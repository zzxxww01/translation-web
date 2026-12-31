"""SemiAnalysis discovery and delivery. Reuse the article importer and the persistent Agent poller."""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from src.api.dependencies import get_project_manager
from src.services import article_figures, article_sent, article_variants, longform_repair
from src.services.agent_translate import SKILL, find_outputs
from src.services.semianalysis import MODEL, Queue, digest, slug_of
from src.settings import settings
from . import automation
from .substack import get_substack_client, get_substack_library, import_substack_article

log = logging.getLogger(__name__)
SYNC_SECONDS = 300


def queue():
    return Queue(Path(settings.substack_library_file).with_name("semianalysis_queue.json"))


def observe(q, library):
    q.discover(library.posts())


def sync(q, library):
    # Existing history is the initial baseline. Never backfill the library on a fresh install.
    if not library.count():
        library.ensure_synced()
    observe(q, library)
    library.sync()
    observe(q, library)
    if library.pending_digests():
        library.start_digest_worker()


def slack_match(url):
    slug = slug_of(url)
    if not slug:
        return None
    q = queue()
    if not q.path.exists():
        return None
    if not q.owns(url):
        # Slack can receive the permalink before either the UI or the periodic scan.
        observe(q, get_substack_library())
        if not q.owns(url) and not q.known(slug):
            q.request(slug, url)
    return q.items().get(slug)


async def launch(q, slug, item):
    pm = get_project_manager()
    async with automation._translate_lock:
        pid = item.get("project")
        if not pid:
            project, _ = await import_substack_article(pm, get_substack_client(), item["url"])
            pid = project.id
            q.update(slug, project=pid)
        if await asyncio.to_thread(article_sent.read, pm, pid):
            q.update(slug, hidden=True, state="sent")
            return
        result = await automation._start_agent(pm, pid, item["title"], "codex", article_token=digest(slug)[:16])
        rid = result.get("run_id")
        if not rid and result.get("variant_id"):
            # Never replace an existing, possibly edited, translation.
            q.update(slug, state="attention", message="已有 Codex 译本，请查看项目")
            return
        if not rid:
            raise RuntimeError("Could not start Codex")
        q.update(slug, run=rid, state="running", message="Codex 翻译与润色中", failures=0)


def check(q, slug, item):
    pm = get_project_manager()
    client = automation.get_skill_runner()
    store = automation.get_agent_store()
    pid, rid = item["project"], item["run"]
    record = store.get(pid).get("codex", {})
    if record.get("run_id") != rid:
        q.update(slug, state="attention", message="项目中的 Codex 任务已变更")
        return
    run = client.run(rid)
    if (run.get("harness") != "codex" or run.get("skill") != SKILL or run.get("model") != MODEL
            or run.get("actual_model") not in (None, "", MODEL)):
        q.update(slug, state="attention", message="实际模型与指定模型不符")
        return
    status = run.get("status")
    if status in ("running", "queued") or run.get("busy"):
        q.update(slug, state="running", failures=0,
                 message="等待 Codex 空位" if status == "queued" else "Codex 翻译与润色中")
        return
    outputs = find_outputs(client.files(rid), final_only=True) if status == "idle" and run.get("result_ok") else None
    stopped_short = status == "idle" and run.get("result_ok") and record.get("article_token") and not outputs
    if run.get("awaiting_reply") or status in ("waiting", "error") or stopped_short:
        # Resume only our own job and only once per stop. Never answer a general user question.
        stamp = run.get("updated_at")
        if item.get("continued") == stamp and stamp:
            return
        if (not stamp or run.get("detached_questions") or run.get("auto_reply_at")
                or item.get("resumes", 0) >= 2 or not record.get("article_token")):
            q.update(slug, state="attention", message="制作暂停，请查看项目")
            return
        if status == "error" and time.time() < stamp + 120:
            return
        client.resume_article(rid)
        store.update(pid, "codex", status="running", error=None, stalled_at=None)
        q.update(slug, continued=stamp, resumes=item.get("resumes", 0) + 1,
                 state="running", message="正在续译")
        return
    if record.get("status") == "failed":
        q.update(slug, state="attention", message="译本导入异常，请查看项目")
        return
    if record.get("status") != "done":
        q.update(slug, state="running", message="核对原文与译稿")
        return
    variant = record["variant_id"]
    receipt = article_variants.read_import_record(pm, variant) or {}
    if (not run.get("result_ok") or run.get("actual_model") != MODEL
            or receipt.get("run_id") != rid or receipt.get("model") != MODEL):
        q.update(slug, state="attention", message="译本校验未通过")
        return
    if article_sent.read(pm, pid):
        q.update(slug, state="sent", hidden=True)
        return
    progress = longform_repair.advance(pm, pid, variant, client)
    if progress == "running":
        q.update(slug, state="running", message="Codex 6.3 Astra 正在补译和润色")
        return
    if progress in ("attention", "protected", "paused"):
        why = {"protected": "缺译位置有人工修改，已保留原稿", "paused": "主译本已切换或翻译已暂停",
               "attention": "自动补译未通过校验，请查看项目"}
        q.update(slug, state="attention", message=why[progress])
        return
    summary = pm.get_translation_summary(variant)
    total = summary.total_paragraphs
    if not total or summary.translated_paragraphs != total:
        q.update(slug, state="attention", message=f"译本对齐缺少 {total - summary.translated_paragraphs} 段")
        return
    if not outputs:
        q.update(slug, state="attention", message="未找到完整的中英文终稿")
        return
    # Use the polished Markdown itself. The paragraph editor can omit nested images and tables.
    text = client.read(rid, outputs["zh"]).replace("\r\n", "\n")
    try:
        text, count = longform_repair.patched_markdown(pm, variant, rid, text)
    except ValueError:
        q.update(slug, state="attention", message="补译后图文校验未通过，已保留原文和译稿")
        return
    text = article_figures.restore(pm._project_dir(pid) / "source.html", text)
    q.finish(slug, text, variant, total, repair_count=count)


async def process(q):
    for slug, item in q.items().items():
        if (item["state"] in {"sent", "ready"} or item.get("done")
                or item.get("after", 0) > time.time()):
            continue
        if item["state"] == "attention" and not item.get("run") and not item.get("failures"):
            continue
        try:
            if item.get("run"):
                await asyncio.to_thread(check, q, slug, item)
            else:
                await launch(q, slug, item)
        except Exception as exc:
            attempts = item.get("failures", 0) + 1
            auth = getattr(exc, "error_code", "") in {"COOKIE_EXPIRED", "COOKIE_MISSING", "PAYWALLED"}
            message = "需要更新文章订阅权限" if auth else "暂时无法完成，自动重试中"
            q.update(slug, state="attention" if auth or attempts >= 6 else "retry", failures=attempts,
                     message=message,
                     after=time.time() + min(1800, 30 * 2 ** min(6, attempts)))
            log.warning("Publication %s deferred (%s)", slug, type(exc).__name__)


async def loop():
    q = queue()
    library = get_substack_library()
    next_sync = 0
    while True:
        try:
            if time.monotonic() >= next_sync:
                next_sync = time.monotonic() + SYNC_SECONDS
                await asyncio.to_thread(sync, q, library)
            else:
                await asyncio.to_thread(observe, q, library)
        except Exception as exc:
            log.warning("Publication sync deferred (%s)", type(exc).__name__)
        try:
            await process(q)
        except Exception as exc:
            log.warning("Publication queue deferred (%s)", type(exc).__name__)
        await asyncio.sleep(30)
