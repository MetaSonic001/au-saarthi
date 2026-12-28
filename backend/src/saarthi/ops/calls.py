"""The model calls of one question: one shared limit on how many and how long, and a record of each.

Every stage (reading, agent, writing) asks the model through `call`, so no stage can spend time the others already
used. The record says why each call was made, how long it took and which requests it needed; it holds no text.
"""

from __future__ import annotations

import asyncio
import contextvars
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any


class OutOfBudget(RuntimeError):
    """The question has used its calls or its time: answer from what is there."""


@dataclass
class Budget:
    max_calls: int
    deadline_s: float
    t0: float = field(default_factory=time.perf_counter)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def left_s(self) -> float:
        return self.deadline_s - (time.perf_counter() - self.t0)

    def calls_left(self) -> int:
        return self.max_calls - len(self.calls)


_BUDGET: contextvars.ContextVar[Budget | None] = contextvars.ContextVar("saarthi_budget", default=None)
_TRIES: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar("saarthi_tries", default=None)
_MIN_S = 1.5  # less time than this is not worth starting a call for


@contextmanager
def budget(max_calls: int, deadline_s: float) -> Iterator[Budget]:
    b = Budget(max_calls, deadline_s)
    token = _BUDGET.set(b)
    try:
        yield b
    finally:
        _BUDGET.reset(token)


def allows(calls: int = 1, seconds: float = _MIN_S) -> bool:
    """Whether an optional extra step (a rewrite, a second search) still fits this question."""
    b = _BUDGET.get()
    return b is None or (b.calls_left() >= calls and b.left_s() >= seconds)


def tried(ms: float, result: str) -> None:
    """One request to the provider, noted by the provider client: "ok", "429", "timeout", …"""
    if (tries := _TRIES.get()) is not None:
        tries.append({"ms": round(ms), "result": result})


async def call(llm: Any, purpose: str, messages: list[dict[str, Any]], *, reason: str = "", timeout: float, total: float | None = None, **kw: Any) -> Any:
    """Ask the model within the question's budget. `timeout` is for one request, `total` for the call with its retry."""
    b = _BUDGET.get()
    if not allows():
        raise OutOfBudget(purpose)
    whole = min(total or 2 * timeout + 1, b.left_s() if b else 1e9)
    tries: list[dict[str, Any]] = []
    span: dict[str, Any] = {"purpose": purpose, "reason": reason, "model": kw.get("model"), "start_ms": round((time.perf_counter() - b.t0) * 1000) if b else 0}
    if b:
        b.calls.append(span)
    token, t = _TRIES.set(tries), time.perf_counter()
    try:
        res = await asyncio.wait_for(llm.chat(messages, timeout=min(timeout, whole), **kw), whole)
        span.update(
            prompt=res.prompt_tokens,
            cached=res.cached_tokens,
            completion=res.completion_tokens,
            reasoning=res.reasoning_tokens,
            tools=[c.name for c in res.tool_calls],
        )
        return res
    except BaseException as exc:
        span["error"] = type(exc).__name__
        raise
    finally:
        _TRIES.reset(token)
        span.update(ms=round((time.perf_counter() - t) * 1000), tries=tries)
