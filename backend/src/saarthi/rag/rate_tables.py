"""AU's deposit rate tables, read from the indexed pages by their structure.

Nothing about a table is written into the code or the config: not its heading, not its columns, not its date. The
config only names the official rates page for each product (a hint; the pages retrieved for the question are tried
too). On that page every table is found from its rows ("<tenure band> | <label>: <n>%"), and each rate column is
classified from its own words:

* customer category: "Senior Citizen" in the column label or the table heading → senior, else regular;
* variant: "monthly / quarterly payout" → monthly; non-callable, bulk, ≥ ₹1 crore, green, FCNR, tax-saver → special;
  everything else → retail (the table a plain "FD rate" question is about);
* effective date: the "w.e.f. / effective from" sentence inside the table's own section;
* compounding: worked out from the table's own "Annualized Yield" column (7.25% that yields 7.45% → quarterly).

When AU changes the layout, the tables are still found as long as rows keep a tenure and a rate. If no retail table
can be read, callers fall back to the normal model answer and the crawl logs a warning for the admin.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi.conversion import journeys as jr
from saarthi.domain import Chunk, Sentence
from saarthi.rag.tenure import _SENIOR

_PCT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")
_RATE_LABEL = re.compile(r"interest|\brates?\b|\broi\b", re.I)
_YIELD_LABEL = re.compile(r"annuali[sz]ed|\byield\b", re.I)
_MONTHLY = re.compile(r"\b(monthly|quarterly)\s+pay\s*-?outs?\b", re.I)
_SPECIAL = re.compile(r"non[- ]?callable|\bbulk\b|>=|≥|\bgreen\b|\bfcnr\b|tax[- ]?saver|\brfc\b|\b1\s*crore\b", re.I)
_FD = re.compile(r"\b(fds?|fixed deposits?|term deposits?)\b", re.I)
_RD = re.compile(r"\b(rds?|recurring deposits?)\b", re.I)
log = structlog.get_logger(__name__)
_EFFECTIVE = re.compile(r"w\.?\s?e\.?\s?f\.?|with effect from|effective (?:from|date)", re.I)
_DATE = re.compile(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s*[ ,]?\s*([A-Za-z]{3,9})\.?\s*['’,]?\s*,?\s*'?(\d{4})")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@dataclass
class RateTable:
    url: str
    title: str
    section: str  # full heading path of the table
    heading: str  # the table's own heading (last part of the path)
    column: str  # the rate column's label
    product: str  # fd | rd | "" when the page doesn't say
    category: str  # regular | senior
    variant: str  # retail | monthly | special
    rows: list[jr.RateRow]
    effective: str | None = None  # "16 December 2026"
    effective_ref: tuple[Sentence, Chunk] | None = None  # the sentence that states the date (for a citation)
    yields: dict[str, float] = field(default_factory=dict)  # sentence id → annualized yield %, same row

    def at(self, months: float) -> jr.RateRow | None:
        """The row whose tenure band contains `months`."""
        return next((r for r in self.rows if r.band[0] - 1e-6 <= months <= r.band[1] + 1e-6), None)

    @property
    def highest(self) -> jr.RateRow:
        return max(self.rows, key=lambda r: (r.rate, -r.band[0]))

    @property
    def lowest(self) -> jr.RateRow:
        return min(self.rows, key=lambda r: (r.rate, r.band[0]))

    def compounding(self, row: jr.RateRow) -> int:
        """Compounding periods a year implied by AU's own yield for this row (0 = simple interest, no yield given)."""
        y = self.yields.get(row.sentence.id)
        if y is None:
            ys = [(r, self.yields[r.sentence.id]) for r in self.rows if r.sentence.id in self.yields]
            if not ys or row.band[1] <= min(r.band[0] for r, _ in ys):
                return 0  # AU gives no yield for its shortest tenures: interest is simple there
            row, y = ys[0]
        return implied_compounding(row.rate, y)


def implied_compounding(rate: float, annual_yield: float) -> int:
    """The compounding frequency n (1, 2, 4, 12) for which (1 + r/n)^n - 1 is closest to the published yield."""
    if annual_yield <= rate + 1e-9:
        return 1
    best = min((1, 2, 4, 12), key=lambda n: abs(((1 + rate / 100 / n) ** n - 1) * 100 - annual_yield))
    return best


def effective_date(text: str) -> str | None:
    """'Applicable Interest Rates on Fixed Deposits w.e.f. 16 th December, 2026' → '16 December 2026'."""
    m = _EFFECTIVE.search(text or "")
    if not m:
        return None
    d = _DATE.search(text[m.end() : m.end() + 40])
    if not d:
        return None
    mon = _MONTHS.get(d.group(2).lower()[:3])
    if not mon:
        return None
    return f"{int(d.group(1))} {_MONTH_NAMES[mon - 1]} {d.group(3)}"


def short_date(full: str | None) -> str | None:
    """'16 December 2026' → '16 Dec 2026'."""
    if not full:
        return None
    p = full.split()
    return f"{p[0]} {p[1][:3]} {p[2]}" if len(p) == 3 else full


def _label(cell: str) -> tuple[str, str] | None:
    if ":" not in cell:
        return None
    lab, val = cell.split(":", 1)
    return lab.strip().strip("*").strip(), val.strip()


