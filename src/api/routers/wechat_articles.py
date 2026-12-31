"""Automatic article layouts for the review desk and the primary translation editor."""
from __future__ import annotations

import asyncio
import html
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from src.services import article_sent, longform_repair, review_preparation, wechat_editions as editions, wechat_images as pictures
from src.services.review_actions import Conflict, require
from src.services import reading_cards, review_shelf
from src.services.semianalysis import digest, slug_of
from src.services.translation_run_registry import translation_run_registry
from ..dependencies import get_project_manager
from . import automation, publications, review
from .translate_utils import validate_path_component

router = APIRouter()
log = logging.getLogger(__name__)


def root():
    return publications.queue().path.parent / "wechat_ready"


def _project(pm, pid):
    if not validate_path_component(pid):
        raise KeyError(pid)
    summary = pm.get_translation_summary(pid)
    require(not translation_run_registry.get_active_run(pid) and summary.total_paragraphs
            and summary.total_paragraphs == summary.translated_paragraphs)
    base = pm._project_dir(pid)
    stats = [(str(f.relative_to(base)), f.stat().st_mtime_ns, f.stat().st_size) for f in
             [base / "meta.json", *sorted((base / "sections").rglob("*.json"))]]
    return digest([pid, stats]), lambda: pm.project_export_service.export_markdown(pid, preview_only=True)


def _immutable(q, slug, item):
    key = "sa-" + digest(slug)
    revision = item["revision"]
    return digest([key, revision]), lambda: q.result(key, revision)["text"]


def _publication(pm, q, slug, item):
    revision, load = reading_cards.edition(root(), *_immutable(q, slug, item))
    meta = pm._project_dir(item["variant"]) / "meta.json"
    if not meta.exists() or meta.stat().st_mtime_ns < q._file(slug, item["revision"]).stat().st_mtime_ns:
        return revision, load
    title = (pm.get(item["variant"]).title_translation or "").strip()
    if not title or title == item.get("title", "").strip():
        return revision, load

    def with_title():
        # The paragraph editor cannot represent all nested figures in an
        # imported article. Keep the frozen layout when only its title changed.
        text = load().lstrip("\ufeff \n")
        head, sep, body = text.partition("\n")
        escaped = re.sub(r"([\\\[\]!*_\x60])", r"\\\1", html.escape(" ".join(title.splitlines()), quote=False))
        return "# " + escaped + (sep + body if head.startswith("# ") else "\n\n" + text)

    return digest([revision, "title", title]), with_title


def shelf_for_request(desk, pm, work):
    """Only reuse a complete owner-visible layout for this exact article link."""
    slug = slug_of(work.target)
    if not slug or work.version:
        return None
    target = "archive-" + digest(slug)
    mains = list(pm.list_summaries(include_variants=False))
    for row in review_shelf.rows(desk, root(), _layout_info, pm=pm, mains=mains):
        if row["id"] != target:
            continue
        # An editable project created later takes priority over a historical copy.
        if any(not main.variant_of and slug_of(main.original_url or "") == slug
               and main.id != row.get("sentProject") for main in mains):
            return None
        return dict(state="ready", project=target, shelfRevision=row["version"], label=row["note"],
                    archiveKind=row["archiveKind"], sentProject=row.get("sentProject"), message="已有排版，审核长文")
    return None


