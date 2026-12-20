"""`saarthi loadtest`: many simultaneous customers against a running API (brief: "a sudden increase in concurrent
customer requests"; "handle multiple simultaneous users").

Each virtual user has its own session and asks a realistic mix: popular questions (which the answer cache serves),
follow-ups in the same session, questions in Hindi/Hinglish, and unique long-tail questions (which reach the LLM).
The run ramps to a baseline, then jumps to a spike. It reports, per phase: requests, answered / graceful refusals /
rate-limited (429) / timeouts (504) / errors (5xx or network), and latency p50 / p95 / max.

A 429 or a polite "try again" is the system protecting itself (rate limits, LLM circuit breaker), not a failure;
a 5xx or a dropped connection is a failure.
"""

from __future__ import annotations

import asyncio
import json
import random
import statistics
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field

import httpx

POPULAR = [
    "What is the FD interest rate for senior citizens?",
    "savings account interest rate",
    "How do I block my debit card?",
    "What documents are required to open a savings account?",
    "home loan interest rate",
    "Where can I find the latest schedule of charges?",
    "credit card late payment charges",
    "FD ka rate kya hai 1 saal ke liye?",
    "बचत खाते पर ब्याज दर क्या है?",
]
LONG_TAIL = [
    "Can I open a recurring deposit for {n} months?",
    "What is the interest on a fixed deposit of {n} days?",
    "Is there a charge for {n} cash withdrawals at a non-AU ATM?",
    "Difference between AU Royale and AU Eternity savings account for {n} lakh balance",
    "mujhe {n} mahine ka FD karna hai, rate kitna milega?",
]
FOLLOW_UPS = [("What is the FD rate for 2 years?", "And for senior citizens?"), ("Tell me about the AU Zenith credit card", "What is its annual fee?")]


@dataclass
class Result:
    phase: str
    kind: str
    ms: float
    outcome: str


@dataclass
class Load:
    api: str
    results: list[Result] = field(default_factory=list)

    async def user(self, client: httpx.AsyncClient, phase: str, stop_at: float, think: tuple[float, float], n: int = 0) -> None:
        session = uuid.uuid4().hex[:16]
        # Each virtual customer gets its own client address (RFC 2544 benchmarking range), as real visitors do;
        # otherwise every request shares 127.0.0.1 and the per-client rate limit is all that gets measured.
        headers = {"x-forwarded-for": f"198.18.{n // 250}.{n % 250 + 1}"}
        rng = random.Random(session)
        while time.monotonic() < stop_at:
            r = rng.random()
            if r < 0.6:
                qs, kind = [rng.choice(POPULAR)], "popular"
            elif r < 0.8:
                qs, kind = list(rng.choice(FOLLOW_UPS)), "follow_up"
            else:
                qs, kind = [rng.choice(LONG_TAIL).format(n=rng.randint(2, 99))], "long_tail"
            for q in qs:
                t0 = time.perf_counter()
                try:
                    resp = await client.post(f"{self.api}/v1/chat", json={"question": q, "session_id": session, "lang": "en"}, headers=headers)
                    code = resp.status_code
                    if code == 200:
                        status = resp.json().get("status", "")
                        outcome = {"answered": "answered", "search_only": "degraded_search_only"}.get(status, f"graceful_{status}")
                    elif code == 429:
                        outcome = "rate_limited"
                    elif code == 504:
                        outcome = "timeout"
                    else:
                        outcome = f"error_{code}"
                except httpx.HTTPError as exc:
                    outcome = f"network_{type(exc).__name__}"
                self.results.append(Result(phase, kind, (time.perf_counter() - t0) * 1000, outcome))
                await asyncio.sleep(rng.uniform(*think))

    async def phase(self, client: httpx.AsyncClient, name: str, users: int, seconds: float, think: tuple[float, float]) -> None:
        stop_at = time.monotonic() + seconds
        print(f"phase {name}: {users} users for {seconds:.0f}s", flush=True)
        await asyncio.gather(*(self.user(client, name, stop_at, think, i) for i in range(users)))


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, round(p / 100 * (len(values) - 1)))]


def summarise(results: list[Result]) -> dict:
    out: dict = {}
    for phase in dict.fromkeys(r.phase for r in results):
        rs = [r for r in results if r.phase == phase]
        ok = [r.ms for r in rs if r.outcome == "answered"]
        outcomes = Counter(r.outcome for r in rs)
        failures = sum(n for o, n in outcomes.items() if o.startswith(("error_", "network_")))
        out[phase] = {
            "requests": len(rs),
            "outcomes": dict(outcomes),
            "failure_rate": round(failures / len(rs), 4) if rs else 0,
            "answered_p50_ms": round(_pct(ok, 50)),
            "answered_p95_ms": round(_pct(ok, 95)),
            "answered_max_ms": round(max(ok)) if ok else 0,
            "all_responses_p50_ms": round(_pct([r.ms for r in rs if not r.outcome.startswith(("error_", "network_"))], 50)),
            "all_responses_p95_ms": round(_pct([r.ms for r in rs if not r.outcome.startswith(("error_", "network_"))], 95)),
            "by_kind_p50_ms": {
                k: round(statistics.median([r.ms for r in rs if r.kind == k and r.outcome == "answered"] or [0])) for k in ("popular", "follow_up", "long_tail")
            },
        }
    return out


async def run(api: str, base_users: int, spike_users: int, seconds: float) -> dict:
    load = Load(api.rstrip("/"))
    limits = httpx.Limits(max_connections=spike_users + base_users + 10, max_keepalive_connections=spike_users + base_users)
    async with httpx.AsyncClient(timeout=60, limits=limits, headers={"x-saarthi-test": "1"}) as client:
        await load.phase(client, "warmup", 2, min(20, seconds / 3), (0.5, 1.0))
        await load.phase(client, "baseline", base_users, seconds, (2.0, 5.0))
        await load.phase(client, "spike", spike_users, seconds, (0.5, 2.0))
    report = summarise(load.results)
    print(json.dumps(report, indent=2))
    return report
