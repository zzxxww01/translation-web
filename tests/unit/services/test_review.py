import asyncio
import json
import time
from types import SimpleNamespace
from threading import RLock

from unittest.mock import AsyncMock, Mock

import pytest

from src.api.routers import review_producers as producers
from src.services import review_preparation as prep

from src.services import review_followups as follow
from src.services.review import Desk, Conflict
from src.services.slack_store import SlackStore
from src.services.post_drafts import slack_draft_id


@pytest.fixture
def office(tmp_path):
    t = f"{time.time() - 600:.6f}"
    c = "C12345678"
    root = {"ts": t, "user": "U2", "text": "This is the original text for translation."}
    db = SlackStore(tmp_path / "slack.db")
    db.upsert(c, [root], True)
    inbox = SimpleNamespace(
        db=db, auth=lambda: {"user_id": "U1"},
        normalize_message=lambda c, m: dict(m, is_me=False, files=[], user_name="Kim", segments=[]),
    )
    state = dict(originalText=root["text"], generatedTitles=["译稿"], versions=[dict(id="v1", content="初译", type="translation")])
    doc = dict(id=slack_draft_id(c, t), source="slack", state=state, created_at=time.time(),
               slack=dict(channel_id=c, thread_ts=t), extraction=dict(message_ts=[t], latest_ts=t, extracted_at=time.time()))
    docs = {doc["id"]: doc}
    drafts = SimpleNamespace(get=docs.get, slack_index=lambda: {
        f"{c}:{t}": dict(id=doc["id"], sent=bool(doc.get("sent_at")), sent_auto=False)
    } if docs else {})
    ws = SimpleNamespace(lock=RLock(), data=dict(projects={}))
    new = lambda: Desk(tmp_path / "review", inbox, drafts, ws)
    yield SimpleNamespace(new=new, desk=new(), db=db, doc=doc, docs=docs, state=state, root=root, c=c, t=t,
                          allowed={c: "news"}, ws=ws)
    db.close()


def test_followups_use_verified_sources_own_state_and_never_mutate_the_review(office):
    o = office
    c, t, desk = o.c, o.t, o.desk
    folder = desk.path / "followups"
    folder.mkdir()
    entry = dict(cid=c, ts=t, stamp=follow.signature(o.root), kind="channel", author="Kim",
                 title="核对账号来源", note="需要反馈", draft="Is there a link?")
    (folder / "sources.json").write_text(json.dumps({"since": time.time(), "entries": [entry]}))
    assert follow.items(desk, {}) == []
    item, = follow.items(desk, o.allowed)
    assert item["draft"] == entry["draft"] and item["state"] == "open"
    with pytest.raises(KeyError):
        follow.mark(desk, {}, item["id"], item["version"], True)
    done = follow.mark(desk, o.allowed, item["id"], item["version"], True)
    assert done["state"] == "done" and not desk.rows
    assert follow.items(o.new(), o.allowed) == [done]
    with pytest.raises(Conflict):
        follow.mark(desk, o.allowed, item["id"], item["version"], False)
    assert follow.mark(desk, o.allowed, done["id"], done["version"], False)["state"] == "open"
    o.db.upsert(c, [dict(o.root, text="cancelled")], True)
    assert follow.items(desk, o.allowed) == []


def test_followup_jump_uses_precise_question_and_verified_workspace(office):
    o = office
    folder = o.desk.path / "followups"
    folder.mkdir()
    dm = "D12345678"
    root = o.t
    question = f"{float(root) + 5:.6f}"
    # Neither the thread root nor the latest DM is the message to answer.
    text = "Could you confirm the dates, <@U1>?"
    rows = []
    for c in (dm, o.c):
        msg = dict(user="U2", ts=question, text=text)
        if c == o.c:
            msg["thread_ts"] = root
        o.db.upsert(c, [msg], c == dm)
        rows.append(dict(cid=c, ts=question, stamp=follow.signature(msg),
                         kind="dm" if c == dm else "channel", title="确认日期", note="需要回复"))
    (folder / "sources.json").write_text(json.dumps({"since": time.time(), "entries": rows}))
    auth = {"user_id": "U1", "url": "https://team.slack.com/"}
    o.desk.inbox.auth = lambda: auth
    allowed = {**o.allowed, dm: "Lee"}
    by_kind = {row["kind"]: row for row in follow.items(o.desk, allowed)}
    assert by_kind["channel"]["messageTs"] == question
    assert by_kind["channel"]["permalink"] == (
        f"https://team.slack.com/archives/{o.c}/p{question.replace('.', '')}?thread_ts={root}&cid={o.c}"
    )
    assert by_kind["dm"]["permalink"] == f"https://team.slack.com/archives/{dm}/p{question.replace('.', '')}"
    assert by_kind["dm"]["url"] == "/slack?c=" + dm
    auth["url"] = "https://team.slack.com.example.org"
    assert not any(row.get("permalink") for row in follow.items(o.desk, allowed))
    assert not follow.items(o.desk, {})


