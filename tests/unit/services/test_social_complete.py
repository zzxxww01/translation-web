"""Source-only workbench. No release, editorial, extraction or publication classifier."""

import asyncio
from types import SimpleNamespace
from threading import RLock

import pytest

from src.api.routers import review
from src.core.file_utils import read_json, write_json_atomic
from src.services import social_editor, social_archive, social_evidence, social_feed
from src.services.review import Desk
from src.services.slack_store import SlackStore

C, REF, ME, AUTHOR = "C11111111", "C22222222", "U11111111", "U33333333"
BASE = 1798000000
POST = "The first open hardware design for our new lab is now available for everyone to study."


def ts(i):
    return f"{BASE + i}.123456"


def msg(n, text, root=0, user=AUTHOR, **kw):
    return dict(ts=ts(n), thread_ts=ts(root), user=user, text=text, **kw)


def test_only_explicitly_reviewed_slack_archives_affect_picture_material():
    from src.services.social_changes import attachments

    f = dict(id="F12345678", mimetype="application/zip", size=120, updated=1)
    root = msg(0, POST)
    base = dict(messages=[ts(1)])
    watched = dict(base, archives=[f["id"]])

    def version(picks, **change):
        return attachments([root, msg(1, "", files=[dict(f, **change)])], [root], ME, picks=picks)

    original = version(watched)
    assert original[0] == original[3] == [] and not original[2]
    assert original != version(watched, updated=2) != version(watched, size=200)
    assert original != version(watched, mode="tombstone")
    assert original != version(watched, id="F98765432") == version(base)
    assert original != version(dict(watched, messages=[]))
    assert original != attachments([root], [root], ME, picks=watched)


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = SlackStore(tmp_path / "mirror.db")
    inbox = SimpleNamespace(
        db=db,
        auth=lambda: dict(user_id=ME),
        normalize_message=lambda c, m: dict(m, user_name="Test", segments=[], is_me=m["user"] == ME),
    )
    docs = SimpleNamespace(get=lambda _: None, slack_index=lambda: {})
    ws = SimpleNamespace(lock=RLock(), data={"projects": {}})
    path = tmp_path / "review"
    folder = path / "social"
    folder.mkdir(parents=True)
    write_json_atomic(folder / "editor.json", {C: dict(since=BASE, channels=[REF])})
    write_json_atomic(folder / "retention.json", {C: dict(since=BASE - 100, reviewed={}, reports=[REF])})
    allowed = {C: "social", REF: "requests"}

    def no(*args, **kwargs):
        pytest.fail("The workbench may only translate and proofread")

    for module, names in (
        (social_editor, ["poll", "analyze", "proposal"]),
        (social_evidence, ["refresh"]),
        (social_archive, ["consider", "poll"]),
        (social_feed, ["screen_text"]),
    ):
        for name in names:
            monkeypatch.setattr(module, name, no)

    def make():
        return Desk(path, inbox, docs, ws, complete_only=True)

    desk = make()

    def scan(d=desk):
        d.scan(allowed, select_social=True, repost=[C])
        assert not d.history_jobs
        return [r for r in d.items(allowed) if not r["blocked"]]

    def put(*rows, c=C):
        db.upsert(c, list(rows), True)

    yield SimpleNamespace(**locals())
    db.close()


def test_complete_copy_does_not_need_approval_or_a_model_and_uses_no_extractor(env):
    s = env
    s.put(msg(0, POST), msg(1, "will post tomorrow", user="OPERATIONS"))
    (r,) = s.scan()
    assert r["completeOnly"] and not r.get("validUntil") and not r.get("priority")
    assert s.desk.rows[r["id"]]["source"] == POST
    assert not s.desk.rows[r["id"]]["extract"]
    assert not asyncio.run(review._select_social(s.desk, s.allowed))

    async def produce(source, **kwargs):
        assert source == POST
        return dict(stages=["初译", "二", "三", "终稿"], title="实验室", checks=[], warnings=[])

    asyncio.run(s.desk.process(r["id"], s.allowed, s.no, produce))
    (ready,) = s.scan()
    assert ready["state"] == "ready"
    s.put(
        msg(2, "thanks!", user="OPS"),
        msg(3, "I have posted on XHS", user=ME, files=[dict(id="F12345678", mimetype="image/png")]),
    )
    assert s.scan() == [ready] and s.scan(s.make()) == [ready]


@pytest.mark.parametrize("tail,kind,mime,remove", [
    ("\n+ viz @Kim", "mention", "video/mp4", True),
    ("\n+ viz @Kim", "mention", "image/png", True),
    ("\n+ viz @Kim", "text", "image/png", False),
    ("\n+ viz @Kim", "mention", "text/plain", False),
    ("\nVisualization by @Kim", "mention", "image/png", False),
    (" + viz @Kim", "mention", "image/png", False),
    ("\n+ viz @Kim\nCredit retained.", "mention", "image/png", False),
])
def test_only_a_separate_visual_assignment_with_slack_mention_is_excluded(env, tail, kind, mime, remove):
    def normalize(c, m):
        return dict(m, user_name="Test", is_me=False, segments=[
            dict(type="text", text=POST + tail.split("@")[0]), dict(type=kind, text="@Kim")])

    env.inbox.normalize_message = normalize
    env.put(msg(0, POST + tail, files=[dict(id="F12345678", mimetype=mime)]))
    (r,) = env.scan()
    assert env.desk.rows[r["id"]]["source"] == (POST if remove else POST + tail)
    assert env.db.thread(C, ts(0))[0]["text"] == POST + tail


def test_wait_for_every_reply_and_every_numbered_part(env):
    s = env
    s.put(msg(0, "Thread", reply_count=2, latest_reply=ts(3)), msg(1, "1/3 " + POST))
    assert not s.scan()
    s.put(msg(3, "3/3 The final part."))
    assert not s.scan()
    s.put(msg(2, "2/3 More observations."))
    (r,) = s.scan()
    copy = s.desk.rows[r["id"]]["source"]
    assert copy.index("1/3") < copy.index("2/3") < copy.index("3/3")
    s.db.mark_deleted(C, [ts(2)])
    assert not s.scan() and not s.desk.pending(s.allowed)
    s.put(msg(2, "2/3 More observations."))
    assert s.scan()[0]["id"] == r["id"]


def test_bundled_article_is_one_slack_message_and_keeps_its_copy(env):
    s = env
    copy = (POST + " (1/4)\n\nThe second test was faster. (2/4)\n\n"
            "The third result was flat. (3/4)\n\nFull data: <https://example.org/chart> (4/4)")
    s.put(msg(0, "<!subteam^S123> Annual trends"), msg(1, copy),
          msg(2, "Four numbered parts and a conclusion.", bot_id="B123", user="BOT"))
    (entry,) = s.scan()
    row = s.desk.rows[entry["id"]]
    assert row["source"] == copy
    assert row["social"]["parts"] == [ts(1)]
    assert s.scan(s.make()) == [entry]
    # A missing middle part after an edit must invalidate the old copy.
    s.put(msg(1, copy.replace("The second test was faster. (2/4)\n\n", "")))
    assert not s.scan()
    s.put(msg(1, copy.replace("faster", "slower")))
    (current,) = s.scan()
    assert current["id"] == entry["id"]
    assert s.desk.rows[current["id"]]["source"] == copy.replace("faster", "slower")


