"""Continuously prepare copyable text. No approval or publication on the worker paths."""
import asyncio
import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from src.services import repost_queue, review_source, review_translation, slack_backfill
from src.services.review import Desk, Conflict
from src.settings import settings
from . import leaf, leaf_intake, post_drafts
from .slack_inbox import get_slack_ai, get_slack_inbox, read_slack_settings
from .substack import get_substack_client

router = APIRouter(prefix="/review")
log = logging.getLogger(__name__)


class Change(BaseModel):
    op: Literal["edit", "copy", "reopen", "resolve", "retry", "ignore", "adopt", "restore"]
    version: str = Field(min_length=1, max_length=40)
    title: str | None = Field(None, max_length=500)
    body: str | None = Field(None, max_length=500000)


def _guard(c, t):
    if post_drafts.slack_run_in_progress(c, t):
        raise Conflict("正在从讨论更新原稿，请稍后再试")
    return f"{c}:{t}" in repost_queue.load_skips(post_drafts._skips_path())


@lru_cache(maxsize=1)
def _desk(owner):
    ws = leaf.workspace()
    return Desk(ws.root / "review" / owner, get_slack_inbox(), post_drafts.get_draft_store(), ws, _guard)


def _current():
    desk = _desk(leaf_intake.actor())
    return desk, {c["id"]: c["name"] for c in desk.inbox.conversations()}


def _connected():
    return Path(settings.slack_credentials_file).is_file() and get_slack_inbox().store.load() is not None


@router.get("")
def board(response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not _connected():
        return dict(items=[], enabled=False, sync=dict(conversations=0, history_complete=0, threads=0,
                    threads_complete=0, gaps=0, last_sync=0, retry_after=0, error=""))
    try:
        desk, allowed = _current()
        return dict(items=desk.items(allowed), enabled=True, sync=slack_backfill.summary(desk.inbox))
    except Exception as exc:
        raise HTTPException(503, "无法读取 Slack，请检查连接和账号") from exc


def _item(key, change=None):
    try:
        desk, allowed = _current()
        return desk.detail(key, allowed, change)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "未找到可见的译稿") from exc
    except Exception as exc:
        raise HTTPException(503, "无法核对最新来源，请稍后再试") from exc


@router.get("/{key}")
def item(key: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return _item(key)


@router.post("/{key}")
def update(key: str, change: Change):
    return _item(key, change.model_dump(exclude_none=True))


def _scan(desk, allowed):
    options = read_slack_settings()
    desk.scan(allowed, discover=options["auto_translate_mentions"],
              skipped=repost_queue.load_skips(post_drafts._skips_path()),
              busy=post_drafts.slack_run_in_progress, repost=options["repost_channels"])
    desk.retry_due(allowed)


async def _extract(messages, previous):
    return await review_source.extract(messages, previous, get_slack_ai(), get_substack_client())


async def _work(desk, key, allowed):
    try:
        await desk.process(key, allowed, _extract, review_translation.produce)
    except Exception as exc:
        log.warning("Review task unavailable (%s)", type(exc).__name__)


async def worker():
    running = {}
    next_scan = 0
    try:
        while True:
            try:
                if _connected():
                    desk, allowed = await asyncio.to_thread(_current)
                    if time.monotonic() >= next_scan:
                        await asyncio.to_thread(_scan, desk, allowed)
                        next_scan = time.monotonic() + 30
                    running = {key: task for key, task in running.items() if not task.done()}
                    for key in desk.pending(allowed):
                        if len(running) >= 2:
                            break
                        if key not in running:
                            running[key] = asyncio.create_task(_work(desk, key, allowed))
            except Exception as exc:
                log.warning("Review queue unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(5 if running else 12)
    finally:
        for task in running.values():
            task.cancel()
        await asyncio.gather(*running.values(), return_exceptions=True)


async def history():
    while True:
        delay = 30
        try:
            if _connected():
                result = await asyncio.to_thread(slack_backfill.run_once, get_slack_inbox())
                delay = max(1, result["retry_after"])
        except Exception as exc:
            log.warning("History queue unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(delay)
