"""The Slack worker must produce a copyable final with no UI session."""

import asyncio
import time
from threading import RLock
from types import SimpleNamespace

import pytest

from src.api.routers import review
from src.core.file_utils import write_json_atomic
from src.services import social_intake as gate, social_editor as editor
from src.services.slack_store import SlackStore
from src.services.review import Desk

C, ME, OPS = "C11111111", "U11111111", "U22222222"
T = "1798000000.123456"
RULES = {"publishers": [OPS]}
COPY = (
    "We measured throughput on our new accelerator. The latest test covers several popular inference models."
)


def msg(n, text, **kw):
    return dict(ts=f"17980000{n:02d}.123456", thread_ts=T, text=text, user=OPS if n else "U33333333", **kw)


@pytest.fixture
def env(tmp_path):
    db = SlackStore(tmp_path / "slack.db")
    inbox = SimpleNamespace(
        db=db,
        auth=lambda: {"user_id": ME},
        normalize_message=lambda cid, m: dict(m, is_me=False, files=[], segments=[], user_name="Editor"),
    )
    ws = SimpleNamespace(lock=RLock(), data={"projects": {}})
    docs = SimpleNamespace(get=lambda _: None, slack_index=lambda: {})
    path = tmp_path / "review"
    social = path / "social"
    social.mkdir(parents=True)
    write_json_atomic(social / "policy.json", {C: RULES})
    write_json_atomic(social / "editor.json", {C: dict(since=1)})
    desk = Desk(path, inbox, docs, ws, automatic_proof=True)
    allowed = {C: "social"}

    def scan():
        desk.scan(allowed, repost=[C], select_social=True)
        desk.retry_due(allowed)

    db.upsert(C, [msg(0, COPY), msg(1, "will post tomorrow")], True)
    yield SimpleNamespace(db=db, desk=desk, allowed=allowed, scan=scan, social=social)
    db.close()


def send():
    return dict(state="send", proof=2, parts=[0], why="运营已发布实测", shelf="benchmark")


async def until(test):
    async with asyncio.timeout(2):
        while not test():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_incoming_clearance_wakes_idle_worker_without_page_or_manual_run(env, monkeypatch):
    marks = []

    async def model(context):
        marks.append("judge")
        return send()

    async def extract(messages, old):
        marks.append("extract")
        assert [m["text"] for m in messages if m["is_source"]] == [COPY]
        return dict(source=COPY, kind="帖子", warnings=[])

    async def produce(source, **kw):
        marks.append("translate")
        return dict(stages=["初稿", "流畅", "地道", "终稿"], title="实测", checks=[], warnings=[])

    async def verify(row, messages):
        marks.append("proof")
        return dict(proof=dict(status="verified", note="已校对"))

    monkeypatch.setattr(review, "_current", lambda: (env.desk, env.allowed))
    monkeypatch.setattr(review, "_connected", lambda: True)
    monkeypatch.setattr(review, "_scan", lambda *_: env.scan())
    monkeypatch.setattr(review, "_wake", asyncio.Event())
    monkeypatch.setattr(review, "_extract", extract)
    monkeypatch.setattr(review.review_translation, "produce", produce)
    monkeypatch.setattr(review.review_proof, "proofread", verify)
    monkeypatch.setattr(editor, "analyze", model)
    worker = asyncio.create_task(review.worker())
    try:
        await until(lambda: env.db.social_current(C, T))
        assert not marks and not env.desk.rows
        await asyncio.to_thread(env.db.upsert, C, [msg(2, "posted on socials")], False)
        key = gate.digest([C, T])
        await until(lambda: ((env.desk.rows.get(key) or {}).get("proof") or {}).get("status") == "verified")
        row = env.desk.rows[key]
        assert row["body"] == "终稿" and row["state"] == "ready" and not row["copied_at"]
        env.db.upsert(C, [msg(3, "thanks!")], False)
        await until(lambda: env.db.social_current(C, T))
        assert marks == ["judge", "extract", "translate", "proof"]
        assert env.desk.rows[key]["version"] == row["version"]
        env.db.upsert(C, [msg(4, "do not post yet")], False)
        await until(lambda: env.desk.rows[key]["blocked"])
        assert marks == ["judge", "extract", "translate", "proof"]
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_selection_transient_errors_survive_third_failure_and_restart(env, monkeypatch):
    env.db.upsert(C, [msg(2, "posted on socials")], False)
    env.scan()
    now = [time.time()]
    monkeypatch.setattr(time, "time", lambda: now[0])
    calls = []

    async def model(prompt):
        calls.append(1)
        if len(calls) <= 3:
            raise TimeoutError("offline")
        return send()

    async def poll():
        return await editor.poll(env.db, [C], env.social, ME, {C: RULES}, model)

    for i in range(3):
        assert not await poll()
        item = env.db.social_current(C, T)
        assert item["state"] == "judge" and not env.desk.rows
        assert not await poll() and len(calls) == i + 1
        now[0] = item["retry"] + 1
    assert await poll() == 1 and len(calls) == 4
    env.scan()
    assert len(env.desk.pending(env.allowed)) == 1