def test_new_asks_use_local_threads_and_do_not_promote_a_mention_into_a_reply(office, monkeypatch):
    o = office
    now = time.time() - 250
    folder = o.desk.path / "followups"
    folder.mkdir()
    (folder / "sources.json").write_text(json.dumps({"since": now, "entries": []}))
    d = "D12345678"
    allowed = {**o.allowed, d: "Lee"}
    def put(i, text, c=o.c, **params):
        ts = f"{now + i:.6f}"
        o.db.upsert(c, [{"ts": ts, "user": "U2", "text": text, **params}], "thread_ts" not in params)
        return ts
    put(1, "<@U1>")
    put(2, "Thanks <@U1>!")
    put(3, "Could you translate this article into Chinese?", d)
    root = put(4, "Here is the podcast")
    put(5, "<@U1> please subtitle this clip", thread_ts=root)
    ask = put(6, "<@U1> can you verify the account?")
    put(7, "Did you manage to find it?", d)
    put(8, "Could you check it?", bot_id="BOT")
    put(9, "<@U1> please don't translate the article")
    put(10, "<@U3> please translate this article", d)
    put(11, "FYI, released yesterday")
    items = follow.items(o.desk, allowed)
    assert sorted(i["kind"] for i in items) == ["article", "channel", "dm", "media"]
    assert root in next(i for i in items if i["kind"] == "media")["url"]
    assert next(i for i in items if i["kind"] == "dm")["url"] == "/slack?c=" + d
    assert not o.desk.rows
    with monkeypatch.context() as m:
        m.setattr(o.db, "thread", lambda *_: pytest.fail("unchanged thread parsed again"))
        assert follow.items(o.desk, allowed) == items
    put(12, "Confirmed", thread_ts=ask, user="U1")
    assert sorted(i["kind"] for i in follow.items(o.desk, allowed) if i["state"] != "done") == ["article", "dm", "media"]
    assert all(i["kind"] == "media" for i in follow.items(o.desk, o.allowed) if i["state"] != "done")


@pytest.fixture
def feed(office):
    d = "D12345678"
    since = time.time() - 220
    folder = office.desk.path / "followups"
    folder.mkdir()
    office.allowed[d] = "Lee"

    def seed(*rows):
        (folder / "sources.json").write_text(json.dumps(dict(since=since, entries=rows)))

    def put(n, text, cid=d, **more):
        ts = f"{since + n:.6f}"
        msg = dict(ts=ts, text=text, user="U2") | more
        office.db.upsert(cid, [msg], "thread_ts" not in more)
        return msg

    seed()
    return office, put, seed, lambda: follow.items(office.desk, office.allowed)


def test_replies_are_conservative_reversible_and_reopen_on_a_new_ask(feed):
    o, put, _, items = feed
    put(1, "Can you confirm the date?")
    ask, = items()
    put(2, "I'll check", user="U1")
    put(3, "Confirmed", o.c, user="U1")
    assert items() == [ask]
    put(4, "Yes, it is Friday.", user="U1")
    done, = items()
    assert done["state"] == "done" and done["resolvedBy"] == "reply"
    with pytest.raises(Conflict):
        follow.mark(o.desk, o.allowed, ask["id"], ask["version"], True)
    reopened = follow.mark(o.desk, o.allowed, done["id"], done["version"], False)
    assert items() == [reopened] and reopened["state"] == "open"
    put(5, "What about the venue?")
    assert len([i for i in items() if i["state"] == "open"]) == 2
    put(6, "At the main office.", user="U1")
    assert [i["id"] for i in items() if i["state"] == "open"] == [ask["id"]]


def test_seeded_thread_closes_only_on_a_reply_in_that_thread(feed):
    o, put, seed, items = feed
    seed(dict(cid=o.c, ts=o.t, stamp=follow.signature(o.root), kind="channel", title="确认时间", note="哪一天？"))
    put(1, "Yes", o.c, user="U1")
    put(2, "Yes", o.c, thread_ts=o.t, user="U3")
    put(3, "Which day?", o.c, user="U1", thread_ts=o.t)
    assert items()[0]["state"] == "open"
    put(4, "Yes, Thursday", o.c, user="U1", thread_ts=o.t)
    assert items()[0]["resolvedBy"] == "reply"
    put(5, "<@U1> can you check the cost?", o.c, thread_ts=o.t)
    assert sum(i["state"] == "open" for i in items()) == 1


def test_media_waits_then_surfaces_the_actual_source_without_reopening_history(feed, monkeypatch):
    o, put, seed, items = feed
    seed(dict(cid=o.c, ts=o.t, stamp=follow.signature(o.root), kind="media", state="waiting",
              title="Trainium 短片字幕", note="等待素材", draft="Please share the video."))
    put(1, "Here is the wrong video <https://youtu.be/abcd1234>", o.c)
    assert items()[0]["state"] == "waiting"
    put(2, "Here it is <https://youtu.be/abcdef12345>", o.c, thread_ts=o.t)
    row, = items()
    assert row["state"] == "open" and not row["draft"]
    assert row["material"]["media"][0]["url"] == "https://youtu.be/abcdef12345"
    assert row["material"]["thread_ts"] == o.t
    monkeypatch.setattr(o.db, "thread", lambda *_: pytest.fail("re-parsed idle thread"))
    assert items() == [row]