@pytest.mark.parametrize("two", [
    "First section. (1/3)\n\nSecond section. (2/3)",
    "1/3 First section.\n2/3 Second section.",
    "*1/3*\nFirst section. (1/3)\n\n*2/3*\nSecond section. (2/3)",
    "First section. （1/3）\n第二段材料。 （2/3）",
    "第一段材料。（1/3）\n第二段材料。（2/3）",
    "1 / 3 First section.\n2 / 3 Second section.",
    "First section. (1/3):thread:\n<https://example.org/results> (2/3)",
])
def test_bundled_article_can_continue_in_another_message(env, two):
    s = env
    s.put(msg(0, "Thread"), msg(2, "Closing remarks. (3/3)"))
    assert not s.scan()
    s.put(msg(1, two))
    (row,) = s.scan()
    assert s.desk.rows[row["id"]]["source"] == two + "\n\nClosing remarks. (3/3)"


@pytest.mark.parametrize("copy", [
    "One (1/3)\nThree (3/3)", "One (1/2)\nTwo (2/3)", "One (1/2)\nOne (1/2)\nTwo (2/2)",
    "One (1/2)\n(2/2)", "1/2 First\n2/2 [insert chart]", "2/2 Second\n1/2 First",
    "1/3 One\n3/3 Three", "1/2 First\n2/2 Copy pending", "One (1/2)\nStill writing… (2/2)",
    "1/2 One (1/3)\n2/2 Two (2/2)", "1/2 One\n2/2 <@U11111111>",
    "One (1/3)\nThree (3/3)[semianalysis]",
    "第一段材料。（1/3）\n第三段材料。（3/3）",
    "## X thread\n**1/3**\nFirst section\n**3/3**\nThird section",
])
def test_bundled_article_waits_on_inconsistent_or_incomplete_parts(env, copy):
    env.put(msg(0, "Research thread"), msg(1, copy))
    assert not env.scan()


@pytest.mark.parametrize("copy", [
    "## X thread\n**1/2**\nOur first set of results.\n**2/2**\nOur second set of results.",
    "First report. (1/2)\n\nFollow-up. (2/2)[semianalysis]",
    "First report. (1/2)\n\nThree years later the results changed. (2/2)",
])
def test_bundled_article_with_a_heading_or_footer_keeps_both_sections(env, copy):
    env.put(msg(0, "Thread"), msg(1, copy))
    (item,) = env.scan()
    assert env.desk.rows[item["id"]]["source"] == copy


@pytest.mark.parametrize("slot", ["[link]", "[link to newsletter]", "[insert article link]"])
def test_bundled_article_waits_for_author_link_then_updates_in_place(env, slot):
    copy = "One (1/2)\nRead more here " + slot + " (2/2)"
    env.put(msg(0, "Thread"), msg(1, copy))
    assert not env.scan()
    env.put(msg(2, "link: <https://example.org/article>"))
    (row,) = env.scan()
    assert env.desk.rows[row["id"]]["source"] == copy.replace(slot, "https://example.org/article")
    env.put(msg(3, "updated link: <https://example.org/new>"))
    (after,) = env.scan()
    assert after["id"] == row["id"]
    assert env.desk.rows[row["id"]]["source"] == copy.replace(slot, "https://example.org/new")


def test_recover_only_previously_missed_bundles_once(env, monkeypatch):
    from src.services import social_complete

    s = env
    s.scan()
    s.put(msg(0, "Thread"), msg(1, "One (1/2)\nTwo (2/2)"), msg(2, "Only part (2/3)", 2),
          msg(3, "An unrelated proposal to review.", 3))
    db = s.db._db
    db.execute("DELETE FROM social_imports WHERE cid=? AND batch='bundled-copy-v1'", (C,))
    db.execute("UPDATE social_topics SET checked=rev,verdict='missing_source',detail=? WHERE cid=?",
               ('{"state":"missing_source"}', C))
    calls = []
    original = social_complete.assemble

    def counted(raw, *args, **kwargs):
        calls.append(raw[0]["ts"])
        return original(raw, *args, **kwargs)

    monkeypatch.setattr(social_complete, "assemble", counted)
    (item,) = s.scan()
    assert s.desk.rows[item["id"]]["ts"] == ts(0)
    assert s.scan(s.make()) == [item]
    assert calls == [ts(0)]


def test_only_link_mentions_acknowledgement_and_incomplete_card_are_not_copy(env):
    s = env
    link = "https://x.com/semianalysis/status/123456"
    s.put(
        msg(0, f"<@{ME}> please repost this on XHS"),
        msg(1, "thank you!", 1),
        msg(2, link, 2, attachments=[dict(from_url=link, text=POST + "…")]),
    )
    assert not s.scan()
    s.put(msg(2, link, 2, attachments=[dict(from_url=link, text=POST)]))
    (r,) = s.scan()
    assert s.desk.rows[r["id"]]["source"] == POST


def test_shorts_and_non_technical_posts_survive_without_a_release_or_subject_filter(env):
    s = env
    s.put(
        msg(0, "Post: See you in London!"),
        msg(1, "Our annual photography exhibition opens in March.", 1),
        msg(2, f"<@{ME}>", 1),
    )
    direct, other = s.scan()
    assert direct["direct"] and not other["direct"]
    assert s.desk.rows[other["id"]]["source"] == "See you in London!"


def test_thread_suffixes_and_other_authors_exclude_chat_but_include_numbered_links(env):
    s = env
    s.put(
        msg(0, "Framework launch thread for Monday"),
        msg(1, POST + " (1/3):thread:", user="OTHER"),
        msg(2, "Read the results: <https://example.org/results> (3/3)", user="OTHER"),
    )
    assert not s.scan()
    s.put(msg(3, "Results from another project here. (2/3)", user="OTHER"))
    (r,) = s.scan()
    src = s.desk.rows[r["id"]]["source"]
    assert "Framework" not in src and "https://example.org/results" in src
    assert src.index("(1/3)") < src.index("(2/3)") < src.index("(3/3)")
    s.put(msg(4, "I would recommend we wait for tomorrow's briefing before sharing this.", user="OTHER"))
    assert s.scan() == [r]


@pytest.mark.parametrize("date", ["Post going out 12/31", "Going live on 1/2", "Tweet scheduled for 2/3"])
def test_operator_schedule_date_is_not_an_incomplete_series(env, date):
    s = env
    s.put(msg(0, "Research thread"), msg(1, POST))
    (before,) = s.scan()
    s.put(msg(2, date, user="editor"))
    (after,) = s.scan()
    assert after["id"] == before["id"]
    assert s.desk.rows[after["id"]]["source"] == POST
    s.put(msg(3, "The next chart is available (2/3)"))
    assert not s.scan()  # A real numbered fragment still needs the rest of its series.


def test_quoted_line_and_updated_source_do_not_duplicate_the_post_or_add_editor_instructions(env):
    s = env
    cta = "The research model is now available, contact us for a trial."
    s.put(msg(0, "<!subteam^S123> Product update"), msg(1, POST),
          msg(2, "> <!subteam^S123> " + cta + "\nlets also add this line into the post thanks"))
    (item,) = s.scan()
    assert s.desk.rows[item["id"]]["source"] == POST + "\n\n" + cta
    updated = POST + "\n\n" + cta.replace("available,", "available")
    s.put(msg(1, updated), msg(3, "Post going out 12/31", user="editor"))
    (item,) = s.scan()
    assert s.desk.rows[item["id"]]["source"] == updated
    assert s.scan() == [item]


