"""Per-request trace of the answer pipeline, for evaluation and debugging. Off unless a caller opens one.

The engine calls `note(stage, **data)` at each step (route, understand, retrieval, answer path, prompt, raw model
output, verification, final answer). Outside `capture()` every call is a no-op, so production requests pay nothing.

    with trace.capture() as t:
        ans = await engine.ask(req)
    t["stages"]  # [{"stage": "retrieve", ...}, ...]
"""

from __future__ import annotations

import contextvars
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_CURRENT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("saarthi_trace", default=None)


@contextmanager
def capture() -> Iterator[dict[str, Any]]:
    t: dict[str, Any] = {"t0": time.perf_counter(), "stages": []}
    token = _CURRENT.set(t)
    try:
        yield t
    finally:
        _CURRENT.reset(token)


def active() -> bool:
    return _CURRENT.get() is not None


def note(stage: str, **data: Any) -> None:
    t = _CURRENT.get()
    if t is None:
        return
    t["stages"].append({"stage": stage, "ms": round((time.perf_counter() - t["t0"]) * 1000, 1), **data})


def chunks_summary(chunks: list[Any]) -> list[dict[str, Any]]:
    """Retrieved chunks as plain data (url, section, scores, sentences)."""
    out = []
    for i, rc in enumerate(chunks, 1):
        c = rc.chunk
        out.append(
            {
                "rank": i,
                "url": c.url,
                "title": c.title,
                "section": c.section,
                "score": round(float(rc.score), 4),
                "rerank": round(float(rc.rerank_score), 4) if rc.rerank_score is not None else None,
                "sentences": [s.text[:300] for s in c.sentences],
            }
        )
    return out
