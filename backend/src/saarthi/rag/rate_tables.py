"""AU's deposit rate tables, read from the indexed pages by their structure.

Nothing about a table is written into the code or the config: not its heading, not its columns, not its date. The
config only names the official rates page for each product (a hint; the pages retrieved for the question are tried
too). On that page every table is found from its rows ("<tenure band> | <label>: <n>%"), and each rate column is
classified from its own words:

* customer category: "Senior Citizen" in the column label or the table heading → senior, else regular;
* variant: "monthly payout" → monthly; "quarterly payout" → quarterly; non-callable, bulk, ≥ ₹1 crore, green, FCNR,
  tax-saver, RFC → special; everything else → retail (the table a plain "FD rate" question is about);
* effective date: the "w.e.f. / effective from" sentence inside the table's own section;
* compounding: worked out from the table's own "Annualized Yield" column (7.25% that yields 7.45% → quarterly);
  RD tables publish no yield column and default to quarterly compounding (4) per IBA convention.

Also provides:
* `discover_savings_slabs(chunks)`: parses AU's savings account balance-slab table using ONLY each row's own
  "Rate of Interest applicable" cell (never the merged methodology cell).
* `discover_bulk_fd(chunks)`: parses AU's bulk FD table (≥ ₹3 Crore) whose columns are amount slabs.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi.conversion import journeys as jr
from saarthi.domain import Chunk, Sentence
from saarthi.rag.tenure import _SENIOR, row_band_days, tenure_to_days

_PCT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")
_RATE_LABEL = re.compile(r"interest|\brates?\b|\broi\b", re.I)
_YIELD_LABEL = re.compile(r"annuali[sz]ed|\byield\b", re.I)
_MONTHLY_PAYOUT = re.compile(r"\bmonthly\s+pay\s*-?outs?\b", re.I)
_QUARTERLY_PAYOUT = re.compile(r"\bquarterly\s+pay\s*-?outs?\b", re.I)
_SPECIAL = re.compile(
    r"non[- ]?callable|\bbulk\b|>=|≥|\bgreen\b|\bfcnr\b|tax[- ]?saver|\brfc\b|\b1\s*crore\b"
    r"|greater\s+than\s+or\s+equal\s+to|crores?\s*(?:and|&)\s+above",
    re.I,
)
_FD = re.compile(r"\b(fds?|fixed deposits?|term deposits?)\b", re.I)
_RD = re.compile(r"\b(rds?|recurring deposits?)\b", re.I)
_SAVINGS_SLAB_LABEL = re.compile(r"balance\s*slab|slab", re.I)
_SAVINGS_RATE_LABEL = re.compile(r"rate\s+of\s+interest\s+applicable|applicable\s+(?:interest\s+)?rate|roi", re.I)
_INR_QTY = re.compile(r"(?:inr|rs\.?|₹)?\s*(\d+(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lacs?|l|thousands?|k)?", re.I)
_AMOUNT_SLAB_COL = re.compile(r"(?:cr|crore|lakh|lac)", re.I)
log = structlog.get_logger(__name__)
_EFFECTIVE = re.compile(r"w\.?\s?e\.?\s?f\.?|with effect from|effective (?:from|date)", re.I)
_DATE = re.compile(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s*[ ,]?\s*([A-Za-z]{3,9})\.?\s*['’,]?\s*,?\s*'?(\d{4})")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]

RETAIL_FD_MAX_EXCLUSIVE = 30_000_000.0  # ₹3 Crore


@dataclass
class SavingsSlab:
    """One ordered balance slab from AU's savings account interest rate table."""

    lo: float  # inclusive lower bound in INR (0 for "< 1 Lakh")
    hi: float | None  # exclusive upper bound in INR (None for "750 Crores & above")
    rate: float  # p.a. percentage from the row's own "Rate of Interest applicable" cell ONLY
    rate_text: str  # e.g. "2.50%" or "7.00%*"
    label: str  # e.g. "INR 1 Lakh to less than INR 3 Lakhs"
    sentence_id: str
    url: str
    title: str = ""
    section: str = ""
    quote: str = ""
    effective: str | None = None
    rule: str = "incremental"  # "incremental" (< 100 Cr) | "flat_above_1l" (100-750 Cr) | "flat_above_750cr" (750 Cr+)
    page: int = 0