def test_missing_material_does_not_count_and_later_delivery_is_not_a_reply(feed):
    o, put, _, items = feed
    put(1, "Can you translate the article?")
    row, = items()
    assert row["state"] == "waiting" and row["draft"]
    put(2, "Sure, please send it", user="U1")
    put(3, "Here is the article: <https://example.substack.com/p/news|News>")
    item, = items()
    assert item["state"] == "open" and item["material"]["articles"][0]["label"] == "News"
    assert not item["draft"]
    put(4, "麻烦给这个视频加字幕 <https://youtu.be/abcd1234>")
    assert items()[0]["kind"] == "media" and items()[0]["state"] == "open"
    assert not follow.items(o.desk, {o.c: "news"})


def test_direct_questions_inside_post_threads_and_withdrawal(feed):
    o, put, _, items = feed
    from src.services.leaf_inbox import digest
    o.desk.rows[digest([o.c, o.t])] = {}
    put(1, "<@U1> please post this", o.c, thread_ts=o.t)
    assert not items()
    put(2, "<@U1> Could you verify the chart?", o.c, thread_ts=o.t)
    put(3, "Never mind", o.c, thread_ts=o.t, user="U3")
    assert items()[0]["state"] == "open"
    put(4, "Never mind", o.c, thread_ts=o.t)
    assert items()[0]["resolvedBy"] == "withdrawn"


def test_flat_dm_question_without_punctuation_is_not_closed_by_a_new_topic(feed):
    _, put, _, items = feed
    put(1, "Do you have access to our WeChat account")
    put(2, "We have a meeting tomorrow")
    put(3, "See you tomorrow", user="U1")
    row, = items()
    assert row["kind"] == "dm" and row["state"] == "open"


def test_explicit_requests_recognize_the_link_or_file_and_skip_the_post_worker(feed):
    o, put, _, items = feed
    d = "D12345678"
    o.desk.complete_only = True
    first = put(1, "Please translate this <https://example.substack.com/p/news>")
    put(2, "Please translate this <https://youtu.be/abcdef12345>")
    file = {"id": "F1234567", "url_private": "https://files.slack.com/file", "name": "source.mp4",
            "mimetype": "video/mp4"}
    put(3, "请翻译这个", files=[file])
    assert [r["kind"] for r in items()] == ["media", "media", "article"]
    assert items()[0]["material"]["media"][0]["file_id"] == file["id"]
    assert "url_private" not in str(items())
    o.desk._sync(d, first["ts"], o.allowed)
    assert not o.desk.pending(o.allowed)
    post = put(4, "Please translate this post about a YouTube video\n" + "Text of a social post. " * 18)
    o.desk._sync(d, post["ts"], o.allowed)
    assert len(o.desk.pending(o.allowed)) == 1
    assert len(items()) == 3


def test_unchanged_poll_skips_reconciliation_and_invalidates_only_changed_roots(feed, monkeypatch):
    o, put, _, items = feed
    ask = put(1, "Can you confirm the article date?")
    other = put(2, "<@U1> please check the numbers", o.c)
    before = items()
    assert len(before) == 2
    with monkeypatch.context() as m:
        m.setattr(follow, "_evidence", lambda *_: pytest.fail("idle poll re-evaluated tasks"))
        assert items() == before
    seen = []
    original = o.db.thread
    monkeypatch.setattr(o.db, "thread", lambda c, t: seen.append(t) or original(c, t))
    put(3, "Confirmed", o.c, user="U1", thread_ts=other["ts"])
    after = items()
    assert seen == [other["ts"]] and after[0]["state"] == "done"
    o.db.mark_deleted("D12345678", [ask["ts"]])
    assert len(items()) == 1


def test_media_delivery_outside_thread_needs_same_person_and_subject(feed):
    o, put, seed, items = feed
    seed(dict(cid=o.c, ts=o.t, stamp=follow.signature(o.root), kind="media", state="waiting",
              title="Trainium 短片字幕", note="等待素材"))
    put(1, "Trainium <https://youtu.be/abcdef0>", o.c, user="U9")
    assert items()[0]["state"] == "waiting"
    delivery = put(2, "Trainium clips <https://youtu.be/abcdef1>", o.c)
    item, = items()
    assert item["state"] == "open" and item["material"]["thread_ts"] == delivery["ts"]
    o.db.mark_deleted(o.c, [delivery["ts"]])
    assert items()[0]["state"] == "waiting"


def test_reply_source_loads_only_the_adjacent_screenshot_or_thread_root(feed):
    o, put, _, items = feed
    image = lambda n: dict(id=f"F123456{n}", name="file.png", mimetype="image/png",
                           url_private="https://files.slack.com/secret")
    o.desk.inbox.normalize_message = lambda c, msg: dict(msg, is_me=False)
    put(1, "", files=[image(1)])
    put(2, "", files=[image(2)])
    put(4, "Can you confirm this?")
    put(5, "", files=[image(3)], user="U1")
    current, = items()
    with pytest.raises(KeyError):
        follow.source(o.desk, {}, current["id"], current["version"])
    with pytest.raises(Conflict):
        follow.source(o.desk, o.allowed, current["id"], "old")
    result = follow.source(o.desk, o.allowed, current["id"], current["version"])
    assert result == {"text": "Can you confirm this?", "images": ["F1234562"]}
    root = put(10, "This is the original screenshot", o.c, files=[image(4)])
    put(11, "off topic", o.c, files=[image(5)], thread_ts=root["ts"])
    put(12, "<@U1> please check", o.c, thread_ts=root["ts"])
    ask = items()[0]
    result = follow.source(o.desk, o.allowed, ask["id"], ask["version"])
    assert result["images"] == ["F1234564"] and "secret" not in str(result)


