"""State transitions for an editor's suggestions. Only the reviewer can accept or copy."""
from __future__ import annotations

import time
from datetime import datetime


class Conflict(ValueError):
    pass


def require(test):
    if not test:
        raise Conflict("内容或状态已变更，请刷新后核对最新译稿")


EDITOR_DEFAULTS = dict(editor=None, editorAttempts=0, nextAssessment=0, assessed=False)
DRAFT_DEFAULTS = dict(revising=False, revision=None, revisionError="", revisionRequest="")
EDIT_DEFAULTS = dict(**EDITOR_DEFAULTS, **DRAFT_DEFAULTS, revisionNote="", beforeRevision=None)
EDIT_OPS = ("rewrite", "accept_revision", "dismiss_revision", "undo_revision")
RESTORABLE = ("title", "body", "reason", "state", "checks", "warnings", "manual", "progress",
              "editor", "assessed", "revisionNote", "proof", "beforeProof", "proofSkip")


def priority(row, now):
    if row["state"] == "done":
        return 0, -row["copied_at"]
    if row["hasRevision"]:
        return 0, -row["updated"]
    if row["blocked"]:
        return 4, -row["updated"]
    if now - 3600 < row["due"] <= now + 86400:
        return 1, row["due"]
    return 2 if row["direct"] else 3, -row.get("priority", 0), -row["updated"]


def deadline(doc):
    plan = doc.get("send_time") or {}
    try:
        if plan.get("shanghai") and not plan.get("tz_assumed"):
            date = datetime.fromisoformat(plan["shanghai"])
            if date.tzinfo:
                return date.timestamp()
    except (ValueError, TypeError):
        pass
    return 0


def fields(row):
    data = {k: row.get(k, EDIT_DEFAULTS[k]) for k in
            ("editor", "revising", "revisionError", "revisionRequest", "revisionNote")}
    return dict(**data, hasRevision=bool(row.get("revision")), canUndoRevision=bool(row.get("beforeRevision")),
                direct=row.get("direct", False), due=row.get("due", 0))


def editable(row):
    return (row["state"] in ("ready", "check") and not row["blocked"] and not row["failed"]
            and bool(row["source"] and row["body"]) and not row["suggestion"])


def edit_changes(row, command):
    op = command["op"]
    require(editable(row))
    proposal = row.get("revision")
    waiting = row.get("revising")
    if op == "dismiss_revision":
        require(proposal or waiting or row.get("revisionError"))
        return DRAFT_DEFAULTS
    require(not waiting)
    if op == "accept_revision":
        require(proposal)
        previous = {k: row.get(k, EDIT_DEFAULTS.get(k)) for k in RESTORABLE}
        warnings = list(dict.fromkeys(row["warnings"] + proposal["warnings"]))
        return dict(**DRAFT_DEFAULTS, **EDITOR_DEFAULTS, title=proposal["title"], body=proposal["body"],
                    manual=True, revisionNote=proposal["note"], beforeRevision=previous,
                    reason=warnings[0] if warnings else "已采用改稿", progress="已采用改稿",
                    state="check" if warnings or row["state"] == "check" else "ready",
                    checks=proposal["checks"], warnings=warnings)
    require(not proposal)
    if op == "undo_revision":
        require(row.get("beforeRevision"))
        return dict(**DRAFT_DEFAULTS, **row["beforeRevision"], beforeRevision=None)
    instruction = (command.get("instruction") or "").strip()
    require(op == "rewrite" and 1 <= len(instruction) <= 600)
    return dict(revising=True, revisionRequest=instruction, revisionError="", requestedAt=time.time())


def eligible(row, rewrite):
    if rewrite:
        return editable(row) and row.get("revising")
    return (row["state"] in ("ready", "check") and not row["blocked"] and not row["failed"]
            and not row.get("assessed") and not row.get("editor") and not row.get("revising")
            and not row.get("revision") and row.get("editorAttempts", 0) < 3
            and time.time() >= row.get("nextAssessment", 0) and row["source"]
            and (row["suggestion"] or row["body"]) and not row["extract"])


def assessment(row, result):
    """An equivalent value can clear formatting flags only. Never approve or discard an edit."""
    editor = {k: result[k] for k in ("summary", "focus", "findings", "evidence")}
    changes = dict(editor=editor, assessed=True)
    if result["findings"]:
        warnings = list(dict.fromkeys(row["warnings"] + result["findings"]))
        changes.update(state="check", warnings=warnings, reason=result["findings"][0])
    elif (result["equivalent"] and row["warnings"] and not row["suggestion"] and not row["manual"]
          and not row["source_warnings"] and len(row["stages"]) == 4
          and all(w.startswith(("数字或百分比与原文有差异", "终稿段落数量减少")) for w in row["warnings"])):
        changes.update(state="ready", warnings=[], reason="已复核译文中的格式差异",
                       checks=row["checks"] + ["已复核数值写法或分段差异"])
    return changes
