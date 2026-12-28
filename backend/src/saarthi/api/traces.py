"""How each question was answered: its steps, model calls, times and marks, for the console's "How answers were made" page.

Two levels. Every question keeps times, counts and outcomes. A test session, started here by an administrator, also
keeps its prompts, passages and checks for a few days, and each of its answers is marked by the judge.
"""

from __future__ import annotations

import secrets
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select

from saarthi.api.admin import AdminPrincipal, admin
from saarthi.runtime import Runtime
from saarthi.storage.db import Interaction, RequestTrace

router = APIRouter(prefix="/v1/admin/traces", tags=["admin"], dependencies=[Depends(admin)])
_SESSION_S = 4 * 3600


def _rt(request: Request) -> Runtime:
    return request.app.state.rt


@router.post("/sessions")
async def start(request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, Any]:
    """A code the chat window sends with its questions (?saarthi_test=<code> on any page that shows the chat)."""
    rt, code = _rt(request), secrets.token_hex(5)
    await rt.cache.set(f"testsess:{code}", {"by": who.name}, _SESSION_S)
    await rt.db.audit(who.name, "test_session.start", code=code)
    return {"code": code, "hours": _SESSION_S // 3600, "detail_days": rt.settings.trace_detail_days}


@router.post("/sessions/{code}/end")
async def end(code: str, request: Request, who: AdminPrincipal = Depends(admin)) -> dict[str, bool]:
    await _rt(request).cache.delete(f"testsess:{code}")
    await _rt(request).db.audit(who.name, "test_session.end", code=code)
    return {"ok": True}


def _row(t: RequestTrace, i: Interaction | None) -> dict[str, Any]:
    calls = t.data.get("calls", [])
    return {
        "id": t.id,
        "request_id": t.request_id,
        "at": t.at,
        "test": t.test,
        "status": t.status,
        "total_ms": t.total_ms,
        "calls": len(calls),
        "model_ms": sum(c.get("ms", 0) for c in calls),
        "retries": t.data.get("retries", 0),
        "score": t.score,
        "question": i.question_masked if i else "",
        "answer": i.answer_text if i else "",
        "cost_usd": i.cost_usd if i else 0,
        "verified": i.verified if i else False,
        "sources": len(i.citations or []) if i else 0,
    }


@router.get("")
async def recent(request: Request, test: str = "", tests_only: bool = False, limit: int = 50) -> dict[str, Any]:
    """The newest questions (one test session's, all test sessions', or customers') with totals over them."""
    rt = _rt(request)
    await rt.drain()
    async with rt.db.session() as s:
        q = select(RequestTrace, Interaction).join(Interaction, Interaction.id == RequestTrace.id, isouter=True)
        if test:
            q = q.where(RequestTrace.test == test)
        else:
            q = q.where(RequestTrace.test != "" if tests_only else RequestTrace.test == "")
        rows = [_row(t, i) for t, i in (await s.execute(q.order_by(RequestTrace.at.desc()).limit(max(1, min(limit, 200))))).all()]
        w = select(RequestTrace.test, func.count(), func.max(RequestTrace.at)).where(RequestTrace.test != "")
        found = (await s.execute(w.group_by(RequestTrace.test).order_by(func.max(RequestTrace.at).desc()).limit(20))).all()
    times = sorted(r["total_ms"] for r in rows)
    marks = [r["score"]["score"] for r in rows if r["score"]]
    return {
        "items": rows,
        "sessions": [{"code": c, "questions": n, "last": at, "open": bool(await rt.cache.get(f"testsess:{c}"))} for c, n, at in found],
        "summary": {
            "questions": len(rows),
            "typical_ms": statistics.median(times) if times else None,
            "slowest_ms": times[-1] if times else None,
            "calls": round(statistics.mean(r["calls"] for r in rows), 1) if rows else None,
            "answered": sum(r["status"] == "answered" for r in rows),
            "score": round(statistics.mean(marks), 2) if marks else None,
            "scored": len(marks),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        },
    }


@router.get("/{tid}")
async def one(tid: str, request: Request) -> dict[str, Any]:
    rt = _rt(request)
    await rt.drain()
    async with rt.db.session() as s:
        got = (
            await s.execute(select(RequestTrace, Interaction).join(Interaction, Interaction.id == RequestTrace.id, isouter=True).where(RequestTrace.id == tid))
        ).first()
    if got is None:
        raise HTTPException(404, "not found")
    t, i = got
    at = t.at if t.at.tzinfo else t.at.replace(tzinfo=UTC)
    kept = datetime.now(UTC) - at < timedelta(days=rt.settings.trace_detail_days)
    return {
        **_row(t, i),
        **t.data,
        "detail": t.detail if kept else None,
        "evidence": (i.evidence if i else None) or [],
        "versions": (i.versions if i else None) or {},
    }
