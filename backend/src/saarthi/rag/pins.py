"""Admin-approved ranking fixes ("pins").

A pin says: for questions about these terms, this page is the right one. Pins come only from an admin
approving a fix suggestion (a user's "wrong page" pick or the offline judge), are audit-logged and can be
switched off. They add a fixed boost in reranking; they never inject text or bypass the answer checks.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from sqlalchemy import select

from saarthi.lang import content_terms
from saarthi.storage.db import Database, RankingPin

MATCH_SHARE = 0.75  # share of a pin's terms the question must contain
REFRESH_S = 60.0  # other API tasks pick up an approval within a minute


@dataclass
class Pin:
    id: int
    terms: frozenset[str]
    url: str
    boost: float


@dataclass
class PinStore:
    pins: list[Pin] = field(default_factory=list)
    revision: str = "0"
    loaded_at: float = 0.0

    async def refresh(self, db: Database) -> None:
        async with db.session() as s:
            rows = (await s.execute(select(RankingPin).where(RankingPin.active.is_(True)).order_by(RankingPin.id))).scalars().all()
        self.pins = [Pin(r.id, frozenset(r.terms or []), r.url, r.boost) for r in rows if r.terms]
        self.revision = hashlib.sha1(",".join(f"{p.id}:{p.boost}" for p in self.pins).encode()).hexdigest()[:10] if self.pins else "0"
        self.loaded_at = time.monotonic()

    async def maybe_refresh(self, db: Database) -> None:
        if time.monotonic() - self.loaded_at > REFRESH_S:
            await self.refresh(db)

    def boosts(self, query: str) -> dict[str, tuple[float, int]]:
        """url → (boost, pin id) for pins whose terms the query covers."""
        if not self.pins:
            return {}
        q = content_terms(query)
        out: dict[str, tuple[float, int]] = {}
        for p in self.pins:
            if len(p.terms & q) / len(p.terms) >= MATCH_SHARE and p.boost > out.get(p.url, (0.0, 0))[0]:
                out[p.url] = (p.boost, p.id)
        return out


def pin_terms(text: str) -> list[str]:
    return sorted(content_terms(text))[:12]
