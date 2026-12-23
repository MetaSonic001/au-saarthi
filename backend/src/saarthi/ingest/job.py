"""One content-update job: progress the admin can watch, a stop that works, and limits that protect customers.

The job never holds the server: between any two steps it checks for a stop request, its page and time limits, and how
busy the machine is. A page is complete in the index before the next one starts, so stopping loses nothing.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from saarthi.config import Settings
from saarthi.ops.load import Load, measure


class JobStopped(Exception):
    """The job ends here; what is already indexed stays."""


@dataclass
class CrawlJob:
    settings: Settings
    started_by: str = "manual"
    kind: str = "update"  # update: page by page, safe beside customers | full: whole site, offline machines
    customers: Callable[[], int] = lambda: 0  # questions being answered right now
    guard: bool = True  # wait while the machine is busy
    state: str = "starting"  # starting | running | waiting | paused | stopping | done | stopped | failed
    note: str = ""
    total: int = 0
    done: int = 0
    current: str = ""
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    run_id: int | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    load: Load | None = None
    checked: dict[str, Any] = field(default_factory=dict)  # what the check of AU's site map found
    _stop: bool = False
    _paused: bool = False
    _t0: float = field(default_factory=time.monotonic)
    _waited: float = 0.0

    @property
    def active(self) -> bool:
        return self.finished_at is None

    def stop(self, why: str = "stopped by the admin") -> None:
        self._stop = True
        self.state, self.note = "stopping", why

    def pause(self, on: bool) -> None:
        self._paused = on
        if on and not self._stop:
            self.state, self.note = "paused", "paused by the admin"

    def finish(self, state: str, note: str = "") -> None:
        self.state, self.note, self.current = state, note, ""
        self.finished_at = datetime.now(UTC)

    def _busy(self, now: Load, resuming: bool) -> str:
        s, gap = self.settings, 15.0 if resuming else 0.0  # resume only once clearly calmer, so it doesn't flicker
        if now.memory_pct is not None and now.memory_pct > s.crawl_max_memory_pct - gap / 5:
            return f"memory at {now.memory_pct:.0f}%"
        if now.cpu_pct is not None and now.cpu_pct > s.crawl_max_cpu_pct - gap:
            return f"CPU at {now.cpu_pct:.0f}%"
        if now.loop_lag_ms > s.crawl_max_lag_ms:
            return "replies are slowing down"
        return ""

    async def checkpoint(self) -> None:
        """Called between steps. Returns when it is fine to go on; raises JobStopped when the job must end."""
        t0, waiting = time.monotonic(), False
        while True:
            if self._stop:
                raise JobStopped(self.note or "stopped by the admin")
            if self.guard and time.monotonic() - self._t0 - self._waited > self.settings.crawl_max_minutes * 60:
                raise JobStopped(f"time limit of {self.settings.crawl_max_minutes} minutes reached; the rest waits for the next update")
            why, state = "", "waiting"
            if self._paused:
                why, state = "paused by the admin", "paused"
            elif self.guard:
                if self.customers():
                    why = "answering customers first"
                else:
                    self.load = await measure(0.3)
                    why = self._busy(self.load, waiting)
            if self._stop:
                continue
            if not why:
                self.state, self.note = "running", ""
                if waiting:
                    self._waited += time.monotonic() - t0
                return
            self.state, self.note, waiting = state, why, True
            if not self._paused and time.monotonic() - t0 > self.settings.crawl_max_wait_minutes * 60:
                raise JobStopped(f"the server stayed busy for {self.settings.crawl_max_wait_minutes} minutes ({why})")
            await asyncio.sleep(0.3 if self._paused or self.customers() else 1.5)

    def view(self) -> dict[str, Any]:
        secs = ((self.finished_at or datetime.now(UTC)) - self.started_at).total_seconds()
        left = round(secs / self.done * (self.total - self.done)) if self.active and self.done >= 3 else None
        return {
            "active": self.active,
            "kind": self.kind,
            "state": self.state,
            "note": self.note,
            "total": self.total,
            "done": self.done,
            "current": self.current,
            "started_by": self.started_by,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "seconds": round(secs),
            "seconds_left": left,
            "run_id": self.run_id,
            "stats": self.stats,
            "checked": self.checked,
            "cpu_pct": self.load.cpu_pct if self.load else None,
            "memory_pct": self.load.memory_pct if self.load else None,
        }