def test_materials_are_only_from_selected_parts_and_explicit_quote():
    from src.services.review_materials import materials
    def msg(ts, text="", fid="", mime="image/png", mine=False):
        return dict(ts=ts, text=text, is_me=mine, files=[
            dict(id=fid, name="file", mimetype=mime, size=100, url="https://not-slack.example")
        ] if fid else [])

    rows = [msg("1", "QT of https://x.com/person/status/123456?utm=abc"),
            msg("2", fid="F1234567"), msg("3", fid="F1234567"),
            msg("4", "posted https://x.com/other/status/12345", "F0000000", mine=True),
            msg("5", fid="F3333333", mime="video/mp4"), msg("6", fid="F4444444", mime="video/mp4"),
            msg("7", fid="F8888888"), msg("8", fid="F9999999", mime="image/svg+xml")]
    info = dict(parts=["2", "3", "4", "6", "8"], asset="F3333333")
    pack = materials(dict(ts="1", social=info), rows)
    assert pack["quote"] == "https://x.com/person/status/123456"
    assert [f["id"] for f in pack["files"]] == ["F1234567", "F3333333"]
    assert "not-slack" not in str(pack)
    rows[0]["text"] = "QT of https://x.com.bad.example/s/status/123"
    assert not materials(dict(ts="1", social=info), rows)["quote"]


async def produce(source, *, stages, title, checkpoint):
    for step in ["初译", "易读", "地道", "定稿"][len(stages):]:
        stages = stages + [step]
        await checkpoint(stages)
    return dict(stages=stages, title=title or "新标题", checks=["已检查"], warnings=[])


async def extract(msgs, previous):
    return dict(source=msgs[0]["text"], warnings=[], kind="帖子")


def scan(o):
    o.desk.scan(o.allowed)
    return o.desk.items(o.allowed)[0]


def run(o, fn=produce):
    row = scan(o)
    asyncio.run(o.desk.process(row["id"], o.allowed, extract, fn))
    return o.desk.detail(row["id"], o.allowed)


def act(o, row, op, **data):
    return o.desk.detail(row["id"], o.allowed, dict(version=row["version"], op=op, **data))


def test_task_list_distinguishes_pending_source_from_an_existing_suggestion(office):
    o = office
    o.docs.clear()
    o.db.upsert(o.c, [dict(o.root, text="Please translate this to Chinese\nHello")], True)
    pending = scan(o)
    assert pending["postedAt"] == float(o.t)
    assert pending["extract"] and not pending["hasSource"]
    assert not pending["hasSuggestion"] and pending["warnings"] == []
    assert pending["direct"] is False and pending["due"] == 0

    manual = act(o, run(o), "edit", body="手改")
    o.db.upsert(o.c, [dict(o.root, text="Please translate this to Chinese\nHello again",
                           edited={"ts": str(time.time())})], True)
    changed = scan(o)
    assert changed["hasSource"] and changed["extract"]
    assert changed["postedAt"] == float(o.t) < changed["updated"]
    compared = run(o)
    summary, = o.desk.items(o.allowed)
    assert summary["hasSource"] and not summary["extract"]
    assert summary["hasSuggestion"] and compared["suggestion"] == "定稿"
    assert summary["warnings"] == compared["warnings"] and summary["warnings"]
    assert compared["body"] == manual["body"]
    assert not {"body", "source", "suggestion", "thread", "stages", "revision"} & summary.keys()
    act(o, compared, "resolve")
    resolved, = o.desk.items(o.allowed)
    assert not resolved["hasSuggestion"] and resolved["warnings"] == []


def test_copy_is_explicit_scoped_and_persistent(office):
    o = office
    row = run(o)
    assert row["state"] == "ready" and row["body"] == "定稿"
    assert row["stages"] == ["初译", "易读", "地道", "定稿"]
    assert not o.desk.items({})
    with pytest.raises(KeyError):
        o.desk.detail(row["id"], {})
    edited = act(o, row, "edit", title="新题", body="手改")
    with pytest.raises(Conflict):
        act(o, row, "copy")
    done = act(o, edited, "copy")
    assert done["copied_at"] and done["state"] == "done"
    assert not o.doc.get("sent_at") and o.state["versions"][0]["content"] == "初译"
    o.desk = o.new()
    assert scan(o)["version"] == done["version"] and not o.desk.pending(o.allowed)
    back = act(o, done, "reopen")
    assert back["state"] == "ready" and back["body"] == "手改"
    assert act(o, back, "restore")["body"] == "定稿"