def test_old_blocked_schedule_rechecked_once_without_reopening_unrelated_work(env, monkeypatch):
    from src.services import social_complete

    s = env
    s.put(msg(0, POST), msg(1, "Other complete body about a different project.", 1))
    s.scan()
    prior = next(row for row in s.desk.rows.values() if row["ts"] == ts(0))
    social_feed._park(s.desk, prior["id"], "等待补齐 Slack 原稿")
    s.put(msg(2, "Post going out 12/31", user="editor"))
    for root, rev in s.db.social_changes(C, mode=s.db._db.execute(
            "SELECT mode FROM social_channels WHERE cid=?", (C,)).fetchone()[0]):
        assert root == ts(0)
        assert s.db.social_checked(C, root, rev, dict(state="missing_source", watchDraft=True))
    calls = []
    assemble = social_complete.assemble

    def counted(raw, *args, **kwargs):
        calls.append(raw[0]["ts"])
        return assemble(raw, *args, **kwargs)

    monkeypatch.setattr(social_complete, "assemble", counted)
    assert len(s.scan()) == 2
    assert len(s.scan()) == 2
    assert calls == [ts(0)]


def test_repost_links_with_no_body_stay_out_of_translation_and_explain_what_is_missing(env):
    s = env
    s.put(msg(0, "repost"), msg(1, POST))
    (item,) = s.scan()
    s.put(msg(1, "linkedin: <https://linkedin.com/feed/update/abc>\nx: <https://x.com/abc/status/123>"))
    assert not s.scan()
    assert "转发链接" in s.desk.rows[item["id"]]["reason"]
    s.put(msg(2, "Copy: " + POST))
    (restored,) = s.scan()
    assert restored["id"] == item["id"]


def test_open_series_survives_scheduling_dates_and_replies(env):
    s = env
    s.put(
        msg(0, "Series thread"),
        msg(1, "1/ " + POST),
        msg(2, "2/ The lab opens in February."),
        msg(3, "thanks for the post will post 12/19", user="ops"),
    )
    (row,) = s.scan()
    assert s.desk.rows[row["id"]]["source"] == "1/ " + POST + "\n\n2/ The lab opens in February."


def test_check_real_late_links_and_complete_text_with_attribution(env):
    s = env
    source = POST + " A large share of the parts will be manufactured locally, according to <@U33333333>."
    s.put(
        msg(
            0,
            source,
            files=[
                dict(id="F11111111", file_access="visible"),
                dict(id="F22222222", file_access="file_not_found"),
            ],
        )
    )
    (r,) = s.scan()
    assert s.desk.rows[r["id"]]["source"] == source and r["missingFiles"] == 1


def test_pending_copy_is_rechecked_when_supplied_and_comments_are_not_copy(env):
    s = env
    s.put(msg(0, "Copy to follow"), msg(3, "Can we discuss the agenda for our next meeting?", 3))
    assert not s.scan()
    s.put(msg(1, "Final copy: " + POST))
    (r,) = s.scan()
    assert s.desk.rows[r["id"]]["source"] == POST
    s.put(msg(2, "Revised copy: " + POST.replace("first", "second")))
    (again,) = s.scan()
    assert s.desk.rows[again["id"]]["source"] == POST.replace("first", "second")


def test_direct_referral_to_a_complete_older_post_keeps_one_task(env):
    s = env
    s.put(msg(-500, POST, -500))
    assert not s.scan()
    link = f"https://team.slack.com/archives/{C}/p" + ts(-500).replace(".", "")
    s.put(msg(3, f"<@{ME}> please repost this on XHS {link}", 3), c=REF)
    (r,) = s.scan()
    assert r["direct"] and r["platform"] == "小红书" and r["requestUrl"]
    assert s.desk.rows[r["id"]]["source"] == POST


def test_old_suppression_is_restored_to_history_without_retranslation(env):
    s = env
    s.put(msg(0, POST))
    (r,) = s.scan()
    row = s.desk.rows[r["id"]]
    s.desk._save(
        row,
        body="手改稿",
        manual=True,
        state="ready",
        blocked=True,
        parked="已过时",
        social=dict(material="old", parts=[ts(0)], validUntil=1, priority=97),
    )
    s.db.seed_topics(C, {"migration": [ts(0)]})
    (r,) = s.scan()
    assert r["historyOnly"] and r["manual"] and r["state"] == "ready" and not r.get("priorityLabel")
    assert s.desk.rows[r["id"]]["body"] == "手改稿" and not s.desk.pending(s.allowed)
    s.put(msg(3, "Thanks!", user="OPS"))
    assert s.scan() == [r]


def test_legacy_slack_hold_is_not_a_manual_skip_and_missing_attachments_are_visible(env):
    s = env
    s.ws.data["projects"] = {
        "project": dict(threads=[[C, ts(0)]], hold=dict(flag="hold", text="The claim holds up."))
    }
    s.put(msg(0, POST))
    (r,) = s.scan()
    s.desk._save(
        s.desk.rows[r["id"]], state="ready", body="译文", social=dict(parts=[ts(0)], material="old")
    )
    s.put(msg(0, POST, files=[dict(id="F11111111", file_access="file_not_found")]))
    (ready,) = s.scan()
    assert ready["state"] == "ready" and ready["missingFiles"] == 1
    assert s.ws.data["projects"]["project"]["hold"]
    s.desk.scan(s.allowed, select_social=True, repost=[C], skipped=[C + ":" + ts(0)])
    assert s.desk.rows[r["id"]]["blocked"]


def test_owner_clips_or_screenshot_cannot_replace_source_and_corrections_use_latest_text(env):
    s = env
    s.put(msg(0, POST), msg(1, "posted to XHS", user=ME, files=[dict(id="F55555555", mimetype="image/png")]))
    (r,) = s.scan()
    assert s.desk.rows[r["id"]]["source"] == POST
    new = POST.replace("new lab", "Tokyo office")
    s.put(msg(0, new, edited={"ts": ts(3)}))
    (updated,) = s.scan()
    assert r["id"] == updated["id"] and r["version"] != updated["version"]
    assert s.desk.rows[r["id"]]["source"] == new and not s.desk.rows[r["id"]]["extract"]


def test_ignore_restore_and_copy_do_not_call_the_translator_again(env):
    s = env
    s.put(msg(0, POST))
    (r,) = s.scan()
    s.desk._save(
        s.desk.rows[r["id"]],
        body="手改稿",
        manual=True,
        state="ready",
        proof=dict(status="verified", note="已核对"),
    )

    def change(op):
        old = s.desk.rows[r["id"]]
        return s.desk.detail(r["id"], s.allowed, dict(op=op, version=old["version"]))

    assert change("ignore")["state"] == "ignored"
    assert s.scan()[0]["state"] == "ignored"
    back = change("retry")
    assert back["state"] == "ready" and back["body"] == "手改稿" and back["proof"]["status"] == "verified"
    assert change("copy")["state"] == "done"
    s.put(msg(2, "@ team, one more thing", user="OPS"))
    assert s.scan()[0]["state"] == "done" and not s.desk.pending(s.allowed)


