"""Editorial actions are scoped to the exact reviewed version and never publish."""
import asyncio
import time

import pytest

from src.services.review import Conflict
from test_review import office, act, run, scan  # noqa: F401


async def rewrite(**data):
    assert data["body"] == "定稿"
    assert data["messages"][0]["who"] == "Kim"
    return dict(title="标题", body="短稿", note="缩短了开头。", checks=[], warnings=[])


async def assess(**data):
    return dict(summary="请核对数据。", focus="核对原文数字。", evidence=[0], findings=[], equivalent=True)


def request(o, row):
    return act(o, row, "rewrite", instruction="再简练一些")


def complete(o, r, model=rewrite):
    asyncio.run(o.desk.edit_pass(r["id"], o.allowed, model, rewrite=True))
    return o.desk.detail(r["id"], o.allowed)


def test_revision_is_a_proposal_until_accepted_and_can_undo(office):
    o = office
    row = run(o)
    with pytest.raises(Conflict):
        act(o, row, "rewrite", instruction="   ")
    draft = request(o, row)
    assert draft["revising"] and draft["body"] == "定稿"
    with pytest.raises(Conflict):
        act(o, draft, "copy")
    o.desk = o.new()
    assert o.desk.editor_queue(o.allowed, rewrite=True) == [draft["id"]]
    proposal = complete(o, draft)
    assert proposal["hasRevision"] and not proposal["revising"]
    assert proposal["revision"]["body"] == "短稿" and proposal["body"] == "定稿"
    with pytest.raises(Conflict):
        act(o, proposal, "copy")
    accepted = act(o, proposal, "accept_revision")
    assert accepted["body"] == "短稿" and accepted["manual"] and accepted["canUndoRevision"]
    restored = act(o, accepted, "undo_revision")
    assert restored["body"] == "定稿" and restored["title"] == "译稿" and not restored["canUndoRevision"]
    assert not o.doc.get("sent_at") and o.state["versions"][0]["content"] == "初译"


def test_cancel_and_late_completion(office):
    o = office
    draft = request(o, run(o))

    async def delayed(**kw):
        act(o, draft, "dismiss_revision")
        return await rewrite(**kw)

    current = complete(o, draft, delayed)
    assert not current["hasRevision"] and current["body"] == "定稿" and not current["revising"]
    draft = request(o, current)

    async def correction(**kw):
        o.db.upsert(o.c, [dict(o.root, text="Corrected text")], True)
        return await rewrite(**kw)

    current = complete(o, draft, correction)
    assert not current["hasRevision"] and current["state"] == "working" and not current["revising"]


def test_failed_edit_keeps_original_and_hold_blocks_new_request(office):
    o = office
    draft = request(o, run(o))

    async def timed_out(**kw):
        raise TimeoutError("secret")

    current = complete(o, draft, timed_out)
    assert current["revisionError"] and "secret" not in str(current)
    assert current["body"] == "定稿" and not current["revising"]
    o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, text="Hold off", user="U3")], False)
    with pytest.raises(Conflict):
        request(o, scan(o))


def test_editor_guard_and_risk_recheck(office):
    o = office
    row = run(o)
    key = row["id"]
    assert o.desk.editor_queue(o.allowed, rewrite=False) == [key]
    assert not o.desk.editor_queue({}, rewrite=False)
    asyncio.run(o.desk.edit_pass(key, o.allowed, assess, rewrite=False))
    current = o.desk.detail(key, o.allowed)
    assert current["editor"]["evidence"] == [0] and current["version"] == row["version"]
    assert not o.desk.editor_queue(o.allowed, rewrite=False)
    for warning, target in [("正文链接与原文不一致，请检查是否遗漏或改动。", "check"),
                            ("数字或百分比与原文有差异，请核对数值、单位和量级换算。", "ready")]:
        o.desk._save(o.desk.rows[key], editor=None, assessed=False, warnings=[warning], state="check")
        asyncio.run(o.desk.edit_pass(key, o.allowed, assess, rewrite=False))
        assert scan(o)["state"] == target


def test_flags_never_silently_change_a_confirmed_translation(office):
    o = office
    row = run(o)

    async def review(**kw):
        result = await assess(**kw)
        result["findings"] = ["请确认金额单位"]
        act(o, row, "copy")
        return result

    asyncio.run(o.desk.edit_pass(row["id"], o.allowed, review, rewrite=False))
    assert scan(o)["state"] == "done"


def test_first_run_rechecks_discussion_only_edits_once(office):
    o = office
    key = scan(o)["id"]
    old = o.desk.rows[key].copy()
    old.pop("direct")
    o.desk._save(old, state="check", extract=True, warnings=["检测到更新，但无法确认更正已应用"])
    assert scan(o)["state"] == "working"
    assert run(o)["state"] == "ready"
    assert not o.desk.pending(o.allowed)


def test_editor_flags_real_discrepancy_before_copy(office):
    o = office
    initial = run(o)

    async def risk(**kw):
        return {**await assess(**kw), "findings": ["译稿没有保留金额单位"]}

    asyncio.run(o.desk.edit_pass(initial["id"], o.allowed, risk, rewrite=False))
    assert scan(o)["state"] == "check"
    with pytest.raises(Conflict):
        act(o, initial, "copy")
    assert act(o, scan(o), "resolve")["state"] == "ready"
    assert not o.desk.editor_queue(o.allowed, rewrite=False)


def test_one_time_context_repair_never_requeues_an_approved_draft(office):
    o = office
    o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, user="U3",
                           text="The new dashboard should be ready by tomorrow.")], False)
    key = scan(o)["id"]
    old = o.desk.rows[key].copy()
    old.pop("validation", None)
    o.desk._save(old, state="check", extract=True, warnings=["检测到更新，但无法确认更正已应用"])
    assert scan(o)["state"] == "working"
    assert not scan(o)["blocked"]
    o.desk._save(o.desk.rows[key], state="check")
    assert scan(o)["state"] == "check"
    o.desk._save(old, state="done", copied_at=time.time(), extract=True, warnings=["无法确认更正"])
    assert scan(o)["state"] == "done"


def test_revisit_only_verifiable_formatting_and_keep_all_previous_findings(office, monkeypatch):
    from src.services import review_editor

    monkeypatch.setattr(review_editor, "_equivalent", lambda *args: True)
    o = office
    key = run(o)["id"]
    old = o.desk.rows[key].copy()
    old.pop("validation", None)
    warning = "数字或百分比与原文有差异，请核对数值、单位和量级换算。"
    o.desk._save(old, state="check", editor=dict(findings=["存在疑问"]), assessed=True, warnings=[warning])
    assert scan(o)["editor"]["findings"]
    o.desk._save(old, state="check", editor=dict(findings=[]), assessed=True, warnings=[warning])
    assert scan(o)["state"] == "check" and o.desk.editor_queue(o.allowed, rewrite=False) == [key]
    asyncio.run(o.desk.edit_pass(key, o.allowed, assess, rewrite=False))
    assert scan(o)["state"] == "ready" and not o.desk.editor_queue(o.allowed, rewrite=False)
