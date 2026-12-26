"""A public English post is evidence, not a Chinese delivery receipt."""

import pytest
from src.services.slack_store import SlackStore

C = "C12345678"
T = "1740000000.000001"
M = "U12345678"
OPS = "U21234567"
RULES = {"publishers": [OPS], "aliases": ["Reviewer"]}
COPY = "Our newest benchmark shows an improvement in inference throughput on the same chips. Here are the results."
URL = "https://x.com/SemiAnalysis_/status/1234567890123456789"


def msg(i, text="", user=OPS, **fields):
    return dict(ts=f"174000000{i}.000001", thread_ts=T, user=user, text=text, **fields)


def thread(*replies):
    return [
        msg(0, COPY, user="U3"),
        *[msg(i, text) if isinstance(text, str) else text for i, text in enumerate(replies, 1)],
    ]


def decision(*replies):
    from src.services.social_intake import evaluate

    return evaluate(thread(*replies), M, RULES)


@pytest.mark.parametrize(
    "signal",
    [
        "sch tomorrow 8am PT",
        "drafted for approval",
        "will post",
        "posting rn",
        "is it posted?",
        "not posted yet",
        "another post went out an hour ago",
        "thanks @team",
        "👍",
        "posted on socials, please hold off",
    ],
)
def test_waiting_signals_never_translate(signal):
    assert decision(signal)["state"] != "go"


def test_clearance_can_change_in_both_directions():
    assert decision("posted on socials")["state"] == "go"
    assert decision("posted on socials", "wait, don't publish yet")["state"] == "hold"
    assert (
        decision("posted on socials", "wait, don't publish yet", "updated post is live")["state"] == "go"
    )
    assert decision("posted on socials", "don't post in China", "live on X")["state"] == "hold"
    assert decision(f"sch 12/31 <@{M}>")["state"] != "go"
    assert decision(f"please post on XHS now <@{M}>")["direct"]
    assert decision(f"please post on XHS now <@{M}>")["state"] == "go"
    assert decision(f"congrats <@{M}>")["state"] != "go"
    assert decision(msg(1, "posted", user="Urandom"))["state"] != "go"


def test_link_needs_matching_content_and_irrelevant_update_is_stable():
    def link(copy):
        return msg(1, URL, attachments=[{"text": copy, "from_url": URL}])

    assert decision(link("A separate event last week."))["state"] != "go"
    live = decision(link(COPY))
    assert live["state"] == "go"
    assert decision(link(COPY), "thanks!", "lol")["signature"] == live["signature"]
    assert decision(link(COPY), "please replace throughput with latency")["signature"] != live["signature"]


def test_receipt_and_delayed_media():
    from src.services.social_intake import evaluate

    g = [msg(0, "Grid video"), msg(1, f"please post this on XHS <@{M}>")]
    assert evaluate(g, M, RULES)["state"] != "go"
    g.append(msg(2, attachments=[{"files": [{"id": "F12", "mimetype": "video/mp4"}]}]))
    assert evaluate(g, M, RULES)["state"] == "go"
    g.append(msg(3, user=M, files=[{"mimetype": "image/png"}]))
    assert evaluate(g, M, RULES)["state"] == "preview"
    g.append(msg(4, f"please repost this on WeChat <@{M}>"))
    assert evaluate(g, M, RULES)["state"] == "go"
    g.append(msg(5, "I have posted in Wechat", user=M))
    assert evaluate(g, M, RULES)["state"] == "sent"


def test_cache_refresh_ignores_server_layout_and_reactions_but_keeps_edits(tmp_path):
    path = tmp_path / "slack.db"
    db = SlackStore(path)
    first = msg(0, COPY, blocks=[{"block_id": "old"}])
    db.upsert(C, [first], True)
    ((key, rev),) = db.social_changes(C)
    assert db.social_checked(C, key, rev, {"state": "go"})
    db.close()
    db = SlackStore(path)
    refreshed = dict(first, blocks=[{"block_id": "different"}], reactions=[{"name": "heart"}])
    db.upsert(C, [refreshed], True)
    assert db.thread(C, T)[0]["reactions"] == refreshed["reactions"]
    assert not db.social_changes(C)
    for patch in [
        {"text": COPY + " See the correction."},
        {"files": [{"id": "F234", "updated": 42}]},
        {"attachments": [{"title": "New card"}]},
        {"reply_count": 1},
        {"user": "U44444444"},
    ]:
        refreshed.update(patch)
        db.upsert(C, [refreshed], False)
        ((key, rev),) = db.social_changes(C)
        assert db.social_checked(C, key, rev, {"state": "wait"})
    db.close()