def _source(project, key="", output=""):
    """Re-resolve membership, project and revision at preview AND at copy time."""
    pm, q = get_project_manager(), publications.queue()
    if key.startswith("archive-"):
        desk, _ = review._current()
        return review_shelf.resolve(desk, project, key, output, pm=pm)
    if key.startswith("library-"):
        require(validate_path_component(project))
        main = pm.get(project)
        require(not main.variant_of and key == "library-" + digest(project)
                and not article_sent.read(pm, project)
                and not any(x.get("project") == project for x in q.items().values()))
        result = _project(pm, main.primary_target or main.id)
        require(output == result[0])
        return result
    if key and not key.startswith("sa-"):
        desk, allowed = review._current()
        work, job = review_preparation.resolve(desk, allowed, key, output)
        require(work.kind == "article" and job["project"] == project)
        if job.get("shelfRevision"):
            current = shelf_for_request(desk, pm, work)
            require(current and current["project"] == project and current["shelfRevision"] == job["shelfRevision"])
            return review_shelf.resolve(desk, project, project, job["shelfRevision"], pm=pm)
        return _project(pm, project)
    for slug, item in q.items().items():
        if item["state"] != "ready" or project not in (item.get("project"), item.get("variant")):
            continue
        if key:
            require(key == "sa-" + digest(slug) and not item.get("done")
                    and not item.get("hidden") and output == item["revision"] and project == item["project"])
        if project == item["project"] and (pm._project_dir(item["project"]) / "meta.json").is_file():
            selected = pm.get(item["project"]).primary_target or item["project"]
            if key:
                require(not article_sent.read(pm, item["project"]))
            if selected != item["variant"]:
                return _project(pm, selected)
        if _body_edited(pm, q, slug, item):
            return _project(pm, item["variant"])
        source = _publication(pm, q, slug, item)
        if key:
            source[1]()  # verify the immutable input still exists and matches its revision
        return source
    require(not key and not output)
    return _project(pm, project)


def review_text(project, key, output):
    """The desk reader and the rich clipboard must follow the same saved article."""
    try:
        revision, load = _source(project, key, output)
        text = load()
        require(text.strip() and _source(project, key, output)[0] == revision)
        return {"text": text, "version": digest([revision, text])}
    except Conflict:
        raise
    except ValueError as exc:
        raise Conflict("译稿暂时不能导出，请打开项目核对") from exc


def _body_edited(pm, q, slug, item):
    # The immutable polished copy retains nested images that the paragraph editor cannot represent.
    # After an edit, both views must use the saved version.
    created = q._file(slug, item["revision"]).stat().st_mtime_ns
    return any(p.stat().st_mtime_ns > created for p in
               (pm._project_dir(item["variant"]) / "sections").rglob("*.json"))


def history(q, followups, *, desk=None):
    """Expose an existing primary edition once. No translation, approval or publication from a GET."""
    pm = get_project_manager()
    covered = {o.get("project") for task in followups for o in task.get("production", [])}
    covered.update(item.get("project") for item in q.items().values())
    mains = list(pm.list_summaries(include_variants=False))
    rows = review_shelf.rows(desk, root(), _layout_info, pm=pm, mains=mains) if desk is not None else []
    for main in mains:
        target = main.primary_target or main.id
        if main.variant_of or main.id in covered or target in covered or article_sent.read(pm, main.id):
            continue
        try:
            revision, _ = _project(pm, target)
            edition = editions.lookup(root(), revision)
            if edition["state"] != "ready":
                continue
            meta = pm.get(target)
            title = meta.title_translation or meta.title
        except (Conflict, ValueError, OSError):
            continue
        output = dict(kind="article", state="ready", key=revision, project=main.id, label="已保存的主译本",
                      message="审核公众号图文", imageCount=edition["total"])
        rows.append(dict(id="library-" + digest(main.id), version=revision, kind="article", state="open",
                         title=title, originalTitle=main.title, draft="", historyOnly=True, direct=False,
                         conversation="文章库", author="SemiAnalysis" if slug_of(main.original_url or "") else "手动导入",
                         postedAt=main.created_at.timestamp(), url=main.original_url or "", resolvedBy="",
                         production=[output], note="历史未确认 · 已有公众号排版"))
    return sorted(rows, key=lambda item: -item["postedAt"])