def test_changes_and_hold_supersede_review_without_losing_hand_edits(office):
    o = office
    o.state["versions"].append(dict(id="v2", type="manual", content="人工版"))
    old = scan(o)
    assert old["manual"] and not o.desk.pending(o.allowed)
    o.db.upsert(o.c, [dict(o.root, text="Corrected source text", edited={"ts": str(time.time())})], True)
    with pytest.raises(Conflict):
        act(o, old, "copy")
    changed = run(o)
    assert changed["state"] == "check" and changed["body"] == "人工版" and changed["suggestion"] == "定稿"
    chosen = act(o, changed, "adopt")
    if chosen["state"] == "check":
        chosen = act(o, chosen, "resolve")
    assert chosen["body"] == "定稿"
    o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, text="Please hold off", user="U3")], False)
    with pytest.raises(Conflict):
        act(o, chosen, "copy")
    held = scan(o)
    assert held["blocked"] and not o.desk.pending(o.allowed)
    with pytest.raises(Conflict):
        act(o, held, "resolve")


def test_retry_resumes_after_failure_and_no_stale_write(office):
    o = office

    async def broken(source, *, stages, title, checkpoint):
        assert stages == ["初译"]
        await checkpoint(stages + ["易读"])
        raise TimeoutError("sensitive")

    failed = run(o, broken)
    assert failed["failed"] and "sensitive" not in str(failed)
    retry = act(o, failed, "retry")
    assert retry["stages"] == ["初译", "易读"]

    async def delayed(source, **kw):
        act(o, retry, "ignore")
        return await produce(source, **kw)

    assert run(o, delayed)["state"] == "ignored"
    assert not o.desk.pending(o.allowed)


def test_new_requests_and_gaps(office):
    o = office
    o.docs.clear()
    o.desk.scan(o.allowed)
    assert not o.desk.items(o.allowed)
    o.db.upsert(o.c, [dict(o.root, text="Please translate this to Chinese\nAn article", reply_count=1)], True)
    assert scan(o)["blocked"] and not o.desk.pending(o.allowed)
    o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, text="Thank you", user="U3")], False)
    row = run(o)
    assert row["body"] and len(row["thread"]) == 2
    assert act(o, row, "ignore")["state"] == "ignored"
    assert scan(o)["state"] == "ignored"


def test_marked_sent_and_paused_are_not_generated(office):
    o = office
    o.doc["sent_at"] = time.time()
    o.desk.scan(o.allowed)
    assert not o.desk.items(o.allowed)
    del o.doc["sent_at"]
    o.ws.data["projects"]["p"] = dict(threads=[[o.c, o.t]], hold={"ts": o.t})
    assert scan(o)["blocked"]
    assert not o.desk.pending(o.allowed)


def test_no_ambient_chat_or_negated_requests(office):
    o = office
    o.docs.clear()
    for text in ["I use Google Translate every day", "Don't translate this", "不需要翻译这份文档"]:
        o.db.upsert(o.c, [dict(o.root, text=text)], True)
        o.desk.scan(o.allowed)
        assert not o.desk.items(o.allowed)


def test_acknowledgment_does_not_cancel_inflight_work(office):
    o = office

    async def delayed(source, **kw):
        o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, text="Thanks!", user="U3")], False)
        scan(o)
        return await produce(source, **kw)

    assert run(o, delayed)["state"] == "ready"
    assert not o.desk.pending(o.allowed)


def test_ambiguous_request_remains_flagged_after_interruption(office):
    o = office
    o.docs.clear()
    o.db.upsert(o.c, [dict(o.root, text="Please translate this to Chinese\nHello")], True)
    key = scan(o)["id"]

    async def pick(msgs, previous):
        return dict(source="Hello", kind="短讯", warnings=["多候选"])

    async def broken(source, **kw):
        raise TimeoutError()

    asyncio.run(o.desk.process(key, o.allowed, pick, broken))
    act(o, scan(o), "retry")
    row = run(o)
    assert "多候选" in row["warnings"] and row["state"] == "check"


def test_repeated_corrections_use_latest_text(office):
    o = office
    run(o)
    seen = []
    for text in ("Correction, 110", "Correction, 120"):
        o.db.upsert(o.c, [dict(o.root, text=text)], True)
        key = scan(o)["id"]

        async def pick(msgs, previous):
            seen.append(previous)
            return dict(source=msgs[0]["text"], kind="短讯", warnings=[])

        asyncio.run(o.desk.process(key, o.allowed, pick, produce))
    assert seen == [o.root["text"], "Correction, 110"]


def test_copy_rechecks_latest_legacy_skips_and_edits(office):
    o = office
    row = act(o, run(o), "edit", body="手改")
    o.state["versions"].append(dict(id="v2", type="manual", content="旧工作台的新版本"))
    clash = o.desk.detail(row["id"], o.allowed)
    assert clash["state"] == "check" and clash["body"] == "手改"
    assert clash["suggestion"] == "旧工作台的新版本" and not o.desk.pending(o.allowed)
    ready = act(o, clash, "resolve")
    o.desk.guard = lambda c, t: True
    with pytest.raises(Conflict):
        act(o, ready, "copy")
    assert o.desk.detail(row["id"], o.allowed)["blocked"]