def test_instruction_is_a_reply_not_a_post_even_when_long_and_tagged(env):
    from src.services.review_followups import _classify

    chat = msg(
        0,
        f"yo wassup <@{ME}>, can u please make sure all the posts in <#{C}> are out on social "
        "platforms, if i missed tagging you somewhere please translate them and let me know how I can help",
    )
    env.put(chat, c=REF)
    assert not env.scan()
    assert _classify(chat, REF, env.inbox.auth(), {})[0] == "channel"


def test_pending_url_and_handle_correction_change_the_copy_but_not_chat(env):
    s = env
    s.put(
        msg(0, "Launch results <!subteam^S123>"),
        msg(1, POST + " Thanks @Acme. Full chart below."),
        msg(2, "we are ingesting the curve rn, will post the link"),
    )
    assert not s.scan()
    s.put(msg(3, "<https://example.org/results?x=1&y=2|chart>"))
    (r,) = s.scan()
    src = s.desk.rows[r["id"]]["source"]
    assert "https://example.org/results?x=1&y=2" in src and "ingesting" not in src
    s.put(msg(4, "Hey <@U88888888>, Acme’s official X handle is @Acme__AI. can you pls update the tag?"))
    (r2,) = s.scan()
    assert r2["version"] != r["version"] and "@Acme__AI" in s.desk.rows[r["id"]]["source"]
    s.put(
        msg(5, "Updated!", user="OPS"),
        msg(6, "post is live on socials <https://x.com/company/status/900>", user="OPS"),
    )
    assert s.scan() == [r2]
    s.put(msg(3, "<https://example.org/corrected>"))
    (again,) = s.scan()
    src = s.desk.rows[r["id"]]["source"]
    assert "corrected" in src and "results?" not in src
    s.db.mark_deleted(C, [ts(3)])
    assert not s.scan()


def test_explicit_late_link_replaces_original_and_reopens_copy(env):
    s = env
    s.put(msg(0, POST + " https://example.org/old"))
    (r,) = s.scan()
    old = s.desk.rows[r["id"]]
    s.desk._save(old, state="done", body="旧稿", copied_at=BASE + 5)
    s.put(msg(6, "Updated link: <https://example.org/new>"))
    (v,) = s.scan()
    row = s.desk.rows[v["id"]]
    assert row["state"] == "working" and row["previousCopy"]["body"] == "旧稿"
    assert row["source"].count("https://") == 1 and "example.org/new" in row["source"]


def test_updated_graphics_invalidate_copy_without_retranslating_text(env):
    from src.services.review_materials import materials
    from src.services.review_actions import Conflict

    s = env

    def pic(n):
        return dict(id="F1111111" + str(n), mimetype="image/png", size=n)

    s.put(msg(0, POST, files=[pic(1), pic(2)]))
    (r,) = s.scan()
    old = s.desk._save(s.desk.rows[r["id"]], state="ready", body="手工修订", manual=True)
    s.put(msg(1, "Updated image 2", files=[pic(3)]))
    (v,) = s.scan()
    new = s.desk.rows[r["id"]]
    assert v["version"] != old["version"] and v["state"] == "ready" and new["body"] == "手工修订"
    assert [f["size"] for f in materials(new, s.db.thread(C, ts(0)))["files"]] == [1, 3]
    with pytest.raises(Conflict):
        s.desk.detail(r["id"], s.allowed, dict(op="copy", version=old["version"]))
    s.put(msg(2, "", user=ME, files=[pic(4)]))
    assert s.scan() == [v]
    s.put(msg(1, "Updated image 2", files=[dict(pic(3), updated=42)]))
    assert s.scan()[0]["version"] != v["version"]


def test_link_placeholder_can_be_resolved_separately_and_saved_sources_get_new_files(env):
    s = env
    s.put(msg(0, POST + " [link]"))
    assert not s.scan()
    s.put(msg(1, "https://example.org/research"))
    (v,) = s.scan()
    assert s.desk.rows[v["id"]]["source"] == POST + " https://example.org/research"


def test_curated_source_cannot_be_replaced_with_a_discussion_or_unrelated_url(env):
    s = env
    s.put(msg(0, POST + " https://example.org/blog"))
    (v,) = s.scan()
    row = s.desk.rows[v["id"]]
    s.desk._save(
        row,
        state="ready",
        body="手改稿",
        manual=True,
        source="Chosen excerpt https://example.org/blog",
        social=dict(parts=[ts(0)], material="old"),
    )
    s.put(msg(1, "<https://www.youtube.com/watch?v=123>"))
    (v,) = s.scan()
    assert s.desk.rows[v["id"]]["source"] == "Chosen excerpt https://example.org/blog"
    s.put(msg(2, "Corrected link: <https://example.org/revised>"))
    (v,) = s.scan()
    assert s.desk.rows[v["id"]]["source"] == "Chosen excerpt https://example.org/revised"
    s.db.mark_deleted(C, [ts(2)])
    (v,) = s.scan()
    assert s.desk.rows[v["id"]]["source"] == "Chosen excerpt https://example.org/blog"


def test_missing_file_waits_and_replacement_releases_the_same_draft(env):
    from src.services.review_actions import Conflict

    s = env
    s.put(
        msg(
            0,
            POST,
            files=[
                dict(id="F11111111", mimetype="image/png"),
                dict(id="F11111112", file_access="file_not_found"),
            ],
        )
    )
    (v,) = s.scan()
    row = s.desk._save(s.desk.rows[v["id"]], state="ready", body="译文", proofSkip=True)
    with pytest.raises(Conflict):
        s.desk.detail(v["id"], s.allowed, dict(op="copy", version=row["version"]))
    s.put(msg(2, "Replacement image", files=[dict(id="F11111113", mimetype="image/png")]))
    (r,) = s.scan()
    assert not r.get("missingFiles") and r["state"] == "ready"
    assert s.desk.rows[r["id"]]["social"]["imageIds"] == ["F11111111", "F11111113"]


def test_charts_redistributed_to_numbered_parts_of_one_post(env):
    from src.services.social_changes import attachments

    def image(index):
        return dict(id=f"F9000000{index}", mimetype="image/png", name=f"{index}-chart.png", size=2048)

    parts = [msg(i, POST + f" {i}/4 :thread:", files=[image(i)]) for i in range(1, 4)]
    parts[0]["files"].extend([dict(id=f"F8000000{j}", file_access="file_not_found") for j in (1, 2)])
    root = msg(0, "new charts")
    assert attachments([root, *parts], parts, ME)[0] == ["F90000001", "F90000002", "F90000003"]
    assert attachments([root, *parts], parts, ME)[2] == 0
    parts[2]["files"][0]["name"] = "4-elsewhere.png"
    assert attachments([root, *parts], parts, ME)[2] == 2


def test_copy_never_validates_the_previous_text_after_newer_text_is_cached(env):
    from src.services.review_actions import Conflict

    s = env
    s.put(msg(0, POST))
    (r,) = s.scan()
    row = s.desk._save(s.desk.rows[r["id"]], state="done", body="旧版", copied_at=BASE + 1)
    s.put(msg(0, POST + " Updated chart."))
    with pytest.raises(Conflict):
        s.desk.detail(row["id"], s.allowed)
    (r,) = s.scan()
    assert r["state"] == "working" and "Updated chart." in s.desk.rows[r["id"]]["source"]


