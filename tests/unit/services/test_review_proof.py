"""Translation proofing is autonomous. Approval and the clipboard remain user actions."""
import asyncio
import time

import pytest

from src.services import review_proof as proof
from src.services.review import Conflict
from test_review import office, act, run, scan  # noqa: F401


def suggestion(**kw):
    return dict(status="ok", edits=[], corrections=[], title="", note="已逐项比对原稿。", evidence=[0]) | kw


def verdict(**kw):
    return dict(status="verified", note="已核实正文数字和链接。", summary="这是一则产品介绍。",
                evidence=[0], facts=True, complete=True, current=True, links=True, changes=[]) | kw


def ask(monkeypatch, *responses):
    calls = []

    async def mock(task, prompt, data):
        calls.append(data)
        return responses[len(calls) - 1]

    monkeypatch.setattr(proof.review_editor, "_ask", mock)
    return calls


def perform(source, body, **kw):
    row = dict(body=body, title="产品介绍", source=source, warnings=[], manual=False, suggestion="",
               brief="", source_warnings=[]) | kw
    messages = [dict(text=source, user_name="Kim", ts="1.0", is_source=True),
                dict(text="Correction: 2019 should read 2020.", ts="2.0", after_extraction=True)]
    return asyncio.run(proof.proofread(row, messages))


def test_missing_link_is_restored_before_tags_and_rechecked(monkeypatch):
    calls = ask(monkeypatch, suggestion(), verdict())
    result = perform("Read this. https://example.org/a", "请阅读。\n\n#科技", manual=True)
    assert result["body"] == "请阅读。\n\nhttps://example.org/a\n\n#科技"
    assert result["state"] == "ready" and not result["warnings"]
    assert result["beforeProof"]["body"] == "请阅读。\n\n#科技"
    assert result["proof"]["canUndo"] and result["proof"]["status"] == "verified"
    assert len(calls) == 2 and calls[-1]["body"] == result["body"]


def test_old_visual_assignment_is_removed_before_proof_with_undo(monkeypatch):
    note = "\n+ viz @Kim 帆"
    source, body = "Power costs are rising.", "用电成本正在上涨。"
    row = dict(body=body + note, title="电费", source=source + note, warnings=[], manual=False,
               suggestion="", brief="", social=dict(completeOnly=True))
    message = dict(text=row["source"], is_source=True, files=[dict(mimetype="video/mp4")],
                   segments=[dict(type="text", text=source + "\n+ viz "), dict(type="mention", text="@Kim 帆")])
    calls = ask(monkeypatch, suggestion(), verdict())
    result = asyncio.run(proof.proofread(row, [message]))
    assert calls[0]["source"] == source and calls[0]["body"] == body
    assert calls[1]["messages"][0]["text"] == row["source"]
    assert result["body"] == body and result["source"] == source and result["proof"]["canUndo"]
    assert result["beforeProof"]["body"] == row["body"] and result["beforeProof"]["source"] == row["source"]
    assert message["text"] == row["source"]
    row["manual"] = True
    calls = ask(monkeypatch, suggestion(), verdict())
    asyncio.run(proof.proofread(row, [message]))
    assert calls[0]["body"] == row["body"]


def test_a_visual_assignment_does_not_excuse_dropping_a_qualification(monkeypatch):
    note = "\n+ viz @Kim"
    source = "Operating costs are rising in our network.\nPreliminary data only."
    body = "公司整个网络的运营成本正在逐步上涨。\n仅为初步数据。"
    row = dict(body=body + note, title="成本", source=source + note, warnings=[], manual=False,
               suggestion="", brief="", social=dict(completeOnly=True))
    message = dict(text=row["source"], is_source=True, files=[dict(mimetype="image/png")],
                   segments=[dict(type="text", text=source + "\n+ viz "), dict(type="mention", text="@Kim")])
    cut = suggestion(edits=[dict(old="\n仅为初步数据。", new="")])
    ask(monkeypatch, cut, cut)
    with pytest.raises(ValueError, match="缺失整段"):
        asyncio.run(proof.proofread(row, [message]))


