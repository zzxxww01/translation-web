"""Source-only workbench. No release, editorial, extraction or publication classifier."""

import asyncio
from types import SimpleNamespace
from threading import RLock

import pytest

from src.api.routers import review
from src.core.file_utils import write_json_atomic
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