def test_task_type_is_read_only_scoped_and_available_immediately_after_restart(office, monkeypatch):
    o = office
    o.db.upsert(o.c, [dict(o.root, text="QRT upcoming event")], True)
    first = scan(o)
    assert first["taskType"] == "转发配文"
    assert o.desk.detail(first["id"], o.allowed)["taskType"] == first["taskType"]
    file = o.desk.path / (first["id"] + ".json")
    original = file.read_bytes()
    desk = o.new()
    calls = []
    thread = o.db.thread
    monkeypatch.setattr(o.db, "thread", lambda c, t: calls.append(t) or thread(c, t))
    assert not desk.items({})
    desk.pending(o.allowed)
    assert calls == []
    for _ in range(2):
        row = desk.items(o.allowed)[0]
        assert row["taskType"] == first["taskType"] and row["version"] == first["version"]
    assert len(calls) == 1 and file.read_bytes() == original
    o.db.upsert(o.c, [dict(o.root, text="Reply to https://example.org")], True)
    desk.scan(o.allowed)
    assert desk.items(o.allowed)[0]["taskType"] == "回复文案"


def test_worker_drafts_only_once_and_suppresses_stale_replies(feed, monkeypatch):
    o, put, _, _ = feed
    put(1, "Can you check the date?")
    put(2, "<@U1> could you review it?", o.c)
    llm = AsyncMock(return_value="Which date should I use?")
    monkeypatch.setattr(producers, "generate_with_fallback_budget", llm)
    assert len(prep.present(o.desk, o.allowed)) == 2 and not llm.called

    async def run():
        await asyncio.gather(*(prep.prepare(o.desk, o.allowed, producers.process) for _ in range(2)))
        await prep.prepare(o.new(), o.allowed, producers.process)

    asyncio.run(run())
    assert llm.await_count == 2
    assert all(x["draft"] == llm.return_value for x in prep.present(o.desk, o.allowed))
    put(3, "Confirmed", user="U1")
    assert not next(x for x in prep.present(o.desk, o.allowed) if x["kind"] == "dm")["draft"]
    assert not prep.present(o.desk, {})


def test_missing_input_delivery_then_resume_and_deduplicate(feed):
    o, put, _, _ = feed
    ask = put(1, "Please subtitle the video")
    fake = AsyncMock(return_value=dict(state="ready", project="p", job="j"))
    asyncio.run(prep.prepare(o.desk, o.allowed, fake))
    assert not fake.called
    put(2, "<https://youtu.be/abcdef123>", thread_ts=ask["ts"])
    put(3, "Can you subtitle this clip <https://youtu.be/abcdef123>", o.c)
    asyncio.run(prep.prepare(o.desk, o.allowed, fake))
    asyncio.run(prep.prepare(o.new(), o.allowed, fake))
    assert fake.await_count == 1
    task = prep.present(o.desk, o.allowed)[0]
    key = task["production"][0]["key"]
    work, job = prep.resolve(o.desk, o.allowed, task["id"], key)
    assert work.kind == "subtitle" and job["project"] == "p"
    with pytest.raises(KeyError):
        prep.resolve(o.desk, {}, task["id"], key)


def test_longform_auto_terms_resume_and_no_restart_when_done(feed, monkeypatch):
    o, put, _, _ = feed
    put(1, "Please translate this article <https://sample.substack.com/p/test>")
    pm = Mock()
    pm.get_translation_summary.return_value = SimpleNamespace(translated_paragraphs=0, total_paragraphs=2, status="created")
    pm.get.return_value = SimpleNamespace(variant_of=None)
    verify = Mock(return_value="complete")
    monkeypatch.setattr(producers.longform_repair, "advance", verify)
    monkeypatch.setattr(producers, "get_project_manager", lambda: pm)
    monkeypatch.setattr(producers, "get_batch_service", lambda: object())
    monkeypatch.setattr(producers, "get_substack_client", lambda: object())
    monkeypatch.setattr(producers, "import_substack_article", AsyncMock(return_value=(SimpleNamespace(id="book"), False)))
    monkeypatch.setattr(producers.article_slack_source, "remember", Mock())
    start = AsyncMock()
    monkeypatch.setattr(producers, "launch_longform", start)
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    start.assert_awaited_once()
    options = start.await_args.args[2]
    assert options.auto_accept_terms and options.method == "normal" and options.retranslate_scope == "resume"
    verify.assert_not_called()
    pm.get_translation_summary.return_value.translated_paragraphs = 2
    asyncio.run(prep.prepare(o.new(), o.allowed, producers.process))
    verify.assert_called_once()
    assert verify.call_args.args[:3] == (pm, "book", "book")
    assert prep.present(o.desk, o.allowed)[0]["production"][0]["state"] == "ready"
    start.assert_awaited_once()


def test_withdrawal_while_generating_is_never_committed(feed):
    o, put, _, _ = feed
    ask = put(1, "Can you verify?")

    async def slow(*args):
        put(2, "Never mind", thread_ts=ask["ts"])
        return dict(state="ready", draft="obsolete")

    asyncio.run(prep.prepare(o.desk, o.allowed, slow))
    assert prep.present(o.desk, o.allowed)[0]["state"] == "done"
    assert not prep._path(o.desk).exists()


