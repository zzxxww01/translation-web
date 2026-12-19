"""Global glossary router."""

from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from src.api.dependencies import GlossaryManagerDep
from src.api.middleware import NotFoundException, BadRequestException
from src.api.middleware.rate_limit import limiter
from src.api.utils.concurrency import run_blocking
from src.core.glossary import infer_glossary_tags, normalize_glossary_tags
from src.core.models import GlossaryTerm, TranslationStrategy


router = APIRouter(prefix="/glossary", tags=["glossary"])


class TermRequest(BaseModel):
    original: str
    translation: Optional[str] = None
    strategy: TranslationStrategy = TranslationStrategy.TRANSLATE
    short_name: Optional[str] = Field(None, max_length=32)
    note: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    status: str = "active"


class TermUpdateRequest(BaseModel):
    translation: Optional[str] = None
    strategy: Optional[TranslationStrategy] = None
    short_name: Optional[str] = Field(None, max_length=32)
    note: Optional[str] = None
    tags: Optional[List[str]] = None
    status: Optional[str] = None


class TermResponse(BaseModel):
    aliases: List[str] = Field(default_factory=list)
    original: str
    translation: Optional[str] = None
    strategy: str
    short_name: Optional[str] = Field(None, max_length=32)
    note: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    scope: str
    source: Optional[str] = None
    status: str
    updated_at: Optional[str] = None


class GlossaryResponse(BaseModel):
    version: int
    terms: List[TermResponse]


class BatchGlossaryRequest(BaseModel):
    originals: List[str] = Field(default_factory=list)
    action: Literal[
        "delete",
        "set_status",
        "set_strategy",
        "add_tags",
        "replace_tags",
        "remove_tags",
    ]
    status: Optional[str] = None
    strategy: Optional[TranslationStrategy] = None
    tags: List[str] = Field(default_factory=list)


def _normalize_tags(tags: Optional[List[str]]) -> List[str]:
    return normalize_glossary_tags(tags)


def _initial_tags(original: str, tags: Optional[List[str]]) -> List[str]:
    normalized = _normalize_tags(tags)
    if normalized:
        return normalized
    return infer_glossary_tags(original)


def _term_to_response(term: GlossaryTerm, scope: str = "global") -> dict:
    payload = term.model_dump(mode="json")
    payload["scope"] = scope
    payload["source"] = term.source or "manual"
    payload["status"] = term.status or "active"
    payload["tags"] = list(term.tags)
    return payload


def _find_existing_term(glossary, original: str) -> GlossaryTerm:
    existing = glossary.get_term(original)
    if not existing:
        raise NotFoundException(detail=f"Term '{original}' not found")
    return existing


def _apply_term_updates(
    existing: GlossaryTerm,
    body: TermUpdateRequest,
    *,
    scope: str,
) -> GlossaryTerm:
    fields_set = body.model_fields_set
    updated = existing.model_copy(deep=True)

    if "translation" in fields_set:
        updated.translation = body.translation
    if "strategy" in fields_set and body.strategy is not None:
        updated.strategy = body.strategy
    if "short_name" in fields_set:
        updated.short_name = body.short_name
    if "note" in fields_set:
        updated.note = body.note
    if "tags" in fields_set:
        updated.tags = _normalize_tags(body.tags)
    if "status" in fields_set and body.status is not None:
        updated.status = body.status

    updated.scope = scope
    updated.source = existing.source or "manual"
    updated.updated_at = datetime.now()
    return updated


def _apply_batch_action(glossary, body: BatchGlossaryRequest) -> tuple[list[GlossaryTerm], int]:
    originals = {item.strip().lower() for item in body.originals if item.strip()}
    matched = [term for term in glossary.terms if term.original.lower() in originals]

    if body.action == "delete":
        glossary.terms = [term for term in glossary.terms if term.original.lower() not in originals]
        return [], len(matched)

    if body.action == "set_status" and body.status is None:
        raise BadRequestException(detail="Batch action 'set_status' requires status")
    if body.action == "set_strategy" and body.strategy is None:
        raise BadRequestException(detail="Batch action 'set_strategy' requires strategy")

    normalized_tags = _normalize_tags(body.tags)
    if body.action in {"add_tags", "replace_tags", "remove_tags"} and not normalized_tags:
        raise BadRequestException(detail=f"Batch action '{body.action}' requires tags")

    updated_terms: list[GlossaryTerm] = []
    for term in matched:
        updated = term.model_copy(deep=True)
        if body.action == "set_status":
            updated.status = body.status or updated.status
        elif body.action == "set_strategy":
            updated.strategy = body.strategy or updated.strategy
        elif body.action == "add_tags":
            updated.tags = _normalize_tags([*updated.tags, *normalized_tags])
        elif body.action == "replace_tags":
            updated.tags = normalized_tags
        elif body.action == "remove_tags":
            removed = {tag.lower() for tag in normalized_tags}
            updated.tags = [tag for tag in updated.tags if tag.lower() not in removed]
        updated.updated_at = datetime.now()
        glossary.add_term(updated)
        updated_terms.append(updated)

    return updated_terms, len(matched)


