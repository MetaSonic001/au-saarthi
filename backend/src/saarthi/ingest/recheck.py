"""Re-check every open radar flag against the current rules and the facts table.

Runs at start-up and after every crawl (partial ones too), so flags stored under older, looser rules, or flags
that a later crawl made untrue, never stay on the console. A cleared flag keeps its row with status "cleared"
(audit trail); only "open" and "acknowledged" flags are shown.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select

from saarthi.ingest.facts import Fact, expired_dates, find_conflicts
from saarthi.storage.db import ConflictRow, CrawlRun, FactRow, StaleItem

if TYPE_CHECKING:
    from saarthi.runtime import Runtime

log = structlog.get_logger(__name__)
SHOWN = ("open", "acknowledged")


async def recheck_radar(rt: Runtime, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    now = datetime.now(UTC)
    async with rt.db.session() as s:
        rows = (await s.execute(select(FactRow))).scalars().all()
        facts = [Fact(r.key, r.attribute, r.value, r.number, r.unit, [], r.url, r.sentence_id or "", r.sentence, now) for r in rows]
        live = {c.id: c for c in find_conflicts(facts)}
        cleared_c = added_c = 0
        stored = {r.id: r for r in (await s.execute(select(ConflictRow))).scalars().all()}
        for cid, row in stored.items():
            if row.status in SHOWN and cid not in live:
                row.status, cleared_c = "cleared", cleared_c + 1
            elif cid in live:
                row.values, row.last_seen = live[cid].values, now
                if row.status == "cleared":
                    row.status = "open"
        for cid, c in live.items():
            if cid not in stored:
                s.add(ConflictRow(id=cid, key=c.key, values=c.values, severity=c.severity))
                added_c += 1
        cleared_s = 0
        for st in (await s.execute(select(StaleItem).where(StaleItem.status.in_(SHOWN), StaleItem.reason == "past_date"))).scalars():
            try:
                flagged = date.fromisoformat(st.detail[:10])
            except ValueError:
                flagged = None
            # The flagged date itself must be an end date that has passed (not the start of the same offer).
            if flagged not in expired_dates(st.sentence, st.url, today):
                st.status, cleared_s = "cleared", cleared_s + 1
    out = {"conflicts_live": len(live), "conflicts_cleared": cleared_c, "conflicts_added": added_c, "stale_cleared": cleared_s}
    log.info("radar.recheck", **out)
    return out


async def close_orphan_runs(rt: Runtime) -> int:
    """At start-up no crawl of this server can be running: a run still marked "running" was cut off (restart,
    stopped process) and must not show as in progress on the console."""
    n = 0
    async with rt.db.session() as s:
        for run in (await s.execute(select(CrawlRun).where(CrawlRun.status == "running"))).scalars():
            run.status, n = "interrupted", n + 1
            run.errors = [*(run.errors or []), "interrupted: the process stopped before the run finished"]
    if n:
        log.info("crawl.orphans_closed", runs=n)
    return n
