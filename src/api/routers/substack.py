"""
Substack article browsing and one-click import endpoints.
"""

import asyncio
import logging
import re
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from src.core.project import ProjectListSummary, ProjectManager
from src.services import article_primary, article_sent, article_slack_source, review_shelf
from src.services.semianalysis import slug_of
from src.services.substack_library import LibraryPost, SubstackLibrary, make_llm_digest_fn
from src.services.substack_service import (
    SubstackClient,
    SubstackCookieStore,
    SubstackError,
    article_key,
    normalize_article_url,
)
from src.services.terminology_review_job_service import TerminologyReviewJobStore
from src.services.translation_run_registry import translation_run_registry
from src.settings import settings
from src.api.utils.concurrency import run_blocking

from ..dependencies import ProjectManagerDep
from ..middleware import APIException
from ..middleware.rate_limit import limiter
from .projects_management import _build_project_response
from .projects_models import ProjectResponse


router = APIRouter(prefix="/substack")


def get_substack_client() -> SubstackClient:
    store = SubstackCookieStore(
        cookie_file=Path(settings.substack_cookie_file),
        env_file=Path(".env"),
        domain=settings.substack_cookie_domain,
    )
    return SubstackClient(store)


SubstackClientDep = Annotated[SubstackClient, Depends(get_substack_client)]


@lru_cache(maxsize=1)
def get_substack_library() -> SubstackLibrary:
    # 全进程共用一份：清单在内存里缓存，后台生成中文的线程也只开一个
    return SubstackLibrary(
        Path(settings.substack_library_file),
        client_factory=get_substack_client,
        digest_fn=make_llm_digest_fn(),
    )


SubstackLibraryDep = Annotated[SubstackLibrary, Depends(get_substack_library)]

# not_imported 没导入；imported 已导入还没翻；awaiting_terms 翻译在等你确认术语；
# translating 翻译中；partial 翻了一部分停下了；translated 已译完；sent 标记过已发送（services/article_sent.py，
# 不管进度）。进度只看主译本
ArticleStatus = Literal["not_imported", "imported", "awaiting_terms", "translating", "partial", "translated", "sent", "archived"]
# all 全部；not_imported / imported 导没导入；unsent 译完还没发；sent 已发送
ArticleFilter = Literal["all", "not_imported", "imported", "unsent", "sent", "archived"]


class DeskEdition(BaseModel):
    task: str = Field(pattern=r"^archive-[0-9a-f]{32}$")
    kind: Literal["saved", "translated", "restored", "library"]
    title: str
    excerpt: bool


class SubstackArticle(BaseModel):
    edition: Optional[DeskEdition] = None
    title: str
    subtitle: str
    slug: str
    url: str
    post_date: str
    is_paid: bool
    cover_image: Optional[str] = None
    wordcount: Optional[int] = None
    zh_title: str = ""
    zh_summary: str = ""
    project_id: Optional[str] = None
    status: ArticleStatus = "not_imported"
    progress: int = 0  # 已翻段落的百分比
    sent_at: Optional[str] = None  # 标记已发送的时间


class SubstackArticlePage(BaseModel):
    articles: List[SubstackArticle]
    next_offset: Optional[int] = None  # 没有更多时为 None
    total: int = 0  # 符合当前搜索和筛选的总篇数
    pending_digests: int = 0  # 还没有中文标题和摘要的篇数
    counts: Dict[str, int] = Field(default_factory=dict)  # 当前搜索下各筛选（ArticleFilter）的篇数
    digesting: bool = False  # 后台正在生成；前端据此决定要不要定时刷新


class SubstackSyncResult(BaseModel):
    added: int
    total: int


class SlackSourceRequest(BaseModel):
    """从 Slack 页导入时带上来源 thread，工作台据此跳回去。"""
    channel_id: str = Field(..., max_length=20)
    thread_ts: str = Field(..., max_length=24)
    channel_name: str = Field("", max_length=80)


class SubstackImportRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2000)
    name: Optional[str] = Field(None, max_length=200)
    slack: Optional[SlackSourceRequest] = None


class ArticleLookupRequest(BaseModel):
    urls: List[str] = Field(..., min_length=1, max_length=10)


class ArticleLookupItem(BaseModel):
    edition: Optional[DeskEdition] = None
    url: str
    project_id: Optional[str] = None
    status: ArticleStatus = "not_imported"
    progress: int = 0


class ArticleLookupResponse(BaseModel):
    items: List[ArticleLookupItem]


