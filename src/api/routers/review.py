"""Continuously prepare copyable text. No approval or publication on the worker paths."""
import asyncio
import logging
import time
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from src.services import repost_queue, review_editor, review_proof, review_source, review_translation, slack_backfill
from src.services.review import Desk, Conflict
from src.services import review_delivery, review_followups, review_preparation
from src.services import monthly_agent, monthly_import, social_archive, social_editor, social_feed, social_reports
from src.settings import settings
from . import leaf, leaf_intake, post_drafts, publications
from .slack_inbox import get_slack_ai, get_slack_inbox, read_slack_settings
from .substack import get_substack_client

router = APIRouter(prefix="/review")
log = logging.getLogger(__name__)
_wake = asyncio.Event()
_monthly_wake = asyncio.Event()
_desk_init = Lock()


class Change(BaseModel):
    op: Literal["edit", "copy", "reopen", "resolve", "retry", "ignore", "adopt", "restore",
                "rewrite", "dismiss_revision", "accept_revision", "undo_revision", "retry_proof", "undo_proof"]
    version: str = Field(min_length=1, max_length=40)
    title: str | None = Field(None, max_length=500)
    body: str | None = Field(None, max_length=500000)
    instruction: str | None = Field(None, max_length=600)


def _guard(c, t):
    if post_drafts.slack_run_in_progress(c, t):
        raise Conflict("正在从讨论更新原稿，请稍后再试")
    return f"{c}:{t}" in repost_queue.load_skips(post_drafts._skips_path())


@lru_cache(maxsize=1)
def _desk(owner):
    ws = leaf.workspace()
    return Desk(ws.root / "review" / owner, get_slack_inbox(), post_drafts.get_draft_store(), ws, _guard,
                automatic_proof=True, complete_only=True)


def _current():
    owner = leaf_intake.actor()
    # Concurrent lru_cache misses can each return a different mutable Desk.
    # Serialize the lookup, keeping Slack I/O and worker operations outside.
    with _desk_init:
        desk = _desk(owner)
    return desk, {c["id"]: c["name"] for c in desk.inbox.conversations()}


def _connected():
    return Path(settings.slack_credentials_file).is_file() and get_slack_inbox().store.load() is not None


def cached_desk():
    """Local article lookups must never trigger a conversation scan or auth call."""
    if not _connected():
        return None
    info = get_slack_inbox().cached_auth()
    if not info or not info.get("user_id"):
        return None
    with _desk_init:
        return _desk(leaf_intake.owner_key(info))


@router.get("")
def board(response: Response):
    response.headers["Cache-Control"] = "no-store"
    q = publications.queue()
    def workspace(articles, desk=None, allowed=None, items=(), monthly=None):
        from .wechat_articles import history, layouts

        result = dict(owner="local", posts={}, articles=[], supplements=[], usage={})
        try:
            if desk is not None:
                result.update(review_delivery.workspace(desk, allowed))
            result["articles"] = history(q, articles, desk=desk)
            if desk is not None:
                keys = _visible(items, articles, result["articles"], monthly)
                result["usage"] = review_delivery.usage(desk, keys)
            result["layouts"] = layouts([*articles, *result["articles"]], result.get("headings", {}))
            for row in result["articles"]:
                row.pop("archiveLayout", None)
        except Exception as exc:
            log.warning("Workbench details deferred (%s)", type(exc).__name__)
            result["unavailable"] = True
        return result

    def articles_only():
        articles = q.present([])
        return dict(items=[], enabled=False, workspace=workspace(articles), **({"followups": articles} if articles else {}),
                    sync=dict(conversations=0, history_complete=0, threads=0,
                              threads_complete=0, gaps=0, last_sync=0, retry_after=0, error=""))
    if not _connected():
        return articles_only()
    try:
        desk, allowed = _current()
        followups = q.present(review_preparation.present(desk, allowed))
        items, month = desk.items(allowed), monthly_agent.summary(desk, allowed)
        return dict(items=items, enabled=True, sync=slack_backfill.summary(desk.inbox),
                    monthly=month, followups=followups, workspace=workspace(followups, desk, allowed, items, month))
    except Exception as exc:
        if q.items():
            return articles_only()
        raise HTTPException(503, "无法读取 Slack，请检查连接和账号") from exc


def _visible(items, followups, history, monthly):
    keys = {x["id"] for rows in (items, followups, history) for x in rows}
    if monthly:
        keys.add("month-" + monthly["period"])
    return keys


