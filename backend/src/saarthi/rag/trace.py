"""Per-request trace of the answer pipeline, for evaluation and debugging.

The engine calls `note(stage, **data)` at each step (route, understand, retrieval, answer path, prompt, raw model
output, verification, final answer). Every question keeps `timeline()`: steps, times and outcomes, no text. The full
stages (prompts, passages, model output) are kept only by an evaluation or a test session started in the console.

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
    """The trace of what runs inside; within another capture, that one goes on."""
    if (outer := _CURRENT.get()) is not None:
        yield outer
        return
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


_SAFE = ("path", "status", "intent", "kind", "attempt", "ok", "reason", "answered", "steps", "stage_of")


def timeline(t: dict[str, Any]) -> list[dict[str, Any]]:
    """The steps without a word of the question, the answer or the prompts."""
    out = []
    for s in t["stages"]:
        row = {"stage": s["stage"], "ms": s["ms"], **{k: s[k] for k in _SAFE if k in s}}
        if s["stage"] in ("retrieve", "look_for"):
            row["passages"], row["pages"] = len(s["chunks"]), len({c["url"] for c in s["chunks"]})
        if s["stage"] == "agent":
            row["lookups"] = [c["tool"] + (f" ({c['error']})" if c["error"] else "") for c in s["calls"]]
        if s.get("codes"):
            row["checks_failed"] = s["codes"]
        out.append(row)
    return out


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