class SubstackImportResponse(BaseModel):
    project: ProjectResponse
    already_imported: bool = False


class SubstackCookieStatus(BaseModel):
    configured: bool
    domain: str


class SubstackCookieRequest(BaseModel):
    cookie: str = Field(..., min_length=1, max_length=20000)


def _to_api_error(error: SubstackError) -> APIException:
    status_code = 502 if error.code == "UPSTREAM_ERROR" else 400
    return APIException(status_code=status_code, detail=error.message, error_code=error.code)


def _imported_projects(pm: ProjectManager) -> Tuple[Dict[str, ProjectListSummary], Dict[str, List[str]]]:
    """原文链接 → 主项目摘要（同一篇导入过多次时保留最新的那个），以及主项目 → 它的译本 2（孪生项目）id。"""
    imported: Dict[str, ProjectListSummary] = {}
    variants: Dict[str, List[str]] = {}
    for summary in reversed(pm.list_summaries(include_variants=True)):
        if summary.variant_of:
            variants.setdefault(summary.variant_of, []).append(summary.id)
            continue
        key = article_key(summary.original_url)
        if key:
            imported[key] = summary
    return imported, variants


_TERM_REVIEW_JOB_ID = re.compile(r"[0-9a-f]{32}")


def _awaiting_terms(pm: ProjectManager, project_id: str, run_id: Optional[str]) -> bool:
    # 术语预检阶段的 run_id 就是预检任务 ID；确认窗口打开时任务记录里是 waiting
    if not run_id or not _TERM_REVIEW_JOB_ID.fullmatch(run_id):
        return False
    try:
        job = TerminologyReviewJobStore(pm.projects_path).get(project_id, run_id)
    except (OSError, ValueError):
        return False
    return job.get("confirmation_status") == "waiting"