class TakeStep(BaseModel):
    model_config = {"strict": True, "extra": "forbid"}
    owner: str = Field(pattern=r"^[a-f0-9]{24}$")
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    platform: Literal["xhs", "wechat", "other", "slack"]
    step: Literal["media", "title", "body", "reply", "published", "later", "view"]
    stamp: str = Field(pattern=r"^[a-zA-Z0-9_./:-]{0,256}$")


@router.post("/usage")
def save_step(change: TakeStep):
    from .wechat_articles import history

    try:
        desk, allowed = _current()
        rows = desk.items(allowed)
        if any(r["id"] == change.key for r in rows):
            keys = {change.key}
        else:
            queue = publications.queue()
            tasks = queue.present(review_preparation.present(desk, allowed))
            archive = history(queue, tasks, desk=desk) if change.key.startswith(("library-", "archive-")) else []
            keys = _visible([], tasks, archive, monthly_agent.summary(desk, allowed))
        return review_delivery.record(desk, keys, **change.model_dump())
    except KeyError as exc:
        raise HTTPException(404, "任务已移出工作台，请刷新列表") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


class FollowupChange(BaseModel):
    model_config = {"strict": True, "extra": "forbid"}
    done: bool
    version: str = Field(min_length=1, max_length=40)


@router.get("/followups/{key}/result/{output}")
def prepared_result(key: str, output: str, response: Response):
    from .review_producers import read_result
    from .wechat_articles import review_text

    response.headers["Cache-Control"] = "no-store"
    try:
        if key.startswith("archive-"):
            return review_text(key, key, output)
        if key.startswith("library-"):
            from .wechat_articles import history
            row = next((r for r in history(publications.queue(), []) if r["id"] == key), None)
            if not row:
                raise KeyError(key)
            return review_text(row["production"][0]["project"], key, output)
        if key.startswith("sa-"):
            _, item = publications.queue().ready(key, output)
            return review_text(item["project"], key, output)
        desk, allowed = _current()
        work, job = review_preparation.resolve(desk, allowed, key, output)
        if work.kind == "article":
            return review_text(job["project"], key, output)
        return read_result(desk, work, job)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, "未找到可见成品") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/followups/{key}/source")