def test_incremental_history_restart_deletion_and_late_edit(tmp_path):
    path = tmp_path / "slack.db"
    db = SlackStore(path)
    db.upsert(C, thread("sch"), True)
    assert hasattr(db, "social_changes")
    ((key, revision),) = db.social_changes(C)
    db.upsert(C, [msg(2, "posted on socials")], False)
    assert not db.social_checked(C, key, revision, {"state": "wait"})
    ((key, revision),) = db.social_changes(C)
    assert db.social_checked(C, key, revision, {"state": "go"})
    db.close()
    db = SlackStore(path)
    db.upsert(C, thread("sch"), True)
    assert not db.social_changes(C)
    assert db.social_active(C)[T]["state"] == "go"
    db.mark_deleted(C, ["1740000002.000001"])
    assert db.social_changes(C) and not db.social_active(C)
    assert not db.social_changes("C00000000")
    db.close()


def test_image_assignment_later_in_old_thread_and_screenshot_matching():
    from src.services.social_intake import evaluate, match_image

    g = thread(
        "posted",
        msg(2, user=M, files=[{"id": "F123", "mimetype": "image/png"}]),
        msg(3, f"<@{M}>", user="U4"),
        msg(
            4,
            "Would you mind reposting these on our Chinese channels?",
            user="U4",
            files=[{"id": "F234", "mimetype": "image/png"}],
        ),
    )
    result = evaluate(g, M, RULES)
    assert result["state"] == "link" and result["screens"] == ["F234"]
    assert match_image(COPY, [(T, COPY), ("other", "another title")]) == T
    assert match_image(COPY, [(T, COPY), ("other", COPY)]) is None
    assert match_image("the", [(T, COPY)]) is None


def test_directory_lookup_does_not_drop_short_subject_words(tmp_path):
    from src.services.social_feed import bind_screens
    from types import SimpleNamespace
    from unittest.mock import patch

    # A longer article preview below the actual screenshot must not dominate the SQL shortlist.
    db = SlackStore(tmp_path / "test.db")
    title = "Voyager is now live and we saw a new high in a test of many new chip tasks today."
    other = "Methods for chip tasks today. Collaborative development processes can successfully support the team."
    db.upsert(C, [msg(0, title), dict(msg(1, other), thread_ts="1740000001.000001")], True)
    entry = dict(screens=["F1"], request=1740000003, refs=[])
    tail = " ".join("verylongsubsequentword" + str(n) for n in range(16))
    with patch(
        "src.services.social_feed.screen_text", return_value=title + " " + other[30:80] + " " + tail
    ):
        bind_screens(SimpleNamespace(db=db), tmp_path, C, [msg(2)], entry)
    assert entry["refs"] == [[C, T]]
    db.close()


def test_conditional_requests_and_delayed_publications_stay_back():
    assert decision(f"<@{M}> please post this on XHS after launch")["state"] != "go"
    assert decision(f"<@{M}> please post in Chinese channels, not before Monday")["state"] != "go"
    assert decision(f"<@{M}> please post on WeChat after 12pm")["state"] != "go"
    assert decision("posted on socials", "hold until Monday", "posted on X")["state"] != "go"
    assert decision("posted", "please do not post in China", "posted")["state"] == "hold"
    assert decision(f"<@{M}> if it does well then please post it on XHS")["state"] != "go"
    assert decision(f"<@{M}> please post on WeChat after approval")["state"] != "go"
    assert decision(f"please post on XHS now <@{M}>", "please wait until tomorrow")["state"] == "hold"
    assert decision("posted on socials", "rescheduled for tomorrow")["state"] != "go"
    assert decision("posted on socials", "no XHS", "still live on X")["state"] == "hold"
    assert (
        decision("posted on socials", msg(2, "Reviewer posted last night", user="U3"))["state"] == "sent"
    )
    assert decision(f"<@{M}> do you think we can share our analytics on WeChat?")["state"] != "go"


def test_repeated_clearance_does_not_change_translation_input():
    assert (
        decision("we can post this after it is approved", "post is out on all platforms")["state"] == "go"
    )
    assert decision("posted on socials", f"will post on Monday <@{M}>")["state"] != "go"
    assert decision(f"please translate this now <@{M}>")["state"] == "go"
    assert decision(f"please translate this into English <@{M}>")["state"] != "go"
    assert decision("posted", f"please post on WeChat tomorrow <@{M}>")["state"] != "go"
    original = decision("posted")
    assert decision("posted", "updated post is live")["material"] == original["material"]
    assert decision("posted", f"<@{M}> please repost on WeChat")["material"] == original["material"]
    assert decision("posted", "correction: 20 not 10")["material"] != original["material"]
    assert (
        decision("posted", msg(2, files=[{"id": "F2", "mimetype": "image/png"}]))["material"]
        != original["material"]
    )