@dataclass
class BulkFDTable:
    """One bulk FD rate table (≥ ₹3 Crore) whose columns are amount slabs."""

    url: str
    title: str
    section: str
    heading: str
    effective: str | None
    slabs: list[tuple[tuple[float, float | None], str]]  # ((lo_inr, hi_inr), column_label)
    rows: list[dict[str, Any]]  # each: {tenure, band, band_days, rates: {(lo, hi): float}, sentence_id, quote}


@dataclass
class RateTable:
    url: str
    title: str
    section: str  # full heading path of the table
    heading: str  # the table's own heading (last part of the path)
    column: str  # the rate column's label
    product: str  # fd | rd | "" when the page doesn't say
    category: str  # regular | senior
    variant: str  # retail | monthly | quarterly | special | bulk
    rows: list[jr.RateRow]
    effective: str | None = None  # "16 December 2026"
    effective_ref: tuple[Sentence, Chunk] | None = None  # the sentence that states the date (for a citation)
    yields: dict[str, float] = field(default_factory=dict)  # sentence id → annualized yield %, matching category

    def at(self, months: float) -> jr.RateRow | None:
        """The row whose tenure band contains `months` (day-boundary aware, zero dead zones between AU bands)."""
        want_days = tenure_to_days(months)
        for r in self.rows:
            db = row_band_days(r.sentence.text)
            if db and db[0] <= want_days <= db[1]:
                return r
        return next((r for r in self.rows if r.band[0] - 1e-6 <= months <= r.band[1] + 1e-6), None)

    def at_days(self, days: int) -> jr.RateRow | None:
        """The row whose tenure band contains `days` (exact integer day lookup)."""
        for r in self.rows:
            db = row_band_days(r.sentence.text)
            if db and db[0] <= days <= db[1]:
                return r
        return self.at(days / (365 / 12))

    @property
    def highest(self) -> jr.RateRow:
        return max(self.rows, key=lambda r: (r.rate, -r.band[0]))

    @property
    def lowest(self) -> jr.RateRow:
        return min(self.rows, key=lambda r: (r.rate, r.band[0]))

    def compounding(self, row: jr.RateRow) -> int:
        """Compounding periods a year implied by AU's own yield for this row (0 = simple interest, no yield given).
        RD tables publish no yield column and default to 4 (quarterly, per IBA convention and AU RD terms)."""
        y = self.yields.get(row.sentence.id)
        if y is None:
            ys = [(r, self.yields[r.sentence.id]) for r in self.rows if r.sentence.id in self.yields]
            if not ys:
                if self.product == "rd":
                    return 4
                # Senior / variant FD tables often omit the yield column. AU's regular FD table implies quarterly
                # compounding from 3 months 1 day upward and simple interest below it; apply the same rule so a
                # senior maturity is never shown as simple interest next to a compounded regular one.
                return 0 if row.band[1] <= 3.0 + 1e-9 else 4
            if row.band[1] <= min(r.band[0] for r, _ in ys):
                return 0  # AU gives no yield for its shortest FD tenures: interest is simple there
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


def _inr_multiplier(unit: str | None) -> float:
    if not unit:
        return 1.0
    u = unit.lower().rstrip(".")
    if u.startswith(("cr", "crore")):
        return 10_000_000.0
    if u.startswith(("lakh", "lac")) or u == "l":
        return 100_000.0
    if u.startswith("thousand") or u == "k":
        return 1_000.0
    return 1.0


def _parse_single_inr(text: str) -> float | None:
    m = _INR_QTY.search(text.replace(",", ""))
    if not m:
        return None
    return float(m.group(1)) * _inr_multiplier(m.group(2))


