"""Authenticated Leaf workspace, mounted alongside the Slack inbox."""

import asyncio
import logging
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from src.settings import settings
from src.services.leaf import Workspace, Request
from src.services.slack_inbox import SlackInboxError
from .slack_inbox import get_slack_inbox
from .automation import get_skill_runner
from .post_drafts import get_draft_store
from ..dependencies import ProjectManagerDep
from src.services.leaf_delivery import Handoff, transition
from src.services.post_drafts import DraftError
from src.services.translation_run_registry import translation_run_registry

router = APIRouter(prefix="/leaf")
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def workspace():
    return Workspace(
        Path(settings.slack_cache_dir).parent / "leaf",
        get_slack_inbox(),
        get_skill_runner(),
        cache=Path(settings.slack_cache_dir),
    )


async def loop(method, interval):
    while True:
        try:
            await asyncio.to_thread(getattr(workspace(), method))
            if method == "sync":
                recent = await asyncio.to_thread(get_draft_store().list, source="slack", limit=60)
                await asyncio.to_thread(workspace().watch_drafts, recent)
        except Exception as exc:
            log.warning("Leaf %s unavailable: %s", method, type(exc).__name__)
        await asyncio.sleep(interval)


@router.get("")
def snapshot():
    board = workspace().snapshot()
    board["translations"] = {r.project_id: r.current_step or "翻译中"
                             for r in translation_run_registry.list_active_runs()}
    return board


@router.get("/incoming")
def incoming(picker: bool = False):
    try:
        return {"items": workspace().sources["slack"].incoming(picker=picker)}
    except SlackInboxError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


@router.get("/sources/slack/{channel}/{thread}")
def choices(channel: str, thread: str):
    try:
        items, _ = workspace().sources["slack"].list(channel, thread)
        return {"items": items}
    except SlackInboxError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


@router.post("/delivery")
def handoff(body: Handoff, pm: ProjectManagerDep):
    try:
        return transition(workspace(), body, pm, get_draft_store())
    except DraftError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, "稿件不存在，请刷新清单") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("")
def action(body: Request):
    try:
        return workspace().request(body)
    except SlackInboxError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


def serve(path, inline=False):
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise HTTPException(404, "文件不存在")
    mime = {
        ".mp3": "audio/mpeg",
        ".mp4": "video/mp4",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".webm": "video/webm",
        ".ogg": "audio/ogg",
        ".mov": "video/quicktime",
        ".aac": "audio/aac",
        ".flac": "audio/flac",
    }.get(path.suffix)
    return FileResponse(
        path,
        media_type=mime or "application/octet-stream",
        filename=path.name,
        content_disposition_type="inline" if inline and mime else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.get("/assets/{aid}")
def original(aid: str):
    w = workspace()
    a = w.data["assets"].get(aid)
    if not a or a["state"] != "ready":
        raise HTTPException(404, "请先取回素材")
    return serve(w.asset_path(a), True)


@router.get("/exports/{pid}/{jid}/{name}")
def output(pid: str, jid: str, name: str, preview: bool = False):
    w = workspace()
    jobs = w.data["projects"].get(pid, {}).get("jobs", [])
    j = next((j for j in jobs if j["id"] == jid), None)
    if not j or (name not in j["files"] and name != j.get("sample")):
        raise HTTPException(404, "成品尚未验证")
    return serve(w.root / "exports" / jid / name, preview)
