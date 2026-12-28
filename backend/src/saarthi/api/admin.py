"""Admin API: crawl control and status, content radar, quality and funnel, kill switch, config and index
versions with rollback, audit log. Every state-changing call is written to the audit log."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from saarthi.agent import catalog
from saarthi.api.security import SESSION_COOKIE, AdminPrincipal, authenticate_admin, client_ip, make_session, verify_password
from saarthi.assist.service import PROMPT_REV
from saarthi.ingest.job import CrawlJob
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.ops.config_store import validate_config
from saarthi.ops.load import measure
from saarthi.ops.maintenance import purge_old_records
from saarthi.rag.pins import pin_terms
from saarthi.runtime import Runtime
from saarthi.storage.db import (
    AuditLog,
    ConflictRow,
    CrawlEvent,
    CrawlRun,
    IndexVersion,
    Interaction,
    NudgeLog,
    Page,
    PageFeedback,
    RankingPin,
    StaleItem,
    utcnow,
)

log = structlog.get_logger(__name__)


async def _live_session(request: Request, who: AdminPrincipal) -> AdminPrincipal:
    """A sign-in cookie counts only while its session is held server-side (signing out or expiry ends it)."""
    sid = who.get("sid")
    if sid and not await request.app.state.rt.cache.get(f"adminsess:{sid}"):
        raise HTTPException(401, "session ended; sign in again")
    return who


async def admin(request: Request) -> AdminPrincipal:
    return await _live_session(request, authenticate_admin(request, request.app.state.rt.settings))


async def _drained(request: Request) -> None:
    """Admin views read the interaction log, which is written just after each reply: wait for pending writes."""
    await request.app.state.rt.drain()


# Customer activity only: benchmark and load-test questions are logged with channel "test" and left out of the
# console's usage, quality and content-gap figures (they still count toward model spend, which is real money).
_CUSTOMER = func.coalesce(Interaction.versions["channel"].as_string(), "widget") != "test"

router = APIRouter(prefix="/v1/admin", tags=["admin"], dependencies=[Depends(admin), Depends(_drained)])


async def capture_principal(request: Request) -> AdminPrincipal:
    """Admin, or the capture-only token (lets a browser tab upload pages without holding the admin key)."""
    s = request.app.state.rt.settings
    tok = request.headers.get("x-capture-token")
    if tok and s.capture_token and hmac.compare_digest(tok.encode(), s.capture_token.get_secret_value().encode()):
        return AdminPrincipal(sub="capture-token")
    return await _live_session(request, authenticate_admin(request, s))


# ---- Password sign-in (proof of concept). Production signs in through the bank's SSO (OIDC) instead. ----
login_router = APIRouter(prefix="/v1/admin", tags=["admin"])
_LOGIN_PER_MIN, _MAX_FAILS, _USER_MAX_FAILS, _LOCK_S = 5, 10, 30, 900


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=256)


@login_router.post("/login")
async def login(request: Request, body: LoginIn) -> JSONResponse:
    rt = _rt(request)
    s = rt.settings
    if not s.admin_password_hash:
        raise HTTPException(404, "password sign-in is not enabled")
    ipk = hashlib.sha256(client_ip(request, s.trusted_proxies).encode()).hexdigest()[:24]
    userk = hashlib.sha256(body.username.strip().lower().encode()).hexdigest()[:24]
    fails_key = f"adminfail:{ipk}"
    user_fails_key = f"adminfail:user:{userk}"
    fails = int(await rt.cache.get(fails_key) or 0)
    user_fails = int(await rt.cache.get(user_fails_key) or 0)
    if fails >= _MAX_FAILS or user_fails >= _USER_MAX_FAILS:
        raise HTTPException(429, "Too many failed sign-ins. Try again in 15 minutes.", headers={"retry-after": str(_LOCK_S)})
    if await rt.cache.incr_window(f"adminlogin:{ipk}", 60) > _LOGIN_PER_MIN:
        raise HTTPException(429, "Too many sign-in attempts. Wait a minute.", headers={"retry-after": "60"})
    user_ok = hmac.compare_digest(body.username.strip().lower().encode(), s.admin_username.lower().encode())
    # Always run the (deliberately slow) hash check, so a wrong username takes as long as a wrong password.
    pw_ok = await asyncio.to_thread(verify_password, body.password, s.admin_password_hash.get_secret_value())
    if not (user_ok and pw_ok):
        await rt.cache.incr_ttl(fails_key, _LOCK_S)
        await rt.cache.incr_ttl(user_fails_key, _LOCK_S)
        await rt.db.audit(f"ip:{ipk[:8]}", "admin.login_failed")
        raise HTTPException(401, "Wrong username or password.")
    await rt.cache.delete(fails_key)
    await rt.cache.delete(user_fails_key)
    cookie, sid = make_session(s, s.admin_username)
    ttl = s.admin_session_hours * 3600
    await rt.cache.set(f"adminsess:{sid}", 1, ttl)
    await rt.db.audit(s.admin_username, "admin.login")
    resp = JSONResponse({"ok": True, "user": s.admin_username, "expires_in_s": ttl})
    resp.set_cookie(
        SESSION_COOKIE, cookie, max_age=ttl, path="/v1/admin", httponly=True, samesite="strict", secure=s.env == "prod" or request.url.scheme == "https"
    )
    return resp


@login_router.post("/logout")
async def logout(request: Request) -> JSONResponse:
    rt = _rt(request)
    try:
        who = authenticate_admin(request, rt.settings)
        if who.get("sid"):
            await rt.cache.delete(f"adminsess:{who['sid']}")
            await rt.db.audit(who.name, "admin.logout")
    except HTTPException:
        pass
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/v1/admin")
    return resp


@login_router.get("/session")
async def session(request: Request) -> dict[str, Any]:
    """Lets the console know whether its cookie is still good, and whether password sign-in is offered."""
    rt = _rt(request)
    out: dict[str, Any] = {"password_login": bool(rt.settings.admin_password_hash), "signed_in": False}
    try:
        who = await admin(request)
        out.update(signed_in=True, user=who.name)
    except HTTPException:
        pass
    return out


capture_router = APIRouter(prefix="/v1/admin", tags=["admin"])


def _rt(request: Request) -> Runtime:
    return request.app.state.rt


class CrawlIn(BaseModel):
    scope: Literal["updates", "prefix", "urls", "all"] = "updates"
    prefix: str | None = None
    urls: list[str] | None = None
    rebuild: bool = False
    fetch: bool = True


class CaptureItem(BaseModel):
    url: str = Field(max_length=1000)
    html: str = Field(max_length=3_000_000)


class FeatureIn(BaseModel):
    name: str
    value: bool
    note: str = ""


class ConfigIn(BaseModel):
    data: dict[str, Any]
    note: str = Field(min_length=3, max_length=500)


class StatusIn(BaseModel):
    # Maker-checker: the radar (maker) raises a flag; a person (checker) confirms it ("acknowledged": real, sent to
    # the content team), dismisses it ("dismissed": not an issue) or closes it ("resolved": fixed on the site).
    status: str = Field(pattern="^(open|acknowledged|dismissed|resolved)$")


SHOWN = ("open", "acknowledged")
_SECURE = re.compile(r"\[[A-Z ]+ hidden\]")
_BANKING = re.compile(
    r"bank|account|deposit|\bfd\b|\brd\b|loan|card|rate|interest|charge|fee|balance|branch|kyc|emi|nps|ppf|upi|cheque|"
    r"locker|insurance|mutual|overdraft|atm|ifsc|net ?banking|savings|current|salary|pension|tds|nri|"
    r"खाता|बैंक|ब्याज|जमा|लोन|ऋण|कार्ड|शुल्क|शाखा|बचत",
    re.I,
)
_ADVICE = re.compile(r"\bstocks?\b|shares?\b|crypto|bitcoin|should i (put|invest|buy)|which (mutual fund|fund|stock|share)", re.I)


def is_content_gap(question: str, last_missed: Any, answered_after: Any) -> bool:
    """A real gap: a banking question, not a refused secret (OTP / card / password), not investment advice, and not
    answered since (an old failure that today's build answers is not a gap)."""
    if _SECURE.search(question) or _ADVICE.search(question) or not _BANKING.search(question):
        return False
    return not (answered_after and last_missed and answered_after >= last_missed)


@router.get("/pulse")
async def pulse(request: Request) -> dict[str, str]:
    """Two short stamps that change when there is something new to show: `questions` (a customer asked, rated or
    clicked) and `site` (a crawl, a setting or a decision by the team). The console asks every few seconds and loads
    a screen again only when its stamp moved, so it stays live at almost no cost."""
    day = datetime.now(UTC) - timedelta(days=1)
    async with _rt(request).db.session() as s:
        asked = (await s.execute(select(func.max(Interaction.at), func.count(Interaction.feedback)).where(Interaction.at >= day))).one()
        clicks = (await s.execute(select(func.max(NudgeLog.id), func.max(NudgeLog.clicked_at)))).one()
        reported = (await s.execute(select(func.max(PageFeedback.id)))).scalar_one()
        audited = (await s.execute(select(func.max(AuditLog.id)))).scalar_one()
        run = (await s.execute(select(CrawlRun.id, CrawlRun.status).order_by(CrawlRun.id.desc()).limit(1))).one_or_none()
    stamp = lambda *xs: "-".join(str(x) for x in xs)  # noqa: E731
    return {
        "questions": stamp(*asked, *clicks, reported),
        "site": stamp(audited, *(run or ()), request.app.state.engine.breaker.is_open),
    }


@router.get("/overview")
async def overview(request: Request) -> dict[str, Any]:
    rt = _rt(request)
    async with rt.db.session() as s:
        by_status = dict((await s.execute(select(Page.status, func.count()).group_by(Page.status))).all())
        last_runs = (await s.execute(select(CrawlRun).order_by(CrawlRun.id.desc()).limit(10))).scalars().all()
        last_ok = (await s.execute(select(CrawlRun).where(CrawlRun.status.in_(["ok", "degraded"])).order_by(CrawlRun.id.desc()).limit(1))).scalar_one_or_none()
        open_conflicts = (await s.execute(select(func.count()).select_from(ConflictRow).where(ConflictRow.status.in_(SHOWN)))).scalar_one()
        stale = (await s.execute(select(func.count()).select_from(StaleItem).where(StaleItem.status.in_(SHOWN)))).scalar_one()
        since = datetime.now(UTC) - timedelta(days=7)
        chats = (
            await s.execute(select(func.count(), func.avg(Interaction.cost_usd), func.avg(Interaction.latency_ms)).where(Interaction.at >= since, _CUSTOMER))
        ).one()
        lat = [
            r[0] for r in (await s.execute(select(Interaction.latency_ms).where(Interaction.at >= since, _CUSTOMER, Interaction.status == "answered"))).all()
        ]
    lat.sort()
    p50 = lat[len(lat) // 2] if lat else None
    p95 = lat[int(len(lat) * 0.95) - 1] if len(lat) >= 20 else (lat[-1] if lat else None)
    version, cfg = await rt.config.active()
    engine = request.app.state.engine
    return {
        "pages": by_status,
        "chunks": await rt.vectors.count(),
        "index_version": rt.vectors.collection,
        "config_version": version,
        "generation_enabled": cfg.get("features", {}).get("generation", True) and not rt.settings.kill_switch,
        "breaker_open": engine.breaker.is_open,
        "crawl_running": rt.crawl_lock.locked() or bool(rt.crawl_job and rt.crawl_job.active),
        "last_successful_crawl": last_ok.finished_at if last_ok else None,
        "runs": [
            {
                "id": r.id,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "trigger": r.trigger,
                "scope": r.scope,
                "status": r.status,
                "stats": r.stats,
                "errors": r.errors[:5],
            }
            for r in last_runs
        ],
        "open_conflicts": open_conflicts,
        "open_stale": stale,
        "week": {"chats": chats[0], "avg_cost_usd": round(chats[1] or 0, 6), "avg_latency_ms": round(chats[2] or 0, 1), "p50_ms": p50, "p95_ms": p95},
        "llm": {"provider": rt.llm.name, "answer_model": rt.settings.llm_model_answer, "fast_model": rt.settings.llm_model_fast},
    }


def _job(rt: Runtime, who: str) -> CrawlJob:
    return CrawlJob(rt.settings, started_by=who, customers=lambda: rt.asking)


@router.post("/crawl")
async def trigger_crawl(body: CrawlIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """Start a content update. `updates` (the default) reads AU's site map and refreshes only the pages that are new or
    changed; `prefix` / `urls` refresh a section or given pages. All of these run page by page beside customers and can
    be stopped. `all` and `rebuild` process the whole site at once and are refused on a server that answers customers."""
    rt = _rt(request)
    if rt.crawl_lock.locked() or (rt.crawl_job and rt.crawl_job.active):
        raise HTTPException(409, "an update is already running")
    if (body.scope == "all" or body.rebuild) and not rt.settings.crawl_full_in_api:
        raise HTTPException(
            409,
            "A whole-site rebuild takes every CPU core for hours, so it does not run on the server that answers customers. "
            "Use 'Check for updates' here, or run `saarthi crawl` on another machine and import its snapshot.",
        )
    if body.scope in ("prefix", "urls") and not (body.prefix if body.scope == "prefix" else body.urls):
        raise HTTPException(422, "say which section or pages to refresh")
    await rt.db.audit(who.name, "crawl.trigger", **body.model_dump())
    job = rt.crawl_job = _job(rt, f"admin:{who.name}")

    async def work() -> None:
        try:
            if body.scope == "updates":
                from saarthi.ingest.update import check

                job.note = "reading AU's site map"
                plan = await check(rt, live=body.fetch)
                urls = [e.url for e in plan.entries()]
                if not urls:
                    return job.finish("done", "nothing new: every page on AU's site map is already up to date")
                job.checked = {
                    "new": len(plan.new),
                    "changed": len(plan.changed),
                    "saved": len(plan.saved),
                    "retry": len(plan.retry),
                    "rates": len(plan.rates),
                    "live": plan.live,
                }
                await IngestPipeline(rt).update(plan.entries(), trigger=job.started_by, scope="new and changed pages", fetch=body.fetch, job=job)
            else:
                await IngestPipeline(rt).run(
                    trigger=job.started_by,
                    urls=body.urls if body.scope == "urls" else None,
                    prefix=body.prefix if body.scope == "prefix" else None,
                    rebuild=body.rebuild,
                    fetch=body.fetch,
                    job=job,
                )
            await request.app.state.engine.sync(force=True)
        except Exception as exc:
            log.exception("admin.crawl_failed")
            job.finish("failed", repr(exc)[:200])
        finally:
            if job.active:
                job.finish("done")

    request.app.state.bg.add(t := asyncio.create_task(work()))
    t.add_done_callback(request.app.state.bg.discard)
    return {"started": True}


@router.get("/crawl")
async def crawl_status(request: Request) -> dict[str, Any]:
    rt = _rt(request)
    now = await measure(0.2)
    return {
        "job": rt.crawl_job.view() if rt.crawl_job else None,
        "server": {"cpu_pct": now.cpu_pct, "memory_pct": now.memory_pct, "answering": rt.asking},
        "limits": {
            "cpu_pct": rt.settings.crawl_max_cpu_pct,
            "memory_pct": rt.settings.crawl_max_memory_pct,
            "minutes": rt.settings.crawl_max_minutes,
            "pages": rt.settings.crawl_max_update_pages,
            "seconds_between_pages": rt.settings.crawl_delay_s,
        },
        "full_rebuild_here": rt.settings.crawl_full_in_api,
    }


@router.post("/crawl/{action}")
async def crawl_control(action: Literal["stop", "pause", "resume"], request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    job = _rt(request).crawl_job
    if not job or not job.active:
        raise HTTPException(409, "no update is running")
    if action == "stop":
        job.stop(f"stopped by {who.name}")
    else:
        job.pause(action == "pause")
    await _rt(request).db.audit(who.name, f"crawl.{action}", done=job.done, total=job.total)
    return job.view()


@router.post("/coverage/check")
async def coverage_check(request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """Read AU's site map now and say what an update would do. Nothing is fetched beyond the site map or indexed."""
    from saarthi.ingest.update import check

    plan = await check(_rt(request), live=True)
    await _rt(request).db.audit(who.name, "coverage.check", live=plan.live, new=len(plan.new), changed=len(plan.changed))
    return {
        "live": plan.live,
        "checked_at": plan.checked_at,
        "on_site": plan.on_site,
        "new": len(plan.new),
        "changed": len(plan.changed),
        "saved": len(plan.saved),
        "retry": len(plan.retry),
        "rates": len(plan.rates),
        "gone": len(plan.gone),
        "errors": plan.errors[:5],
    }


@router.get("/coverage")
async def coverage_tree(request: Request, product: str | None = None) -> dict[str, Any]:
    """Departments and products with page counts; with ?product=, that product's pages."""
    from saarthi.ingest.coverage import coverage, slim

    tree = await coverage(_rt(request))
    if product is None:
        return slim(tree)
    for d in tree["departments"]:
        for p in d["products"]:
            if p["id"] == product:
                return {**p, "pages": p["pages"][:500], "department": d["name"]}
    raise HTTPException(404, "no such product")


@capture_router.post("/capture")
async def capture(items: list[CaptureItem], request: Request, index: bool = False, who: AdminPrincipal = Depends(capture_principal)) -> dict[str, Any]:
    """Accept pages captured by an ordinary browser when the CDN blocks automated fetching.

    With ?index=true the pages are indexed right away (incremental, from the uploaded copy: nothing is
    fetched from the bank's site), so a page is answerable seconds after someone opened it.
    """
    rt = _rt(request)
    saved, rejected = [], []
    for it in items[:200]:
        try:
            saved.append(await save_capture(rt, it.url, it.html))
        except ValueError as exc:
            rejected.append({"url": it.url, "reason": str(exc)})
    if saved:
        await rt.db.audit(who.name, "capture.upload", count=len(saved))
        if index:
            _queue_index(request, saved)
    return {"saved": len(saved), "rejected": rejected, "indexing": bool(saved and index)}


def _queue_index(request: Request, urls: list[str]) -> None:
    """Debounced: captures arriving close together are indexed in one incremental run."""
    st = request.app.state
    pending: set[str] = getattr(st, "capture_pending", None) or set()
    st.capture_pending = pending
    first = not pending
    pending.update(urls)
    if not first:
        return
    rt = _rt(request)

    async def job() -> None:
        await asyncio.sleep(3)
        while rt.crawl_lock.locked():  # noqa: ASYNC110 - the pipeline takes the lock itself; wait for a running crawl
            await asyncio.sleep(2)
        batch = sorted(pending)
        pending.clear()
        try:
            rt.crawl_job = _job(rt, "capture")
            await IngestPipeline(rt).run(trigger="capture", urls=batch, fetch=False, job=rt.crawl_job)
            await st.engine.sync(force=True)
        except Exception:
            log.exception("capture.index_failed")

    st.bg.add(t := asyncio.create_task(job()))
    t.add_done_callback(st.bg.discard)


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int, request: Request, kind: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    async with _rt(request).db.session() as s:
        q = select(CrawlEvent).where(CrawlEvent.run_id == run_id)
        if kind:
            q = q.where(CrawlEvent.kind == kind)
        rows = (await s.execute(q.order_by(CrawlEvent.id.desc()).limit(min(limit, 1000)))).scalars().all()
    return [{"url": r.url, "kind": r.kind, "detail": r.detail, "at": r.at} for r in rows]


@router.get("/pages")
async def pages(request: Request, status: str | None = None, q: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    async with _rt(request).db.session() as s:
        query = select(Page)
        if status:
            query = query.where(Page.status == status)
        if q:
            query = query.where(Page.url.contains(q))
        total = (await s.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
        rows = (await s.execute(query.order_by(Page.url).limit(min(limit, 500)).offset(offset))).scalars().all()
    return {
        "total": total,
        "items": [
            {
                "url": p.url,
                "status": p.status,
                "title": p.title,
                "type": p.page_type,
                "http": p.http_status,
                "last_crawled": p.last_crawled,
                "last_changed": p.last_changed,
                "sitemap_lastmod": p.sitemap_lastmod,
                "duplicate_of": p.duplicate_of,
                "near_duplicate_of": p.near_duplicate_of,
                "chunks": p.chunk_count,
                "error": p.error,
                "flags": p.flags,
            }
            for p in rows
        ],
    }


@router.get("/radar")
async def radar(request: Request) -> dict[str, Any]:
    from saarthi.ingest.coverage import nothing_there, page_state

    async with _rt(request).db.session() as s:
        conflicts = (
            (await s.execute(select(ConflictRow).where(ConflictRow.status.in_(SHOWN)).order_by(ConflictRow.severity, ConflictRow.last_seen.desc()).limit(200)))
            .scalars()
            .all()
        )
        stale = (await s.execute(select(StaleItem).where(StaleItem.status.in_(SHOWN)).order_by(StaleItem.seen_at.desc()).limit(200))).scalars().all()
        dups = (await s.execute(select(Page).where(Page.status == "duplicate").limit(200))).scalars().all()
        near = (await s.execute(select(Page).where(Page.near_duplicate_of.is_not(None)).limit(200))).scalars().all()
        quarantined = (await s.execute(select(Page).where(Page.status == "quarantined"))).scalars().all()
        blocked = (await s.execute(select(Page).where(Page.status.in_(["blocked", "error"])).limit(200))).scalars().all()
        old = datetime.now(UTC) - timedelta(days=2)
        not_refreshed = (await s.execute(select(Page).where(Page.status == "ok", Page.last_crawled < old).limit(200))).scalars().all()
        removed = (await s.execute(select(Page).where(Page.status == "removed").order_by(Page.last_crawled.desc()).limit(200))).scalars().all()
        thin = (await s.execute(select(Page).where(Page.status == "ok", Page.chunk_count <= 1).limit(200))).scalars().all()
        pending = (await s.execute(select(Page).where(Page.status == "new").limit(200))).scalars().all()
        dup_titles = (
            await s.execute(
                select(Page.title, func.count(), func.group_concat(Page.url) if _sqlite(request) else func.string_agg(Page.url, ","))
                .where(Page.status == "ok", Page.title != "")
                .group_by(Page.title)
                .having(func.count() > 1)
                .limit(100)
            )
        ).all()
        by_status = dict((await s.execute(select(Page.status, func.count()).group_by(Page.status))).all())
        since = datetime.now(UTC) - timedelta(days=7)
        missed = (
            await s.execute(
                select(Interaction.question_masked, func.count(), func.max(Interaction.at))
                .where(
                    Interaction.at >= since,
                    _CUSTOMER,
                    Interaction.status == "not_found",
                    Interaction.intent == "information",
                    # Only failures of the answer logic running now: an older build's miss may be answered today.
                    Interaction.versions["prompt"].as_string() == PROMPT_REV,
                )
                .group_by(Interaction.question_masked)
            )
        ).all()
        answered_at = dict(
            (
                await s.execute(
                    select(Interaction.question_masked, func.max(Interaction.at))
                    .where(Interaction.question_masked.in_([q for q, _, _ in missed]), Interaction.status == "answered")
                    .group_by(Interaction.question_masked)
                )
            ).all()
        )
        last_crawl = (await s.execute(select(func.max(CrawlRun.finished_at)))).scalar()
    usable = sum(n for st, n in by_status.items() if st not in ("excluded", "duplicate", "removed"))
    gaps = sorted(((q, n) for q, n, last in missed if is_content_gap(q, last, answered_at.get(q))), key=lambda x: -x[1])[:15]
    return {
        "as_of": last_crawl,
        "coverage": {
            "pages_by_status": by_status,
            "indexed": by_status.get("ok", 0),
            "known_pages": usable,
            "coverage_pct": round(100 * by_status.get("ok", 0) / usable, 1) if usable else 0.0,
        },
        "removed": [{"url": p.url, "last_crawled": p.last_crawled} for p in removed],
        "thin": [{"url": p.url, "title": p.title, "chunks": p.chunk_count} for p in thin],
        "pending": [{"url": p.url} for p in pending],
        "duplicate_titles": [{"title": t, "count": n, "urls": (urls or "").split(",")[:10]} for t, n, urls in dup_titles],
        "content_gaps": [{"question": q, "count": n} for q, n in gaps],
        "conflicts": [
            {"id": c.id, "key": c.key, "values": c.values, "severity": c.severity, "status": c.status, "first_seen": c.first_seen, "last_seen": c.last_seen}
            for c in conflicts
        ],
        "stale": [{"id": x.id, "url": x.url, "sentence": x.sentence, "reason": x.reason, "detail": x.detail, "status": x.status} for x in stale],
        "duplicates": [{"url": p.url, "duplicate_of": p.duplicate_of} for p in dups],
        "near_duplicates": [{"url": p.url, "near_duplicate_of": p.near_duplicate_of} for p in near],
        "quarantined": [{"url": p.url, "flags": p.flags} for p in quarantined],
        "failing": [
            {"url": p.url, "status": p.status, "error": p.error, "http": p.http_status, "why": page_state(p.url, p.status, p.error, 0, False)[1]}
            for p in blocked
            if not nothing_there(p.url, p.error)
        ],
        "not_refreshed_48h": [{"url": p.url, "last_crawled": p.last_crawled} for p in not_refreshed],
    }


def _sqlite(request: Request) -> bool:
    return _rt(request).settings.database_url.startswith("sqlite")


CHANGE_KINDS = ("new", "changed", "removed", "fact_changed", "fact_added", "fact_removed")


@router.get("/changes")
async def changes(request: Request, runs: int = 5) -> list[dict[str, Any]]:
    """What changed on the website in the last crawls: pages added / updated / removed and rate, fee or
    limit values that changed (old → new). Saarthi already answers from the new content."""
    async with _rt(request).db.session() as s:
        rs = (await s.execute(select(CrawlRun).order_by(CrawlRun.id.desc()).limit(min(runs, 30)))).scalars().all()
        out = []
        for r in rs:
            ev = (
                (await s.execute(select(CrawlEvent).where(CrawlEvent.run_id == r.id, CrawlEvent.kind.in_(CHANGE_KINDS)).order_by(CrawlEvent.id).limit(2000)))
                .scalars()
                .all()
            )
            grouped: dict[str, list[dict[str, str]]] = {k: [] for k in CHANGE_KINDS}
            for e in ev:
                grouped[e.kind].append({"url": e.url, "detail": e.detail})
            out.append(
                {
                    "run_id": r.id,
                    "started_at": r.started_at,
                    "finished_at": r.finished_at,
                    "trigger": r.trigger,
                    "status": r.status,
                    "stats": r.stats,
                    "events": grouped,
                }
            )
    return out


@router.post("/stale/{sid}")
async def set_stale(sid: int, body: StatusIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    rt = _rt(request)
    async with rt.db.session() as s:
        await s.execute(update(StaleItem).where(StaleItem.id == sid).values(status=body.status))
    await rt.db.audit(who.name, "stale.status", id=sid, status=body.status)
    return {"ok": True}


@router.post("/conflicts/{cid}")
async def set_conflict(cid: str, body: StatusIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    rt = _rt(request)
    async with rt.db.session() as s:
        await s.execute(update(ConflictRow).where(ConflictRow.id == cid).values(status=body.status))
    await rt.db.audit(who.name, "conflict.status", id=cid, status=body.status)
    await request.app.state.engine.refresh_conflicts()
    return {"ok": True}


@router.get("/insights")
async def insights(request: Request, days: int = 7) -> dict[str, Any]:
    """Funnel, unanswered questions, per-language quality signals, safety and nudge log."""
    days = max(1, min(days, 90))
    since = datetime.now(UTC) - timedelta(days=days)
    async with _rt(request).db.session() as s:
        by_status = dict(
            (await s.execute(select(Interaction.status, func.count()).where(Interaction.at >= since, _CUSTOMER).group_by(Interaction.status))).all()
        )
        by_lang = (
            await s.execute(
                select(Interaction.lang, Interaction.status, func.count())
                .where(Interaction.at >= since, _CUSTOMER)
                .group_by(Interaction.lang, Interaction.status)
            )
        ).all()
        fb = (
            await s.execute(
                select(Interaction.lang, func.avg(Interaction.feedback), func.count(Interaction.feedback))
                .where(Interaction.at >= since, _CUSTOMER, Interaction.feedback.is_not(None))
                .group_by(Interaction.lang)
            )
        ).all()
        unanswered = (
            await s.execute(
                select(Interaction.question_masked, func.count())
                .where(Interaction.at >= since, _CUSTOMER, Interaction.status == "not_found")
                .group_by(Interaction.question_masked)
                .order_by(func.count().desc())
                .limit(30)
            )
        ).all()
        nudges = (
            await s.execute(
                select(NudgeLog.action_id, NudgeLog.slot, func.count(), func.count(NudgeLog.clicked_at))
                .where(NudgeLog.shown_at >= since)
                .group_by(NudgeLog.action_id, NudgeLog.slot)
            )
        ).all()
        not_now = (await s.execute(select(func.count()).select_from(NudgeLog).where(NudgeLog.shown_at >= since, NudgeLog.outcome == "not_now"))).scalar_one()
        safety = (
            await s.execute(
                select(Interaction.intent, func.count())
                .where(Interaction.at >= since, _CUSTOMER, Interaction.intent.in_(["attack", "secure_channel", "out_of_scope", "human"]))
                .group_by(Interaction.intent)
            )
        ).all()
        journey_done = (
            (await s.execute(select(Interaction.question_masked).where(Interaction.at >= since, _CUSTOMER, Interaction.intent == "journey"))).scalars().all()
        )
        dated = (await s.execute(select(Interaction.at, Interaction.status).where(Interaction.at >= since, _CUSTOMER))).all()
        top_q = (
            await s.execute(
                select(Interaction.question_masked, func.count())
                .where(Interaction.at >= since, _CUSTOMER, Interaction.status == "answered")
                .group_by(Interaction.question_masked)
                .order_by(func.count().desc())
                .limit(15)
            )
        ).all()
        to_human = (
            await s.execute(
                select(Interaction.question_masked, func.count())
                .where(Interaction.at >= since, _CUSTOMER, Interaction.intent.in_(["human", "secure_channel"]))
                .group_by(Interaction.question_masked)
                .order_by(func.count().desc())
                .limit(15)
            )
        ).all()
        recent = (
            await s.execute(
                select(Interaction.status, Interaction.latency_ms, Interaction.verified, Interaction.judged, Interaction.citations)
                .where(Interaction.at >= since, _CUSTOMER)
                .order_by(Interaction.at.desc())
                .limit(5000)
            )
        ).all()
        cite_opens = (
            await s.execute(select(func.count()).select_from(NudgeLog).where(NudgeLog.shown_at >= since, NudgeLog.action_id == "citation"))
        ).scalar_one()
        total = sum(by_status.values())
        shown = sum(n[2] for n in nudges if n[1] not in ("journey_start", "journey_offer"))
        clicked = sum(n[3] for n in nudges if n[1] not in ("journey_start", "journey_offer"))
    _, cfg = await _rt(request).config.active()
    conversion = _conversion(cfg, nudges, journey_done)
    langs: dict[str, dict[str, int]] = {}
    for lang, status, n in by_lang:
        langs.setdefault(lang, {})[status] = n
    return {
        "funnel": {
            "questions": total,
            "answered_with_citations": by_status.get("answered", 0),
            "buttons_shown": shown,
            "buttons_clicked": clicked,
            "not_now": not_now,
        },
        "by_status": by_status,
        "by_day": _by_day(dated, days, datetime.now(UTC)),
        "by_language": langs,
        "feedback_by_language": {lang: {"avg": round(avg or 0, 3), "n": n} for lang, avg, n in fb},
        "unanswered": [{"question": q, "count": n} for q, n in unanswered],
        "nudges": [{"action_id": a, "slot": slot, "shown": n, "clicked": c} for a, slot, n, c in nudges],
        "safety": dict(safety),
        "top_questions": [{"question": q, "count": n} for q, n in top_q],
        "to_human": [{"question": q, "count": n} for q, n in to_human],
        "products": _product_interest(recent),
        "calculators": {a: {"shown": n, "used": c} for a, slot, n, c in nudges if "calc" in a},
        "quality": _quality(recent, cite_opens),
        "conversion": conversion,
    }


_IST = timedelta(hours=5, minutes=30)


def _by_day(rows: Sequence[Any], days: int, now: datetime) -> list[dict[str, Any]]:
    """Questions a day (Indian time) by how they ended: answered, sent to AU's team, or not answered. Quiet days are 0."""
    today = (now + _IST).date()
    out = {today - timedelta(days=i): {"answered": 0, "team": 0, "missed": 0} for i in range(days - 1, -1, -1)}
    for at, status in rows:
        day = out.get((at.replace(tzinfo=None) + _IST).date())  # stored in UTC, with or without the zone
        if day is not None:
            day["answered" if status == "answered" else "team" if status == "redirected" else "missed"] += 1
    return [{"day": d.isoformat(), **n} for d, n in out.items()]


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))], 1)


def _quality(rows: Sequence[Any], cite_opens: int) -> dict[str, Any]:
    """Answer quality from the live log: how many answers passed the claim check, the offline judge's mean score,
    latency percentiles and how often people opened a source."""
    answered = [r for r in rows if r[0] == "answered"]
    lat = [float(r[1]) for r in rows if r[1]]
    judged = [float(r[3]) for r in rows if r[3] is not None]
    return {
        "answered": len(answered),
        "verified_rate": round(sum(1 for r in answered if r[2]) / len(answered), 3) if answered else None,
        "judge_mean": round(sum(judged) / len(judged), 3) if judged else None,
        "judged": len(judged),
        "latency_ms": {"p50": _pct(lat, 0.5), "p90": _pct(lat, 0.9), "p95": _pct(lat, 0.95)},
        "citation_opens": cite_opens,
        "citation_open_rate": round(cite_opens / len(answered), 3) if answered else None,
    }


def _product_interest(rows: Sequence[Any]) -> list[dict[str, Any]]:
    """Which products answers were about (the first cited page's product, else its section), most asked first."""
    counts: dict[str, int] = {}
    for r in rows:
        cites = r[4] or []
        first = cites[0] if cites else ""
        url = first.get("url", "") if isinstance(first, dict) else str(first)
        skip = ("personal-banking", "en", "blogs", "pdf", "terms-and-conditions")
        if url and (product := catalog.for_url(url)):
            counts[product.name] = counts.get(product.name, 0) + 1
            continue
        parts = [p for p in url.split("://", 1)[-1].split("?")[0].split("/")[1:] if p and p not in skip and not p.endswith(".pdf")]
        if parts:
            key = "Notices and documents" if parts[0] in ("pdfs", "notice-board-language") else parts[0].replace("-", " ")
            counts[key] = counts.get(key, 0) + 1
    return [{"area": k, "count": n} for k, n in sorted(counts.items(), key=lambda x: -x[1])[:12]]


def _conversion(cfg: dict[str, Any], nudges: Any, journey_done: Sequence[str]) -> dict[str, Any]:
    """Click-through per product (start = AU's online journey, learn = product page) and journeys started / completed."""
    products = cfg.get("products") or {}
    owner: dict[str, tuple[str, str]] = {}
    for pid, p in products.items():
        for role in ("start", "learn"):
            if p.get(role):
                owner.setdefault(p[role], (pid, role))
    by_product: dict[str, dict[str, int]] = {}
    journeys: dict[str, dict[str, int]] = {}
    for action_id, slot, n, c in nudges:
        if action_id.startswith("journey:"):
            j = journeys.setdefault(action_id.split(":", 1)[1], {"offered": 0, "started": 0, "completed": 0})
            if slot == "journey_offer":
                j["offered"] += n
            elif slot == "journey_start":
                j["started"] += n
            continue
        if action_id in owner:
            pid, role = owner[action_id]
            d = by_product.setdefault(pid, {"start_shown": 0, "start_clicked": 0, "learn_shown": 0, "learn_clicked": 0})
            d[f"{role}_shown"] += n
            d[f"{role}_clicked"] += c
    for q in journey_done:
        jid = (q or "").split(" ", 1)[0].removeprefix("journey:")
        if jid:
            journeys.setdefault(jid, {"offered": 0, "started": 0, "completed": 0})["completed"] += 1
    for d in by_product.values():
        d["start_ctr"] = round(d["start_clicked"] / d["start_shown"], 3) if d["start_shown"] else 0  # type: ignore[assignment]
    return {"products": by_product, "journeys": journeys}


class FixDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    url: str | None = Field(default=None, max_length=1024)  # page to pin; defaults to the user's pick
    note: str = Field(default="", max_length=500)


@router.get("/fixes")
async def fixes(request: Request, status: str = "open", limit: int = 100) -> dict[str, Any]:
    """Fix suggestions: users who picked another page, and answers the offline judge scored low.

    Grouped by (query, suggested page) so repeated signals rise to the top.
    """
    async with _rt(request).db.session() as s:
        rows = (
            (await s.execute(select(PageFeedback).where(PageFeedback.status == status).order_by(PageFeedback.at.desc()).limit(min(limit, 500)))).scalars().all()
        )
    groups: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    for r in rows:
        key = (r.search_query.lower().strip(), r.shown_url, r.chosen_url)
        g = groups.setdefault(
            key,
            {
                "ids": [],
                "question": r.question_masked,
                "search_query": r.search_query,
                "lang": r.lang,
                "shown_url": r.shown_url,
                "chosen_url": r.chosen_url,
                "sources": set(),
                "reasons": [],
                "min_score": None,
                "last_at": r.at,
            },
        )
        g["ids"].append(r.id)
        g["sources"].add(r.source)
        if r.reason and r.reason not in g["reasons"]:
            g["reasons"].append(r.reason)
        if r.score is not None:
            g["min_score"] = r.score if g["min_score"] is None else min(g["min_score"], r.score)
    out = sorted(groups.values(), key=lambda g: (-len(g["ids"]), str(g["last_at"])), reverse=False)
    for g in out:
        g["count"] = len(g["ids"])
        g["sources"] = sorted(g["sources"])
        g["reasons"] = g["reasons"][:5]
    async with _rt(request).db.session() as s:
        pins = (await s.execute(select(RankingPin).order_by(RankingPin.id.desc()).limit(200))).scalars().all()
    return {
        "suggestions": out,
        "pins": [
            {
                "id": p.id,
                "query": p.query,
                "terms": p.terms,
                "url": p.url,
                "boost": p.boost,
                "active": p.active,
                "by": p.created_by,
                "at": p.created_at,
                "note": p.note,
            }
            for p in pins
        ],
    }


@router.post("/fixes/{fid}")
async def decide_fix(fid: int, body: FixDecisionIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """Approve → pin the page for questions like this one (all similar open suggestions close too). Reject → close."""
    rt = _rt(request)
    pin_id = None
    async with rt.db.session() as s:
        fb = (await s.execute(select(PageFeedback).where(PageFeedback.id == fid))).scalar_one_or_none()
        if fb is None:
            raise HTTPException(404, "unknown suggestion")
        url = body.url or fb.chosen_url
        if body.decision == "approve":
            if not url:
                raise HTTPException(422, "choose the page to pin")
            if (await s.execute(select(Page.id).where(Page.url == url))).first() is None:
                raise HTTPException(422, "page is not in the index")
            terms = pin_terms(fb.search_query or fb.question_masked)
            if len(terms) < 2:
                raise HTTPException(422, "question too short to pin safely; edit the site config instead")
            pin = RankingPin(created_by=who.name, query=fb.search_query or fb.question_masked, terms=terms, url=url, feedback_id=fb.id, note=body.note)
            s.add(pin)
            await s.flush()
            pin_id = pin.id
        similar = (
            (
                await s.execute(
                    select(PageFeedback).where(
                        PageFeedback.status == "open", PageFeedback.search_query == fb.search_query, PageFeedback.shown_url == fb.shown_url
                    )
                )
            )
            .scalars()
            .all()
        )
        for r in {fb, *similar}:
            r.status = "approved" if body.decision == "approve" else "rejected"
            r.decided_by = who.name
            r.decided_at = utcnow()
    await rt.db.audit(who.name, f"fix.{body.decision}", id=fid, url=url, pin_id=pin_id, note=body.note)
    await rt.pins.refresh(rt.db)
    return {"ok": True, "pin_id": pin_id}


class JudgeIn(BaseModel):
    days: int = Field(default=1, ge=1, le=30)
    sample: int = Field(default=20, ge=1, le=200)
    threshold: float = Field(default=0.7, ge=0, le=1)
    gap: float = Field(default=0.0, ge=0, le=60)


@router.post("/judge")
async def run_judge(body: JudgeIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """Run the offline judge now (normally nightly). Low scores land in Fix suggestions."""
    from saarthi.evals.judge import run_nightly

    await _rt(request).db.audit(who.name, "judge.run", **body.model_dump())
    return await run_nightly(_rt(request), days=body.days, sample=body.sample, threshold=body.threshold, gap=body.gap)


@router.post("/pins/{pid}/disable")
async def disable_pin(pid: int, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    rt = _rt(request)
    async with rt.db.session() as s:
        await s.execute(update(RankingPin).where(RankingPin.id == pid).values(active=False))
    await rt.db.audit(who.name, "pin.disable", id=pid)
    await rt.pins.refresh(rt.db)
    return {"ok": True}


@router.get("/interactions")
async def interactions(
    request: Request, status: str | None = None, limit: int = 50, q: str | None = None, lang: str | None = None, feedback: int | None = None
) -> list[dict[str, Any]]:
    async with _rt(request).db.session() as s:
        find = select(Interaction).order_by(Interaction.at.desc()).limit(min(limit, 200))
        if status:
            find = find.where(Interaction.status == status)
        if lang:
            find = find.where(Interaction.lang == lang)
        if feedback is not None:
            find = find.where(Interaction.feedback > 0 if feedback > 0 else Interaction.feedback < 0)
        if q and q.strip():
            find = find.where(Interaction.question_masked.icontains(q.strip()[:200], autoescape=True))
        rows = (await s.execute(find)).scalars().all()
    return [
        {
            "id": r.id,
            "at": r.at,
            "lang": r.lang,
            "intent": r.intent,
            "status": r.status,
            "question": r.question_masked,
            "answer": r.answer_text,
            "citations": r.citations,
            "actions": r.actions,
            "flags": r.flags,
            "latency_ms": r.latency_ms,
            "cost_usd": r.cost_usd,
            "feedback": r.feedback,
            "pages": r.pages or [],
            "judged": r.judged,
            "versions": r.versions or {},
        }
        for r in rows
    ]


@router.post("/features")
async def set_feature(body: FeatureIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """Kill switch and feature flags. `generation=false` stops all AI answers within seconds."""
    rt = _rt(request)
    vid = await rt.config.set_feature(body.name, body.value, who.name, body.note)
    return {"config_version": vid}


@router.post("/breaker/reset")
async def reset_breaker(request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    request.app.state.engine.breaker.reset()
    await _rt(request).db.audit(who.name, "breaker.reset")
    return {"ok": True}


@router.get("/config")
async def get_config(request: Request, version: int | None = None) -> dict[str, Any]:
    rt = _rt(request)
    if version:
        data = await rt.config.get(version)
        if data is None:
            raise HTTPException(404, "no such version")
        return {"version": version, "data": data}
    v, data = await rt.config.active()
    return {"version": v, "data": data, "history": await rt.config.history()}


@router.post("/config")
async def publish_config(body: ConfigIn, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    rt = _rt(request)
    errors = validate_config(body.data, rt.rules.is_trusted_link)
    if errors:
        raise HTTPException(422, {"errors": errors})
    return {"version": await rt.config.publish(body.data, who.name, body.note)}


@router.post("/config/{version}/rollback")
async def rollback_config(version: int, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    try:
        await _rt(request).config.rollback(version, who.name)
    except KeyError as exc:
        raise HTTPException(404, "no such version") from exc
    return {"ok": True}


@router.get("/index")
async def index_versions(request: Request) -> list[dict[str, Any]]:
    async with _rt(request).db.session() as s:
        rows = (await s.execute(select(IndexVersion).order_by(IndexVersion.created_at.desc()))).scalars().all()
    return [{"name": r.name, "created_at": r.created_at, "chunks": r.chunks, "pages": r.pages, "active": r.active} for r in rows]


@router.post("/index/{name}/activate")
async def activate_index(name: str, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, str]:
    rt = _rt(request)
    if name not in await rt.vectors.list_versions():
        raise HTTPException(404, "no such index version")
    await rt.activate_index(name)
    await rt.db.audit(who.name, "index.activate", name=name)
    return {"active": name}


@router.get("/audit")
async def audit(request: Request, limit: int = 100) -> list[dict[str, Any]]:
    async with _rt(request).db.session() as s:
        rows = (await s.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500)))).scalars().all()
    return [{"at": r.at, "actor": r.actor, "action": r.action, "detail": r.detail} for r in rows]


@router.get("/benchmark")
async def benchmark(request: Request) -> dict[str, Any]:
    """Latest benchmark report written by `saarthi eval` (evals/reports/latest.json)."""
    path = Path(request.app.state.rt.settings.data_dir) / "reports" / "latest.json"
    if not path.exists():
        return {"available": False}
    return {"available": True, **json.loads(path.read_text(encoding="utf-8"))}


@router.post("/retention/purge")
async def purge(request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, int]:
    rt = _rt(request)
    out = await purge_old_records(rt)
    await rt.db.audit(who.name, "retention.purge", **out)
    return out


@router.get("/spend")
async def spend_report(request: Request, days: int = 14) -> dict[str, Any]:
    """Model spend per day (estimated from the interaction log), the daily cap, the limits, and AWS cost if enabled."""
    from saarthi.ops import spend

    rt = _rt(request)
    out = await spend.report(rt, days)
    out["aws"] = await spend.aws_cost(rt)
    return out
