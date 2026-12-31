"""Account-scoped preparation. GET requests only read the journal. No delivery operations."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass

from src.core.file_utils import write_json_atomic
from src.services import review_followups as follow
from src.services import review_context
from src.services.leaf_inbox import digest
from src.services.review_actions import Conflict

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Work:
    key: str
    kind: str
    channel: str
    thread: str
    target: str
    label: str
    version: str = ""
    context: str = ""


def plan(row, item):
    if item["state"] != "open":
        return
    kind = item["kind"]
    if kind in ("dm", "channel") and not row.get("draft"):
        context = json.dumps([{k: m[k] for k in ("mine", "author", "text", "at") if k in m}
                              for m in item.get("context", [])], ensure_ascii=False)
        identity = [item["id"], row["stamp"]]
        if item.get("context"):
            identity.append(context)
        yield Work(digest(identity), "reply", row["cid"],
                   row.get("root") or row["ts"], row["ts"], "回复草稿", row["stamp"], context)
    material = item.get("material")
    if not material:
        return
    for link in material.get("articles") or material.get("media") or []:
        target = link.get("file_id") or link["url"]
        action = "article" if kind == "article" else "subtitle" if link["kind"] == "video" else "transcript"
        version = link.get("version", "")
        yield Work(digest([action, target, version]), action, material["channel_id"], material["thread_ts"],
                   target, link.get("label", ""), version)


def _path(desk):
    return desk.path / "followups" / "production.json"


def _record(desk, key, job):
    with desk.lock:
        journal = follow._read(_path(desk))
        if journal.get(key) != job:
            journal[key] = job
            write_json_atomic(_path(desk), journal, indent=None)


def present(desk, allowed):
    with desk.lock:
        journal = follow._read(_path(desk))
        values = []
        for row, item in follow._entries(desk, allowed).values():
            view = dict(item)
            outputs = []
            for work in plan(row, item):
                job = journal.get(work.key, {})
                if job.get("draft"):
                    view["draft"] = job["draft"]
                    continue
                visible = {k: job[k] for k in ("state", "message", "project", "job", "files") if k in job}
                if work.kind == "article" and job.get("shelfRevision"):
                    visible["label"] = job["label"]
                    if not outputs:
                        view["archiveKind"] = job["archiveKind"]
                        if job.get("sentProject"):
                            view["sentProject"] = job["sentProject"]
                outputs.append(dict({"key": work.key, "kind": work.kind, "label": work.label,
                                     "state": "pending", "message": "已排队"}, **visible))
            if outputs:
                view["production"] = outputs
            values.append(review_context.display(view, desk, allowed))
    return sorted(values, key=lambda v: (not v["direct"], -v["postedAt"]))


def _pending(desk, allowed):
    entries = follow._entries(desk, allowed)
    # Same file shared in two threads should have only one producer.
    return {w.key: w for row, item in entries.values() for w in plan(row, item)}


async def prepare(desk, allowed, process):
    """One backend owner per account. Resume from durable project/job handles after restart."""
    with desk.lock:
        if getattr(desk, "preparing", False):
            return
        desk.preparing = True
    try:
        pending = await asyncio.to_thread(_pending, desk, allowed)
        if not pending:
            return
        journal = await asyncio.to_thread(follow._read, _path(desk))
        lanes = {"reply": 2, "article": 1, "subtitle": 2, "transcript": 2}

        async def advance(work, job):
            try:
                if (await asyncio.to_thread(_pending, desk, allowed)).get(work.key) != work:
                    return
                result = await process(desk, work, dict(job))
                if result.get("draft") and (await asyncio.to_thread(_pending, desk, allowed)).get(work.key) != work:
                    return
            except Exception as exc:
                log.warning("Preparation %s deferred (%s)", work.kind, type(exc).__name__)
                failures = job.get("failures", 0) + 1
                result = dict(job, failures=failures, state="retry" if failures < 4 else "failed",
                              after=time.time() + min(600, 30 * 2 ** failures),
                              message="暂时失败，自动重试中" if failures < 4 else "未完成，请检查素材或服务权限")
            await asyncio.to_thread(_record, desk, work.key, result)

        tasks = []
        for key, work in pending.items():
            job = journal.get(key, {})
            # A shelf link is a reference, not a generated result. Revalidate
            # it locally while the request is live, including after a restart.
            if ((job.get("state") in ("ready", "failed") and not job.get("shelfRevision"))
                    or job.get("after", 0) > time.time()):
                continue
            if not job.get("project"):
                if not lanes[work.kind]:
                    continue
                lanes[work.kind] -= 1
            tasks.append(advance(work, job))
        await asyncio.gather(*tasks)
    finally:
        desk.preparing = False


def resolve(desk, allowed, item_id, key):
    row, item = follow._entries(desk, allowed)[item_id]
    work = next((w for w in plan(row, item) if w.key == key and w.kind != "reply"), None)
    job = follow._read(_path(desk)).get(key)
    if not work or not job or job["state"] != "ready":
        raise Conflict("素材或进度已变化，请刷新后再试")
    return work, job