@pytest.mark.asyncio
async def test_new_substantive_directive_can_clear_a_wait_but_reaction_or_repeat_cannot(env):
    calls = []

    async def model(prompt):
        calls.append(1)
        return dict(send(), state="wait" if len(calls) == 1 else "send", proof=4)

    for row in (
        msg(2, f"<@{ME}> posted for XHS"),
        msg(3, f"<@{ME}> posted for XHS"),
        msg(4, f"<@{ME}> please publish on XHS now"),
    ):
        env.db.upsert(C, [row], False)
        env.scan()
        await editor.poll(env.db, [C], env.social, ME, {C: RULES}, model)
    env.scan()
    assert len(calls) == 2 and env.db.social_current(C, T)["state"] == "go"
    assert len(env.desk.pending(env.allowed)) == 1


def test_missing_latest_reply_blocks_a_stale_release_even_when_count_matches():
    raw = [msg(0, COPY, reply_count=1, latest_reply=msg(3, "")["ts"]), msg(2, "posted on socials")]
    assert gate.evaluate(raw, ME, RULES)["state"] == "gap"


@pytest.mark.asyncio
async def test_outage_recovery_resumes_checkpoint_then_proof_and_never_requeues_a_stop(env):
    env.db.upsert(C, [msg(2, "posted on socials")], False)
    env.scan()

    async def model(_):
        return send()

    await editor.poll(env.db, [C], env.social, ME, {C: RULES}, model)
    env.scan()
    (key,) = env.desk.pending(env.allowed)
    desk = env.desk

    async def source(*_):
        return dict(source=COPY, kind="帖子", warnings=[])

    async def offline(*a, **kw):
        if "checkpoint" in kw:
            await kw["checkpoint"](["初译"])
        raise TimeoutError("offline")

    async def produce(text, stages, **kw):
        assert stages == ["初译"]
        return dict(stages=["初译", "二", "三", "终稿"], title="实测", checks=[], warnings=[])

    for _ in range(3):
        await desk.process(key, env.allowed, source, offline)
        desk._save(desk.rows[key], bump=False, retry_at=0)
        desk.retry_due(env.allowed)
    assert desk.pending(env.allowed) == [key]
    await desk.process(key, env.allowed, source, produce)
    assert desk.rows[key]["body"] == "终稿"
    for _ in range(3):
        assert desk.proof_queue(env.allowed) == [key]
        await desk.proof_pass(key, env.allowed, offline)
        desk._save(desk.rows[key], bump=False, proofRetryAt=0)
    assert desk.proof_queue(env.allowed) == [key]
    env.db.upsert(C, [msg(3, "hold off")], False)
    env.scan()
    assert not desk.pending(env.allowed) and not desk.proof_queue(env.allowed)


def test_db_notifications_ignore_cosmetic_updates_and_other_channels(env):
    env.scan()
    signalled = []
    env.db.watch_social({C}, lambda: signalled.append(True))
    env.db.upsert(C, [msg(0, COPY, reactions=[dict(name="yes")])], True)
    env.db.upsert("C99999999", [msg(1, "posted")], True)
    assert not signalled
    env.db.upsert(C, [msg(2, "posted")], False)
    assert len(signalled) == 1
    env.scan()
    env.db.mark_deleted(C, [msg(2, "")["ts"]])
    assert len(signalled) == 2
