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