def _layout_info(edition, suggestion=None):
    """Track headline and body separately, without copying article HTML into the task list."""
    if edition["state"] != "ready":
        return dict(state=edition["state"])
    body = edition["html"]
    heading = ""
    match = re.match(r"^\s*(?:<section\b[^>]*>\s*)?(<h1\b[^>]*>(.*?)</h1>)", body, re.I | re.S)
    if match and not re.search(r"<img\b|data-latex", match[1], re.I):
        heading = html.unescape(re.sub(r"<[^>]+>", "", match[2])).strip()
        body = body[:match.start(1)] + body[match.end(1):]
    title = suggestion["title"] if suggestion and suggestion.get("original") == heading else heading
    return dict(state="ready", version=edition["version"], heading=title, original=heading,
                titleStamp=digest(title), bodyStamp=digest(body), imageCount=edition["total"])


def layouts(rows, headings):
    details = {}
    for row in rows:
        if row.get("state") == "done":
            continue
        if row.get("archiveLayout") and row["id"].startswith("archive-"):
            details[row["id"]] = row["archiveLayout"]
            continue
        for output in row.get("production", []):
            project = output.get("project")
            if not project or output["kind"] != "article" or output["state"] != "ready":
                continue
            try:
                revision, _ = _source(project, row["id"], output["key"])
                details[project] = _layout_info(editions.lookup(root(), revision), headings.get(project))
            except (Conflict, KeyError, OSError, ValueError):
                details[project] = dict(state="pending")
    return details


def _prepare_primary(pm, q, folder, main, pid):
    if translation_run_registry.get_active_run(pid) or translation_run_registry.is_cancelled(pid):
        return
    summary = pm.get_translation_summary(pid)
    if not longform_repair.eligible(summary):
        return
    # Counted-as-translated English text can still fail the export completeness check.
    # Use the cached QA result on steady state scans; never send a completed draft to a model.
    if summary.translated_paragraphs == summary.total_paragraphs:
        rev, load = _project(pm, pid)
        editions.prepare(folder, pm, pid, rev, load)
        status = editions.lookup(folder, rev)["state"]
    else:
        status = "blocked"
    if status == "blocked":
        repair = longform_repair.advance(pm, main.id, pid, automation.get_skill_runner())
        if repair != "done":
            return
        rev, load = _project(pm, pid)
        editions.prepare(folder, pm, pid, rev, load)
        status = editions.lookup(folder, rev)["state"]
    if status != "ready":
        return
    job = longform_repair.record(pm, pid)
    if job.get("state") in {"running", "retry", "attention"}:
        # A user may have finished editing while the remote task was running.
        longform_repair.advance(pm, main.id, pid, automation.get_skill_runner())
        return
    if job.get("state") not in {"done", "applying"}:
        return
    slug = slug_of(main.original_url or "")
    if not slug or slug in q.items() or article_sent.read(pm, main.id):
        return
    text = load()
    if _project(pm, pid)[0] != rev or (pm.get(main.id).primary_target or main.id) != pid:
        return
    published = next((p.post_date for p in publications.get_substack_library().posts() if p.slug == slug),
                     main.created_at.isoformat())
    q.repaired(url=main.original_url, project=main.id, variant=pid, date=published,
               text=text, paragraphs=summary.total_paragraphs, run=job["run"], count=job["count"])


def prepare_all():
    pm, q, folder = get_project_manager(), publications.queue(), root()
    pictures.expire(folder)
    managed = set()
    owners = set()
    for slug, item in q.items().items():
        if item.get("project") and (item["state"] != "ready" or item.get("hidden") or item.get("done")):
            owners.add(item["project"])
        if item["state"] != "ready" or item.get("hidden") or item.get("done"):
            continue
        try:
            if ((pm._project_dir(item["project"]) / "meta.json").is_file()
                    and article_sent.read(pm, item["project"])):
                continue
            original = not _body_edited(pm, q, slug, item)
            if original and item.get("run"):
                try:
                    current = pm.get(item["project"])
                    if (current.primary_target or current.id) == item["variant"]:
                        reading_cards.advance(folder, *_immutable(q, slug, item), lambda: pm.get(item["variant"]),
                                              automation.get_skill_runner)
                except Exception as exc:
                    log.warning("Reading card check deferred (%s)", type(exc).__name__)
            if original:
                editions.prepare(folder, pm, item["project"], *_publication(pm, q, slug, item))
                managed.add(item["variant"])
        except Exception as exc:
            log.warning("WeChat publication deferred (%s)", type(exc).__name__)
    # This also covers Slack-created and manually imported articles, without a Slack dependency.
    projects = pm.list_summaries(include_variants=True)
    targets = {p.primary_target or p.id: p for p in projects if not p.variant_of
               and p.id not in owners and not article_sent.read(pm, p.id)}
    for project in projects:
        if project.id not in targets or project.id in managed:
            continue
        try:
            _prepare_primary(pm, q, folder, targets[project.id], project.id)
        except (Conflict, FileNotFoundError):
            continue
        except Exception as exc:
            log.warning("WeChat layout deferred (%s)", type(exc).__name__)


