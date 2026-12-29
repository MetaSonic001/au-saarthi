"""Every product's facts, their figures and the settled disagreements, kept ready so that no question waits for them.

Made in the background when the server starts and again when the content changes; until it is ready, a question reads the
facts it needs itself.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import structlog

from saarthi.domain import Chunk, Sentence
from saarthi.factsheets import governance as gov
from saarthi.factsheets import store
from saarthi.factsheets.governance import ANNUAL_FEE, FOREX, Ruling
from saarthi.factsheets.store import Fact, Sheet

log = structlog.get_logger(__name__)

Live = list[tuple[Fact, Sentence, Chunk]]
LOUNGES = ("domestic", "international", "railway")
_PER = {"quarter": 4, "month": 12}
_COUNT = re.compile(
    r"\b(\d+|one|two|four|eight)\b(?!\s*(?:st|nd|rd|th)\b)[^.;₹\d(]{0,70}?\b(?:per|every|each|a)\s+(?:calendar\s+)?(quarter|month|year|annum)\b|\b(\d+)\b[^.;₹\d(]{0,60}\bannually\b",
    re.I,
)
_SPEND = re.compile(r"\bspen[dt]\w*\b[^.]{0,60}(?:₹|\brs\.?|\binr)\s*\d|(?:₹|\brs\.?|\binr)\s*[\d,]+[^.]{0,40}\bspen[dt]", re.I)
_WORD_NUMBER = {"one": 1, "two": 2, "four": 4, "eight": 8}


def visits_a_year(value: str) -> int | None:
    """ "2 complimentary domestic lounge visits every quarter" → 8."""
    m = _COUNT.search(value)
    if not m:
        return None
    if m[3]:
        return int(m[3])
    n = _WORD_NUMBER.get(m[1].lower()) or int(m[1])
    return n * _PER.get(m[2].lower(), 1)


class Shelf:
    def __init__(self, rt: Any, reader: Any) -> None:
        self.rt, self.reader = rt, reader
        self.governance = gov.Governance(rt, reader)
        self.sheets: list[Sheet] = []
        self._facts: dict[str, Live] = {}
        self._made_for: int | None = None
        self._task: asyncio.Task[None] | None = None

    def refresh(self, content_rev: int) -> asyncio.Task[None] | None:
        """Start making it for this content, unless that is done or under way."""
        if content_rev != self._made_for and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._make(content_rev))
        return self._task

    async def ready(self, content_rev: int) -> None:
        if task := self.refresh(content_rev):
            await asyncio.shield(task)

    async def _make(self, content_rev: int) -> None:
        t = time.perf_counter()
        try:
            sheets = await store.all_sheets(self.rt)
            facts = {}
            for s in sheets:
                facts[s.id] = await self._with_conditions(s, await store.live_facts(self.reader, s))
                await asyncio.sleep(0)  # customers are being answered meanwhile
            await self.governance.refresh(content_rev)
            self.sheets, self._facts, self._made_for = sheets, facts, content_rev
            log.info("shelf.ready", products=len(facts), ms=round((time.perf_counter() - t) * 1000))
        except Exception as exc:
            log.warning("shelf.failed", error=repr(exc)[:200])

    async def _with_conditions(self, sheet: Sheet, live: Live) -> Live:
        """ "Access 16 domestic lounges" and "spend ₹50,000 in the quarter to get it" are two sentences of a card's page: a fact
        sheet that kept only the first gets the second put in front of it."""
        if (
            sheet.kind != "card"
            or not any(f.attribute == "lounge" for f, *_ in live)
            or any(_SPEND.search(f.value) for f, *_ in live if f.attribute == "lounge")
        ):
            return live
        for chunk in await self.reader.chunks(sheet.url):
            for s in chunk.sentences:
                if re.search(r"\blounge", s.text, re.I) and _SPEND.search(s.text) and len(s.text) < 300:
                    return [(Fact("lounge", s.text, chunk.url, s.id, s.text), s, chunk), *live]
        return live

    async def all_sheets(self) -> list[Sheet]:
        return self.sheets or await store.all_sheets(self.rt)

    async def facts(self, sheet: Sheet) -> Live:
        kept = self._facts.get(sheet.id)
        return kept if kept is not None else await store.live_facts(self.reader, sheet)

    def rulings(self, product_ids: set[str]) -> list[Ruling]:
        return [r for r in self.governance._all if r.product.id in product_ids]

    async def family(self, product_id: str) -> list[Sheet]:
        """Every product of a kind: the kids and senior accounts are savings accounts too."""
        return [s for s in await self.all_sheets() if s.id != s.family and (s.family == product_id or s.family.endswith(f"_{product_id}"))]

    async def figures(self, sheets: list[Sheet]) -> dict[tuple[str, str], float]:
        """(product, point) → its figure, only where it is certain: a disagreement or two readings leave it out."""
        out: dict[tuple[str, str], float] = {}
        ids = {s.id for s in sheets}
        for r in self.rulings(ids):
            if r.attribute in (ANNUAL_FEE, FOREX) and not r.unresolved:
                out[r.product.id, r.attribute] = r.values[0]
        for s in sheets:
            counts: dict[str, set[int]] = {}
            for f, *_ in await self.facts(s):
                if f.attribute == "lounge" and (n := visits_a_year(f.value)) is not None:
                    for kind in LOUNGES:
                        if re.search(rf"\b{kind}\b", f.value, re.I):
                            counts.setdefault(kind, set()).add(n)
                elif f.attribute == FOREX and (s.id, FOREX) not in out and (m := re.search(r"(\d+(?:\.\d+)?)\s*%", f.value)):
                    out[s.id, FOREX] = float(m[1])
                elif f.attribute == FOREX and (s.id, FOREX) not in out and re.search(r"\b(?:zero|0|no)\b.{0,20}mark", f.value, re.I):
                    out[s.id, FOREX] = 0.0
            for kind, seen in counts.items():
                if len(seen) == 1:
                    out[s.id, f"lounge_{kind}"] = float(next(iter(seen)))
        return out