def parse_amount_slab(label: str) -> tuple[float, float | None] | None:
    """Parse an INR balance or amount slab label into (lo, hi) in rupees (hi=None means open-ended).

    Examples:
        'Less than INR 1 Lakh' -> (0.0, 100000.0)
        'INR 1 Lakh to less than INR 3 Lakhs' -> (100000.0, 300000.0)
        'INR 750 Crores & above' -> (7500000000.0, None)
        '3 Cr to <=5 Cr' -> (30000000.0, 50000000.0)
        '>5 Cr to <=10 Cr' -> (50000000.0, 100000000.0)
        '200.00 Cr and Above' -> (2000000000.0, None)
    """
    cleaned = label.strip().replace(",", "")
    if re.match(r"^(?:less than|below|upto|up to|<)\s*", cleaned, re.I):
        val = _parse_single_inr(cleaned)
        return (0.0, val) if val is not None else None
    if re.search(r"(?:&|and)\s*above|\bonwards\b|\+$|above$", cleaned, re.I):
        val = _parse_single_inr(cleaned)
        return (val, None) if val is not None else None
    m = re.match(r"^(.*?)\s+to\s+(?:less than\s+|upto\s+|up to\s+|<=?\s*)?(.*)$", cleaned, re.I)
    if not m:
        return None
    lo = _parse_single_inr(m.group(1))
    hi = _parse_single_inr(m.group(2))
    if lo is None or hi is None or hi < lo:
        return None
    return (lo, hi)


def _classify_variant(raw_label: str, heading: str) -> str:
    combined = f"{raw_label} {heading}"
    if _MONTHLY_PAYOUT.search(combined):
        return "monthly"
    if _QUARTERLY_PAYOUT.search(combined):
        return "quarterly"
    if _SPECIAL.search(combined):
        return "special"
    return "retail"


def discover(chunks: list[Chunk]) -> list[RateTable]:
    """Every rate table on a page (≥ 2 rows with a tenure band and a rate), one per rate column."""
    by_section: dict[str, list[tuple[Sentence, Chunk]]] = {}
    for c in sorted(chunks, key=lambda c: c.position):
        by_section.setdefault(c.section or c.title, []).extend((s, c) for s in c.sentences)
    out: list[RateTable] = []
    for section, sents in by_section.items():
        columns: dict[str, list[jr.RateRow]] = {}
        raw_labels: dict[str, str] = {}
        # Key yields by (sentence_id, category) so a row carrying both regular & senior yields never overwrites.
        yields: dict[tuple[str, str], float] = {}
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
                    y_cat = "senior" if _SENIOR.search(lab) else "regular"
                    yields[(s.id, y_cat)] = float(m.group(1))
                elif _RATE_LABEL.search(lab):
                    key = re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", lab)).strip().lower()
                    raw_labels.setdefault(key, lab)
                    columns.setdefault(key, []).append(jr.RateRow(s, c, band, float(m.group(1)), m.group(0), tenure))
        heading = section.split("›")[-1].strip()
        title = sents[0][1].title if sents else ""
        product = "rd" if _RD.search(f"{section} {title}") else "fd" if _FD.search(f"{section} {title}") else ""
        for key, rows in columns.items():
            if len(rows) < 2:
                continue
            raw_lab = raw_labels.get(key, key)
            category = (
                "senior"
                if _SENIOR.search(raw_lab) or (_SENIOR.search(heading) and not _SENIOR.search(" ".join(raw_labels.values())))
                else "regular"
            )
            variant = _classify_variant(raw_lab, heading)
            # Build per-table yields preferring the exact (sentence_id, category) match, falling back to regular
            # only when that row has no category-specific yield (e.g. a table with a single shared yield column).
            table_yields: dict[str, float] = {}
            for r in rows:
                if (r.sentence.id, category) in yields:
                    table_yields[r.sentence.id] = yields[(r.sentence.id, category)]
                elif category == "regular" and (r.sentence.id, "regular") in yields:
                    table_yields[r.sentence.id] = yields[(r.sentence.id, "regular")]
            out.append(
                RateTable(
                    url=sents[0][1].url,
                    title=title,
                    section=section,
                    heading=heading,
                    column=key,
                    product=product,
                    category=category,
                    variant=variant,
                    rows=rows,
                    effective=eff[0] if eff else None,
                    effective_ref=(eff[1], eff[2]) if eff else None,
                    yields=table_yields,
                )
            )
    return out


