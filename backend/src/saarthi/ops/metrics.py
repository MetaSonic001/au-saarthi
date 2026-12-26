"""Prometheus metrics, cost estimation and the automatic circuit breaker."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Mapping

from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter("saarthi_chat_requests_total", "Chat requests", ["intent", "status", "lang"])
LATENCY = Histogram("saarthi_chat_latency_seconds", "End-to-end answer latency", buckets=(0.25, 0.5, 1, 1.5, 2, 3, 5, 8, 13, 21))
STAGE = Histogram("saarthi_stage_seconds", "Latency per pipeline stage", ["stage"], buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8))
VERIFY_FAIL = Counter("saarthi_verification_failures_total", "Answers that failed verification", ["reason"])
LLM_TOKENS = Counter("saarthi_llm_tokens_total", "LLM tokens", ["model", "kind"])
LLM_ERRORS = Counter("saarthi_llm_errors_total", "LLM call errors", ["model"])
COST = Counter("saarthi_llm_cost_usd_total", "Estimated LLM cost (USD)")
CACHE_HITS = Counter("saarthi_answer_cache_hits_total", "Answer cache hits")
CACHE_ERRORS = Counter("saarthi_cache_errors_total", "Cache operation errors", ["op"])
DAILY_SPEND = Gauge("saarthi_daily_spend_usd", "Estimated daily LLM spend (USD)")
BLOCKED = Counter("saarthi_guard_blocks_total", "Guardrail interventions", ["kind"])
KILL = Gauge("saarthi_generation_enabled", "1 if generation is enabled, 0 if search-only")
BREAKER = Gauge("saarthi_breaker_open", "1 if the automatic breaker has forced search-only mode")
BUDGET_CAPPED = Counter("saarthi_budget_capped_total", "Questions answered search-only because the daily LLM budget was used up")
RATE_LIMITED = Counter("saarthi_rate_limited_total", "Requests rejected by rate limiting")


def _norm(model: str) -> str:
    """'openai.gpt-oss-120b-1:0' (Bedrock), 'openai/gpt-oss-120b' (Groq) and 'gpt-oss-120b' name the same model."""
    m = model.lower().split("/")[-1]
    m = m.removeprefix("openai.").removeprefix("us.").removeprefix("apac.")
    return m.split(":")[0].removesuffix("-1")


def cost_usd(prices: Mapping[str, tuple[float, ...]], model: str, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
    """What a call cost. Prompt tokens the provider served from its cache are billed at the cached price, when the list has one."""
    if not model or not (prompt_tokens or completion_tokens):
        return 0.0
    nm = _norm(model)
    # Longest matching name wins, so "gpt-luna-mini" is not priced as "gpt-luna".
    key = next((k for k in sorted(prices, key=lambda k: -len(_norm(k))) if _norm(k) == nm or _norm(k) in nm), None)
    # An unknown model is priced at the dearest known rate, so the spend cap can never read zero by mistake.
    price = prices[key] if key else max(prices.values(), key=lambda p: p[0] + p[1], default=(1.0, 4.0))
    pin, pout, pcached = price[0], price[1], price[2] if len(price) > 2 else price[0]
    cached = max(0, min(cached_tokens, prompt_tokens))
    return ((prompt_tokens - cached) * pin + cached * pcached + completion_tokens * pout) / 1e6


class CircuitBreaker:
    """Opens (forces search-only) when the recent generation failure rate is too high."""

    def __init__(self) -> None:
        self.window: deque[bool] = deque(maxlen=20)
        self.open_until = 0.0

    def record(self, ok: bool, *, window: int, threshold: float, cooldown_s: float) -> None:
        if self.window.maxlen != window:
            self.window = deque(self.window, maxlen=window)
        self.window.append(ok)
        if len(self.window) >= max(5, window // 2):
            fail_rate = 1 - sum(self.window) / len(self.window)
            if fail_rate >= threshold:
                self.open_until = time.monotonic() + cooldown_s
                self.window.clear()
        BREAKER.set(1 if self.is_open else 0)

    @property
    def is_open(self) -> bool:
        return time.monotonic() < self.open_until

    def reset(self) -> None:
        self.open_until = 0.0
        self.window.clear()
        BREAKER.set(0)
