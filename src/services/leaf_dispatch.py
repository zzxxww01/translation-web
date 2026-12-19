"""Confirmed work only. Runs on the Leaf process event loop with an atomic local journal."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from src.core.file_utils import read_json, write_json_atomic

from .leaf import Request, require
from .leaf_inbox import blocked, channels, signature

log = logging.getLogger(__name__)
RUNNING = ("queued", "running", "waiting", "retry")
FINAL = ("done", "ignored")


class Decision(BaseModel):
    id: str
    sig: str
    op: Literal["ignore", "restore", "post", "article", "media", "stop", "retry", "seen"]
    outputs: list[Literal["subtitle", "podcast", "short", "transcript", "wechat", "copy"]] = Field(
        default_factory=list, max_length=6
    )
    main: str = ""
    audio: str = ""
    script: str = ""
    clips: list[str] = Field(default_factory=list, max_length=10)
    project: str = ""
    article: int = Field(0, ge=0, le=9)


def load(path):
    return read_json(path) if path.exists() else {}


class Dispatcher:
    def __init__(self, workspace, path: Path):
        self.ws = workspace
        self.path = path
        self.journal = load(path)
        self.inbox = workspace.sources["slack"].inbox
        self.rows = {}
        self.lock = threading.RLock()
        for task in self.journal.values():
            if task["state"] == "running":
                # Never replay a possibly accepted external submission after a crash.
                task.update(state="failed", message="上次提交时服务重启，请先检查已有任务再继续")

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.path, self.journal, indent=None)

    def mark(self, task, state, message, **values):
        with self.lock:
            task.update(state=state, message=message, updated=time.time(), **values)
            self.save()

    def view(self, allowed):
        jobs = []
        for task in sorted(self.journal.values(), key=lambda j: -j["updated"]):
            if any(ref["channel"] not in allowed for ref in task["refs"]):
                continue
            jobs.append(
                {
                    k: v
                    for k, v in task.items()
                    if k
                    in (
                        "id",
                        "sig",
                        "title",
                        "state",
                        "message",
                        "updated",
                        "project",
                        "article_id",
                        "run",
                        "op",
                        "attempt",
                        "texts",
                        "clips_done",
                        "clip_projects",
                        "channel",
                        "thread",
                        "next",
                    )
                }
            )
        return jobs

    def make(self, req):
        r = self.rows.get(req.id)
        require(r and r["sig"] == req.sig, "原讨论已更新，请刷新后重新核对")
        prior = self.journal.get(req.id)
        require(not prior or prior["state"] not in RUNNING, "该讨论已有执行中的计划")
        require(
            req.op in ("ignore", "seen") or not prior or prior["sig"] != req.sig, "已处理，请先恢复待办或重试"
        )
        require(not r["hold"] or req.op in ("ignore", "seen"), "原帖有暂停提示，请先核对")
        require(
            not r.get("projects")
            or req.op not in ("post", "article")
            or not any(self.ws.data["projects"].get(k, {}).get("hold") for k in r["projects"]),
            "关联项目暂停中",
        )
        now = time.time()
        task = dict(
            id=r["id"],
            sig=r["sig"],
            title=r["title"],
            channel=r["channel"],
            thread=r["thread"],
            state="queued",
            message="已排队",
            updated=now,
            op=req.op,
            attempt=0,
            refs=[],
        )
        members = [r]
        if req.op == "post":
            require(
                r["kind"] == "post" and not r["draft"] and not r["sent"] and not r["approved"],
                "已有译稿或非新帖，请打开原稿处理",
            )
        if req.op == "article":
            require(req.article < len(r["articles"]), "请重新选择文章")
            task["url"] = r["articles"][req.article]["url"]
        if req.op == "media":
            members.extend(self.rows[k] for k in r["related"] if k in self.rows)
            files = {a["id"]: (v, a) for v in members for a in v["files"]}
            selected = {x for x in [req.main, req.audio, req.script, *req.clips] if x}
            require(req.main and selected <= files.keys() and req.outputs, "请选择主素材和制作内容")
            require(
                len(set(req.outputs)) == len(req.outputs) and len(set(req.clips)) == len(req.clips),
                "不能重复选择",
            )
            main = files[req.main][1]
            require(main["kind"] != "script", "主素材必须是音频或视频")
            require("subtitle" not in req.outputs or main["kind"] == "video", "字幕视频需要视频主素材")
            require("short" not in req.outputs or req.clips or main["kind"] == "video", "短视频需要视频素材")
            require(
                not req.audio or ("podcast" in req.outputs and files[req.audio][1]["kind"] == "audio"),
                "请选择对白音频",
            )
            require(not req.script or files[req.script][1]["kind"] == "script", "请选择英文稿")
            require(
                all(files[x][1]["kind"] == "video" and x != req.main for x in req.clips)
                and (not req.clips or "short" in req.outputs),
                "请选择不同的短视频",
            )
            require(
                len({(files[k][1]["target"], files[k][1]["version"]) for k in selected}) == len(selected),
                "同一素材不能重复选取",
            )
            if req.project:
                require(req.project in self.ws.data["projects"], "项目不存在")
            elif main["owners"]:
                task["project"] = main["owners"][0]
            members = [v for v in members if v is r or any(f["id"] in selected for f in v["files"])]
            require(not any(v["hold"] for v in members), "关联讨论中有暂停提示")
            task.update(
                main=main,
                outputs=req.outputs,
                audio=files[req.audio][1] if req.audio else None,
                script=files[req.script][1] if req.script else None,
                clips=[files[x][1] for x in req.clips],
            )
            if req.project:
                task["project"] = req.project
        task["refs"] = [{k: v[k] for k in ("channel", "thread", "sig")} for v in members]
        if req.op in ("ignore", "seen"):
            task.update(
                state="ignored" if req.op == "ignore" else "done",
                message="已忽略" if req.op == "ignore" else "已核对",
            )
        return task

    async def submit(self, requests):
        allowed = await asyncio.to_thread(channels, self.inbox)
        with self.ws.lock, self.lock:
            require(
                1 <= len(requests) <= 10 and len({x.id for x in requests}) == len(requests),
                "请选择 1 至 10 个不同讨论",
            )
            require(
                len(requests) == 1 or all(x.op in ("post", "ignore") for x in requests),
                "批量处理只支持新帖翻译或忽略",
            )
            changed = self.journal.copy()
            for req in requests:
                old = changed.get(req.id)
                if req.op in ("retry", "restore", "stop"):
                    require(
                        old
                        and old["sig"] == req.sig
                        and all(ref["channel"] in allowed for ref in old["refs"]),
                        "记录已变化或频道不可访问",
                    )
                    if req.op == "restore":
                        require(old["state"] not in RUNNING, "计划未结束")
                        del changed[req.id]
                    elif req.op == "stop":
                        require(
                            old["state"] in ("waiting", "queued", "retry"), "当前步骤已提交，请在项目中取消"
                        )
                        changed[req.id] = dict(
                            old,
                            state="failed",
                            message="已停止后续派发，已启动的任务请在项目中处理",
                            updated=time.time(),
                        )
                    else:
                        require(old["state"] == "failed", "只有失败的计划可重试")
                        changed[req.id] = dict(
                            old, state="queued", message="重新核对", attempt=0, next=0, updated=time.time()
                        )
                else:
                    task = self.make(req)
                    require(all(ref["channel"] in allowed for ref in task["refs"]), "频道不可访问")
                    if task["state"] == "queued":
                        for other in changed.values():
                            if other["state"] not in RUNNING:
                                continue
                            require(
                                not any(ref in other["refs"] for ref in task["refs"]),
                                "同一讨论已在另一计划中",
                            )
                    changed[req.id] = task
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.path, changed, indent=None)
            self.journal = changed

    def validate(self, task, live):
        allowed = channels(self.inbox)
        for ref in task["refs"]:
            c, t = ref["channel"], ref["thread"]
            require(c in allowed, "频道不可访问")
            messages = (
                self.inbox.replies(c, t)["messages"]
                if live
                else [self.inbox.normalize_message(c, m) for m in self.inbox.db.thread(c, t)]
            )
            require(messages and signature(messages) == ref["sig"], "原帖内容已变，请刷新收件箱重新确认")
            require(not any(blocked(m) for m in messages), "讨论中有暂停或取消提示")

    async def tick(self, handlers):
        # At most one dispatch per cycle. Previously queued media work is tracked by Workspace.
        for key in list(self.journal):
            task = self.journal.get(key)
            if (
                not task
                or task["state"] not in ("retry", "queued", "waiting")
                or task.get("next", 0) > time.time()
            ):
                continue
            was_waiting = task["state"] == "waiting"
            self.mark(task, "running", "正在核对来源")
            try:
                await asyncio.to_thread(self.validate, task, not was_waiting)
                result = await handlers[task["op"]](task)
                state, message = result
                self.mark(task, state, message, next=time.time() + 12 if state == "waiting" else 0, attempt=0)
            except Exception as exc:
                transient = isinstance(exc, (TimeoutError, ConnectionError)) or getattr(
                    exc, "status_code", None
                ) in (429, 502, 503, 504)
                if transient and not task.get("submitting") and task["attempt"] < 2:
                    n = task["attempt"] + 1
                    self.mark(
                        task, "retry", f"连接暂时不可用，{n} 分钟后重试", attempt=n, next=time.time() + 60 * n
                    )
                else:
                    msg = (
                        str(exc)[:140]
                        if isinstance(exc, ValueError)
                        else "处理未完成，请核对原帖与已有任务后重试"
                    )
                    self.mark(task, "failed", msg, submitting=False)
                    log.warning("Leaf inbox %s failed: %s", task["op"], type(exc).__name__)
            if task["state"] != "waiting" or not was_waiting:
                break

    def attach(self, task, f, mode, project=""):
        return self.ws.request(
            Request(
                op=mode,
                channel=f["channel"],
                thread=f["thread"],
                target=f["target"],
                version=f["version"],
                project=project,
            )
        )

    def media_step(self, task):
        if not task.get("assets"):
            pid = task.get("project", "")
            if pid:
                with self.ws.lock:
                    require(not self.ws.data["projects"][pid]["hold"], "关联项目已暂停")
            selected = {}
            for key in ("main", "script", "audio"):
                f = task.get(key)
                if not f:
                    continue
                mode = "link" if pid else "collect"
                # Material already attached to the requested project needs no download.
                if not pid or pid not in f["owners"]:
                    result = self.attach(task, f, mode, pid)
                    pid = result["project"]
                    task["project"] = pid
                    self.save()
                with self.ws.lock:
                    p = self.ws.data["projects"][pid]
                    selected[key] = next(
                        x
                        for x in p["assets"]
                        if self.ws.data["assets"][x]["target"] == f["target"]
                        and self.ws.data["assets"][x]["version"] == f["version"]
                    )
            task["assets"] = selected
            self.save()
        pid = task["project"]
        with self.ws.lock:
            p = self.ws.data["projects"][pid]
            require(not p["hold"] and not p["correction"], "项目已暂停或有更正，请核对")
            if p["attention"]:
                return "waiting", "请在项目里核对原帖更新"
            aids = task["assets"]
            dependencies = [j for j in p["jobs"] if j["action"] == "fetch" and j["asset"] in aids.values()]
            for j in dependencies:
                require(j["state"] not in ("failed", "cancelled"), "素材取回失败，请在项目中重试")
                if j["state"] != "done":
                    return "waiting", "取回素材并校时"
            if task.get("job"):
                jp = self.ws.data["projects"][task["job_project"]]
                job = next(j for j in jp["jobs"] if j["id"] == task["job"])
                require(not job.get("stale"), "制作依据已变化，请核对版本")
                require(
                    job["state"] not in ("failed", "cancelled"), "制作中断，请先在项目中重试或取消后续计划"
                )
                if job["state"] != "done":
                    return "waiting", "等待 Agent 确认" if job["state"] == "waiting" else job[
                        "stage"
                    ] or "制作中"
                task.setdefault("finished", []).append(task["step"])
                task.pop("job")
                self.save()
            if not p["rows"]:
                require("transcript" not in task.get("finished", []), "没有可校对的主稿")
                return self.start(task, pid, aids["main"], "transcript", "transcript")
            if not p["reviewed"]:
                return "waiting", "等待确认双语稿"
            if task.get("review_rev") is not None:
                require(task["review_rev"] == p["rev"], "主稿版本变化，请重新确认制作计划")
            task["review_rev"] = p["rev"]
            finished = task.get("finished", [])
            for action in ("subtitle", "podcast", "short"):
                if action not in task["outputs"]:
                    continue
                if action == "short" and task["clips"]:
                    continue
                if action not in finished:
                    aid = aids.get("audio", aids["main"]) if action == "podcast" else aids["main"]
                    if aid != p["clock"] and p["alignment"].get(aid, {}).get("offset") is None:
                        return "waiting", "请在项目中核对素材时间差"
                    return self.start(task, pid, aid, action, action)
        for f in task["clips"]:
            if f["id"] in finished:
                continue
            child = self.attach(task, f, "collect")["project"]
            with self.ws.lock:
                clip = self.ws.data["projects"][child]
                require(not clip["hold"] and not clip["correction"], "短视频项目需核对")
                aid = next(
                    a
                    for a in clip["assets"]
                    if self.ws.data["assets"][a]["target"] == f["target"]
                    and self.ws.data["assets"][a]["version"] == f["version"]
                )
                task.setdefault("clip_projects", {})[f["id"]] = child
                return self.start(task, child, aid, "short", f["id"])
        return "done", "已完成，打开项目审核"

    def start(self, task, pid, aid, action, step):
        result = self.ws.request(Request(op="start", project=pid, asset=aid, action=action, harness="codex"))
        require(result["project"] == pid, "该素材已在另一项目制作，请核对")
        task.update(job=result["job"], job_project=pid, step=step)
        self.save()
        return "waiting", {
            "transcript": "生成双语稿",
            "subtitle": "制作双语视频",
            "podcast": "制作中文播客",
            "short": "制作短视频",
        }[action]
