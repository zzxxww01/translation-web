"""Manual review and handoff. No outbound calls or changes to publication records."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Literal

from pydantic import BaseModel, Field

from .post_drafts import current_translation
from .translation_run_registry import translation_run_registry


class Handoff(BaseModel):
    kind: Literal["article", "post", "project", "job"]
    item: str = Field(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9_-]+$")
    project: str = ""
    version: str = Field(min_length=1, max_length=128)
    seq: int = Field(ge=0)
    action: Literal["submit", "approve", "return", "deliver", "reopen"]
    note: str = Field("", max_length=500)
    title: str = Field("", max_length=500)


def fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def article_version(root):
    """Track saved section edits even when the approval counts don't change."""
    files = [root / "meta.json"]
    for section in sorted((root / "sections").glob("*")):
        if section.is_dir():
            files.extend(f for f in (section / "meta.json", section / "translation.md") if f.is_file())
    stamps = []
    for path in files:
        stat = path.stat()
        stamps.append((path.parent.name, path.name, stat.st_mtime_ns, stat.st_size))
    return fingerprint(stamps)


def text_version(p):
    return fingerprint([p["title"], p["body"], p["skip"], p["rev"], len(p["discussion"])])


def check(ok, message):
    if not ok:
        raise ValueError(message)


def subject(data, req, pm, drafts):
    if req.kind == "article":
        check(not any(run.project_id == req.item for run in translation_run_registry.list_active_runs()),
              "文章仍在翻译，请完成后再审核")
        return article_version(pm._project_dir(req.item))
    if req.kind == "post":
        doc = drafts.get(req.item)
        check(doc and current_translation(doc["state"]).strip(), "请先保存帖子译文")
        slack = doc.get("slack")
        if slack:
            thread = [slack.get("channel_id"), slack.get("thread_ts")]
            check(not any(thread in p["threads"] and (p["hold"] or p["attention"] or p["correction"])
                          for p in data["projects"].values()), "请先核对关联项目的原帖提醒")
        return str(doc.get("rev", 0))
    p = data["projects"].get(req.project if req.kind == "job" else req.item)
    check(p, "找不到项目")
    if req.action in ("approve", "deliver"):
        check(not (p["hold"] or p["attention"] or p["correction"]), "请先核对原帖并解除暂停或更正提醒")
    if req.kind == "project":
        check(not p["assets"] and p["body"].strip(), "请先保存图文正文，音视频请按成品审核")
        return text_version(p)
    j = next((j for j in p["jobs"] if j["id"] == req.item), None)
    check(j and j["state"] == "done" and j["files"] and not j.get("stale") and j["asset"] in p["assets"],
          "仅可审核已验证且有效的当前成品")
    return j["id"]


TRANSITIONS = {
    "submit": ({"draft", "returned"}, "review"),
    "approve": ({"review"}, "ready"),
    "return": ({"review", "ready"}, "returned"),
    "deliver": ({"ready"}, "delivered"),
    "reopen": ({"delivered"}, "review"),
}


def transition(workspace, req, pm, drafts):
    with workspace.lock:
        data = workspace.data
        key = f"{req.kind}:{req.item}"
        records = data.get("deliveries", {})
        old = records.get(key, {})
        check(req.seq == old.get("seq", 0), "审核记录已变化，请刷新后重试")
        version = subject(data, req, pm, drafts)
        check(version == req.version, "内容已更新，请刷新后重新核对")
        default = "review" if req.kind == "job" else "draft"
        stage = old["stage"] if old.get("version") == version else default
        allowed, target = TRANSITIONS[req.action]
        check(stage in allowed, "当前状态不允许此操作，请刷新后重试")
        note = req.note.strip()
        check(req.action != "return" or note, "请填写退回原因")
        event = dict(at=time.time(), action=req.action, note=note, version=version, stage=target)
        entry = dict(event, title=req.title, kind=req.kind, seq=req.seq + 1, events=[*old.get("events", []), event])
        # Replace only the ledger. Workers may own live references to other groups.
        data["deliveries"] = {**records, key: entry}
        try:
            workspace.commit()
        except Exception:
            data["deliveries"] = records
            raise
        return entry