def discover(chunks: list[Chunk]) -> list[RateTable]:
    """Every rate table on a page (≥ 3 rows with a tenure band and a rate), one per rate column."""
    by_section: dict[str, list[tuple[Sentence, Chunk]]] = {}
    for c in sorted(chunks, key=lambda c: c.position):
        by_section.setdefault(c.section or c.title, []).extend((s, c) for s in c.sentences)
    out: list[RateTable] = []
    for section, sents in by_section.items():
        columns: dict[str, list[jr.RateRow]] = {}
        yields: dict[str, float] = {}
        eff: tuple[str, Sentence, Chunk] | None = None
        for s, c in sents:
            if eff is None and (d := effective_date(s.text)):
                eff = (d, s, c)
            parts = [p.strip() for p in s.text.split(" | ")]
            if len(parts) < 2:
                continue
            band = jr.parse_band(parts[0])
            if not band:
                continue
            tenure = parts[0].split(":", 1)[1].strip() if ":" in parts[0] else parts[0]
            for p in parts[1:]:
                lv = _label(p)
                if not lv or not (m := _PCT.search(lv[1])):
                    continue
                lab, _ = lv
                if _YIELD_LABEL.search(lab):
                    yields[s.id] = float(m.group(1))
                elif _RATE_LABEL.search(lab):
                    key = re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", lab)).strip().lower()
                    columns.setdefault(key, []).append(jr.RateRow(s, c, band, float(m.group(1)), m.group(0), tenure))
        heading = section.split("›")[-1].strip()
        title = sents[0][1].title if sents else ""
        product = "rd" if _RD.search(f"{section} {title}") else "fd" if _FD.search(f"{section} {title}") else ""
        for key, rows in columns.items():
            if len(rows) < 2:
                continue
            label_and_heading = f"{key} {heading}"
            out.append(
                RateTable(
                    url=sents[0][1].url,
                    title=title,
                    section=section,
                    heading=heading,
                    column=key,
                    product=product,
                    category="senior" if _SENIOR.search(key) or (_SENIOR.search(heading) and not _SENIOR.search(" ".join(columns))) else "regular",
                    variant="monthly" if _MONTHLY.search(label_and_heading) else "special" if _SPECIAL.search(heading) else "retail",
                    rows=rows,
                    effective=eff[0] if eff else None,
                    effective_ref=(eff[1], eff[2]) if eff else None,
                    yields={r.sentence.id: yields[r.sentence.id] for r in rows if r.sentence.id in yields},
                )
            )
    return out


def pick(tables: list[RateTable], product: str, category: str = "regular", variant: str = "retail") -> RateTable | None:
    """The table for this product, customer category and variant (the one with most rows when several match)."""
    ok = [t for t in tables if t.category == category and t.variant == variant and t.product in (product, "")]
    ok.sort(key=lambda t: (t.product == product, len(t.rows)), reverse=True)
    return ok[0] if ok else None


def parse_table_id(table_id: str) -> tuple[str, str, str]:
    """Journey config ids → (product, variant, category): 'fd_monthly_senior' → ('fd', 'monthly', 'senior')."""
    parts = table_id.split("_")
    product = parts[0]
    variant = "monthly" if "monthly" in parts else "retail"
    category = "senior" if "senior" in parts else "regular"
    return product, variant, category


async def tables_for(reader: Any, cfg: dict[str, Any], product: str, extra_urls: list[str] | tuple[str, ...] = ()) -> list[RateTable]:
    """The tables on the first page (configured rates page, then pages retrieved for the question) that has a retail
    rate table for this product. Empty when none can be read."""
    hint = ((cfg.get("rate_tables") or {}).get(product) or {}).get("url")
    seen: set[str] = set()
    for url in [u for u in [hint, *extra_urls] if u]:
        if url in seen:
            continue
        seen.add(url)
        tables = discover(await reader.chunks(url))
        if pick(tables, product):
            return [t for t in tables if t.product in (product, "")]
    return []


async def stamp_effective(reader: Any, citations: list[Any]) -> None:
    """Give each cited rate (a quote with a %) the effective date its table states, so every rate answer, the
    model's included, shows "w.e.f." next to the figure. A page with no stated date leaves the citation as is."""
    urls = {c.url for c in citations if "%" in (c.quote or "") and not c.effective}
    if not urls:
        return
    by_sid: dict[str, str] = {}
    for url in urls:
        try:
            for t in discover(await reader.chunks(url)):
                if t.effective:
                    by_sid.update({r.sentence.id: t.effective for r in t.rows})
        except Exception as exc:  # a page that can't be read only loses its date label
            log.warning("rate_tables.effective_failed", url=url, error=repr(exc))
    for c in citations:
        if not c.effective and c.sentence_id in by_sid:
            c.effective = by_sid[c.sentence_id]


def maturity(amount: float, rate: float, months: float, compounding: int) -> float:
    """Maturity value of a cumulative deposit. compounding 0 = simple interest. Days are months x 365/12."""
    years = months / 12
    if compounding <= 0:
        return amount * (1 + rate / 100 * years)
    n = compounding
    whole = math.floor(years * n + 1e-9)
    value = amount * (1 + rate / 100 / n) ** whole
    rest = years - whole / n
    return value * (1 + rate / 100 * rest)  # the part-period after the last compounding earns simple interest