@router.get("", response_model=GlossaryResponse)
@limiter.limit("100/minute")
async def get_global_glossary(request: Request, gm: GlossaryManagerDep):
    def load_response() -> GlossaryResponse:
        glossary = gm.load_global()
        return GlossaryResponse(
            version=glossary.version,
            terms=[
                TermResponse(**_term_to_response(term))
                for term in glossary.terms
            ],
        )

    return await run_blocking(load_response)


@router.post("", response_model=dict)
@limiter.limit("60/minute")
async def add_global_term(request: Request, body: TermRequest, gm: GlossaryManagerDep):
    def add_term() -> dict:
        with gm.global_lock():
            glossary = gm.load_global()
            replaced = glossary.get_term(body.original) is not None

            term = GlossaryTerm(
                original=body.original,
                translation=body.translation,
                strategy=body.strategy,
                note=body.note,
                short_name=body.short_name,
                aliases=glossary.get_term(body.original).aliases if replaced else [],
                tags=_initial_tags(body.original, body.tags),
                scope="global",
                source="manual",
                status=body.status,
            )
            glossary.add_term(term)
            gm.save_global(glossary)

        return {
            "message": "Term added",
            "replaced": replaced,
            "term": _term_to_response(term),
        }

    return await run_blocking(add_term)


async def _update_global_term(original: str, body: TermUpdateRequest, gm) -> dict:
    """按术语原文更新全局术语。"""
    def update_term() -> dict:
        with gm.global_lock():
            glossary = gm.load_global()
            existing = _find_existing_term(glossary, original)
            updated = _apply_term_updates(existing, body, scope="global")
            glossary.add_term(updated)
            gm.save_global(glossary)
        return {"message": "Term updated", "term": _term_to_response(updated)}

    return await run_blocking(update_term)


async def _delete_global_term(original: str, gm) -> dict:
    """按术语原文删除全局术语。"""
    def delete_term() -> dict:
        with gm.global_lock():
            glossary = gm.load_global()
            _find_existing_term(glossary, original)
            original_lower = original.lower()
            glossary.terms = [
                term
                for term in glossary.terms
                if term.original.lower() != original_lower
            ]
            gm.save_global(glossary)
        return {"message": "Term deleted", "original": original}

    return await run_blocking(delete_term)


# 术语原文放在 query 参数里:含 `/` 的术语(如 W/cm²、$/kW)拼进路径段会被
# uvicorn 还原成真斜杠导致 404,路径版路由保留仅为向后兼容(审计 FEB4)。
@router.put("/term", response_model=dict)
@limiter.limit("60/minute")
async def update_global_term_by_query(
    request: Request,
    body: TermUpdateRequest,
    gm: GlossaryManagerDep,
    original: str = Query(..., min_length=1, description="术语原文"),
):
    return await _update_global_term(original, body, gm)


@router.delete("/term", response_model=dict)
@limiter.limit("60/minute")
async def delete_global_term_by_query(
    request: Request,
    gm: GlossaryManagerDep,
    original: str = Query(..., min_length=1, description="术语原文"),
):
    return await _delete_global_term(original, gm)


@router.put("/terms/{original}", response_model=dict)
@limiter.limit("60/minute")
async def update_global_term(
    request: Request,
    original: str,
    body: TermUpdateRequest,
    gm: GlossaryManagerDep,
):
    return await _update_global_term(original, body, gm)


@router.delete("/terms/{original}", response_model=dict)
@limiter.limit("60/minute")
async def delete_global_term(request: Request, original: str, gm: GlossaryManagerDep):
    return await _delete_global_term(original, gm)


@router.post("/batch", response_model=dict)
@limiter.limit("20/minute")
async def batch_update_global_glossary(
    request: Request,
    body: BatchGlossaryRequest,
    gm: GlossaryManagerDep,
):
    def update_batch() -> dict:
        with gm.global_lock():
            glossary = gm.load_global()
            updated_terms, matched_count = _apply_batch_action(glossary, body)
            gm.save_global(glossary)
        return {
            "message": "Batch action applied",
            "action": body.action,
            "matched_count": matched_count,
            "updated_count": len(updated_terms),
            "terms": [_term_to_response(term) for term in updated_terms],
            "originals": body.originals,
        }

    return await run_blocking(update_batch)


