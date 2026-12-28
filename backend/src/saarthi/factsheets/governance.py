"""Which figure governs when AU's own documents disagree.

The same charge is stated on a product page, in the Most Important Terms and Conditions (MITC) and in the Schedule of
Charges. They mostly agree. Where they do not, the kind of document decides, never its date alone:

1. charge disclosures (MITC, Schedule of Charges, Key Fact Statement): AU must publish these, and customers agree to them;
2. the product's own page;
3. guides, offers and blog posts.

A newer edition replaces an older one only within the same series (this year's MITC and last year's MITC). When two
documents of the same rank disagree, nothing published says which one is right: both figures are given to the customer with
their documents, and no answer may choose one of them.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from typing import Any

import structlog

from saarthi.domain import Chunk, Sentence, source_kind
from saarthi.factsheets import store
from saarthi.factsheets.store import Sheet

log = structlog.get_logger(__name__)

DISCLOSURE, PRODUCT_PAGE, GUIDE = 3, 2, 1
_DISCLOSURE = re.compile(r"mitc|schedule[-_ ]?of[-_ ]?charges|key[-_ ]?fact|\bsoc\b", re.I)
_CARD_DOC = re.compile(r"credit[-_ ]?card|mitc|[-_ ]cc\b|\bcc[-_ ]", re.I)
_SERIES = (("MITC", re.compile(r"mitc|most important", re.I)), ("Schedule of Charges", re.compile(r"schedule|charges|key[-_ ]?fact|\bsoc\b", re.I)))
_INR = re.compile(r"(?:₹|`|rs\.?|inr|spends?(?:\s+of)?)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)?", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_FIRST_YEAR = re.compile(r"\b(?:first|1st|1)\s*(?:st)?\s*year\b|within\s+(?:the\s+)?(?:first\s+)?\d+\s+days|first\s+\d+\s+days", re.I)
_LATER_YEAR = re.compile(r"\b(?:2nd|2|second)\s*(?:nd)?\s*year|next year|onwards|renewal|anniversary|in a year|annual spends", re.I)
_WAIVER = re.compile(r"waiv|spends?\b", re.I)

ANNUAL_FEE, WAIVER_FIRST, WAIVER_LATER, FOREX = "annual_fee", "fee_waiver_first_year", "fee_waiver", "forex_markup"
LABELS = {
    ANNUAL_FEE: {"en": "yearly fee", "hi": "सालाना फीस", "hinglish": "yearly fee"},
    WAIVER_FIRST: {"en": "first-year spend for the fee waiver", "hi": "पहले साल की फीस माफी के लिए खर्च", "hinglish": "pehle saal ki fee maafi ke liye kharch"},
    WAIVER_LATER: {"en": "yearly spend for the fee waiver", "hi": "फीस माफी के लिए सालाना खर्च", "hinglish": "fee waiver ke liye yearly kharch"},
    FOREX: {"en": "foreign currency markup", "hi": "विदेशी मुद्रा मार्कअप", "hinglish": "foreign currency markup"},
}  # fmt: skip


@dataclass(frozen=True)
class Stated:
    """One document's figure for one point of one product."""

    value: float
    rank: int
    series: str  # "MITC", "Schedule of Charges", or the page's address
    at: datetime | None
    sentence: Sentence
    chunk: Chunk


@dataclass
class Ruling:
    product: Sheet
    attribute: str
    governing: list[Stated]  # one a series; more than one value among them = unresolved
    outranked: list[Stated] = field(default_factory=list)

    @property
    def values(self) -> list[float]:
        return sorted({s.value for s in self.governing})

    @property
    def unresolved(self) -> bool:
        return len(self.values) > 1

    def shown(self, value: float) -> str:
        return f"{value:g}%" if self.attribute == FOREX else rupees(value)

    def sources(self) -> list[Stated]:
        """One document for each figure, the newest that states it."""
        best: dict[float, Stated] = {}
        for s in sorted(self.governing, key=lambda s: str(s.at or "")):
            best[s.value] = s
        return [best[v] for v in self.values]


def rupees(value: float) -> str:
    whole = str(round(value))
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"₹{head},{tail}" if head else f"₹{tail}"


# "₹ 49 per month" is not a yearly fee, nor is a spend "within the statement cycle" a yearly one
_MONTHLY = re.compile(r"per month|monthly|a month|statement cycle", re.I)


def rank_of(url: str, title: str = "") -> int:
    kind = source_kind(url)
    if kind == "blog":
        return GUIDE
    if _DISCLOSURE.search(f"{url.rsplit('/', 1)[-1]} {title}"):
        return DISCLOSURE
    return PRODUCT_PAGE if kind == "page" else GUIDE


def series_of(url: str, title: str = "") -> str:
    name = f"{url.rsplit('/', 1)[-1]} {title}"
    return next((label for label, pat in _SERIES if pat.search(name)), url) if rank_of(url, title) == DISCLOSURE else url


def _amount(text: str) -> float | None:
    if re.search(r"lifetime free", text, re.I):
        return 0.0
    if m := _INR.search(text):
        scale = {"l": 1e5, "c": 1e7}.get((m[2] or " ")[0].lower(), 1.0)
        return float(m[1].replace(",", "")) * scale if re.search(r"\d", m[1]) else None
    return 0.0 if re.search(r"\bnil\b|\bno (?:annual|joining|yearly)", text, re.I) else None


