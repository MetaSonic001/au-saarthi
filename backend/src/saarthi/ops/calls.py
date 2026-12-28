"""The model calls of one question: one shared limit on how many and how long, and a record of each.

Every stage (reading, agent, writing) asks the model through `call`, so no stage can spend time the others already
used. The record says why each call was made, how long it took and which requests it needed; it holds no text.
"""

from __future__ import annotations

import asyncio
import contextvars
import time
from collections.abc import AsyncIterator, Iterator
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


async def stream(llm: Any, purpose: str, messages: list[dict[str, Any]], *, reason: str = "", timeout: float, **kw: Any) -> AsyncIterator[Any]:
    """Ask the model within the question's budget and pass its reply on as it is written. `timeout` is for one request.
    Every call is recorded with its reason, tokens, tries and when its first words came."""
    from saarthi.providers.llm import stream_whole

    b = _BUDGET.get()
    if not allows():
        raise OutOfBudget(purpose)
    tries: list[dict[str, Any]] = []
    span: dict[str, Any] = {"purpose": purpose, "reason": reason, "model": kw.get("model"), "start_ms": round((time.perf_counter() - b.t0) * 1000) if b else 0}
    if b:
        b.calls.append(span)
    t = time.perf_counter()
    end = t + (b.left_s() if b else 1e9)
    own = getattr(llm, "stream", None)
    token = _TRIES.set(tries)
    try:
        pieces = own(messages, timeout=timeout, **kw) if own else stream_whole(llm, messages, timeout=timeout, **kw)
        async with asyncio.timeout(end - t):
            async for piece in pieces:
                if isinstance(piece, str):
                    span.setdefault("first_ms", round((time.perf_counter() - t) * 1000))
                else:
                    span.update(
                        prompt=piece.prompt_tokens,
                        cached=piece.cached_tokens,
                        completion=piece.completion_tokens,
                        reasoning=piece.reasoning_tokens,
                        tools=[c.name for c in piece.tool_calls],
                    )
                yield piece
    except BaseException as exc:
        span["error"] = type(exc).__name__
        raise
    finally:
        # the reader may stop early from another context, where this token means nothing
        try:
            _TRIES.reset(token)
        except ValueError:
            pass
        span.update(ms=round((time.perf_counter() - t) * 1000), tries=tries)