def test_explicit_correction_is_grounded_and_audited(monkeypatch):
    ask(monkeypatch, suggestion(edits=[dict(old="2019", new="2020")],
                                corrections=[dict(old="2019", new="2020", i=1)]), verdict(evidence=[1]))
    result = perform("Released in 2019.", "产品发布于 2019 年。")
    assert "2020" in result["body"] and "2020" in result["source"]
    assert result["beforeProof"]["source"] == "Released in 2019."
    assert result["editor"]["evidence"] == [1]


def test_invalid_source_changes_cannot_be_laundered_by_an_approval(monkeypatch):
    fake = suggestion(corrections=[dict(old="2019", new="2025", i=1)])
    ask(monkeypatch, fake, fake, fake)
    with pytest.raises(ValueError):
        perform("Released in 2019.", "产品发布于 2019 年。")


def test_verifier_requests_new_attempt_instead_of_clearing_flags(monkeypatch):
    calls = ask(monkeypatch, suggestion(), verdict(status="repair", facts=False, note="颜色不符"),
                suggestion(edits=[dict(old="红色", new="蓝色")]), verdict())
    result = perform("The sky is blue.", "天空是红色。")
    assert len(calls) == 4 and result["body"] == "天空是蓝色。"
    assert result["editor"]["focus"] == "" and result["editor"]["findings"] == []


def test_decision_requires_a_real_question_and_thread_evidence(monkeypatch):
    choice = dict(status="decision", question="采用哪一版标题？", options=["沿用原题", "使用修改版"],
                  evidence=[0, 1], note="两个版本的要求冲突。", summary="原题与修订要求冲突。")
    ask(monkeypatch, suggestion(**choice), verdict(**choice))
    result = perform("Version A", "旧稿")
    assert result["state"] == "check" and result["proof"]["question"] == choice["question"]
    assert "body" not in result
    ask(monkeypatch, *([suggestion(**choice), verdict(**(choice | dict(evidence=[99])))] * 2))
    with pytest.raises(ValueError):
        perform("Version A", "旧稿")


def start(o):
    row = run(o)
    o.desk._save(o.desk.rows[row["id"]], state="check", warnings=["已发现差异"], assessed=True,
                 editor=dict(summary="旧提示", findings=["已发现差异"], focus="", evidence=[]))
    assert o.desk.proof_queue({}) == []
    assert o.desk.proof_queue(o.allowed) == [row["id"]]
    return o.desk.detail(row["id"], o.allowed)


def finish(o, r, fn=proof.proofread):
    asyncio.run(o.desk.proof_pass(r["id"], o.allowed, fn))
    return o.desk.detail(r["id"], o.allowed)


def test_existing_items_checked_once_restart_undo_and_explicit_copy(office, monkeypatch):
    o = office
    r = start(o)
    assert r["proof"]["status"] == "pending"
    for op in ("copy", "resolve", "edit", "retry_proof", "rewrite"):
        with pytest.raises(Conflict):
            act(o, r, op)
    o.desk = o.new()
    ask(monkeypatch, suggestion(title="产品简介"), verdict())
    item = finish(o, r)
    assert item["title"] == "产品简介" and item["state"] == "ready" and not item["copied_at"]
    assert item["beforeProof"] == dict(title="译稿", body="定稿")
    assert o.desk.proof_queue(o.allowed) == []
    assert "beforeProof" not in scan(o)
    assert o.state["versions"][0]["content"] == "初译"
    current = act(o, item, "undo_proof")
    assert current["title"] == "译稿" and current["state"] == "check"
    assert current["proof"]["status"] == "decision" and not o.desk.proof_queue(o.allowed)
    approved = act(o, current, "resolve")
    assert approved["state"] == "ready" and not approved.get("proof")
    assert not o.desk.proof_queue(o.allowed)
    assert act(o, approved, "copy")["state"] == "done"
    assert not o.desk.proof_queue(o.allowed)


def test_background_work_never_beats_a_new_hold(office):
    o = office
    r = start(o)

    async def delayed(*args):
        o.db.upsert(o.c, [dict(ts=str(time.time()), thread_ts=o.t, text="Hold off", user="U3")], False)
        return dict(state="ready", body="不应采用")

    item = finish(o, r, delayed)
    assert item["blocked"] and item["body"] != "不应采用"
    assert not o.desk.proof_queue(o.allowed)