def test_only_unambiguous_source_corrections_change_draft(env):
    env.put(msg(0, POST+" Results grew by 20% in 2025."))
    (v,) = env.scan()
    env.put(msg(1, "Correction: 20% should read 22%.", user="OPS"))
    assert env.scan() == [v]
    env.put(msg(2, "Correction: 20% should read 22%."))
    (latest,) = env.scan()
    assert env.desk.rows[latest["id"]]["source"] == POST + " Results grew by 22% in 2025."
    env.db.mark_deleted(C, [ts(2)])
    (original,) = env.scan()
    assert env.desk.rows[original["id"]]["source"].endswith("20% in 2025.")


@pytest.mark.parametrize("display_name", ["Alex", "Alex Li（李明)", "Alex Li (李明)"])
def test_legacy_header_rebinds_edited_copy_and_image_then_rechecks_manual_body(env, display_name):
    s = env
    s.put(msg(0, POST))
    (r,) = s.scan()
    original = POST + " Customers committed to buy 900 chips. Source: https://example.org/blog"
    s.desk._save(
        s.desk.rows[r["id"]],
        body="手改稿，客户承诺购买 900 颗芯片。",
        source=original,
        manual=True,
        state="check",
        extract=True,
        proofSkip=True,
        social=dict(parts=[ts(0)], material="old"),
    )
    s.desk.automatic_proof = True
    image = dict(id="F12345678", mimetype="image/png")
    updated = POST + " Customers expressed interest. Source: https://example.org/blog"
    s.put(
        msg(0, "Professional post and victory lap"),
        msg(
            1,
            updated + f"\n\n@{display_name}'s Computer (https://www.perplexity.ai/computer/123)",
            edited=dict(ts=ts(7)),
            files=[image],
        ),
    )
    (r,) = s.scan()
    row = s.desk.rows[r["id"]]
    assert row["source"] == updated and not row["extract"]
    assert row["body"].startswith("手改稿") and row["proof"]["status"] == "pending"
    assert row["social"]["parts"] == [ts(1)] and row["social"]["imageIds"] == ["F12345678"]
    s.put(msg(2, "Looks good!", user="OPS"))
    assert s.scan() == [r]
    s.put(msg(1, updated.replace("interest", "strong interest"), edited=dict(ts=ts(10)), files=[image]))
    (changed,) = s.scan()
    assert "strong interest" in s.desk.rows[changed["id"]]["source"]


@pytest.mark.parametrize(
    "line",
    [
        "Please reply to https://x.com/example/status/123?src=share with ",
        "https://x.com/example/status/123?src=share\nQT RT: ",
    ],
)
def test_reply_target_is_available_separately_without_the_internal_instruction(env, line):
    from src.services.review_materials import materials

    env.put(msg(0, line + POST))
    (v,) = env.scan()
    row = env.desk.rows[v["id"]]
    assert row["source"] == POST
    assert materials(row, env.db.thread(C, ts(0)))["quote"] == "https://x.com/example/status/123"


def test_curated_app_parts_have_images_not_unselected_bots_or_owner_replies(env):
    from src.services import social_changes

    def shot(n, user=AUTHOR, **kwargs):
        return msg(n, f"{n}/5 {POST}", user=user, files=[dict(id=f"F1234567{n}", mimetype="image/png")],
                   **kwargs)

    parts = [shot(i, bot_id="B12345678") for i in range(1, 6)]
    raw = [msg(0, "Original post"), *parts, shot(6, bot_id="B12345678"), shot(7, user=ME)]
    files, _, missing, videos = social_changes.attachments(raw, parts, ME)
    assert files == [f"F1234567{n}" for n in range(1, 6)] and not videos and not missing


def test_admitted_illustration_takes_precedence_over_initial_text(env):
    env.put(msg(0, POST), msg(1, "thank you", user="OPS"),
            msg(2, "additional images", files=[dict(id="F12345678", mimetype="image/png")]))
    (item,) = env.scan()
    assert env.desk.rows[item["id"]]["social"]["imageIds"] == ["F12345678"]
    assert item["taskType"] == "图文帖"


def post_version(env, original, *, key=None, title="帖子页选中", body="编辑选定的版本\n\n#保留话题", updated=BASE+10,
                 raw=None, kind="manual"):
    from src.services.post_drafts import PostDraftStore, slack_draft_id

    store = PostDraftStore(env.path / "test-posts")
    env.desk.drafts = store
    key = key or slack_draft_id(C, ts(0))
    doc = store.put_system(dict(
        id=key, source="manual" if key.startswith("m_") else "slack", auto=False,
        state=dict(originalText=original, selectedTitle=title, generatedTitles=["未选标题"], currentVersionId="v1",
                   versions=[dict(id="v1", type=kind, content=body), dict(id="v2", type="optimization", content="别的版本")])))
    doc["updated_at"] = updated
    if raw:
        doc.update(raw)
    write_json_atomic(store._path(key), doc)
    return store._path(key)


def first_final(env, text=POST):
    env.put(msg(0, text))
    (item,) = env.scan()
    r = env.desk.rows[item["id"]]
    return env.desk._save(r, state="ready", title="初始标题", body="已校对的旧正文", assessed=True)


def test_pictures_embedded_in_documents_make_a_post_even_when_combined_copy_is_long(env):
    from src.services.review_delivery import pack_stamp

    row = dict(first_final(env), kind="文章")
    row["social"] = dict(row["social"], historyOnly=True, imageIds=[])
    row["deliveryPack"] = dict(kind="pictures", sha="a" * 64, source=pack_stamp(row), count=3,
                               pictureCounts=[1, 2])
    assert env.desk._typed_summary(row)["taskType"] == "图文帖"
    # Don't infer a pictured post from an obsolete package.
    assert env.desk._typed_summary(dict(row, source="replacement"))["taskType"] == "长文翻译"


def test_user_copy_is_pulled_by_selected_version_after_slack_stops_changing(env):
    from src.services.review_actions import Conflict

    first = first_final(env, "1/ " + POST)
    f = post_version(env, POST)
    before = f.read_bytes()
    (item,) = env.scan()
    current = env.desk.detail(item["id"], env.allowed)
    assert item["title"] == "帖子页选中" and item["manual"] and current["body"] == "编辑选定的版本\n\n#保留话题"
    assert current["previousEdition"]["body"] == first["body"]
    assert f.read_bytes() == before and env.scan() == [item]
    local = env.desk.detail(item["id"], env.allowed, dict(op="edit", version=item["version"], body="我亲自改的"))
    assert env.scan()[0]["version"] == local["version"]
    assert env.desk.detail(item["id"], env.allowed)["body"] == "我亲自改的"
    post_version(env, POST, body="另一版", updated=BASE + 15)
    assert env.desk.detail(item["id"], env.allowed)["body"] == "我亲自改的"
    with pytest.raises(Conflict):
        env.desk.detail(item["id"], env.allowed, dict(op="copy", version=first["version"]))


