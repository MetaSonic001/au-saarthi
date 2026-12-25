"""Daily LLM spend: a running total per India day, a cap that switches answers to search-only, and a spend report.

The total lives in the shared cache (fast, one read per question). On a cache miss (restart, new day) it is rebuilt
from the interaction log, which records every answer's estimated cost, so a restart never resets the cap.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import func, select

if TYPE_CHECKING:
    from saarthi.runtime import Runtime

log = structlog.get_logger(__name__)
IST = timedelta(hours=5, minutes=30)
_KEY = "spend:day:"
_TTL = 3 * 86400
_HOUR_KEY = "spend:hour:"


def day(now: datetime | None = None) -> str:
    """The India calendar day (the cap resets at midnight IST)."""
    return ((now or datetime.now(UTC)) + IST).strftime("%Y-%m-%d")


def day_start_utc(d: str) -> datetime:
    return datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=UTC) - IST


async def _from_log(rt: Runtime, d: str) -> float:
    from saarthi.storage.db import Interaction

    start = day_start_utc(d)
    async with rt.db.session() as s:
        total = (await s.execute(select(func.sum(Interaction.cost_usd)).where(Interaction.at >= start, Interaction.at < start + timedelta(days=1)))).scalar()
    return float(total or 0.0)


_lock = asyncio.Lock()


async def _init_day(rt: Runtime, d: str) -> float:
    """Seed today's spend key from the interaction log once (single-flight + SET NX across tasks)."""
    key = _KEY + d
    v = await rt.cache.get(key)
    if v is not None:
        return float(v)
    async with _lock:
        v = await rt.cache.get(key)
        if v is not None:
            return float(v)
        val = round(await _from_log(rt, d), 6)
        created = await rt.cache.set_nx(key, val, _TTL)
        if created:
            return val
        existing = await rt.cache.get(key)
        return float(existing) if existing is not None else val


async def today(rt: Runtime) -> float:
    from saarthi.ops import metrics as m

    total = await _init_day(rt, day())
    m.DAILY_SPEND.set(total)
    return total


async def add(rt: Runtime, usd: float) -> None:
    if usd <= 0:
        return
    from saarthi.ops import metrics as m

    d = day()
    await _init_day(rt, d)
    # Atomic increment in Redis (Lua INCRBYFLOAT + EXPIRE) or in-process MemoryCache fallback.
    total = await rt.cache.incr_float(_KEY + d, usd, _TTL)
    m.DAILY_SPEND.set(total)
    await rt.cache.incr_float(_HOUR_KEY + _hour(), usd, 2 * 3600)


def _hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def _hour_cap(rt: Runtime) -> float:
    return rt.settings.llm_daily_budget_usd * min(1.0, max(0.0, rt.settings.llm_hourly_budget_share))


