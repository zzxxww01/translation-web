"""No Slack, Agent or LLM credentials. Exercise real workspace records in a temporary directory."""

import asyncio
from types import SimpleNamespace

import pytest

from src.services import leaf_inbox as triage
from src.services.leaf import Workspace
from src.services.leaf_dispatch import Decision, Dispatcher

C = "C12345678"
T = "1797129376.007669"


class Slack:
    def __init__(self):
        self.msgs = []
        self.allowed = True
        self.db = SimpleNamespace(messages_in=lambda *a, **k: self.msgs, thread=self.thread)

    def conversations(self):
        return [dict(id=C, kind="channel" if self.allowed else "im", name="sample")]

    def add(self, text="please translate this post", names=(), thread=""):
        ts = f"17971293{76 + len(self.msgs)}.007669"
        files = [
            dict(
                id=f"F00000{len(self.msgs)}0{i}",
                name=n,
                mimetype="video/mp4"
                if n.endswith(".mp4")
                else "audio/wav"
                if n.endswith(".wav")
                else "text/plain",
                size=100,
                version="v1",
            )
            for i, n in enumerate(names)
        ]
        self.msgs.append(
            dict(
                channel_id=C,
                ts=ts,
                thread_ts=thread or ts,
                files=files,
                text=text,
                segments=[],
                user_name="editor",
                permalink="https://slack.com/x",
                mentions_me_direct=False,
                is_me=False,
            )
        )

    def thread(self, c, t):
        return [m for m in self.msgs if c == C and m["thread_ts"] == t]

    def replies(self, c, t):
        return {"messages": self.thread(c, t)}

    def normalize_message(self, c, m):
        return m


@pytest.fixture
def queue(tmp_path):
    ws = Workspace(tmp_path / "test", Slack(), None, tmp_path / "runs")
    return Dispatcher(ws, tmp_path / "plans.json")


def scan(q, drafts=None):
    rows, _ = triage.collect(q.inbox)
    triage.plan_groups(triage.match(rows, drafts or {}, q.ws.data, {}, {}))
    q.rows = {r["id"]: r for r in rows}
    return rows


def decision(row, op="post", **kw):
    return Decision(id=row["id"], sig=row["sig"], op=op, **kw)


def test_channel_scope_deadline_and_pause(queue):
    q = queue
    q.inbox.add("please post 2026-12-21 10:00 ET")
    q.inbox.add("do not post", thread=T)
    q.inbox.add("thanks", thread=T)
    (row,) = scan(q, {C + ":" + T: dict(versions=1)})
    assert row["hold"] and row["draft"] and row["due"]["at"] > 0 and "23:00" in row["due"]["label"]
    answers = triage.validate_predictions(
        [row],
        dict(
            items=[
                dict(id=0, title="publish", intent="post", outputs=["execute", "short"]),
                dict(id=1, title="fake", intent="ignore"),
            ]
        ),
    )
    triage.suggest([row], answers)
    assert row["hold"] and row["outputs"] == ["short"] and not row["quiet"]
    with pytest.raises(ValueError, match="暂停"):
        q.make(decision(row))
    assert not q.journal
    q.inbox.allowed = False
    with pytest.raises(ValueError, match="不可访问"):
        asyncio.run(q.submit([decision(row, "ignore")]))
    assert not scan(q)