def test_audio_and_video_work_reuse_project_and_publish_only_validated_files(feed):
    o, put, _, _ = feed
    files = [dict(id="F1234567", mimetype="audio/mpeg", name="a.mp3", updated=52,
                  url_private="https://files.slack.com/download")]
    put(1, "Please transcribe this audio", files=files)
    job = dict(id="j", state="queued", files=[])
    o.ws.data["projects"]["p"] = dict(hold=None, jobs=[job], rows=[{"zh": "音频译文"}])
    o.ws.request = Mock(return_value=dict(project="p", job="j"))
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    assert o.ws.request.call_args.args[0].action == "transcript"
    assert o.ws.request.call_args.args[0].version == "52"
    item = prep.present(o.desk, o.allowed)[0]
    key = item["production"][0]["key"]
    with pytest.raises(Conflict):
        prep.resolve(o.desk, o.allowed, item["id"], key)
    job.update(state="done", files=["中文.srt", "leaf.json"])
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    work, saved = prep.resolve(o.desk, o.allowed, item["id"], key)
    assert saved["files"] == ["中文.srt"]
    assert producers.read_result(o.desk, work, saved)["text"] == "音频译文"
    o.ws.data["projects"]["p"]["rows"] = [
        {"en": "First", "zh": "第一句"}, {"en": "Next", "zh": "第二句"},
    ]
    assert producers.read_result(o.desk, work, saved)["text"] == "First\n第一句\n\nNext\n第二句"
    from dataclasses import replace
    assert producers.read_result(o.desk, replace(work, kind="subtitle"), saved)["text"] == "第一句\n第二句"
    job["stale"] = True
    with pytest.raises(Conflict):
        producers.read_result(o.desk, work, saved)
    o.ws.request.assert_called_once()


def test_thread_completeness_multiple_clips_and_hold(feed):
    o, put, _, items = feed
    root = put(1, "<https://youtu.be/abcdef1234>", o.c, reply_count=2)
    put(2, "<@U1> please translate this", o.c, thread_ts=root["ts"])
    assert not items()
    put(3, "<https://youtu.be/abcdef5678>", o.c, thread_ts=root["ts"])
    task, = items()
    assert task["kind"] == "media" and len(task["material"]["media"]) == 2
    put(4, "Please hold off for now", o.c, thread_ts=root["ts"])
    fake = AsyncMock()
    asyncio.run(prep.prepare(o.desk, o.allowed, fake))
    fake.assert_not_awaited()


def test_only_selected_nonhistorical_video_gets_a_subtitle_job(feed, monkeypatch):
    o, put, _, items = feed
    o.desk.complete_only = True
    files = [dict(id="F1234567", mimetype="video/mp4", name="v.mp4", updated=52,
                  url_private="https://files.slack.com/download")]
    root = put(1, "Video post", o.c, files=files)
    record = dict(cid=o.c, ts=root["ts"], title="电网", who="A", slack_url="/slack?", state="ready",
                  id="id", version="1", social={"asset": "F1234567", "historyOnly": True})
    o.desk.rows["id"] = record
    monkeypatch.setattr("src.services.social_feed.latest", lambda db, entry: True)
    assert items() == []
    record["social"]["historyOnly"] = False
    item, = items()
    assert item["kind"] == "media" and item["material"]["media"][0]["file_id"] == "F1234567"
    assert item["reviewId"] == record["id"] and item["messageTs"] == root["ts"]
    follow.mark(o.desk, o.allowed, item["id"], item["version"], True)
    assert not prep._pending(o.desk, o.allowed)


def test_reminder_resolves_exact_request_and_acknowledgement_without_claiming_publication(feed, monkeypatch):
    o, put, _, items = feed
    o.desk.inbox.auth = lambda: dict(user_id="U1", url="https://team.slack.com")
    question = put(2, "<@U1> can you check whether all social posts are out?", o.c, user="U3")
    link = f"https://team.enterprise.slack.com/archives/{o.c}/p{question['ts'].replace('.', '')}"
    put(4, "<" + link + ">")
    put(7, "Pls respond!")
    dm, = [r for r in items() if r["kind"] == "dm"]
    channel, = [r for r in items() if r["kind"] == "channel"]
    assert dm["linkedId"] == channel["id"]
    assert "all social posts" in dm["context"][0]["text"]
    llm = AsyncMock(return_value="I’ll check the list.")
    monkeypatch.setattr(producers, "generate_with_fallback_budget", llm)
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    receipt = put(80, "<@U3> OK I will work on it", o.c, user="U1")
    after = prep.present(o.desk, o.allowed)
    assert all(not x["draft"] and x["state"] == "open" for x in after)
    updated, = [r for r in after if r["kind"] == "dm"]
    assert updated["version"] != dm["version"]
    assert updated["context"][-1]["mine"] and "will work" in updated["context"][-1]["text"]
    assert not updated["resolvedBy"] and updated["acknowledgedAt"] == float(receipt["ts"])
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    assert llm.await_count == 4 and all("will work" in c.args[0] for c in llm.await_args_list[-2:])
    # Losing access, deleting a link or changing the answer must invalidate both the draft and the evidence.
    limited, = prep.present(o.desk, {"D12345678": "Lee"})
    assert not limited.get("linkedId") and not limited["draft"] and not limited.get("context")
    o.db.mark_deleted(o.c, [receipt["ts"]])
    assert not any(x.get("acknowledgedAt") for x in items())


