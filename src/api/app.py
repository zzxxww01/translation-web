"""Translation Agent API entrypoint."""

import asyncio
import os
from contextlib import asynccontextmanager
import logging
from dotenv import load_dotenv
from src.settings import settings


# Keep the runtime env aligned with `.env`, including proxy variables.
# Gemini transport selection depends on whether the process sees a proxy.
load_dotenv()

logger = logging.getLogger(__name__)
try:
    settings.validate_required_settings()
except ValueError as exc:
    logger.error("Configuration validation failed: %s", exc)
    raise RuntimeError(str(exc)) from exc

import subprocess
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .release_identity import release_identity
from .middleware import LimitUploadSize, LoggingMiddleware, register_error_handlers
from .middleware.rate_limit import limiter, RateLimitExceeded, _rate_limit_exceeded_handler
from .routers import (
    automation,
    publications,
    confirmation,
    consistency,
    glossary,
    image_cleanup,
    models,
    post_drafts,
    project_glossary,
    projects,
    quality_report,
    segmentation,
    slack,
    slack_inbox,
    leaf,
    leaf_intake,
    review,
    substack,
    tasks,
    tools,
    translate,
    wechat_format,
    wechat_articles,
    workbench,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Slack 页的本地副本：服务一起来就开始后台同步（只拉新的）；没配凭证或在跑测试就不起
    agent_task = None
    leaf_tasks = []
    if not os.environ.get("PYTEST_CURRENT_TEST") and Path(settings.slack_credentials_file).is_file():
        slack_inbox.get_slack_inbox()
        leaf_tasks = [asyncio.create_task(leaf.loop("tick", 3)), asyncio.create_task(leaf.loop("sync", 60))]
        # Keep explicitly accepted jobs. Only the review worker selects new Slack work.
        leaf_tasks.append(asyncio.create_task(leaf_intake.loop(True)))
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        leaf_tasks.extend(asyncio.create_task(loop()) for loop in (review.history, review.worker, review.monthly, review.prepare_followups))
        # Muse 交给 Claude / Codex / agy 翻的文章：翻完自动导回成译本（重启后接着看没导完的）
        agent_task = asyncio.create_task(automation.agent_translate_loop())
        leaf_tasks.append(asyncio.create_task(publications.loop()))
        leaf_tasks.append(asyncio.create_task(wechat_articles.loop()))
    yield
    for task in (agent_task, *leaf_tasks):
        if task:
            task.cancel()


app = FastAPI(
    title="Translation Agent API",
    description="High-quality translation platform API",
    version="2.0.0",
    lifespan=lifespan,
)

# 增加请求体大小限制（支持大文档）
MAX_REQUEST_SIZE = 100 * 1024 * 1024  # 100MB

app.add_middleware(LimitUploadSize, max_request_size=MAX_REQUEST_SIZE)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:54321,http://127.0.0.1:54321").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(LoggingMiddleware)

# 速率限制（公网环境必须）
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

register_error_handlers(app)


app.include_router(translate.router, prefix="/api", tags=["translate"])
app.include_router(models.router, prefix="/api", tags=["models"])
app.include_router(glossary.router, prefix="/api", tags=["glossary"])
app.include_router(project_glossary.router, prefix="/api", tags=["projects"])
app.include_router(confirmation.router, prefix="/api", tags=["confirmation"])
app.include_router(projects.router, prefix="/api", tags=["projects"])
app.include_router(image_cleanup.router, prefix="/api", tags=["image-cleanup"])
app.include_router(quality_report.router, tags=["quality-report"])
app.include_router(slack.router, prefix="/api", tags=["slack"])
app.include_router(slack_inbox.router, prefix="/api", tags=["slack-inbox"])
app.include_router(leaf.router, prefix="/api", tags=["leaf"])
app.include_router(leaf_intake.router, prefix="/api", tags=["leaf"])
app.include_router(review.router, prefix="/api", tags=["review"])
app.include_router(post_drafts.router, prefix="/api", tags=["post-drafts"])
app.include_router(tools.router, prefix="/api", tags=["tools"])
app.include_router(tasks.router, prefix="/api", tags=["tasks"])
app.include_router(consistency.router, prefix="/api", tags=["consistency"])
app.include_router(segmentation.router, prefix="/api", tags=["segmentation"])
app.include_router(wechat_format.router, prefix="/api", tags=["wechat"])
app.include_router(wechat_articles.router, tags=["wechat"])
app.include_router(substack.router, prefix="/api", tags=["substack"])
app.include_router(workbench.router, prefix="/api", tags=["workbench"])
# Muse 自动化：不在 /api 下，nginx 不转发，只给本机 CLI 用
app.include_router(automation.router, tags=["automation"])


frontend_dist_path = Path(__file__).parent.parent.parent / "web" / "frontend" / "dist"


class OptimizedStaticFiles(StaticFiles):
    """StaticFiles that skip source map requests."""

    def lookup_path(self, path: str):
        if path.endswith(".map"):
            return "", None
        return super().lookup_path(path)


class SafeStaticFiles(StaticFiles):
    """StaticFiles that gracefully ignore invalid paths on Windows."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # This mount contains uploaded documents, not trusted SPA assets.
        # A direct source.html or SVG navigation must never gain app-origin JS.
        response.headers.update({
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'self'",
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        })
        return response

    def lookup_path(self, path: str):
        try:
            return super().lookup_path(path)
        except OSError as exc:
            import logging
            logging.getLogger(__name__).debug("SafeStaticFiles: ignoring OSError for path %r: %s", path, exc)
            return "", None


# 只看 dist/ 是否存在不够：构建中途失败（例如 2 GB 机器上 vite 爆内存）会留下只有 vite.svg 的 dist/，
# StaticFiles 在 import 时就会因为 assets/ 不存在而抛错，后端整个起不来。按 assets/ 判断，
# 半成品 dist 和没有 dist 一样：只提供 API，不挂前端。
if (frontend_dist_path / "assets").is_dir():
    app.mount(
        "/assets",
        OptimizedStaticFiles(directory=str(frontend_dist_path / "assets")),
        name="assets",
    )
    app.mount("/static", StaticFiles(directory=str(frontend_dist_path)), name="static")

projects_path = Path(__file__).parent.parent.parent / "projects"
projects_path.mkdir(parents=True, exist_ok=True)  # 确保目录存在
app.mount("/projects", SafeStaticFiles(directory=str(projects_path)), name="projects")


@app.get("/api/release", tags=["system"])
async def release_info():
    """Identity captured by this backend process at import time."""
    return JSONResponse(release_identity(), headers={"Cache-Control": "no-store"})


@app.get(
    "/api/health",
    summary="Health check",
    description="Check whether the API service is running",
    tags=["system"],
)
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "Translation Agent API"}


@app.get(
    "/",
    response_class=HTMLResponse,
    summary="Web UI",
    description="Return the Translation Agent web UI",
    tags=["system"],
    include_in_schema=False,
)
async def root():
    """Return the React frontend app."""
    index_path = frontend_dist_path / "index.html"
    if index_path.exists():
        return FileResponse(index_path)

    return HTMLResponse(
        "<h1>Translation Agent API</h1><p>Frontend not built. Run <code>cd web/frontend && npm run build</code></p>"
    )


@app.get("/api/docs-toggle", include_in_schema=False)
async def docs_toggle():
    """Return whether docs are enabled."""
    return {"enabled": True}


def _collect_port_connections(port: int) -> list[str]:
    """Collect active netstat lines for a given port without using shell pipelines."""
    try:
        result = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            check=False,
        )
        lines = result.stdout.splitlines() if result.stdout else []
    except Exception:
        return []

    needle = f":{port}"
    return [line.strip() for line in lines if needle in line]


@app.get("/api/system/connections")
async def connection_status():
    """Return basic connection stats for the API port."""
    try:
        connections = await asyncio.to_thread(_collect_port_connections, 54321)
        # 安全:仅返回聚合计数,不再回传 netstat 原始行(含本机/对端 IP:Port 与 PID,
        # 属未授权信息泄露,见审计 U8)。
        return {
            "active_connections": len(connections),
            "status": "healthy" if len(connections) < 10 else "warning",
        }
    except Exception as exc:
        return {"error": str(exc)}


@app.get(
    "/{full_path:path}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def spa_fallback(full_path: str):
    """Serve index.html for non-API routes."""
    if full_path.startswith("api/") or full_path.startswith("assets/"):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "Not Found"}, status_code=404)

    index_path = frontend_dist_path / "index.html"
    if index_path.exists():
        return FileResponse(index_path)

    return HTMLResponse(
        "<h1>Translation Agent API</h1><p>Frontend not built. Run <code>cd web/frontend && npm run build</code></p>"
    )