async def hold_model(rt: Runtime, under_way: bool) -> str:
    """Why this question must be answered without the model, or "". Per-address limits cannot see a flood sent from
    thousands of addresses; these look at the whole site. `under_way`: the chat has earlier turns, so a flood of
    new sessions loses the model first and people already talking keep it."""
    from saarthi.ops import metrics as m

    why = ""
    if await over_budget(rt):
        why = "day_budget"
    elif 0 < _hour_cap(rt) < rt.settings.llm_daily_budget_usd and float(await rt.cache.get(_HOUR_KEY + _hour()) or 0) >= _hour_cap(rt):
        why = "hour_budget"
    elif (cap := rt.settings.model_questions_per_minute) > 0:
        n = await rt.cache.incr_window("model:q", 60)
        if n > (cap if under_way else max(1, cap // 2)):
            why = "surge"
    if why:
        m.MODEL_HELD.labels(why).inc()
        # One line a minute, not one per question: a flood must not flood the log
        if await rt.cache.incr_window(f"model:held:{why}", 60) == 1:
            log.warning("model.held", why=why)
    return why


async def over_budget(rt: Runtime) -> bool:
    cap = rt.settings.llm_daily_budget_usd
    return cap > 0 and await today(rt) >= cap


async def report(rt: Runtime, days: int = 14) -> dict[str, Any]:
    """Per-day questions, model answers and estimated LLM cost from the log, plus today's cap status."""
    from saarthi.storage.db import Interaction

    days = max(1, min(days, 60))
    start = day_start_utc(day()) - timedelta(days=days - 1)
    async with rt.db.session() as s:
        rows = (await s.execute(select(Interaction.at, Interaction.cost_usd, Interaction.status).where(Interaction.at >= start))).all()
    by_day: dict[str, dict[str, Any]] = {}
    for i in range(days):
        d = day(start + timedelta(days=i, hours=6))
        by_day[d] = {"day": d, "questions": 0, "model_answers": 0, "search_only": 0, "cost_usd": 0.0}
    for at, cost, status in rows:
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        r = by_day.get(day(at))
        if r is None:
            continue
        r["questions"] += 1
        r["cost_usd"] += cost or 0.0
        r["model_answers"] += 1 if (cost or 0) > 0 else 0
        r["search_only"] += 1 if status in ("search_only", "busy") else 0
    series = [dict(v, cost_usd=round(v["cost_usd"], 4)) for v in by_day.values()]
    month = day()[:7]
    spent_today = await today(rt)
    cap = rt.settings.llm_daily_budget_usd
    answered = [r for r in series if r["model_answers"]]
    per_answer = sum(r["cost_usd"] for r in answered) / max(1, sum(r["model_answers"] for r in answered)) if answered else None
    return {
        "day": day(),
        "today_usd": round(spent_today, 4),
        "daily_cap_usd": cap,
        "capped": cap > 0 and spent_today >= cap,
        "month_to_date_usd": round(sum(r["cost_usd"] for r in series if r["day"].startswith(month)), 4),
        "window_days": days,
        "window_usd": round(sum(r["cost_usd"] for r in series), 4),
        "avg_cost_per_model_answer_usd": round(per_answer, 6) if per_answer is not None else None,
        "series": series,
        "limits": {
            "per_session_per_minute": rt.settings.rate_limit_per_minute,
            "per_ip_per_minute": rt.settings.rate_limit_ip_per_minute,
            "per_ip_per_day": rt.settings.rate_limit_ip_per_day,
            "per_network_per_minute": rt.settings.rate_limit_net_per_minute,
            "model_questions_per_minute": rt.settings.model_questions_per_minute,
            "hourly_cap_usd": round(_hour_cap(rt), 4),
        },
        "llm": {"provider": rt.llm.name, "answer_model": rt.settings.llm_model_answer, "fast_model": rt.settings.llm_model_fast},
        "note": "Estimated from token counts and the price table (SAARTHI_LLM_PRICES); the provider's bill is the final figure.",
    }


# ---- AWS cost (optional): Cost Explorer charges $0.01 per call and its data lags about a day, so one lookup is
# shared by every admin through the shared cache (Valkey) for 6 hours; nobody can force an extra paid call.
_AWS_KEY = "aws:cost:month"
_AWS_TTL = 6 * 3600
_aws_lock = asyncio.Lock()


def _aws_cost_sync(tag_key: str, tag_value: str) -> dict[str, Any]:
    import boto3

    ce = boto3.client("ce", region_name="us-east-1")  # Cost Explorer has one endpoint
    now = datetime.now(UTC).date()
    start = now.replace(day=1)
    end = now + timedelta(days=1)
    q: dict[str, Any] = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "MONTHLY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
    }
    if tag_key:
        q["Filter"] = {"Tags": {"Key": tag_key, "Values": [tag_value]}}
    res = ce.get_cost_and_usage(**q)
    services = []
    for period in res.get("ResultsByTime", []):
        for g in period.get("Groups", []):
            amt = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if amt >= 0.005:
                services.append({"service": g["Keys"][0], "usd": round(amt, 2)})
    services.sort(key=lambda x: -x["usd"])
    return {
        "enabled": True,
        "month": start.isoformat()[:7],
        "month_to_date_usd": round(sum(s["usd"] for s in services), 2),
        "services": services,
        "filter": f"tag {tag_key}={tag_value}" if tag_key else "whole account",
        "note": "From AWS Cost Explorer; AWS updates it a few times a day and it lags up to 24 hours.",
    }


async def aws_cost(rt: Runtime) -> dict[str, Any]:
    s = rt.settings
    if not s.aws_cost_explorer:
        return {"enabled": False}
    cached = await rt.cache.get(_AWS_KEY)
    if cached:
        return cached
    async with _aws_lock:  # two admins opening the tab at once still make one call
        cached = await rt.cache.get(_AWS_KEY)
        if cached:
            return cached
        try:
            data = await asyncio.to_thread(_aws_cost_sync, s.aws_cost_tag_key, s.aws_cost_tag_value)
        except Exception as exc:  # no permission, no credentials, network: retry after an hour, not on every visit
            err = {"enabled": True, "error": f"AWS cost not available: {type(exc).__name__}"}
            await rt.cache.set(_AWS_KEY, err, 3600)
            return err
        data["fetched_at"] = datetime.now(UTC).isoformat()
        data["next_refresh_hours"] = _AWS_TTL // 3600
        await rt.cache.set(_AWS_KEY, data, _AWS_TTL)
        return data