class AuditRow(BaseModel):
    key: str = Field(max_length=512)
    source: str = Field(max_length=200000)
    text: str = Field(max_length=200000)


class AuditRequest(BaseModel):
    rows: list[AuditRow] = Field(max_length=12000)
    project: Optional[str] = Field(None, max_length=200)
    short: bool = False


@router.post("/check")
@limiter.limit("100/minute")
async def check_terms(request: Request, body: AuditRequest, gm: GlossaryManagerDep):
    from src.services.glossary_review import review
    if sum(len(r.source) + len(r.text) for r in body.rows) > 4000000:
        raise BadRequestException(detail="请分批检查")
    def run():
        try:
            glossary = gm.load_merged(body.project) if body.project else gm.load_global()
        except ValueError as exc:
            raise BadRequestException(detail="项目或词库无效") from exc
        result = review(glossary, [r.model_dump() for r in body.rows], body.short)
        result["version"] = gm.load_global().version
        return result
    return await run_blocking(run)


@router.get("/insights")
@limiter.limit("15/minute")
async def term_insights(request: Request, gm: GlossaryManagerDep):
    from src.core.glossary_exports import in_sync
    from src.services.glossary_review import candidates
    def scan():
        glossary = gm.load_global()
        return {**candidates(gm, glossary), "version": glossary.version,
                "synced": in_sync(gm.global_path, glossary),
                "history": list(reversed(list(glossary.decisions.values())))}
    return await run_blocking(scan)


@router.post("/sync")
@limiter.limit("10/minute")
async def sync_terms(request: Request, gm: GlossaryManagerDep):
    from src.core.glossary_exports import publish
    def sync():
        with gm.global_lock():
            glossary = gm.load_global()
            return {"version": glossary.version, "synced": publish(gm.global_path, glossary)}
    return await run_blocking(sync)


class Decision(BaseModel):
    version: int
    action: Literal["add", "alias", "ignore", "undo"]
    original: str = Field(min_length=1, max_length=160)
    value: str = Field("", max_length=160)


def decide(gm, body):
    from src.api.middleware import ConflictException
    from src.core.glossary_exports import in_sync
    with gm.global_lock():
        g = gm.load_global()
        word, value = body.original.strip(), body.value.strip()
        k = word.casefold()
        if not word or any(c in word + value for c in "\n\r|"):
            raise BadRequestException(detail="词条无效")
        if body.version != g.version:
            raise ConflictException(detail="词库已变化，请刷新后重试")
        entry = {"original": word, "value": value, "action": body.action,
                 "time": datetime.now().isoformat(timespec="seconds")}
        if body.action == "undo":
            prior = g.decisions.get(k)
            if not prior:
                raise ConflictException(detail="该决定已撤销")
            if prior["action"] == "add":
                added = g.get_term(word)
                if not added or added.model_dump(mode="json") != prior["saved"]:
                    raise ConflictException(detail="该词已被修改，已保留最新版本")
                g.terms.remove(added)
            elif prior["action"] == "alias":
                term = g.get_term(prior["value"])
                if not term or prior["original"] not in term.aliases:
                    raise ConflictException(detail="别名已变化")
                term.aliases.remove(prior["original"])
            del g.decisions[k]
        else:
            if k in g.decisions:
                raise ConflictException(detail="该词已处理")
            if body.action != "ignore":
                if not value:
                    raise BadRequestException(detail="请填写译名或目标术语")
                if any(k in {x.casefold() for x in [t.original, *t.aliases]} for t in g.terms):
                    raise ConflictException(detail="已有同名词条，请在全局词库编辑")
                if body.action == "alias":
                    target = _find_existing_term(g, value)
                    target.aliases.append(word)
                else:
                    from src.core.glossary import normalize_glossary_term
                    term = normalize_glossary_term(GlossaryTerm(
                        original=word, translation=value, source="cross_document",
                        strategy=TranslationStrategy.PRESERVE if word == value else TranslationStrategy.TRANSLATE,
                    ), default_scope="global")
                    g.add_term(term)
                    entry["saved"] = term.model_dump(mode="json")
            g.decisions[k] = entry
        gm.save_global(g)
        saved = gm.load_global()
        return {"version": saved.version, "synced": in_sync(gm.global_path, saved)}


@router.post("/decisions")
@limiter.limit("60/minute")
async def term_decision(request: Request, body: Decision, gm: GlossaryManagerDep):
    return await run_blocking(decide, gm, body)