def _progress(pm: ProjectManager, project_id: str) -> Optional[Tuple[int, int]]:
    """(已翻段数, 百分比)；项目不在了返回 None。"""
    try:
        summary = pm.get_translation_summary(project_id)
    except FileNotFoundError:
        return None
    total, done = summary.total_paragraphs, summary.translated_paragraphs
    return done, (min(100, done * 100 // total) if total else 0)


def _translation_state(pm: ProjectManager, project_id: str, variant_ids: List[str],
                       primary_target: Optional[str] = None) -> Tuple[ArticleStatus, int]:
    """只看主译本（services/article_primary.py）；主译本在跑或在等术语确认时照旧显示。"""
    main = _progress(pm, project_id)
    if main is None:
        return "not_imported", 0  # 列清单和这里之间项目被删了
    main_done, main_percent = main
    primary = article_primary.resolve_primary(pm, project_id, variant_ids, primary_target=primary_target,
                                              main_started=article_primary.started(project_id, main_done))
    percent = main_percent if primary == project_id else (_progress(pm, primary) or (0, 0))[1]
    active = translation_run_registry.get_active_run(primary)
    if active is not None:
        return ("awaiting_terms" if _awaiting_terms(pm, primary, active.run_id) else "translating"), percent
    if percent >= 100:
        return "translated", 100
    if percent:
        return "partial", percent
    return "imported", 0


def article_state(pm: ProjectManager, project: ProjectListSummary,
                  variant_ids: List[str]) -> Tuple[ArticleStatus, int, Optional[str]]:
    """(状态, 进度, 标记已发送的时间)。标过已发送就显示 sent，进度照旧给。Muse 自动化也用。"""
    status, progress = _translation_state(pm, project.id, variant_ids, project.primary_target)
    sent = article_sent.read(pm, project.id) if status != "not_imported" else None
    return ("sent" if sent else status), progress, (sent["at"] if sent else None)


def _desk_editions(pm: ProjectManager) -> Dict[str, DeskEdition]:
    """Keep links to validated, owner-visible copies separate from editable projects."""
    from . import review, wechat_articles

    try:
        desk = review.cached_desk()
        if desk is None:
            return {}
        rows = review_shelf.rows(desk, wechat_articles.root(), wechat_articles._layout_info, pm=pm, mains=None)
        result = {
            slug: DeskEdition(task=row["id"], kind=row["archiveKind"], title=row["title"],
                              excerpt="节选" in row["title"] or "节选" in row["note"])
            for row in rows if (slug := slug_of(row["url"]))
        }
        return result if review.cached_desk() is desk else {}
    except Exception as exc:
        logging.getLogger(__name__).warning("Article archive unavailable (%s)", type(exc).__name__)
        return {}


def _to_article(
    pm: ProjectManager, post: LibraryPost, project: Optional[ProjectListSummary], variant_ids: List[str],
    state: Optional[Tuple[ArticleStatus, int, Optional[str]]] = None,
) -> SubstackArticle:
    article = SubstackArticle(
        title=post.title,
        subtitle=post.subtitle,
        slug=post.slug,
        url=post.url,
        post_date=post.post_date,
        is_paid=post.is_paid,
        cover_image=post.cover_image,
        wordcount=post.wordcount,
        zh_title=post.zh_title,
        zh_summary=post.zh_summary,
    )
    if project is not None:
        status, progress, sent_at = state or article_state(pm, project, variant_ids)
        if status != "not_imported":
            article.project_id, article.status, article.progress, article.sent_at = project.id, status, progress, sent_at
    return article


@router.get("/articles", response_model=SubstackArticlePage)
async def list_articles(
    pm: ProjectManagerDep,
    library: SubstackLibraryDep,
    offset: int = Query(0, ge=0),
    limit: int = Query(24, ge=1, le=100),
    search: str = Query("", max_length=200),
    imported_filter: ArticleFilter = Query("all", alias="filter"),
):
    # 读服务器上存的清单；只有第一次（清单还是空的）才会当场把全部文章拉一遍
    try:
        await run_blocking(library.ensure_synced)
    except SubstackError as error:
        raise _to_api_error(error) from error
    library.start_digest_worker()

    editions = await asyncio.to_thread(_desk_editions, pm)
    def matches():
        if not editions or not search.strip():
            return library.posts(search)
        words = search.lower().split()
        found = []
        for post in library.posts():
            edition = editions.get(slug_of(post.url))
            if post.matches(words, extra_title=edition.title if edition else ""):
                found.append(post)
        return found

    posts = await asyncio.to_thread(matches)
    imported, variants = await asyncio.to_thread(_imported_projects, pm)

    def project_of(post: LibraryPost) -> Optional[ProjectListSummary]:
        return imported.get(article_key(post.url) or "")

    # 已导入的几十篇都要算状态（「未发送 / 已发送」要计数和筛选）；进度有缓存，不重读段落
    def states():
        result = {}
        for post in posts:
            project = project_of(post)
            if project is not None and post.url not in result:
                result[post.url] = article_state(pm, project, variants.get(project.id, []))
        return result

    state_of = await asyncio.to_thread(states)

    def kind(post: LibraryPost) -> str:
        state = state_of.get(post.url)
        if state is None or state[0] == "not_imported":
            return "archived" if slug_of(post.url) in editions else "not_imported"
        return {"sent": "sent", "translated": "unsent"}.get(state[0], "imported")

    kinds = [kind(post) for post in posts]
    counts = {
        "all": len(posts),
        "not_imported": kinds.count("not_imported"),
        "imported": len(posts) - kinds.count("not_imported") - kinds.count("archived"),
        "unsent": kinds.count("unsent"),
        "sent": kinds.count("sent"),
    }
    if "archived" in kinds:
        counts["archived"] = kinds.count("archived")
    if imported_filter == "imported":
        posts = [post for post, k in zip(posts, kinds) if k not in ("not_imported", "archived")]
    elif imported_filter != "all":
        posts = [post for post, k in zip(posts, kinds) if k == imported_filter]

    def to_article(post: LibraryPost) -> SubstackArticle:
        project = project_of(post)
        article = _to_article(pm, post, project, variants.get(project.id, []) if project else [], state_of.get(post.url))
        if edition := editions.get(slug_of(post.url)):
            article.edition = edition
            if not article.project_id:
                article.status = "archived"
        return article

    page = posts[offset:offset + limit]
    articles = await asyncio.to_thread(lambda: [to_article(post) for post in page])
    return SubstackArticlePage(
        articles=articles,
        next_offset=offset + limit if offset + limit < len(posts) else None,
        total=len(posts),
        pending_digests=library.pending_digests(),
        digesting=library.digest_running(),
        counts=counts,
    )


@router.post("/articles/sync", response_model=SubstackSyncResult)
@limiter.limit("10/minute")
async def sync_articles(
    request: Request,
    library: SubstackLibraryDep,
    full: bool = Query(False),
):
    """平时只看 Substack 最新一页有没有新文章；full=true 把全部清单重新拉一遍。"""
    try:
        added = await run_blocking(library.sync, full=full)
    except SubstackError as error:
        raise _to_api_error(error) from error
    library.start_digest_worker()
    return SubstackSyncResult(added=added, total=library.count())


@router.post("/lookup", response_model=ArticleLookupResponse)
@limiter.limit("60/minute")
async def lookup_articles(request: Request, body: ArticleLookupRequest, pm: ProjectManagerDep):
    """Slack 里贴的文章链接导入过没有、翻到哪了（不联网，只查本地项目）。"""
    def lookup() -> List[ArticleLookupItem]:
        imported, variants = _imported_projects(pm)
        editions = _desk_editions(pm)
        items = []
        for url in body.urls:
            try:
                normalized = normalize_article_url(url)
                key = article_key(normalized)
                edition = editions.get(slug_of(normalized))
            except SubstackError:
                key = edition = None
            project = imported.get(key or "")
            if project is None:
                items.append(ArticleLookupItem(url=url, edition=edition, status="archived" if edition else "not_imported"))
                continue
            status, progress, _sent_at = article_state(pm, project, variants.get(project.id, []))
            items.append(ArticleLookupItem(url=url, project_id=None if status == "not_imported" else project.id,
                                           status=status, progress=progress, edition=edition))
        return items

    return ArticleLookupResponse(items=await run_blocking(lookup))


@router.get("/projects/{project_id}/slack-source")
async def project_slack_source(project_id: str, pm: ProjectManagerDep):
    """这篇是从哪个 Slack thread 导入的；没有就是 null。"""
    return {"slack": await run_blocking(article_slack_source.read, pm, project_id)}


@router.post("/import", response_model=SubstackImportResponse)
@limiter.limit("20/minute")
async def import_article(
    request: Request,
    body: SubstackImportRequest,
    pm: ProjectManagerDep,
    client: SubstackClientDep,
):
    project, already_imported = await import_substack_article(pm, client, body.url, body.name)
    if body.slack is not None and article_slack_source.valid(body.slack.channel_id, body.slack.thread_ts):
        await run_blocking(article_slack_source.remember, pm, project.id, body.slack.channel_id,
                           body.slack.thread_ts, body.slack.channel_name)
    return SubstackImportResponse(project=_build_project_response(project), already_imported=already_imported)


async def import_substack_article(pm: ProjectManager, client: SubstackClient, url: str,
                                  name: Optional[str] = None):
    """导入一篇文章，返回（项目，是否早就导入过）。已导入过的直接返回原项目，不重复下载。

    Muse 自动化（routers/automation.py）也走这里。
    """
    try:
        requested_url = normalize_article_url(url)
    except SubstackError as error:
        raise _to_api_error(error) from error

    imported, _variants = await asyncio.to_thread(_imported_projects, pm)
    existing = imported.get(article_key(requested_url) or "")
    if existing is not None:
        return existing, True

    try:
        article = await run_blocking(client.fetch_article, requested_url)
    except SubstackError as error:
        raise _to_api_error(error) from error

    # 分享链接（open.substack.com 等）跳转后才知道真正的原文地址，再查一次
    existing = imported.get(article_key(article.url) or "")
    if existing is not None:
        return existing, True

    def stage_and_create():
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / f"{article.slug}.html"
            source_path.write_text(article.html, encoding="utf-8")
            return pm.create((name or "").strip() or article.title, str(source_path))

    try:
        meta = await run_blocking(stage_and_create)
    except ValueError as error:
        if "already exists" in str(error):
            raise APIException(
                status_code=409,
                detail=f"已经有同名项目「{article.title}」，请换个项目名再导入",
                error_code="PROJECT_EXISTS",
            ) from error
        raise APIException(status_code=400, detail=str(error), error_code="BAD_REQUEST") from error
    return meta, False


@router.get("/cookie", response_model=SubstackCookieStatus)
async def get_cookie_status(client: SubstackClientDep):
    configured = await asyncio.to_thread(client.cookie_store.is_configured)
    return SubstackCookieStatus(configured=configured, domain=client.cookie_store.domain)


@router.put("/cookie", response_model=SubstackCookieStatus)
@limiter.limit("10/minute")
async def save_cookie(request: Request, body: SubstackCookieRequest, client: SubstackClientDep):
    # 只回状态，永不回显 cookie 本身
    try:
        await asyncio.to_thread(client.cookie_store.save, body.cookie)
    except SubstackError as error:
        raise _to_api_error(error) from error
    return SubstackCookieStatus(configured=True, domain=client.cookie_store.domain)