def test_copy_gets_blocked_when_a_previously_linked_post_changed(env):
    from src.services.review_actions import Conflict

    r = first_final(env)
    post_version(env, POST)
    (current,) = env.scan()
    post_version(env, POST, updated=BASE+30, body="新手改")
    with pytest.raises(Conflict):
        env.desk.detail(r["id"], env.allowed, dict(op="copy", version=current["version"]))
    assert env.desk.detail(r["id"], env.allowed)["body"] == "新手改"


def test_standalone_draft_matches_only_unique_full_copy_never_a_candidate_title(env):
    r = first_final(env)
    post_version(env, POST, key="m_123456789abc", title="")
    (item,) = env.scan()
    assert item["title"] == r["title"] and item["draft_id"] == "m_123456789abc"
    assert env.desk.rows[item["id"]]["body"].endswith("#保留话题")


@pytest.mark.parametrize("mismatch", ["duplicate", "link", "short", "other", "automatic"])
def test_cannot_attach_an_ambiguous_or_stale_post(env, mismatch):
    text = "New devices arrived yesterday." if mismatch == "short" else POST
    r = first_final(env, text)
    if mismatch == "duplicate":
        post_version(env, POST, key="m_fedcba987654")
    post_version(env, text + (" https://not-original.test" if mismatch == "link" else ""),
                 key="s_C22222222_" + ts(0).replace(".", "_") if mismatch == "other" else "m_123456789abc",
                 kind="translation" if mismatch == "automatic" else "manual",
                 raw={"auto": True} if mismatch == "automatic" else None)
    assert env.scan()[0]["title"] == r["title"]


def test_handoff_guidance_does_not_publish_or_turn_returned_images_into_artwork(env):
    r = first_final(env)
    env.put(msg(1, "Preview", user=ME, files=[dict(id="F12345678", mimetype="image/png")]))
    (item,) = env.scan()
    assert item["version"] == r["version"] and item["state"] == "ready"
    detail = env.desk.detail(r["id"], env.allowed)
    assert detail["materials"]["files"] == []
    assert detail["delivery"]["screens"][0]["id"] == "F12345678"
    assert not detail["delivery"].get("published")


def test_clean_final_does_not_strip_link_labels_or_alter_original_dates():
    from src.services.review_delivery import clean

    original = "Renewals in January of next year."
    body = ("许可证将在明年 1 月续期。\nexample.org/a?b=1 (https://example.org/a?b=1)\n"
            "a@b.cn (mailto:a@b.cn)\n报告 (https://x.org/a)\n"
            "b.cn/w (https://b.cn/w?x=1)\n#保留")
    final = clean(original, body, ts(0))
    assert final == ("许可证将在 2027 年 1 月续期。\nhttps://example.org/a?b=1\n"
                     "a@b.cn\n报告 (https://x.org/a)\nb.cn/w (https://b.cn/w?x=1)\n#保留")
    assert clean(original, final, ts(0)) == final
    assert clean(POST, "明年 1 月", ts(0)) == "明年 1 月"


def test_link_and_number_change_retains_a_custom_caption_and_title(env):
    s = env
    source = POST + " We installed 17 units. https://example.com/a"
    r = first_final(s, source)
    edited = s.desk.detail(r["id"], s.allowed, dict(op="edit", version=r["version"], title="实测",
                           body="我们装了 17 台。https://example.com/a\n\n#实验"))
    s.put(msg(0, source.replace("17", "18").replace("/a", "/b"), edited=dict(ts=ts(2))))
    (item,) = s.scan()
    updated = s.desk.detail(r["id"], s.allowed)
    assert item["state"] == "ready" and updated["title"] == "实测"
    assert updated["body"] == "我们装了 18 台。https://example.com/b\n\n#实验"
    assert updated["previousEdition"]["body"] == edited["body"]
    assert updated["version"] != edited["version"] and updated["manual"]


def test_app_relay_must_be_a_single_numbered_series_under_a_human_thread_header():
    from src.services.social_complete import body

    header = msg(0, ":thread: Foundry earnings")
    parts = [msg(i, f"{i}/ " + POST, user="U93210401", bot_id="B88888888",
                 files=[dict(id=f"F1234567{i}", mimetype="image/png")]) for i in range(1, 4)]
    noise = msg(5, "Generated by an app.", user="U93210402", bot_id="B99999999")
    assert body([header, *parts, noise], ME, False) == (parts, None)
    assert body([header, parts[0], parts[2]], ME, False)[0] == []
    assert not body([header, *parts[:2], dict(parts[-1], bot_id="B99999999")], ME, False)[0]
    assert not body([header, parts[0]], ME, False)[0]
    assert not body([parts[0], *parts[1:]], ME, False)[0]
    regular = msg(0, POST)
    assert body([regular, *parts], ME, False)[0] == [regular]


def test_user_steps_survive_restart_are_scoped_and_never_approve_or_send(env):
    from src.services import review_delivery as delivery
    from src.services.review_actions import Conflict

    row = first_final(env)
    key = row["id"]
    meta = delivery.workspace(env.desk, env.allowed)
    ver = meta["posts"][key]["bodyStamp"]
    store = lambda **kwargs: delivery.record(env.desk, {key}, **dict(
        owner=meta["owner"], key=key, stamp=ver, platform="xhs", step="body") | kwargs)
    with pytest.raises(Conflict):
        store(owner="other")
    with pytest.raises(KeyError):
        store(key="hidden")
    store()
    store(platform="wechat", step="title", stamp="abc")
    usage = delivery.usage(env.make(), {key})
    assert usage[key]["xhs"]["body"]["stamp"] == ver
    assert usage[key]["wechat"]["title"]["stamp"] == "abc"
    assert "published" not in usage[key]["xhs"] and "title" not in usage[key]["xhs"]
    assert not delivery.usage(env.desk, set())
    assert env.desk.rows[key] == row
    store(step="published")
    store(step="published", stamp="")
    assert "published" not in delivery.usage(env.desk, {key})[key]["xhs"]
    assert env.desk.rows[key]["state"] == "ready"


@pytest.mark.parametrize("conflict", [False, True])
def test_new_source_merges_unrelated_paragraphs_but_does_not_replace_manual_rewrites(env, conflict):
    source = POST + "\n\nThe prototype is still under test."
    first = first_final(env, source)
    key = first["id"]
    baseline = "我们发布了首个开放硬件设计。\n\n样机仍在测试中。"
    row = env.desk._save(first, body=baseline, title="开放硬件设计")
    mine = baseline.replace("我们发布了", "实验室推出了") + "\n\n#硬件"
    env.desk.detail(key, env.allowed, dict(op="edit", version=row["version"], body=mine, title="我改的标题"))
    changed = source.replace("open hardware", "open software") if conflict else source.replace("still under test", "now shipping")
    env.put(msg(0, changed, edited=dict(ts=ts(5))))
    (item,) = env.scan()
    assert item["state"] == "working"
    new = "首个开源软件已发布。\n\n样机仍在测试中。" if conflict else "首个开源硬件设计已发布。\n\n样机现已发货。"

    async def produce(text, **kwargs):
        assert text == changed
        return dict(stages=[new] * 4, title="另一个标题", checks=[], warnings=[])

    asyncio.run(env.desk.process(key, env.allowed, None, produce))
    saved = env.desk.detail(key, env.allowed)
    assert saved["manual"] and saved["title"] == "我改的标题"
    if conflict:
        assert saved["state"] == "check" and saved["body"] == mine and saved["suggestion"] == new
    else:
        assert saved["state"] == "ready" and not saved["suggestion"]
        assert saved["body"] == mine.replace("仍在测试中", "现已发货")
        assert saved["previousEdition"]["body"] == mine
        assert env.scan()[0]["version"] == saved["version"]