def _figures(text: str, label: str = "") -> Iterable[tuple[str, float]]:
    """(attribute, figure) pairs in a statement about one product; `label` is the row it stands in."""
    about = f"{label} {text}"
    if re.search(r"mark-?\s?up", about, re.I) and (m := _PCT.search(text)):
        yield FOREX, float(m[1])
        return
    for part in re.split(r"[;]|\.\s+(?=\d|[A-Z])", text):
        value = _amount(part)
        if value is None or (value and _MONTHLY.search(part)):
            continue
        if _WAIVER.search(part) or re.search(r"waiv|spends condition", label, re.I):
            if _FIRST_YEAR.search(part):
                yield WAIVER_FIRST, value
            elif _LATER_YEAR.search(f"{part} {label}"):
                yield WAIVER_LATER, value
        elif re.search(r"(?:annual|renewal|membership).{0,12}fee", about, re.I) and (value == 0 or not re.search(r"one[- ]time", text, re.I)):
            yield ANNUAL_FEE, value


def _cells(text: str) -> tuple[str, list[str]]:
    """A row's label and its cells, without the column heading repeated in front of each ("Credit Cards: ₹ 100")."""
    label, *cells = [c.strip() for c in text.split(" | ")]
    heads = [c.split(": ", 1)[0] for c in cells if ": " in c]
    same = len(heads) == len(cells) and len(set(heads)) == 1
    return label, [c.split(": ", 1)[1] if same else c for c in cells]


def _products(sheets: list[Sheet], cell: str) -> list[Sheet]:
    """The products a name cell lists: "Vetta & Tejas", "Zenith , NOMO, Traverse (NRI)"."""
    names = [re.sub(r"\(.*?\)", " ", n).strip() for n in re.split(r",|&|/|\band\b", cell)]
    return [s for n in names if n and (s := store.named(sheets, n) or store.named(sheets, f"{n} credit card"))]


def read_row(sheets: list[Sheet], text: str) -> list[tuple[Sheet, str, float]]:
    """What a table row of a charge document says: name cells, each followed by its figure."""
    if " | " not in text:
        return []
    label, cells = _cells(text)
    out = []
    for name, value in pairwise(cells):
        if re.search(r"\d", name) or len(name) > 260:
            continue
        for product in _products(sheets, name):
            out += [(product, attribute, v) for attribute, v in _figures(value, label)]
    return out


def settle(found: list[tuple[Sheet, str, Stated]]) -> list[Ruling]:
    """One ruling for every product and point that more than one document states."""
    by: dict[tuple[str, str], list[Stated]] = {}
    products = {}
    for product, attribute, stated in found:
        products[product.id] = product
        by.setdefault((product.id, attribute), []).append(stated)
    out = []
    for (pid, attribute), all_ in by.items():
        docs: dict[str, list[Stated]] = {}
        for s in all_:
            docs.setdefault(s.chunk.url, []).append(s)
        # A document that gives one product two figures for one point was misread (a "Zenith⁺" whose plus sign is lost in the
        # PDF's text), so it settles nothing about that product.
        clear = [d[0] for d in docs.values() if len({s.value for s in d}) == 1]
        newest: dict[str, Stated] = {}
        for s in sorted(clear, key=lambda s: str(s.at or "")):
            newest[s.series] = s
        if not newest:
            continue
        top = max(s.rank for s in newest.values())
        governing = [s for s in newest.values() if s.rank == top]
        outranked = [s for s in newest.values() if s.rank < top and s.value not in {g.value for g in governing}]
        out.append(Ruling(products[pid], attribute, governing, outranked))
    return out


async def rulings(rt: Any, reader: Any) -> list[Ruling]:
    """Every point read from AU's charge documents and the cards' own pages, settled."""
    from saarthi.rag.named_pages import _titles

    sheets = [s for s in await store.all_sheets(rt) if s.family == "credit_card" and s.id != s.family]
    found: list[tuple[Sheet, str, Stated]] = []
    for url, title in await _titles(rt):
        if rank_of(url, title) != DISCLOSURE or not _CARD_DOC.search(f"{url} {title}") or re.search(r"commercial|corporate|business", url, re.I):
            continue
        for c in await reader.chunks(url):
            for s in c.sentences:
                for product, attribute, value in read_row(sheets, s.text):
                    found.append((product, attribute, Stated(value, DISCLOSURE, series_of(url, title), c.last_modified, s, c)))
    for sheet in sheets:
        for fact, s, c in await store.live_facts(reader, sheet):
            if fact.attribute not in ("annual_fee", "fee_waiver", "forex_markup") or rank_of(c.url, c.title) == DISCLOSURE:
                continue
            label = {"annual_fee": "annual fee", "fee_waiver": "waiver", "forex_markup": "markup"}[fact.attribute]
            for attribute, value in _figures(fact.value, label):
                found.append((sheet, attribute, Stated(value, rank_of(c.url, c.title), c.url, c.last_modified, s, c)))
    return settle(found)


class Governance:
    """The rulings, kept in memory and worked out again when the content changes."""

    def __init__(self, rt: Any, reader: Any) -> None:
        self.rt, self.reader = rt, reader
        self._made_for: int | None = None
        self._all: list[Ruling] = []

    async def refresh(self, content_rev: int) -> None:
        if content_rev == self._made_for:
            return
        t = time.perf_counter()
        try:
            self._all = await rulings(self.rt, self.reader)
            self._made_for = content_rev
        except Exception as exc:  # the answers go on with the fact sheets alone
            log.warning("governance.failed", error=repr(exc)[:200])
            return
        log.info(
            "governance.ready",
            points=len(self._all),
            unresolved=[f"{r.product.name}: {r.attribute}" for r in self._all if r.unresolved],
            ms=round((time.perf_counter() - t) * 1000),
        )

    def conflicts(self, product_ids: set[str] | None = None) -> list[Ruling]:
        return [r for r in self._all if r.unresolved and (product_ids is None or r.product.id in product_ids)]

    def outranked(self, product_ids: set[str]) -> list[Ruling]:
        return [r for r in self._all if r.outranked and not r.unresolved and r.product.id in product_ids]
