"""文章工作台：三栏对照（英文 / 译本 1 / 译本 2）所需的数据、自动保存、人工改动、译本 2 的创建与导入。

译本 2 是同源孪生项目（见 src/services/article_variants.py），段落 id 与主项目一致。
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from src.api.utils.concurrency import run_blocking
from src.core.models import ElementType, Section
from src.services import article_edits, article_primary, article_sent, article_variants

from ..dependencies import ProjectManagerDep, TranslationStatusServiceDep
from ..middleware import BadRequestException, ConflictException, NotFoundException, ServiceUnavailableException
from ..middleware.rate_limit import limiter
from .projects_management import _project_asset_url
from .translate_utils import validate_path_component

router = APIRouter()

MAX_MARKDOWN_CHARS = 2_000_000


class SaveTextRequest(BaseModel):
    target: str = Field(..., min_length=1, max_length=200)  # 主项目或孪生项目 id
    section_id: str = Field(..., min_length=1, max_length=200)
    paragraph_id: Optional[str] = Field(None, max_length=200)  # 不填 = 章节标题
    text: str = Field(..., max_length=50_000)
    expected_text: Optional[str] = Field(None, max_length=50_000)


class CreateVariantRequest(BaseModel):
    kind: Literal["model"] = "model"
    model: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=40)


class ImportClaudeRequest(BaseModel):
    run_id: Optional[str] = Field(None, max_length=100)
    agent: Literal["claude", "codex", "antigravity"] = "claude"  # 跑 four-step-translate 的 harness
    zh_markdown: str = Field(..., min_length=1, max_length=MAX_MARKDOWN_CHARS)
    en_markdown: str = Field(..., min_length=1, max_length=MAX_MARKDOWN_CHARS)
    model: Optional[str] = Field(None, max_length=128)  # 实际跑的模型（run 的 actual_model / model），只用来显示
    force: bool = False  # 英文稿和下载的原文对不上时也导入


class ClaudeRunRequest(BaseModel):
    run_id: Optional[str] = Field(None, max_length=100)


class PrimaryRequest(BaseModel):
    target: str = Field(..., min_length=1, max_length=200)  # 主项目或孪生项目 id


class ReadingMarkRequest(BaseModel):
    key: Optional[str] = Field(None, min_length=1, max_length=400)  # 行的 key；不填 = 拿掉书签


def _check_id(project_id: str) -> None:
    if not validate_path_component(project_id):
        raise NotFoundException(detail="Project not found")


def _check_target(pm, project_id: str, target: str) -> None:
    """target 必须是这篇文章本身或它的孪生项目。"""
    _check_id(target)
    if target != project_id and pm.get(target).variant_of != project_id:
        raise BadRequestException(detail="这个译本不属于当前文章")


def _status_summary(progress: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "active": bool(progress.get("active_run_id")),
        "run_id": progress.get("active_run_id"),
        "status": progress.get("status"),
        "current_step": progress.get("current_step"),
        "translated": progress.get("translated_paragraphs"),
        "total": progress.get("total_paragraphs"),
        "error": progress.get("error") or progress.get("last_error"),
    }


def _mark_path(pm, project_id: str):
    # 不放 meta.json：后台翻译拿着旧快照存 meta 时会把它冲掉
    return pm._project_dir(project_id) / "artifacts" / "reading-mark.json"


def _read_mark(pm, project_id: str, row_keys: set[str]) -> Optional[Dict[str, str]]:
    try:
        record = pm._read_json(_mark_path(pm, project_id))
        if not isinstance(record, dict):
            return None
        key, at = record.get("key"), record.get("at")
        if not isinstance(key, str) or key not in row_keys or not isinstance(at, str):
            return None
        datetime.fromisoformat(at)
        return {"key": key, "at": at}
    except (OSError, ValueError):
        # 书签是可选状态，损坏、不可读或失效时仍然允许打开文章；不改动原文件。
        return None


def _paragraph_text(paragraph) -> Optional[str]:
    if paragraph.element_type == ElementType.IMAGE:
        return None
    return paragraph.best_translation_text() or None


def _protected_targets(editions) -> list[str]:
    confirmed = {p.confirmed for p in editions.values() if p and p.confirmed}
    return [target for target, p in editions.items()
            if p and (p.confirmed or (confirmed and _paragraph_text(p) in confirmed))]


def _build_rows(project_id: str, sections: List[Section], variants: Dict[str, List[Section]]) -> List[Dict[str, Any]]:
    variant_index = {
        vid: {s.section_id: s for s in v_sections} for vid, v_sections in variants.items()
    }
    rows: List[Dict[str, Any]] = []
    for section in sections:
        twins = {vid: index.get(section.section_id) for vid, index in variant_index.items()}
        twin_paragraphs = {
            vid: {paragraph.id: paragraph for paragraph in twin.paragraphs} if twin else {}
            for vid, twin in twins.items()
        }
        if section.title and not section.synthetic:
            rows.append({
                "key": f"section:{section.section_id}",
                "kind": "section",
                "section_id": section.section_id,
                "paragraph_id": None,
                "source": section.title,
                "web": section.title_translation,
                "alt": {vid: twin.title_translation if twin else None for vid, twin in twins.items()},
            })
        for paragraph in section.paragraphs:
            alt: Dict[str, Optional[str]] = {}
            for vid, paragraphs in twin_paragraphs.items():
                match = paragraphs.get(paragraph.id)
                alt[vid] = _paragraph_text(match) if match else None
            is_image = paragraph.element_type == ElementType.IMAGE
            # A newly imported edition can carry a paragraph approved in a
            # previous edition. Protect that exact text in every edition.
            editions = {project_id: paragraph, **{
                vid: parts.get(paragraph.id) for vid, parts in twin_paragraphs.items()
            }}
            protected = _protected_targets(editions) if not is_image else []
            rows.append({
                "key": f"{section.section_id}/{paragraph.id}",  # 段落 id 只在章节内唯一
                "kind": paragraph.element_type.value,
                "section_id": section.section_id,
                "paragraph_id": paragraph.id,
                "heading_level": paragraph.heading_level,
                "is_metadata": paragraph.is_metadata,
                "block": paragraph.parent_block_id,  # 导入时拆开的长段，几行同属原文一段
                "source": paragraph.source,
                "image": _project_asset_url(project_id, paragraph.source) if is_image else None,
                "manual_targets": protected,
                "web": _paragraph_text(paragraph),
                "alt": alt,
            })
    return rows


def _workbench_revision(pm, project_id: str, variant_ids: List[str]) -> str:
    """Fingerprint inputs to the full response without opening paragraph files."""
    # Legacy primary selection can depend on whether the web translation is active.
    stamps = [("web-active", article_primary.started(project_id, 0))]

    def add(path: Path, name: str) -> None:
        try:
            stat = path.stat()
        except FileNotFoundError:
            stamps.append((name, None))
        else:
            stamps.append((name, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))

    main = pm._project_dir(project_id)
    add(_mark_path(pm, project_id), "reading-mark")
    add(main / "artifacts" / "sent.json", "sent")
    for target in (project_id, *variant_ids):
        root = pm._project_dir(target)
        add(root / "meta.json", target)
        add(root / "artifacts" / "claude-import.json", f"{target}/import")
        sections = root / "sections"
        try:
            entries = sorted(sections.iterdir())
        except FileNotFoundError:
            continue
        for entry in entries:
            if entry.is_dir():
                add(entry / "meta.json", f"{target}/sections/{entry.name}")
    return sha256(repr(stamps).encode()).hexdigest()


@router.get("/projects/{project_id}/workbench")
async def get_workbench(
    project_id: str,
    pm: ProjectManagerDep,
    status_service: TranslationStatusServiceDep,
    if_revision: Annotated[str | None, Query(max_length=64)] = None,
):
    _check_id(project_id)

    def load():
        summaries = article_variants.list_variants(pm, project_id)
        variant_ids = [summary.id for summary in summaries]
        # Capture the version before loading content. A concurrent change will
        # invalidate this response on the next request, even if it races a read.
        revision = _workbench_revision(pm, project_id, variant_ids)
        if revision == if_revision:
            return revision, variant_ids, None

        meta = pm.get(project_id)
        if meta.variant_of:
            raise BadRequestException(detail="这是译本 2 的孪生项目，请打开它的主项目", error_code="IS_VARIANT")
        if meta.primary_target is None and summaries:
            article_primary.pin_existing_default(pm, project_id)
            meta = pm.get(project_id)
        sections = pm.get_sections(project_id)
        variant_metas, variant_sections = [], {}
        for summary in summaries:
            try:  # 重新翻译导入时孪生项目目录先删后建，正好赶上就当它暂时不在
                variant_meta, variant_sections[summary.id] = pm.get(summary.id), pm.get_sections(summary.id)
            except FileNotFoundError:
                continue
            variant_metas.append(variant_meta)
        imports = {v.id: article_variants.read_import_record(pm, v.id) for v in variant_metas if v.variant_kind == "claude"}
        rows = _build_rows(project_id, sections, variant_sections)
        mark = _read_mark(pm, project_id, {row["key"] for row in rows})
        started = article_primary.main_started(pm, project_id)
        texts = {project_id: (meta.title_translation, sections)}
        texts.update({v.id: (v.title_translation, variant_sections[v.id]) for v in variant_metas})
        snapshot = (meta, variant_metas, imports, rows, mark, started, texts, article_sent.read(pm, project_id))
        return revision, variant_ids, snapshot

    try:
        revision, variant_ids, snapshot = await run_blocking(load)
        main_status = _status_summary(await status_service.get_translation_progress(project_id))
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc

    async def variant_status(target: str) -> Dict[str, Any]:
        try:
            return _status_summary(await status_service.get_translation_progress(target))
        except FileNotFoundError:
            # A disappearing variant will have a different revision on the next poll.
            return _status_summary({})

    if snapshot is None:
        return {
            "unchanged": True,
            "revision": revision,
            "statuses": {project_id: main_status, **{
                target: await variant_status(target) for target in variant_ids
            }},
        }

    meta, variant_metas, imports, rows, mark, main_started, texts, sent = snapshot
    variants = []
    for variant in variant_metas:
        variants.append({
            "id": variant.id,
            "kind": variant.variant_kind,
            "label": variant.variant_label or "译本 2",
            "title_translation": variant.title_translation,
            "progress": {"total": variant.progress.total_paragraphs, "approved": variant.progress.approved},
            "status": await variant_status(variant.id),
            "import": imports.get(variant.id),
        })
    original_url = meta.metadata.original_url if meta.metadata else None
    # 封面（og:image）：工作台标题处显示，和文章卡上的是同一张
    cover_image = _project_asset_url(project_id, meta.metadata.cover_image) if meta.metadata else None
    primary = await run_blocking(
        article_primary.resolve_primary, pm, project_id, [v.id for v in variant_metas],
        primary_target=meta.primary_target, main_started=main_started)
    if sent is not None:
        current = await run_blocking(article_sent.digest, *texts[primary])
        sent = {"at": sent["at"], "changed": article_sent.changed_since(sent, primary, current)}
    return {
        "revision": revision,
        "project": {
            "id": meta.id,
            "title": meta.title,
            "title_translation": meta.title_translation,
            "original_url": original_url,
            "cover_image": cover_image,
            "created_at": meta.created_at.isoformat(),
            "claude_run_id": meta.claude_run_id,
            "primary_target": meta.primary_target,
            "primary": primary,
            "web_model": meta.web_model,
            "progress": {"total": meta.progress.total_paragraphs, "approved": meta.progress.approved},
            "status": main_status,
        },
        "variants": variants,
        "rows": rows,
        "reading_mark": mark,
        "sent": sent,
    }


@router.put("/projects/{project_id}/workbench/primary")
async def set_primary(project_id: str, body: PrimaryRequest, pm: ProjectManagerDep):
    """「设为主译本」：存进主项目 meta，换设备也一样。"""
    _check_id(project_id)

    def save():
        if pm.get(project_id).variant_of:
            raise BadRequestException(detail="主译本只能设在文章的主项目上", error_code="IS_VARIANT")
        _check_target(pm, project_id, body.target)
        pm.merge_meta_fields(project_id, fields={"primary_target": body.target, "primary_chosen": True})

    try:
        await run_blocking(save)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    return {"ok": True, "primary_target": body.target}


class SentRequest(BaseModel):
    sent: bool  # true = 标记已发送（再标一次会按现在的主译本更新时间和指纹）；false = 撤销


def set_sent(pm, project_id: str, sent: bool) -> Optional[Dict[str, Any]]:
    """标记 / 撤销「已发送」，返回 {"at", "changed"} 或 None。Muse 自动化也走这里。"""
    meta = pm.get(project_id)  # 文章不存在时抛 FileNotFoundError
    if meta.variant_of:
        raise BadRequestException(detail="请在文章的主项目上标记已发送", error_code="IS_VARIANT")
    if not sent:
        article_sent.clear(pm, project_id)
        return None
    variant_ids = [v.id for v in article_variants.list_variants(pm, project_id)]
    primary = article_primary.resolve_primary(pm, project_id, variant_ids, primary_target=meta.primary_target,
                                              main_started=article_primary.main_started(pm, project_id))
    record = article_sent.mark(pm, project_id, primary)
    return {"at": record["at"], "changed": False}


@router.put("/projects/{project_id}/workbench/sent")
async def put_sent(project_id: str, body: SentRequest, pm: ProjectManagerDep):
    """「已发送」：译文在系统外发出去后手动标记（存在服务器上，文章列表据此显示）。"""
    _check_id(project_id)
    try:
        sent = await run_blocking(set_sent, pm, project_id, body.sent)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    except OSError as error:
        raise ServiceUnavailableException(detail="没保存上，请重试") from error
    return {"ok": True, "sent": sent}


@router.put("/projects/{project_id}/workbench/reading-mark")
async def set_reading_mark(project_id: str, body: ReadingMarkRequest, pm: ProjectManagerDep):
    """「看到这里」书签（一篇一个，存在服务器上，换设备也在）。"""
    _check_id(project_id)

    def save():
        meta = pm.get(project_id)  # 文章不存在时抛 FileNotFoundError
        if meta.variant_of:
            raise BadRequestException(detail="请在主项目上设置阅读标记", error_code="IS_VARIANT")
        path = _mark_path(pm, project_id)
        if body.key is None:
            path.unlink(missing_ok=True)
            return None
        rows = _build_rows(project_id, pm.get_sections(project_id), {})
        if body.key not in {row["key"] for row in rows}:
            raise BadRequestException(detail="阅读标记对应的段落不存在，请刷新文章后重试")
        record = {"key": body.key, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        # ProjectManager 原子写入，失败时保留已有书签。
        pm._write_json(path, record)
        return record

    try:
        mark = await run_blocking(save)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    except OSError as error:
        raise ServiceUnavailableException(detail="阅读标记保存失败，请重试") from error
    return {"ok": True, "reading_mark": mark}


@router.put("/projects/{project_id}/workbench/text")
@limiter.limit("240/minute")
async def save_text(request: Request, project_id: str, body: SaveTextRequest, pm: ProjectManagerDep):
    """自动保存一段（或章节标题）的译文。编辑时保存很频繁，所以不走 20 次/分钟的确认接口。"""
    _check_id(project_id)
    text = body.text.strip()
    if not text:
        raise BadRequestException(detail="译文不能为空")

    def save():
        _check_target(pm, project_id, body.target)
        if body.expected_text is not None:
            from src.core.project import ConcurrentParagraphUpdateError
            from src.core.models import ParagraphStatus
            with article_variants.variant_lock(project_id):
                if article_sent.read(pm, project_id):
                    raise ConflictException(detail="已发送的稿件仅支持导出修订版")
                section = pm.get_section(body.target, body.section_id)
                para = next((p for p in section.paragraphs if p.id == body.paragraph_id), None) if section else None
                if not para or _paragraph_text(para) != body.expected_text:
                    raise ConflictException(detail="段落已变化，请刷新复核")
                try:
                    pm.update_paragraph_locked(body.target, body.section_id, body.paragraph_id,
                                               translation=text, status=ParagraphStatus.APPROVED,
                                               model="manual", expected_paragraph=para)
                except ConcurrentParagraphUpdateError as exc:
                    raise ConflictException(detail="段落已变化，请刷新复核") from exc
                return
        if body.paragraph_id is None:
            section = pm.get_section(body.target, body.section_id)
            if section is None:
                raise FileNotFoundError(body.section_id)
            for _ in range(3):
                _, saved = pm.update_section_title_translation_locked(
                    body.target, body.section_id, text, expected_title_translation=section.title_translation)
                if saved:
                    return
                section = pm.get_section(body.target, body.section_id)
            raise ConflictException(detail="章节标题正在被别处修改，请重试")
        pm.confirm_paragraph(body.target, body.section_id, body.paragraph_id, text)

    try:
        await run_blocking(save)
        from src.services.glossary_review import audit_saved
        await run_blocking(audit_saved, pm, body.target, body.section_id, body.paragraph_id, text)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Paragraph not found") from exc
    return {"ok": True}


@router.get("/projects/{project_id}/workbench/changes")
async def get_changes(project_id: str, target: str, pm: ProjectManagerDep):
    """这个版本里人工改过的段落（初稿 → 现在），带逐字对比。"""
    _check_id(project_id)

    def load():
        _check_target(pm, project_id, target)
        return article_edits.with_segments(article_edits.collect_changes(pm.get_sections(target)))

    try:
        return await run_blocking(load)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc


@router.get("/workbench/human-edits.jsonl")
async def export_human_edits(pm: ProjectManagerDep):
    """所有文章、所有版本的人工改动（机翻初稿 → 现在），一行一段，用来批量分析人工改了什么。"""
    content = await run_blocking(lambda: "".join(article_edits.export_all(pm)))
    stamp = datetime.now().strftime("%Y%m%d")
    return Response(
        content,
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="human-edits-{stamp}.jsonl"'},
    )


@router.post("/projects/{project_id}/variants")
@limiter.limit("10/minute")
async def create_model_variant(request: Request, project_id: str, body: CreateVariantRequest, pm: ProjectManagerDep):
    """建一个孪生项目，之后由前端用指定模型启动它的后台四步法（translation-workflow）。"""
    _check_id(project_id)
    try:
        variant_id = await run_blocking(
            article_variants.create_variant, pm, project_id,
            kind="model", label=body.label, suffix=body.label, replace=False)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    except ValueError as error:
        raise BadRequestException(detail=str(error)) from error
    return {"variant_id": variant_id}


@router.post("/projects/{project_id}/variants/claude")
@limiter.limit("10/minute")
async def import_claude_variant(request: Request, project_id: str, body: ImportClaudeRequest, pm: ProjectManagerDep):
    _check_id(project_id)
    try:
        result = await run_blocking(
            article_primary.import_agent_version, pm, project_id,
            zh_markdown=body.zh_markdown, en_markdown=body.en_markdown, run_id=body.run_id, agent=body.agent,
            model=body.model, force=body.force)
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    except article_variants.AlignmentTooLow as error:  # ValueError 的子类，要排在前面
        raise ConflictException(detail=str(error), error_code="ALIGNMENT_LOW") from error
    except ValueError as error:
        raise BadRequestException(detail=str(error)) from error
    return result


@router.put("/projects/{project_id}/claude-run")
async def set_claude_run(project_id: str, body: ClaudeRunRequest, pm: ProjectManagerDep):
    _check_id(project_id)
    try:
        await run_blocking(lambda: pm.merge_meta_fields(project_id, fields={"claude_run_id": body.run_id}))
    except FileNotFoundError as exc:
        raise NotFoundException(detail="Project not found") from exc
    return {"ok": True, "claude_run_id": body.run_id}


@router.get("/projects/{project_id}/source-html")
async def get_source_html(project_id: str, pm: ProjectManagerDep):
    """原文 HTML，前端拿去交给 Claude（four-step-translate 只接 HTML）。"""
    _check_id(project_id)
    path = pm._project_dir(project_id) / "source.html"
    if not path.is_file():
        raise NotFoundException(detail="这个项目没有原文 HTML（可能是用 Markdown 建的）")
    return FileResponse(path, media_type="text/html", filename=f"{project_id}.html")