def test_editing_a_taken_draft_commits_only_on_save(env):
    row = first_final(env)
    taken = env.desk.detail(row["id"], env.allowed, dict(op="copy", version=row["version"]))
    edited = env.desk.detail(row["id"], env.allowed, dict(op="edit", version=taken["version"], body="我的新稿"))
    assert edited["body"] == "我的新稿" and edited["previousEdition"]["body"] == taken["body"]
    assert edited["state"] == "ready" and not edited["copied_at"]


@pytest.mark.parametrize("keep", ["title", "body"])
def test_only_the_field_changed_on_posts_can_replace_a_saved_desk_edit(env, keep):
    r = first_final(env)
    raw = dict(title="帖子页标题", body="帖子页正文")
    post_version(env, POST, **raw)
    current, = env.scan()
    desk_copy = env.desk.detail(r["id"], env.allowed, dict(op="edit", version=current["version"],
                                      **{keep: "工作台单独改过的" + keep}))
    changed = "body" if keep == "title" else "title"
    raw[changed] = "帖子页刚改的" + changed
    newer = env.desk.rows[r["id"]]["deskEditedAt"] + 2
    post_version(env, POST, updated=newer, **raw)
    result = env.desk.detail(r["id"], env.allowed)
    assert result[changed] == raw[changed]
    assert result[keep] == desk_copy[keep] and result["previousEdition"][keep] == desk_copy[keep]
    assert result["delivery"]["origin"] == "合并两处手改"
    assert env.scan()[0]["version"] == result["version"]
    raw[keep] = "另一次手动修改" + keep
    post_version(env, POST, updated=newer + 10, **raw)
    updated = env.desk.detail(r["id"], env.allowed)
    assert updated[keep] == raw[keep] and updated["previousEdition"][keep] == desk_copy[keep]
    assert updated["delivery"]["origin"] == "帖子页保存稿"


def test_earlier_user_title_is_not_replaced_by_automatic_formatting(env):
    first = first_final(env)
    post_version(env, POST, title="我选择的标题", body="account.example (https://account.example)")
    env.scan()
    item = env.desk.detail(first["id"], env.allowed)
    assert item["body"] == "https://account.example"
    assert item["previousEdition"]["body"] == first["body"]
    local = env.desk.detail(first["id"], env.allowed, dict(op="edit", version=item["version"], body="手动补充的另一段"))
    post_version(env, POST, title="改了标题", body="account.example (https://account.example)",
                 updated=env.desk.rows[first["id"]]["deskEditedAt"] + 1)
    updated = env.desk.detail(first["id"], env.allowed)
    assert updated["body"] == local["body"] and updated["title"] == "改了标题"


def test_explicit_choice_on_auto_post_only_updates_its_title(env):
    r = first_final(env)
    f = post_version(env, POST, title="选定标题", body="自动生成的翻译", kind="translation", raw={"auto": True})
    doc = read_json(f)
    doc["state"].update(pickedTitle="选定标题")
    write_json_atomic(f, doc)
    current = env.desk.detail(r["id"], env.allowed)
    assert current["title"] == "选定标题" and current["body"] == r["body"]
    post_version(env, POST, title="另外生成的", body="自动补写", kind="translation", raw={"auto": True}, updated=BASE+80)
    new = env.desk.detail(r["id"], env.allowed)
    assert new["title"] == current["title"] and new["body"] == current["body"]


def test_selected_media_remains_in_order_then_uses_a_later_replacement():
    from src.services import social_changes

    def img(i):
        return dict(id=f"F1234567{i}", mimetype="image/png")

    a = msg(0, POST, files=[img(0)])
    files = msg(1, "Use these three for the carousel", user="OTHER", files=[img(1), img(2), img(3)])
    initial = [a, files, msg(2, "", user=ME, files=[img(4)]), msg(3, "FYI", files=[img(5)])]
    picks = {"through": ts(3), "messages": [ts(1), ts(2)]}
    images, stamp, missing, videos = social_changes.attachments(initial, [a], ME, picks=picks)
    assert images == [img(i)["id"] for i in (1, 2, 3)] and not missing and not videos
    more = [*initial, msg(4, "Replace chart 2", files=[img(6)]), msg(5, "use this", user=ME, files=[img(7)])]
    ids, stamp2, _, _ = social_changes.attachments(more, [a], ME, picks=picks)
    assert ids == [img(i)["id"] for i in (1, 6, 3)] and stamp != stamp2
    newer = [a, dict(files, files=[img(8)]), *initial[2:]]
    assert social_changes.attachments(newer, [a], ME, picks=picks)[0] == [img(8)["id"]]
    assert not social_changes.attachments([a, *initial[2:]], [a], ME, picks=picks)[0]


def test_video_replacement_and_revision_update_the_material_stamp_without_changing_text():
    from src.services.social_complete import assemble

    old = dict(id="F12345678", mimetype="video/mp4", size=1234)
    corrected = dict(old, id="F12345679")
    raw = [msg(0, POST, files=[old]), msg(1, "Use this video instead", files=[corrected])]
    a = assemble(raw, ME, {}, since=BASE)
    assert a["asset"] == corrected["id"]
    b = assemble([raw[0], dict(raw[1], files=[dict(corrected, updated=4)])], ME, {}, since=BASE)
    assert b["material"] == a["material"] and b["mediaStamp"] != a["mediaStamp"]
    assert b["signature"] != a["signature"]
    separate = [raw[0], msg(1, "and a second clip", files=[corrected])]
    assert not assemble(separate, ME, {}, since=BASE).get("asset")
    saved = dict(body="已有中文稿", source=POST, social=dict(a, mediaPicks={"through": ts(1), "messages": [ts(1)]},
                 historyOnly=True, savedSource=True))
    assert assemble(raw, ME, saved, since=BASE)["asset"] == corrected["id"]
    vanished = assemble([raw[0]], ME, saved, since=BASE)
    assert not vanished.get("asset")


def test_author_captioned_graphic_is_distinct_from_reference_and_receipt():
    from src.services.social_changes import attachments

    raw = [msg(0, POST)]
    for i, label in enumerate(["Picture for the post:", "Example only", "Screenshot for reference",
                               "for posterity", "Here is an unrelated screen"], 1):
        raw.append(msg(i, label, files=[dict(id=f"F1234567{i}", mimetype="image/png")]))
    assert attachments(raw, raw[:1], ME)[0] == ["F12345671"]


