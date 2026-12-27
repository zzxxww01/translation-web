import asyncio
import time
from types import SimpleNamespace
from threading import RLock

import pytest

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
    import json
    from src.services import review_followups as follow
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


def test_new_asks_use_local_threads_and_do_not_promote_a_mention_into_a_reply(office, monkeypatch):
    import json
    from src.services import review_followups as follow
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
    assert sorted(i["kind"] for i in follow.items(o.desk, allowed)) == ["article", "dm", "media"]
    assert all(i["kind"] == "media" for i in follow.items(o.desk, o.allowed))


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