def test_failure_is_retried_without_becoming_a_human_decision(office):
    o = office
    r = start(o)

    async def failed(*args):
        raise TimeoutError("sensitive")

    for _ in range(3):
        r = finish(o, r, failed)
        assert r["body"] == "定稿" and not o.desk.proof_queue(o.allowed)
        o.desk._save(o.desk.rows[r["id"]], bump=False, proofRetryAt=0)
    assert r["proof"]["status"] == "error" and "sensitive" not in str(r)
    assert not o.desk.proof_queue(o.allowed)
    retried = act(o, r, "retry_proof")
    assert retried["proof"]["status"] == "pending" and o.desk.proof_queue(o.allowed)


def test_production_mode_locks_new_translations_and_rechecks_on_source_update(office, monkeypatch):
    o = office
    o.desk.automatic_proof = True
    r = run(o)
    assert r["proof"]["status"] == "pending"
    with pytest.raises(Conflict):
        act(o, r, "copy")
    ask(monkeypatch, suggestion(), verdict())
    latest = finish(o, r)
    assert latest["proof"]["status"] == "verified" and not latest["copied_at"]
    assert not o.desk.proof_queue(o.allowed)
    o.db.upsert(o.c, [dict(o.root, text="A different news story", edited={"ts": str(time.time())})], True)
    changed = scan(o)
    assert changed["state"] == "working" and not changed.get("proof")
    with pytest.raises(Conflict):
        act(o, latest, "copy")


def test_user_handled_decision_does_not_loop_back_to_proofing(office, monkeypatch):
    o = office
    o.desk.automatic_proof = True
    row = run(o)
    choice = dict(status="decision", question="采用哪版？", options=["新稿", "旧稿"], evidence=[0])
    ask(monkeypatch, suggestion(**choice), verdict(**choice))
    item = finish(o, row)
    assert item["proof"]["status"] == "decision"
    edited = act(o, item, "edit", title="我的标题", body="我的定稿")
    assert edited["state"] == "ready" and not edited["proof"] and not o.desk.proof_queue(o.allowed)
    assert act(o, edited, "copy")["state"] == "done"


def test_old_permissions_and_unavailable_material_never_authorize_a_verified_copy(office):
    o = office
    r = start(o)
    key = r["id"]
    o.desk._save(o.desk.rows[key], proof=None, extract=True, body="", source="")
    assert not o.desk.proof_queue(o.allowed)
    unavailable = scan(o)
    assert unavailable["proof"]["status"] == "error"
    assert act(o, unavailable, "retry_proof")["state"] == "working"


def test_legacy_proof_notes_never_end_in_half_a_quantity_or_mutate_the_record(office):
    o = office
    r = run(o)
    clipped = "已" * 156 + "共 12"
    assert len(clipped) == 160
    o.desk._save(o.desk.rows[r["id"]], proof=dict(status="verified", note=clipped, canUndo=True),
                 beforeProof={"body": "定稿", "title": "旧标题"})
    public = scan(o)["proof"]
    assert public["preferSummary"] and "标题" in public["note"] and "12" not in public["note"]
    assert o.desk.detail(r["id"], o.allowed)["proof"] == public
    assert o.desk.rows[r["id"]]["proof"]["note"] == clipped


def test_new_proof_keeps_the_complete_explanation_in_history(monkeypatch):
    note = "已对照最初的报价和更新后的说明。" * 11 + "实测容量为 12 吉瓦。"
    ask(monkeypatch, suggestion(), verdict(note=note))
    result = perform("Capacity is 12 GW.", "实测容量为 12 吉瓦。")
    assert result["proof"]["note"] == note


def test_repeated_social_proof_failure_gets_an_independent_astra_repair(monkeypatch):
    import json

    calls = []

    async def generation(prompt, **opts):
        calls.append(opts["model"])
        return json.dumps(suggestion() if len(calls) == 1 else verdict(), ensure_ascii=False)

    monkeypatch.setattr(proof.review_editor, "generate_with_fallback_budget", generation)
    v = perform(
        "Read this. https://example.org/a", "请阅读。", social=dict(completeOnly=True), proofAttempts=2
    )
    assert v["proof"]["status"] == "verified" and "https://example.org/a" in v["body"]
    assert calls == ["gpt-6.3-astra", "gpt-6.3-astra"]