def test_images_for_numbered_replies_follow_the_requested_order_not_upload_time(env):
    from src.services.review_materials import materials

    def art(n):
        return dict(id=f"F1234567{n}", mimetype="image/png", size=n)

    copy = "First item. (1/3)\nSecond item. (2/3)\nLast item. (3/3)"
    env.put(msg(0, "Research thread"), msg(1, copy),
            msg(2, "Source: Nature, image for 3rd thread", files=[art(3)]),
            msg(3, "Pic for tweet 2", files=[art(2)]),
            msg(4, "image for the first message", files=[art(1)]))
    (item,) = env.scan()
    row = env.desk.rows[item["id"]]
    assert row["source"] == copy
    assert row["social"]["imageIds"] == [art(n)["id"] for n in (1, 2, 3)]
    old = env.desk._save(row, state="ready", body="保留这一版", manual=True)
    env.put(msg(5, "Updated picture for tweet 2", files=[art(4)]),
            msg(6, "Pic for tweet 3", user=ME, files=[art(5)]),
            msg(7, "Pic for tweet 1", user="SOMEONE", files=[art(6)]))
    (current,) = env.scan()
    row = env.desk.rows[item["id"]]
    assert old["version"] != current["version"] and row["body"] == old["body"]
    assert [v["size"] for v in materials(row, env.db.thread(C, ts(0)))["files"]] == [1, 4, 3]
    assert env.scan(env.make()) == [current]


def test_artwork_instructions_cannot_become_copy_or_include_reference_screens():
    from src.services.social_changes import attachments
    from src.services.social_complete import body

    raw = [msg(0, POST, files=[dict(id="F12345670", mimetype="image/png")])]
    captions = ["Pic for tweet 3", "第 2 条的配图", "image for the first message",
                "Screenshot for tweet 1", "Pic for tweet 1 for reference", "Picture for tweet 2?", "图配第2段"]
    for i, text in enumerate(captions, 1):
        raw.append(msg(i, text, files=[dict(id=f"F1234567{i}", mimetype="image/png")]))
    assert body(raw[:4], ME, False)[0] == raw[:1]
    assert attachments(raw, raw[:1], ME)[0] == [f"F1234567{n}" for n in (0, 3, 2, 7, 1)]


def test_replacing_a_section_image_does_not_move_an_untagged_chart():
    from src.services.social_changes import attachments

    raw = [msg(0, POST)]
    for i, label in enumerate(["Image for post 1", "", "Pic for post 3", "New pic for post 1"], 1):
        raw.append(msg(i, label, files=[dict(id=f"F1234567{i}", mimetype="image/png")]))
    assert attachments(raw, raw[:1], ME)[0] == ["F12345674", "F12345672", "F12345673"]


def test_reviewed_picture_order_can_put_a_late_correction_first_but_not_restore_removed_files():
    from src.services.social_changes import attachments

    raw = [msg(0, POST)]
    for i in (1, 2, 3):
        raw.append(msg(i, "", files=[dict(id=f"F1234567{i}", mimetype="image/png")]))
    picks = dict(messages=[ts(2), ts(3)], through=float(ts(3)), order=["F12345673", "F12345672"])
    assert attachments(raw, raw[:1], ME, picks=picks)[0] == picks["order"]
    assert attachments(raw[:3], raw[:1], ME, picks=picks)[0] == ["F12345672"]
    raw.append(msg(4, "Updated image 1", files=[dict(id="F12345674", mimetype="image/png")]))
    assert attachments(raw, raw[:1], ME, picks=picks)[0] == ["F12345674", "F12345672"]


def test_update_sentence_can_arrive_immediately_before_the_authors_new_video():
    from src.services.social_complete import assemble

    one = dict(id="F11111111", mimetype="video/mp4", size=45)
    new = dict(one, id="F22222222", size=53)
    head = [msg(0, POST, files=[one]), msg(1, "Please use this video instead:")]
    assert assemble(head + [msg(2, "", files=[new])], ME, {}, since=BASE)["asset"] == new["id"]
    assert assemble(head + [msg(2, "", user=ME, files=[new])], ME, {}, since=BASE)["asset"] == one["id"]
    # A different author and a subsequent unrelated upload cannot consume the replacement.
    assert not assemble(head + [msg(2, "Another topic"), msg(3, "", files=[new])],
                        ME, {}, since=BASE).get("asset")
    assert assemble(head + [msg(2, "for reference", files=[new])], ME, {}, since=BASE)["asset"] == one["id"]


def test_archived_alternates_exclude_a_withdrawn_clip_in_a_shared_upload():
    from src.services.social_complete import assemble, fragment
    from src.services.review_materials import materials

    files = [dict(id="F1111111" + str(i), mimetype="video/mp4", size=60) for i in range(3)]
    first = msg(0, POST, files=files)
    picks = dict(through=ts(0), messages=[ts(0)], exclude=[files[0]["id"]])
    meta = dict(parts=[ts(0)], fragments={ts(0): fragment(first, None)}, historyOnly=True, savedSource=True,
                mediaPicks=picks)
    prior = dict(source=POST, body="校对稿", social=meta, ts=ts(0))
    collection = assemble([first], ME, prior, since=BASE + 200)
    assert collection["videoIds"] == [x["id"] for x in files[1:]]
    assert not collection.get("asset")
    material = materials(dict(prior, social=collection), [first, msg(1, "", files=[files[0]], is_me=True)])
    assert [x["id"] for x in material["files"]] == collection["videoIds"]
    removed = assemble([dict(first, files=files[:2])], ME, prior, since=BASE + 200)
    assert removed["asset"] == files[1]["id"] and removed["mediaStamp"] != collection["mediaStamp"]


def test_document_participates_in_a_curated_source_stamp():
    from src.services.social_complete import assemble, fragment

    doc = dict(id="F11111111", size=60, mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    head = msg(0, POST, files=[doc])
    picks = dict(through=ts(0), messages=[ts(0)])
    meta = dict(parts=[ts(0)], fragments={ts(0): fragment(head, None)}, historyOnly=True, savedSource=True,
                mediaPicks=picks)
    prior = dict(source=POST, body="校对稿", social=meta, ts=ts(0))
    original = assemble([head], ME, prior, since=BASE + 100)
    changed = assemble([dict(head, files=[dict(doc, updated=12)])], ME, prior, since=BASE + 100)
    assert changed["mediaStamp"] != original["mediaStamp"]
    assert changed["imageIds"] == [] and not changed.get("asset")


def test_saved_copy_extracted_from_a_file_tracks_its_revision_separately_from_photos():
    from src.services.social_complete import assemble, fragment

    doc = dict(id="F11111111", size=60, updated=22, mimetype="application/zip")
    head = msg(0, POST, files=[doc])
    picks = dict(through=ts(0), messages=[ts(0)], archives=[doc["id"]],
                 textFiles={doc["id"]: [ts(0), 22, 60]})
    meta = dict(parts=[ts(0)], fragments={ts(0): fragment(head, None)}, historyOnly=True, savedSource=True,
                mediaPicks=picks)
    saved = dict(source="Full text extracted from the attachment", body="已手改", manual=True, social=meta, ts=ts(0))

    def result(files):
        return assemble([dict(head, files=files)], ME, saved, since=BASE + 100)

    original = result([doc])
    assert original["state"] == "go"
    image = dict(id="F22222222", mimetype="image/png")
    assert result([doc, image])["imageIds"] == [image["id"]]
    for files in ([], [dict(doc, updated=23)], [dict(doc, size=59)], [dict(doc, mode="tombstone")],
                  [dict(doc, id="F33333333")]):
        assert result(files) == {"state": "gap", "documentChanged": True}
    assert result([doc]) == original
    assert saved["body"] == "已手改"