async def loop():
    while True:
        try:
            await asyncio.to_thread(prepare_all)
        except Exception as exc:
            log.warning("WeChat layout scan deferred (%s)", type(exc).__name__)
        await asyncio.sleep(20)


def _current(project, key, output):
    try:
        revision, _ = _source(project, key, output)
        edition = editions.lookup(root(), revision)
        if edition["state"] == "ready":
            require(edition["version"] == digest([revision, edition["html"]]))
        return edition
    except (Conflict, KeyError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(409, "译稿或审核状态已变化，请重新打开") from exc


@router.get("/api/wechat/articles/{project}")
def preview(project: str, response: Response, key: str = "", output: str = "", full: bool = False):
    response.headers["Cache-Control"] = "no-store"
    if not key and not output and not full and validate_path_component(project):
        job = longform_repair.record(get_project_manager(), project)
        if job.get("state") in ("running", "retry"):
            return {"state": "repairing", "total": job["count"]}
        try:
            state = get_project_manager().get_translation_summary(project)
            if (translation_run_registry.get_active_run(project) or not state.total_paragraphs
                    or state.translated_paragraphs != state.total_paragraphs):
                return {"state": "translating"}
        except FileNotFoundError as exc:
            raise HTTPException(404) from exc
    edition = _current(project, key, output)
    return {k: edition[k] for k in ("state", "total", "processed", "version", "html")
            if k in edition and (k != "html" or full)}


class CopyRequest(BaseModel):
    version: str = Field(pattern=r"^[a-f0-9]{32}$")


@router.post("/api/wechat/articles/{project}/copy")
def copy(project: str, body: CopyRequest, response: Response, key: str = "", output: str = ""):
    response.headers["Cache-Control"] = "no-store"
    current = _current(project, key, output)
    if current["state"] != "ready" or current["version"] != body.version:
        raise HTTPException(409, "排版已更新，请重新审核")
    try:
        ticket = pictures.grant(root(), current["images"])
    except FileNotFoundError as exc:
        raise HTTPException(409, "正在补齐图片，请稍后再试") from exc
    return dict(version=current["version"], ticket=ticket, total=current["total"])


def _figure(path: Path, cache: str):
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": cache,
                                      "Content-Security-Policy": "default-src 'none'; sandbox",
                                      "Referrer-Policy": "no-referrer"})


@router.get("/api/wechat/figures/{name}", include_in_schema=False)
def figure(name: str):
    try:
        return _figure(pictures.asset(root(), name), "private, max-age=86400")
    except FileNotFoundError as exc:
        raise HTTPException(404) from exc


# Nginx rewrites only the tightly matched public image route. Never log a ticket in the URI.
@router.api_route("/internal/wechat-figure", methods=["GET", "HEAD"], include_in_schema=False)
def transfer(request: Request):
    try:
        path = pictures.redeem(root(), request.headers.get("X-WX-Ticket", ""), request.headers.get("X-WX-File", ""))
        return _figure(path, "no-store")
    except FileNotFoundError as exc:
        raise HTTPException(404) from exc
