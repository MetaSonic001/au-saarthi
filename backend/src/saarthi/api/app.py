"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from saarthi.api import admin, public
from saarthi.api.security import SecurityHeaders
from saarthi.config import Settings, get_settings
from saarthi.ingest.recheck import close_orphan_runs, recheck_radar
from saarthi.ops.logging import setup_logging
from saarthi.ops.maintenance import start_scheduler
from saarthi.providers.llm import LLM
from saarthi.rag.engine import Engine
from saarthi.runtime import Runtime, build_runtime

log = structlog.get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[4]
WIDGET_DIST = Path(os.environ.get("SAARTHI_WIDGET_DIR") or REPO_ROOT / "widget" / "dist")


class FreshStatic(StaticFiles):
    """Pages and scripts are checked with the server on each load (a 304 when unchanged). Otherwise a browser pairs the
    new admin page with the script it kept from before an update, and the console opens broken. Pages also name their
    scripts with a version, so a copy a browser saved long ago (with older masking rules, say) is never used again."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        path = Path(args[0] if args else kwargs["full_path"])
        r = super().file_response(*args, **kwargs)
        if path.suffix == ".html":

            def stamp(m: re.Match[str]) -> str:
                script = path.parent / m.group(1)
                return f'src="{m.group(1)}?v={script.stat().st_mtime_ns:x}"' if script.is_file() else m.group(0)

            r = HTMLResponse(re.sub(r'src="([\w.-]+\.js)"', stamp, path.read_text(encoding="utf-8")))
        if path.name != "admin.html":  # the console page is never stored (security.py)
            r.headers["cache-control"] = "no-cache"
        return r


def create_app(settings: Settings | None = None, *, runtime: Runtime | None = None, llm: LLM | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(json_logs=settings.env != "dev")

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
        rt = runtime or await build_runtime(settings, llm=llm)
        app.state.rt = rt
        app.state.engine = Engine(rt)
        app.state.bg = set()
        # Flags stored under older rules (or made untrue by a later crawl) are re-checked before anyone sees them.
        try:
            await close_orphan_runs(rt)
            await recheck_radar(rt)
        except Exception as exc:
            log.warning("api.radar_recheck_failed", error=repr(exc))
        await app.state.engine.refresh_conflicts()
        # Embedded mode builds its in-memory search mirror now (~40 s for 44k passages), not on the first customer's question.
        await rt.vectors.warm()
        # One throwaway search loads the query embedder and the BM25 index, so the first customer doesn't wait ~10 s.
        try:
            t_warm = time.perf_counter()
            await app.state.engine.retriever.search(["fixed deposit interest rate"], "fixed deposit interest rate", k=3)
            log.info("api.search_warm", ms=round((time.perf_counter() - t_warm) * 1000))
        except Exception as exc:
            log.warning("api.search_warm_failed", error=repr(exc))
        sched = start_scheduler(rt) if settings.scheduler_enabled else None
        log.info("api.ready", env=settings.env, llm=rt.llm.name, index=rt.vectors.collection)
        yield
        if sched:
            sched.shutdown(wait=False)
        if rt.crawl_job and rt.crawl_job.active:  # end between two pages, not in the middle of one
            rt.crawl_job.stop("the server is restarting")
            await asyncio.wait(list(app.state.bg), timeout=10)
        for t in list(app.state.bg):
            t.cancel()
        if runtime is None:
            await rt.aclose()

    app = FastAPI(
        title="AU Saarthi API",
        version="1.0.0",
        description="Grounded, cited, multilingual search assistant for AU Small Finance Bank's public website.",
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "prod" else None,
        redoc_url=None,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(
        CORSMiddleware,
        allow_private_network=True,
        allow_origins=settings.allowed_origins,
        allow_origin_regex=settings.allowed_origin_regex or None,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type", "x-request-id", "x-admin-key", "x-capture-token", "authorization"],
        max_age=600,
    )
    app.include_router(public.router)
    app.include_router(admin.router)
    app.include_router(admin.capture_router)
    app.include_router(admin.login_router)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("api.unhandled", path=request.url.path)
        return JSONResponse({"detail": "internal error"}, status_code=500)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request) -> Any:
        rt: Runtime = request.app.state.rt
        checks = {"db": False, "vectors": False, "cache": await rt.cache.ping()}
        try:
            await asyncio.wait_for(rt.db.count(admin.Page), 2)
            checks["db"] = True
        except Exception:
            pass
        try:
            checks["vectors"] = bool(await asyncio.wait_for(rt.vectors.ping(), 2)) and (await asyncio.wait_for(rt.vectors.count(), 2)) >= 0
        except Exception:
            checks["vectors"] = False
        ok = all(checks.values())
        return JSONResponse({"ready": ok, **checks}, status_code=200 if ok else 503)

    if settings.expose_metrics:

        @app.get("/metrics", include_in_schema=False)
        async def metrics(request: Request) -> PlainTextResponse:
            # Open to a scraper on the server itself; from anywhere else (e.g. through CloudFront) admin only.
            host = request.client.host if request.client else ""
            if request.headers.get("x-forwarded-for") or host not in ("127.0.0.1", "::1"):
                await admin.admin(request)
            return PlainTextResponse(generate_latest().decode(), media_type=CONTENT_TYPE_LATEST)

    if WIDGET_DIST.exists():
        app.mount("/static", FreshStatic(directory=WIDGET_DIST), name="static")

        @app.get("/", include_in_schema=False)
        async def root() -> RedirectResponse:
            return RedirectResponse(f"/static/demo.html?v={(WIDGET_DIST / 'saarthi.js').stat().st_mtime_ns:x}" if (WIDGET_DIST / "saarthi.js").exists() else "/static/demo.html")

        @app.get("/admin", include_in_schema=False)
        async def admin_ui() -> RedirectResponse:
            return RedirectResponse("/static/admin.html")

    return app


def app_factory() -> FastAPI:  # uvicorn --factory saarthi.api.app:app_factory
    return create_app()
