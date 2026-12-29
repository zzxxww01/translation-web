"""Automatic article layouts for the review desk and the primary translation editor."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from src.services import article_sent, review_preparation, wechat_editions as editions, wechat_images as pictures
from src.services.review_actions import Conflict, require
from src.services.semianalysis import digest
from src.services.translation_run_registry import translation_run_registry
from ..dependencies import get_project_manager
from . import publications, review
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


def _publication(q, slug, item):
    key = "sa-" + digest(slug)
    revision = item["revision"]
    return digest([key, revision]), lambda: q.result(key, revision)["text"]


def _source(project, key="", output=""):
    """Re-resolve membership, project and revision at preview AND at copy time."""
    pm, q = get_project_manager(), publications.queue()
    if key and not key.startswith("sa-"):
        desk, allowed = review._current()
        work, job = review_preparation.resolve(desk, allowed, key, output)
        require(work.kind == "article" and job["project"] == project)
        return _project(pm, project)
    for slug, item in q.items().items():
        if item["state"] != "ready" or project not in (item.get("project"), item.get("variant")):
            continue
        if key:
            require(key == "sa-" + digest(slug) and not item.get("done")
                    and not item.get("hidden") and output == item["revision"] and project == item["project"])
        if _edited(pm, q, slug, item):
            return _project(pm, item["variant"])
        source = _publication(q, slug, item)
        if key:
            source[1]()  # verify the immutable input still exists and matches its revision
        return source
    require(not key and not output)
    return _project(pm, project)


def _edited(pm, q, slug, item):
    # The immutable polished copy retains nested images that the paragraph editor cannot represent.
    # After an edit, both views must use the saved version.
    created = q._file(slug, item["revision"]).stat().st_mtime_ns
    return any(p.stat().st_mtime_ns > created for p in
               (pm._project_dir(item["variant"]) / "sections").rglob("*.json"))


def prepare_all():
    pm, q, folder = get_project_manager(), publications.queue(), root()
    pictures.expire(folder)
    managed = set()
    for slug, item in q.items().items():
        if item["state"] != "ready" or item.get("hidden") or item.get("done"):
            continue
        try:
            editions.prepare(folder, pm, item["project"], *_publication(q, slug, item))
            if not _edited(pm, q, slug, item):
                managed.add(item["variant"])
        except Exception as exc:
            log.warning("WeChat publication deferred (%s)", type(exc).__name__)
    # This also covers Slack-created and manually imported articles, without a Slack dependency.
    projects = pm.list_summaries(include_variants=True)
    targets = {p.primary_target or p.id for p in projects if not p.variant_of and not article_sent.read(pm, p.id)}
    for project in projects:
        if project.id not in targets or project.id in managed:
            continue
        try:
            editions.prepare(folder, pm, project.id, *_project(pm, project.id))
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