@pytest.mark.parametrize("wrong", ["other author", "other workspace", "unrelated", "old", "not slack"])
def test_ambiguous_reminders_do_not_forward_private_conversations(feed, wrong):
    o, put, _, items = feed
    o.desk.inbox.auth = lambda: dict(user_id="U1", url="https://team.slack.com")
    q = put(1, "<@U1> please check the progress", o.c)
    host = {"other workspace": "other.slack.com", "not slack": "team.slack.com.evil.org"}.get(wrong, "team.slack.com")
    put(2, f"https://{host}/archives/{o.c}/p{q['ts'].replace('.', '')}", user="U3" if wrong == "other author" else "U2")
    if wrong == "unrelated":
        put(3, "This belongs to another topic.")
    put(160 if wrong == "old" else 5, "Pls respond!")
    dm, = [x for x in items() if x["kind"] == "dm"]
    assert not dm.get("linkedId") and not dm.get("context")


def test_display_only_slack_formatting_leaves_production_keys_and_edits_alone(feed):
    o, put, _, items = feed
    o.desk.inbox.auth = lambda: dict(user_id="U1", url="https://team.slack.com")
    post = put(1, f"<@U1> please give credentials for the Chinese socials <#{o.c}>", o.c, user="U3")
    pointer = f"https://team.slack.com/archives/{o.c}/p{post['ts'].replace('.', '')}"
    put(2, "<" + pointer + ">")
    put(3, "Pls respond!")
    put(4, "<@U3> OK I will work on it:technologist:", o.c, user="U1")
    before = list(prep._pending(o.desk, o.allowed))
    display = prep.present(o.desk, o.allowed)
    dm, = [v for v in display if v["kind"] == "dm"]
    room, = [v for v in display if v["kind"] == "channel"]
    assert "账号交接" in room["title"]
    assert "@你" in dm["context"][0]["text"] and "#" + o.allowed[o.c] in dm["context"][0]["text"]
    assert ":technologist:" not in dm["context"][-1]["text"]
    assert "<@U1>" in next(v for v in items() if v["kind"] == "dm")["context"][0]["text"]
    assert before == list(prep._pending(o.desk, o.allowed))


def test_link_to_private_edition_reuses_ready_copy_and_validates_the_request_again(feed, monkeypatch, tmp_path):
    from src.api.routers import wechat_articles as wx
    from src.core.file_utils import write_json_atomic
    from src.services import semianalysis as sa, wechat_editions

    o, put, _, _ = feed
    url = "https://newsletter.semianalysis.com/p/old-story"
    private = "archive-" + sa.digest("old-story")
    msg = put(1, f"Please translate this article <{url}?utm_source=slack>")
    q = sa.Queue(tmp_path / "site.json")
    pm = SimpleNamespace(list_summaries=lambda **kw: [])
    monkeypatch.setattr(wx.publications, "queue", lambda: q)
    monkeypatch.setattr(wx.publications, "slack_match", lambda _: None)
    monkeypatch.setattr(wx, "get_project_manager", lambda: pm)
    monkeypatch.setattr(producers, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wx.review, "_current", lambda: (o.desk, o.allowed))
    start = AsyncMock(side_effect=AssertionError("a saved edition must not be imported or translated again"))
    monkeypatch.setattr(producers, "import_substack_article", start)
    monkeypatch.setattr(producers, "get_substack_client", lambda: object())
    monkeypatch.setattr(producers, "launch_longform", start)
    dest = o.desk.path / "delivery/shelf"
    dest.mkdir(parents=True)
    text = "# 历史稿（节选）\n\n一段中文。"
    rev = sa.digest(text)
    file = dest / (rev + ".md")
    file.write_text(text, encoding="utf-8")
    item = dict(project=private, revision=rev, date="2025-10-01", title="历史稿（节选）", images=0,
                url=url, archiveKind="translated", label="已补译 · 节选")
    write_json_atomic(dest / "index.json", [item])
    wechat_editions.prepare(wx.root(), pm, private, rev, lambda: text)
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    asyncio.run(prep.prepare(o.new(), o.allowed, producers.process))
    start.assert_not_called()
    row, = prep.present(o.desk, o.allowed)
    production, = row["production"]
    assert production["state"] == "ready" and production["project"] == private
    assert "节选" in production["label"]
    assert wx.layouts([row], {})[private]["state"] == "ready"
    assert wx.review_text(private, row["id"], production["key"])["text"] == text
    missing = prep.Work("k", "article", "C1", "0", url, "", "changed")
    assert not wx.shelf_for_request(o.desk, pm, missing)
    file.write_text("# 又一版", encoding="utf-8")
    with pytest.raises((Conflict, KeyError)):
        wx.review_text(private, row["id"], production["key"])
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    assert prep.present(o.desk, o.allowed)[0]["production"][0]["state"] == "attention"
    file.write_text(text, encoding="utf-8")
    asyncio.run(prep.prepare(o.desk, o.allowed, producers.process))
    assert prep.present(o.desk, o.allowed)[0]["production"][0]["state"] == "ready"
    start.assert_not_called()
    put(1, "Please translate this article <https://newsletter.semianalysis.com/p/different>", ts=msg["ts"])
    with pytest.raises((Conflict, KeyError)):
        wx.review_text(private, row["id"], production["key"])
    assert prep.present(o.desk, o.allowed)[0]["production"][0]["state"] == "pending"
