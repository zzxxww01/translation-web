"""Persistent proofing state. No Slack writes or implicit review confirmations."""
from __future__ import annotations

from src.services.review_actions import require

RESET = dict(proof=None, beforeProof=None, proofSkip=False, proofAttempts=0, proofRetryAt=0)


def status(row):
    return (row.get("proof") or {}).get("status")


def public(row):
    """Older summaries were cut at 160 characters, sometimes halfway through a number."""
    proof = row.get("proof")
    if not proof or proof["status"] != "verified":
        return proof
    note = proof["note"]
    if len(note) != 160 or note.endswith(("。", "！", "？", ".", "!", "?")):
        return proof
    # Only expose provable changes; never guess how the clipped sentence ended.
    previous = row.get("beforeProof") or {}
    changed = [name for key, name in (("title", "标题"), ("body", "正文"))
               if key in previous and previous[key] != row[key]]
    text = ("已修正" + "和".join(changed) + "，" if changed else "") + "已对照原文和讨论复核终稿。"
    return dict(proof, note=text, preferSummary=True)


def candidate(row):
    if (row.get("social") or {}).get("completeOnly") and row.get("manual") and row.get("suggestion"):
        return False
    return (row["state"] in ("ready", "check") and not row["blocked"] and not row["failed"]
            and not row.get("proofSkip") and not row.get("revising") and not row.get("revision")
            and not row.get("revisionError") and row["reason"] not in ("已人工核对", "已保存手改", "已放回待审核"))


def plan(row):
    if status(row) or not candidate(row):
        return {}
    if not row["source"] or not row["body"] or row["extract"]:
        # A failed extraction must never be replaced by an imagined article or a stale copy.
        if row["state"] != "check":
            return {}
        note = row["warnings"][0] if row["warnings"] else "缺少可用的原文，请重新提取。"
        return dict(proof=dict(status="error", note=note), proofAttempts=3)
    return dict(proof=dict(status="pending", note="正在对照原文和讨论校对终稿。"),
                proofAttempts=0, proofRetryAt=0)


def due(row, now):
    return candidate(row) and status(row) == "pending" and row.get("proofRetryAt", 0) <= now


def failure(row, now, *, retryable=False):
    from src.services.social_intake import backoff

    attempts = row.get("proofAttempts", 0) + 1
    recover = retryable and row.get("social") and not row.get("manual")
    done = attempts >= 3 and not recover
    note = "自动校对未通过，已保留原稿。" if done else "已保留原稿，系统将自动重试校对。"
    return dict(proof=dict(status="error" if done else "pending", note=note),
                proofAttempts=attempts, proofRetryAt=now + (backoff(attempts, 30) if recover else 30 * attempts))


def reset_by_user():
    return RESET | dict(proofSkip=True, editor=None, assessed=True)


def request(row, op):
    if op not in ("retry_proof", "undo_proof"):
        require(status(row) not in ("pending", "error") or op == "ignore")
        return None
    require(candidate(row))
    if op == "retry_proof":
        require(status(row) == "error")
        if not row["source"] or not row["body"] or row["extract"]:
            return RESET | dict(state="working", extract=True, attempts=0, progress="重新提取原文",
                                editor=None, assessed=False, warnings=[], failed=False)
        return RESET | dict(proof=dict(status="pending", note="正在重新校对。"))
    previous = row.get("beforeProof")
    require(status(row) == "verified" and previous and row["state"] == "ready")
    question = "已还原校对前的版本。要保留这版，还是继续修改？"
    return reset_by_user() | previous | dict(
        state="check", reason=question, progress="已还原", warnings=[question],
        proof=dict(status="decision", note="已按你的要求还原。", question=question, options=[]),
    )