def test_group_versions_and_sources(queue):
    q = queue
    q.inbox.add("video", ["Interview-Full.mp4"])
    q.inbox.add("extra", ["Interview-Audio.wav", "Interview-Transcript.docx"])
    q.inbox.add("revised", ["Interview-Full-V2.mp4", "Interview-Short-01.mp4", "Interview-Short-02.mp4"])
    newest, other, old = scan(q)
    assert set(newest["related"]) == {other["id"], old["id"]}
    main, *clips = newest["files"]
    assert main["revision"] == 2 and all(v["clip"] for v in clips)
    audio, script = other["files"]
    assert audio["kind"] == "audio" and script["kind"] == "script"
    req = decision(
        newest,
        "media",
        main=main["id"],
        audio=audio["id"],
        script=script["id"],
        clips=[f["id"] for f in clips],
        outputs=["subtitle", "short", "podcast"],
    )
    task = q.make(req)
    assert len(task["refs"]) == 2
    q.validate(task, True)
    q.inbox.msgs[1]["files"][1]["version"] = "v2"
    with pytest.raises(ValueError, match="已变"):
        q.validate(task, True)
    other["hold"] = True
    with pytest.raises(ValueError, match="暂停"):
        q.make(req)


def test_batch_duplicate_restore_and_persistence(queue):
    q = queue
    q.inbox.add()
    q.inbox.add()
    a, b = scan(q)
    with pytest.raises(ValueError):
        asyncio.run(q.submit([decision(a), Decision(id=b["id"], sig="old", op="post")]))
    assert not q.journal
    asyncio.run(q.submit([decision(a), decision(b, "ignore")]))
    with pytest.raises(ValueError):
        asyncio.run(q.submit([decision(a)]))
    q = Dispatcher(q.ws, q.path)
    assert len(q.view({C})) == 2 and not q.view(set())
    asyncio.run(q.submit([decision(b, "restore")]))
    assert b["id"] not in q.journal
    q.inbox.add("hold off", thread=a["thread"])
    asyncio.run(q.tick({}))
    assert q.journal[a["id"]]["state"] == "failed" and "已变" in q.journal[a["id"]]["message"]


@pytest.mark.parametrize("submitting,attempts", [(True, 1), (False, 3)])
def test_retry_bound(queue, submitting, attempts):
    q = queue
    q.inbox.add()
    (row,) = scan(q)
    asyncio.run(q.submit([decision(row)]))
    calls = []

    async def handler(t):
        calls.append(t["id"])
        t["submitting"] = submitting
        raise TimeoutError

    task = q.journal[row["id"]]
    for _ in range(5):
        task["next"] = 0
        asyncio.run(q.tick({"post": handler}))
    assert len(calls) == attempts and task["state"] == "failed"


def test_review_gate_and_reuse(queue):
    q = queue
    q.inbox.add("video", ["Episode14-Full.mp4"])
    (row,) = scan(q)
    task = q.make(
        decision(row, "media", main=row["files"][0]["id"], outputs=["transcript", "podcast", "subtitle"])
    )
    assert q.media_step(task) == ("waiting", "生成双语稿")
    p = q.ws.data["projects"][task["project"]]
    assert p["jobs"][0]["harness"] == "codex"
    p["jobs"][0]["state"] = "done"
    p.update(rows=[{}], rev=1)
    assert q.media_step(task) == ("waiting", "等待确认双语稿")
    assert len(p["jobs"]) == 1
    p["reviewed"] = True
    assert q.media_step(task) == ("waiting", "制作双语视频")
    p["jobs"][-1]["state"] = "done"
    assert q.media_step(task) == ("waiting", "制作中文播客")
    p["jobs"][-1]["state"] = "done"
    assert q.media_step(task)[0] == "done"
    assert [j["action"] for j in p["jobs"]] == ["transcript", "subtitle", "podcast"]
    p["rev"] += 1
    with pytest.raises(ValueError, match="版本变化"):
        q.media_step(task)


def test_correction_after_draft_even_if_sent(queue):
    q = queue
    q.inbox.add("please translate this updated post")
    drafts = {C + ":" + T: dict(versions=1, created_at=float(T) + 0.5, sent=True)}
    (row,) = scan(q, drafts)
    assert row["quiet"] and not row["edited"]
    q.inbox.add("please replace the quote", thread=T)
    (row,) = scan(q, drafts)
    assert not row["quiet"] and row["edited"]
    with pytest.raises(ValueError):
        q.make(decision(row))
