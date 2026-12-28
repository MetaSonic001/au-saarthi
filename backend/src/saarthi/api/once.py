"""One run per question asked, however many times the request arrives.

The chat window gives each question an id. A second request with that id (a reconnect, a retry after a lost reply)
joins the run already working on it, or gets its finished answer; it never starts another. A run that failed leaves
nothing behind, so asking again with the same id works. Works across servers through the shared cache.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import structlog

from saarthi.providers.cache import Cache

log = structlog.get_logger(__name__)

Event = dict[str, Any]
Work = Callable[[Callable[[Event], Awaitable[None]]], Awaitable[Event]]
_KEEP_S = 300  # how long a finished answer can be fetched again
_LEFT_S = 5.0  # a dropped connection has this long to come back before the work is stopped


class _Run:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self.listeners: set[asyncio.Queue[Event]] = set()
        self.task: asyncio.Task[None] | None = None

    async def emit(self, ev: Event) -> None:
        self.events.append(ev)
        for q in self.listeners:
            q.put_nowait(ev)


class Once:
    def __init__(self, cache: Cache, timeout_s: float) -> None:
        self.cache = cache
        self.timeout_s = timeout_s
        self.runs: dict[str, _Run] = {}

    @staticmethod
    def key(request_id: str, session_id: str, question: str) -> str:
        """An id sent with another question or from another chat is another run."""
        return hashlib.sha256(f"{request_id or uuid.uuid4().hex}|{session_id}|{question}".encode()).hexdigest()[:40]

    async def known(self, key: str) -> bool:
        return key in self.runs or await self.cache.get(f"once:{key}") is not None

    async def events(self, key: str, work: Work, *, shared: bool) -> AsyncIterator[Event]:
        """Every event of the run, from its start, ending with one "answer" or "error". `shared`: the caller sent an id."""
        run = self.runs.get(key)
        if run is None:
            run = self.runs[key] = _Run()
            run.task = asyncio.create_task(self._drive(key, run, work, shared))
        else:
            log.info("once.joined")
        q: asyncio.Queue[Event] = asyncio.Queue()
        for ev in run.events:
            q.put_nowait(ev)
        run.listeners.add(q)
        try:
            while True:
                ev = await q.get()
                yield ev
                if ev["type"] in ("answer", "error"):
                    return
        finally:
            run.listeners.discard(q)
            if not run.listeners and run.task and not run.task.done():
                asyncio.get_running_loop().call_later(_LEFT_S, self._stop_if_left, run)

    @staticmethod
    def _stop_if_left(run: _Run) -> None:
        if not run.listeners and run.task and not run.task.done():
            run.task.cancel()

    async def _drive(self, key: str, run: _Run, work: Work, shared: bool) -> None:
        slot, mine = f"once:{key}", True
        final: Event = {"type": "error", "code": "failed"}
        try:
            if shared and not await self.cache.set_nx(slot, {"type": "running"}, int(self.timeout_s) + 5):
                mine = False
                final = await self._elsewhere(slot)
            else:
                final = await work(run.emit)
        except TimeoutError:
            final = {"type": "error", "code": "timeout"}
        except Exception:
            log.exception("once.failed")
        finally:
            self.runs.pop(key, None)
            if shared and mine:
                if final["type"] == "answer":
                    await self.cache.set(slot, final, _KEEP_S)
                else:
                    await self.cache.delete(slot)
            await run.emit(final)

    async def _elsewhere(self, slot: str) -> Event:
        """The run belongs to another server, or has finished: wait for its answer."""
        end = asyncio.get_running_loop().time() + self.timeout_s
        while asyncio.get_running_loop().time() < end:
            got = await self.cache.get(slot)
            if got is None:
                break  # it failed there
            if got.get("type") == "answer":
                return got
            await asyncio.sleep(0.3)
        return {"type": "error", "code": "timeout"}