def followup_source(key: str, version: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        desk, allowed = _current()
        return review_followups.source(desk, allowed, key, version)
    except KeyError as exc:
        raise HTTPException(404, "跟进事项已变更或不可见") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/followups/{key}")
def mark_followup(key: str, change: FollowupChange):
    try:
        if key.startswith("sa-"):
            return publications.queue().mark(key, change.version, change.done)
        desk, allowed = _current()
        return review_followups.mark(desk, allowed, key, change.version, change.done)
    except KeyError as exc:
        raise HTTPException(404, "跟进事项已变更或不可见") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


class MonthlySave(BaseModel):
    model_config = {"strict": True}
    period: str = Field(pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$")
    version: str = Field(min_length=1, max_length=40)
    changes: dict[str, str | int | None] = Field(max_length=32, strict=True)


class MonthlyInput(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$")
    version: str = Field(min_length=1, max_length=40)
    text: str = Field(default="", max_length=12000)
    images: list[str] = Field(default_factory=list, max_length=4)


def _report(period=None, change=None):
    if not _connected():
        raise HTTPException(404, "请先连接 Slack")
    try:
        desk, allowed = _current()
        if change is None:
            return monthly_agent.view(desk, allowed, period)
        return monthly_agent.save(desk, allowed, change.period, change.version, change.changes)
    except KeyError as exc:
        raise HTTPException(404, "当前账号没有可见的月报") from exc
    except monthly_agent.Stale as exc:
        raise HTTPException(409, "数据已更新，请刷新月报再保存") from exc
    except ValueError as exc:
        raise HTTPException(422, "请检查标题和数量，只填写实际数值") from exc


@router.get("/monthly/report")
def report(response: Response, period: str | None = None):
    response.headers["Cache-Control"] = "no-store"
    return _report(period)


@router.post("/monthly/report")
async def save_report(change: MonthlySave, response: Response):
    response.headers["Cache-Control"] = "no-store"
    item = await asyncio.to_thread(_report, None, change)
    if item["status"] == "ready":
        _monthly_wake.set()
    return item


class MonthlyBook(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$")
    version: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=170)
    payload: str = Field(min_length=1, max_length=2666672)


@router.post("/monthly/import")
async def import_report(data: MonthlyBook, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not _connected():
        raise HTTPException(404, "请先连接 Slack")
    try:
        desk, allowed = await asyncio.to_thread(_current)
        item = await asyncio.to_thread(
            monthly_agent.import_book, desk, allowed, data.period, data.version, data.name, data.payload
        )
    except KeyError as exc:
        raise HTTPException(404, "当前账号没有可见的月报") from exc
    except monthly_agent.Stale as exc:
        raise HTTPException(409, "数据已更新，请刷新月报再导入") from exc
    except ValueError as exc:
        raise HTTPException(422, "请核对平台名、月份和列名，使用本月或上月的 CSV 或 XLSX 明细") from exc
    _monthly_wake.set()
    return item


@router.post("/monthly/preview")
async def preview_report(data: MonthlyInput, response: Response):
    response.headers["Cache-Control"] = "no-store"
    item = await asyncio.to_thread(_report, data.period)
    if data.version != item["version"] or item["status"] == "sent":
        raise HTTPException(409, "月报已更新，请刷新后重试")
    try:
        return await monthly_import.extract(data.period, data.text, data.images)
    except ValueError as exc:
        raise HTTPException(422, "未识别到本月的准确数据，请检查平台、月份和指标") from exc
    except Exception as exc:
        raise HTTPException(503, "暂时无法识别，可重试或直接填写数据") from exc


async def monthly():
    while True:
        _monthly_wake.clear()
        try:
            if _connected():
                desk, allowed = await asyncio.to_thread(_current)
                await monthly_agent.run(desk, allowed)
        except Exception as exc:
            log.warning("Monthly report unavailable (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(_monthly_wake.wait(), timeout=180)
        except asyncio.TimeoutError:
            pass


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


@router.get("/{key}/images")
def download_images(key: str, version: str):
    from src.services.review_materials import image_bundle

    row = _item(key)
    if row["version"] != version or row.get("blocked"):
        raise HTTPException(409, "原稿已更新，请重新打开")
    desk, _ = _current()
    try:
        data = image_bundle(desk.inbox, row["materials"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    latest = _item(key)
    if latest["version"] != version or latest.get("blocked") or latest["materials"] != row["materials"]:
        raise HTTPException(409, "素材已更新，请重新打开")
    return Response(data, media_type="application/zip", headers={
        "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="images.zip"',
    })


def _current_pack(key, version, sha, fid=None):
    row = _item(key)
    pack = (row.get("delivery") or {}).get("pack") or {}
    asset = (pack.get("cuts") or {}).get(fid) if fid is not None else pack
    if (row["version"] != version or row.get("blocked") or not row.get("historyOnly")
            or row.get("state") not in ("ready", "done") or not asset or asset.get("sha") != sha):
        raise HTTPException(409, "原稿或素材已更新，请重新审核")
    return asset


@router.get("/{key}/pack")
def download_pack(key: str, version: str, sha: str):
    desk, _ = _current()
    _current_pack(key, version, sha)
    try:
        data = review_delivery.pack_bytes(desk, sha)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "文件已变动，请刷新后重试") from exc
    _current_pack(key, version, sha)
    if _current()[0].path != desk.path:
        raise HTTPException(409, "工作台账号已切换，请刷新后重试")
    return Response(data, media_type="application/zip", headers={
        "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="materials.zip"',
    })


@router.get("/{key}/pack/pictures/{position}")
def download_picture(key: str, position: int, version: str, sha: str):
    desk, _ = _current()
    pack = _current_pack(key, version, sha)
    try:
        data, mime = review_delivery.pack_picture(desk, pack, position)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "配图已变动，请刷新后重试") from exc
    if _current()[0].path != desk.path or _current_pack(key, version, sha) != pack:
        raise HTTPException(409, "工作台或配图已更新，请刷新后重试")
    return Response(data, media_type=mime, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get("/{key}/clips/{fid}")
def download_clip(key: str, fid: str, version: str, sha: str, download: bool = False):
    desk, _ = _current()
    clip = _current_pack(key, version, sha, fid)
    try:
        path = review_delivery.clip_path(desk, sha, clip.get("size"))
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "成片已变动，请刷新后重试") from exc
    if _current()[0].path != desk.path or _current_pack(key, version, sha, fid) != clip:
        raise HTTPException(409, "工作台或成片已更新，请刷新后重试")
    return FileResponse(path, media_type="video/mp4", filename=Path(clip["name"]).name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/{key}")
async def update(key: str, change: Change):
    result = await asyncio.to_thread(_item, key, change.model_dump(exclude_none=True))
    _wake.set()
    return result


def _scan(desk, allowed):
    options = read_slack_settings()
    desk.scan(allowed, discover=options["auto_translate_mentions"],
              skipped=repost_queue.load_skips(post_drafts._skips_path()),
              busy=post_drafts.slack_run_in_progress, repost=options["repost_channels"], select_social=True,
              proactive=options["auto_translate_repost"])
    desk.retry_due(allowed)


async def _extract(messages, previous):
    return await review_source.extract(messages, previous, get_slack_ai(), get_substack_client())


async def _work(desk, key, allowed, lane="translation"):
    try:
        if lane == "translation":
            await desk.process(key, allowed, _extract, review_translation.produce)
            return True
        elif lane == "proof":
            await desk.proof_pass(key, allowed, review_proof.proofread)
        else:
            await desk.edit_pass(key, allowed, review_editor.rewrite, rewrite=True)
    except Exception as exc:
        log.warning("Review task unavailable (%s)", type(exc).__name__)


async def _select_social(desk, allowed, on_ready=None):
    if desk.complete_only:
        return 0
    path = desk.path / "social"
    rules = await asyncio.to_thread(social_feed.read, path / "policy.json")
    profiles = await asyncio.to_thread(social_feed.read, path / "editor.json")
    for c in desk.social_channels:
        for referral in profiles.get(c, {}).get("channels", []):
            if referral in desk.referrals:
                rules[referral] = rules.get(c, {})
    auth = await asyncio.to_thread(desk.inbox.auth)
    channels = (desk.social_channels | desk.referrals).intersection(allowed)
    completed = await social_editor.poll(desk.inbox.db, channels, path, auth["user_id"], rules, on_ready=on_ready)
    updated = await asyncio.to_thread(social_reports.refresh, desk.inbox, path, allowed, auth["user_id"])
    if updated:
        return True
    return completed + await social_archive.poll(desk)


async def worker():
    running = {}
    next_scan = 0
    selection = None
    pending_selection = False
    subscribed = None
    loop = asyncio.get_running_loop()

    def rescan():
        nonlocal next_scan
        next_scan = 0
        _wake.set()

    def notify():
        # Slack writes are committed from several worker threads.
        if not loop.is_closed():
            loop.call_soon_threadsafe(rescan)

    def completed(task):
        if not task.cancelled() and task.exception() is None and task.result():
            _wake.set()

    try:
        while True:
            _wake.clear()
            try:
                if _connected():
                    desk, allowed = await asyncio.to_thread(_current)
                    if selection is not None and selection.done():
                        done, selection = selection, None
                        if done.result():
                            next_scan = 0
                    if time.monotonic() >= next_scan:
                        # Do not lose an invalidation arriving during a scan.
                        next_scan = time.monotonic() + 30
                        await asyncio.to_thread(_scan, desk, allowed)
                        if subscribed is not None and subscribed is not desk.inbox.db:
                            subscribed.watch_social((), None)
                        subscribed = desk.inbox.db
                        subscribed.watch_social(desk.social_channels | desk.referrals, notify)
                        pending_selection = bool(desk.social_channels) and not desk.complete_only
                    if pending_selection and selection is None:
                        pending_selection = False
                        selection = asyncio.create_task(_select_social(desk, allowed, rescan))
                        selection.add_done_callback(lambda _: _wake.set())
                    queues = {"rewrite": desk.editor_queue(allowed, rewrite=True),
                              "translation": desk.pending(allowed),
                              "proof": await asyncio.to_thread(desk.proof_queue, allowed)}
                    running = {k: task for k, task in running.items() if not task.done()}
                    for (lane, key), task in running.items():
                        if lane != "translation" and key not in queues[lane]:
                            task.cancel()
                    # Interactive edits never wait behind background proofreading.
                    for lane, keys in queues.items():
                        slots = {"proof": 3, "translation": 2, "rewrite": 1}[lane] - sum(l == lane for l, _ in running)
                        for key in keys:
                            if slots <= 0:
                                break
                            if not any(k == key for _, k in running):
                                running[lane, key] = asyncio.create_task(_work(desk, key, allowed, lane))
                                if lane == "translation":
                                    running[lane, key].add_done_callback(completed)
                                slots -= 1
            except Exception as exc:
                log.warning("Review queue unavailable (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(_wake.wait(), 5 if running else 12)
            except asyncio.TimeoutError:
                pass
    finally:
        if subscribed is not None:
            subscribed.watch_social((), None)
        if selection is not None:
            selection.cancel()
            await asyncio.gather(selection, return_exceptions=True)
        for task in running.values():
            task.cancel()
        await asyncio.gather(*running.values(), return_exceptions=True)


async def prepare_followups():
    from .review_producers import process

    while True:
        try:
            if _connected():
                desk, allowed = await asyncio.to_thread(_current)
                await review_preparation.prepare(desk, allowed, process)
        except Exception as exc:
            log.warning("Slack preparation unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(12)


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