def test_wait_then_release_no_draft_reparse_restart_and_withdrawal(tmp_path):
    import asyncio
    from threading import RLock
    from types import SimpleNamespace
    from src.services.review import Desk, Conflict
    from src.core.file_utils import write_json_atomic

    db = SlackStore(tmp_path / "test.db")
    db.upsert(C, thread("sch tomorrow"), True)
    inbox = SimpleNamespace(
        db=db,
        auth=lambda: dict(user_id=M),
        normalize_message=lambda c, m: dict(
            m, is_me=m.get("user") == M, files=[], user_name="Author", segments=[]
        ),
    )
    drafts = SimpleNamespace(get=lambda k: None, slack_index=lambda: {})
    ws = SimpleNamespace(lock=RLock(), data={"projects": {}})
    path = tmp_path / "review"
    (path / "social").mkdir(parents=True)
    write_json_atomic(path / "social" / "policy.json", {C: RULES})

    def new():
        return Desk(path, inbox, drafts, ws)

    desk = new()
    visible = {C: "posts"}

    def sweep():
        desk.scan(visible, repost=[C], select_social=True)
        return desk.items(visible)

    assert not sweep()
    db.upsert(C, [msg(2, "posted on socials")], False)
    (row,) = sweep()
    assert row["state"] == "working" and not row["direct"]

    async def extract(msgs, old):
        return dict(source=COPY, kind="帖子", warnings=[])

    async def produce(source, **kw):
        return dict(stages=["一", "二", "三", "终稿"], title="测试", warnings=[], checks=[])

    asyncio.run(desk.process(row["id"], visible, extract, produce))
    key = row["id"]
    result = desk.detail(key, visible)
    edit = desk.detail(key, visible, dict(version=result["version"], op="edit", body="我的终稿"))
    desk = new()
    assert sweep()[0]["version"] == edit["version"]
    db.upsert(C, [msg(3, "thanks!")], False)
    assert sweep()[0]["version"] == edit["version"]
    db.upsert(C, [msg(4, "posted again")], False)
    current = sweep()[0]
    assert current["state"] == "ready" and not desk.pending(visible)
    assert desk.detail(key, visible)["body"] == "我的终稿"
    db.upsert(C, [msg(5, "don't post yet")], False)
    with pytest.raises(Conflict):
        desk.detail(key, visible, dict(version=current["version"], op="copy"))
    assert sweep()[0]["blocked"]
    assert not desk.pending(visible)
    assert desk.detail(key, visible)["body"] == "我的终稿"
    db.close()


def test_other_conversations_only_act_on_explicit_requests_and_process_once(tmp_path):
    from unittest.mock import patch
    from src.services.review import _requested
    from src.services.social_feed import explicit_requests

    db = SlackStore(tmp_path / "other.db")
    db.upsert(C, thread("please hold off"), True)
    db.upsert(C, [msg(2, "<@U77777777> translate the attached deck")], False)
    assert not explicit_requests(db, [C], M, _requested, 0)
    db.upsert(C, [msg(3, f"<@{M}> please translate this for WeChat")], False)
    assert explicit_requests(db, [C], M, _requested, 0) == {(C, T)}
    with patch.object(db, "thread", side_effect=AssertionError):
        assert explicit_requests(db, [C], M, _requested, 0) == {(C, T)}
    db.mark_deleted(C, [msg(3)["ts"]])
    assert not explicit_requests(db, [C], M, _requested, 0)
    assert len(db.social_changes(C)) == 1
    db.close()


def test_large_asset_uses_only_its_own_slack_permalink():
    from src.services.social_feed import asset_url
    fid = "F12345678"
    url = "https://team.slack.com/files/U12345678/" + fid + "/clip.mp4"
    def link(value):
        return asset_url({"id":fid, "permalink":value, "size":50000000})
    assert link(url) == url
    enterprise = url.replace("team.slack.com", "team.enterprise.slack.com")
    assert link(enterprise) == enterprise
    assert not link(url.replace("team.slack.com", "team.slack.com.untrusted.example"))
    assert not link(url.replace(fid,"F76543210"))
    assert not link(url + "?secret=123")
    assert not link(url.replace("https://","http://"))