def discover_savings_slabs(chunks: list[Chunk]) -> list[SavingsSlab]:
    """Parse AU's savings account balance-slab table into ordered SavingsSlab entries.

    Reads ONLY each row's own "Rate of Interest applicable (per annum)" cell (never the merged
    "Interest Calculation Methodology" cell, which repeats every slab's rate).
    """
    slabs: list[SavingsSlab] = []
    seen_bounds: set[tuple[float, float | None]] = set()
    page_eff: str | None = None
    for c in sorted(chunks, key=lambda c: c.position):
        for s in c.sentences:
            if page_eff is None and (d := effective_date(s.text)):
                page_eff = d
    for c in sorted(chunks, key=lambda c: c.position):
        for s in c.sentences:
            parts = [p.strip() for p in s.text.split(" | ")]
            if len(parts) < 2:
                continue
            first_lv = _label(parts[0])
            if not first_lv or not _SAVINGS_SLAB_LABEL.search(first_lv[0]):
                continue
            bounds = parse_amount_slab(first_lv[1])
            if bounds is None or bounds in seen_bounds:
                continue
            # Strictly read ONLY the row's own "Rate of Interest applicable" cell.
            rate_val: float | None = None
            rate_text = ""
            for cell in parts[1:]:
                lv = _label(cell)
                if not lv:
                    continue
                if "method" in lv[0].lower():
                    continue
                if _SAVINGS_RATE_LABEL.search(lv[0]):
                    m = _PCT.search(lv[1])
                    if m:
                        rate_val = float(m.group(1))
                        # Preserve footnote markers like "7.00%*" or "4.00%^"
                        after = lv[1][m.end() : m.end() + 2].strip()
                        marker = after if after in ("*", "^", "†") else ""
                        rate_text = f"{m.group(0)}{marker}"
                    break
            if rate_val is None:
                continue
            seen_bounds.add(bounds)
            lo, hi = bounds
            if lo >= 7_500_000_000.0:
                rule = "flat_above_750cr"
            elif lo >= 1_000_000_000.0:
                rule = "flat_above_1l"
            else:
                rule = "incremental"
            slabs.append(
                SavingsSlab(
                    lo=lo,
                    hi=hi,
                    rate=rate_val,
                    rate_text=rate_text,
                    label=first_lv[1],
                    sentence_id=s.id,
                    url=c.url,
                    title=c.title,
                    section=c.section,
                    quote=s.text,
                    effective=page_eff,
                    rule=rule,
                    page=s.page,
                )
            )
    slabs.sort(key=lambda sl: (sl.lo, sl.hi if sl.hi is not None else float("inf")))
    return slabs


def discover_bulk_fd(chunks: list[Chunk]) -> list[BulkFDTable]:
    """Parse AU's bulk FD rate tables (≥ ₹3 Crore), whose columns are amount slabs like '3 Cr to <=5 Cr'."""
    by_section: dict[str, list[tuple[Sentence, Chunk]]] = {}
    for c in sorted(chunks, key=lambda c: c.position):
        by_section.setdefault(c.section or c.title, []).extend((s, c) for s in c.sentences)
    out: list[BulkFDTable] = []
    for section, sents in by_section.items():
        eff: str | None = None
        slab_map: dict[tuple[float, float | None], str] = {}
        rows: list[dict[str, Any]] = []
        for s, _c in sents:
            if eff is None and (d := effective_date(s.text)):
                eff = d
            parts = [p.strip() for p in s.text.split(" | ")]
            if len(parts) < 2:
                continue
            band = jr.parse_band(parts[0])
            if not band:
                continue
            tenure = parts[0].split(":", 1)[1].strip() if ":" in parts[0] else parts[0]
            rates: dict[tuple[float, float | None], float] = {}
            for p in parts[1:]:
                lv = _label(p)
                if not lv or not _AMOUNT_SLAB_COL.search(lv[0]):
                    continue
                slab = parse_amount_slab(lv[0])
                m = _PCT.search(lv[1])
                if slab and m:
                    slab_map.setdefault(slab, lv[0])
                    rates[slab] = float(m.group(1))
            if rates:
                rows.append(
                    {
                        "tenure": tenure,
                        "band": band,
                        "band_days": row_band_days(s.text),
                        "rates": rates,
                        "sentence_id": s.id,
                        "quote": s.text,
                    }
                )
        if len(rows) >= 2 and slab_map:
            heading = section.split("›")[-1].strip()
            slabs = sorted(slab_map.items(), key=lambda item: (item[0][0], item[0][1] if item[0][1] is not None else float("inf")))
            out.append(
                BulkFDTable(
                    url=sents[0][1].url,
                    title=sents[0][1].title,
                    section=section,
                    heading=heading,
                    effective=eff,
                    slabs=slabs,
                    rows=rows,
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
    variant = "quarterly" if "quarterly" in parts else "monthly" if "monthly" in parts else "retail"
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
