"""Deterministic deposit calculations over source tables. The model never does arithmetic: it asks for a calculation
(kind + inputs + which source table), this module computes it from that table's published rows, and the answer shows
the result as a calculation block with its inputs, every step, the rows used (cited) and its assumptions.

Kinds (all generic: any table whose first column is an amount range or a tenure range and that has a rate column):

* balance_interest: interest on a balance under a slab table.
    method "incremental": each part of the balance earns its own slab's rate (the slab table says so in its notes);
    method "flat": the whole balance earns the rate of the slab it falls in.
    Daily-balance basis: interest = Σ (balance part × rate × days) / 365. Over 12 monthly credits (when the source
    says interest is paid monthly) the credited interest itself earns interest the next month; both figures are shown.
* deposit_maturity: a lump sum for N months at the rate of the tenure band containing N; compounding every
    `periods_per_year` (taken from the table: rate vs annualised yield, see rate_tables.implied_compounding), whole
    periods compound and any remaining part-period earns simple interest (the same formula the widget's calculator
    and rate_overview use).
* recurring_deposit: a monthly instalment for N months at the band's rate, each instalment compounding quarterly
    from its own deposit date to maturity.
* periodic_payout: interest paid out every month/quarter on a lump sum, amount × rate / frequency, from the payout
    table when the source has one (its rates are already the payout rates).

Nothing here knows any product, rate or page: inputs come from the customer's question (via the model's plan) and
rates from the cited table rows.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.conversion.journeys import parse_band

_UNIT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "thousand": 1e3, "k": 1e3}
_AMT = re.compile(r"(?:₹|rs\.?|inr)?\s*([\d][\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr|thousand|k)?\b", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


# ----------------------------------------------------------------------------------------------------- parsing
def parse_amount(text: str) -> float | None:
    m = _AMT.search(text or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v * _UNIT.get((m.group(2) or "").lower(), 1)


def amount_range(cell: str) -> tuple[float, float] | None:
    """An amount-range cell: 'INR 1 Lakh to less than INR 3 Lakhs' → (1e5, 3e5); 'Less than INR 1 Lakh' → (0, 1e5);
    'INR 750 Crores & above' → (7.5e9, inf); 'Up to ₹5 lakh' → (0, 5e5). None if the cell is not an amount range."""
    text = cell.split(":", 1)[1] if ":" in cell and not re.match(r"\s*(₹|rs|inr|\d)", cell, re.I) else cell
    vals = [
        float(n.replace(",", "")) * _UNIT.get((u or "").lower(), 1)
        for n, u in re.findall(r"([\d][\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr|thousand|k)?\b", text, re.I)
    ]
    vals = [v for v in vals if v >= 100]  # "1 Lakh" yes; stray small numbers (footnote marks) no
    if not vals or not re.search(r"₹|rs\.?|inr|lakh|lac|crore|\bcr\b", text, re.I):
        return None
    if re.match(r"\s*(less than|below|up ?to|upto|<)", text, re.I):
        return 0.0, vals[0]
    if re.search(r"(&|and)\s*above|or more|above|more than|>=|≥|onwards", text, re.I) and len(vals) == 1:
        return vals[0], math.inf
    if len(vals) >= 2:
        return vals[0], vals[1]
    return None


def rate_of(text: str) -> float | None:
    m = _PCT.search(text or "")
    return float(m.group(1)) if m else None


def inr(x: float, paise: bool = False) -> str:
    neg = x < 0
    x = abs(x)
    whole = math.floor(x + (0 if paise else 0.5))
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head))
        s = f"{head},{tail}"
    if paise:
        s += f".{round((x - whole) * 100):02d}"
    return f"{'-' if neg else ''}₹{s}"


def pct(r: float) -> str:
    return f"{r:.2f}%"


# ----------------------------------------------------------------------------------------------------- results
@dataclass
class Step:
    text: str
    cite: str | None = None  # source sentence id (S#) of the row or note this step uses


@dataclass
class Calculation:
    kind: str
    title: str
    inputs: list[tuple[str, str]]
    result_label: str
    result_value: str
    result_detail: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    row_cites: list[str | None] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    method: str = ""
    values: dict[str, float] = field(default_factory=dict)  # named results the answer text may refer to: {C1.total}
    cites: list[str] = field(default_factory=list)

    def to_card_data(self) -> dict[str, Any]:
        return {
            "inputs": [{"label": a, "value": b} for a, b in self.inputs],
            "result": {"label": self.result_label, "value": self.result_value, "detail": self.result_detail},
            "columns": self.columns,
            "rows": [{"cells": [{"text": c} for c in r], "cite": cite} for r, cite in zip(self.rows, self.row_cites, strict=False)],
            "steps": [{"text": s.text, "cite": s.cite} for s in self.steps],
            "assumptions": self.assumptions,
            "method": self.method,
            "kind": self.kind,
        }


class CalcError(ValueError):
    """The calculation cannot be done from this table (wrong kind of table, input outside every band…)."""


@dataclass
class TableRow:
    """What the calculator needs from one source row: its range cell, its rate, and the source sentence id."""

    label: str
    rate: float
    sid: str | None
    lo: float
    hi: float
    rate_text: str = ""
    yield_rate: float | None = None


def rows_with_amount_ranges(rows: list[tuple[str, str, str | None, str | None]]) -> list[TableRow]:
    """rows: (first cell, rate cell, sentence id, yield cell)."""
    out = []
    for label, rate_cell, sid, _y in rows:
        rng = amount_range(label)
        r = rate_of(rate_cell)
        m = _PCT.search(rate_cell)
        if rng and r is not None:
            out.append(TableRow(label, r, sid, rng[0], rng[1], m.group(0) if m else rate_cell))
    return out


def rows_with_tenure_bands(rows: list[tuple[str, str, str | None, str | None]]) -> list[TableRow]:
    out = []
    for label, rate_cell, sid, ycell in rows:
        band = parse_band(label)
        r = rate_of(rate_cell)
        m = _PCT.search(rate_cell)
        if band and r is not None:
            out.append(TableRow(label, r, sid, band[0], band[1], m.group(0) if m else rate_cell, rate_of(ycell or "")))
    return out


def _band_for(rows: list[TableRow], x: float) -> TableRow | None:
    # Tenure bands: "18 months 1 day to 24 months" covers 24; amount slabs: lo ≤ x < hi.
    return next((r for r in rows if r.lo - 1e-6 <= x <= r.hi + 1e-6), None)


# ----------------------------------------------------------------------------------------------------- kinds
def balance_interest(rows: list[TableRow], balance: float, *, method: str = "incremental", days: int = 365, monthly_credit: bool = True) -> Calculation:
    if not rows:
        raise CalcError("no amount-slab rows in this table")
    if balance <= 0:
        raise CalcError("balance must be positive")
    rows = sorted(rows, key=lambda r: r.lo)
    calc = Calculation(
        kind="balance_interest",
        title="Interest on your balance" if method == "incremental" else "Interest on your balance (single slab rate)",
        inputs=[
            ("Balance", inr(balance)),
            ("Period", f"{days} days" if days != 365 else "1 year (365 days)"),
            ("Method", "Incremental slabs" if method == "incremental" else "Whole balance at its slab's rate"),
        ],
        result_label="",
        result_value="",
    )
    if method == "flat":
        r = _band_for(rows, balance) or next((x for x in rows if x.lo <= balance < x.hi), None)
        if not r:
            raise CalcError("balance outside every slab")
        interest = balance * r.rate / 100 * days / 365
        calc.columns = ["Slab", "Amount in slab", "Rate (p.a.)", "Interest"]
        calc.rows = [[r.label, inr(balance), r.rate_text, inr(interest)]]
        calc.row_cites = [r.sid]
        calc.steps.append(Step(f"Whole balance {inr(balance)} × {r.rate_text} × {days} / 365 = {inr(interest)}", r.sid))
        calc.values = {"total": interest, "effective_rate": r.rate, "daily": balance * r.rate / 100 / 365}
        calc.cites = [x for x in [r.sid] if x]
    else:
        parts = []
        for r in rows:
            part = max(0.0, min(balance, r.hi) - r.lo)
            if part <= 0:
                continue
            interest = part * r.rate / 100 * days / 365
            parts.append((r, part, interest))
        interest = sum(p[2] for p in parts)
        calc.columns = ["Slab", "Amount in slab", "Rate (p.a.)", f"Interest ({days} days)"]
        for r, part, i in parts:
            calc.rows.append([r.label, inr(part), r.rate_text, inr(i)])
            calc.row_cites.append(r.sid)
            calc.steps.append(Step(f"{inr(part)} × {r.rate_text} × {days} / 365 = {inr(i, paise=True)}", r.sid))
        calc.values = {"total": interest, "effective_rate": interest / balance / days * 365 * 100, "daily": interest / days}
        calc.cites = [r.sid for r, _, _ in parts if r.sid]
    calc.result_label = "Interest for the period" if days != 365 else "Interest in a year"
    calc.result_value = inr(calc.values["total"])
    calc.result_detail = f"about {inr(calc.values['total'] / 12)} a month · effective rate {calc.values['effective_rate']:.2f}% p.a."
    if monthly_credit and days >= 60:
        n_months = 12 if days == 365 else max(1, round(days / 30.4))
        per = days / n_months
        bal, total = balance, 0.0
        for _ in range(n_months):
            i = _annual_interest(rows, bal, method) * per / 365
            bal += i
            total += i
        calc.values["total_with_monthly_credit"] = total
        calc.assumptions.append(f"If each month's interest stays in the account, it earns interest too: about {inr(total)} over the period.")
    calc.values["monthly_avg"] = calc.values["total"] / 12
    calc.method = (
        "Interest = (daily closing balance × rate × days) / 365, worked out slab by slab."
        if method == "incremental"
        else "Interest = (daily closing balance × rate × days) / 365."
    )
    calc.assumptions += [
        "The balance stays the same every day of the period; with a changing balance each day earns on that day's balance.",
        "Before tax. The bank's own statement is final.",
    ]
    return calc


def _annual_interest(rows: list[TableRow], bal: float, method: str) -> float:
    if method == "flat":
        r = next((x for x in rows if x.lo <= bal < x.hi), rows[-1])
        return bal * r.rate / 100
    return sum(max(0.0, min(bal, r.hi) - r.lo) * r.rate / 100 for r in rows)


def deposit_maturity(rows: list[TableRow], amount: float, months: float, *, periods_per_year: int = 4) -> Calculation:
    if not rows:
        raise CalcError("no tenure rows in this table")
    r = _band_for(rows, months)
    if not r:
        raise CalcError(f"no band for {months} months")
    n = periods_per_year
    years = months / 12
    if n:
        whole = math.floor(years * n + 1e-9)
        grown = amount * (1 + r.rate / 100 / n) ** whole
        value = grown * (1 + r.rate / 100 * (years - whole / n))
    else:
        whole, grown = 0, amount
        value = amount * (1 + r.rate / 100 * years)
    calc = Calculation(
        kind="deposit_maturity",
        title="Deposit maturity",
        inputs=[("Amount", inr(amount)), ("Tenure", _months_text(months)), ("Rate used", f"{r.rate_text} p.a. ({r.label})")],
        result_label="Maturity value",
        result_value=inr(value),
        result_detail=f"interest {inr(value - amount)}",
        columns=["Tenure band", "Rate (p.a.)"],
        rows=[[r.label, r.rate_text]],
        row_cites=[r.sid],
        values={"total": value, "interest": value - amount, "rate": r.rate},
        cites=[x for x in [r.sid] if x],
    )
    freq = {4: "every quarter", 12: "every month", 2: "every half-year", 1: "every year"}.get(n, f"{n} times a year")
    if n:
        calc.steps.append(Step(f"{_months_text(months)} falls in the band '{r.label}': {r.rate_text} p.a.", r.sid))
        calc.steps.append(Step(f"Interest compounds {freq}: {whole} full periods → {inr(amount)} × (1 + {r.rate}%/{n})^{whole} = {inr(grown)}"))
        if years - whole / n > 1e-9:
            calc.steps.append(Step(f"Remaining {round((years - whole / n) * 12, 2):g} months earn simple interest → {inr(value)}"))
        calc.method = f"Maturity = amount × (1 + rate/{n})^(full periods), then simple interest for any part-period."
        if r.yield_rate:
            calc.assumptions.append(f"Compounding {freq} is what the table's annualised yield ({r.yield_rate:.2f}%) implies for {r.rate_text}.")
    else:
        calc.steps.append(Step(f"{_months_text(months)} at {r.rate_text} p.a. simple interest → {inr(value)}", r.sid))
        calc.method = "Simple interest: amount × rate × years."
    calc.assumptions += [
        "An illustration from the published rate, before tax (TDS). The bank's figure at booking is final.",
        "Closing the deposit early earns less.",
    ]
    return calc


def recurring_deposit(rows: list[TableRow], monthly: float, months: int) -> Calculation:
    if not rows:
        raise CalcError("no tenure rows in this table")
    r = _band_for(rows, months)
    if not r:
        raise CalcError(f"no band for {months} months")
    q = r.rate / 400
    value = sum(monthly * (1 + q) ** ((months - k) / 3) for k in range(months))
    paid = monthly * months
    calc = Calculation(
        kind="recurring_deposit",
        title="Recurring deposit maturity",
        inputs=[("Monthly instalment", inr(monthly)), ("Tenure", _months_text(months)), ("Rate used", f"{r.rate_text} p.a. ({r.label})")],
        result_label="Maturity value",
        result_value=inr(value),
        result_detail=f"you pay in {inr(paid)} · interest {inr(value - paid)}",
        columns=["Tenure band", "Rate (p.a.)"],
        rows=[[r.label, r.rate_text]],
        row_cites=[r.sid],
        values={"total": value, "interest": value - paid, "paid": paid, "rate": r.rate},
        cites=[x for x in [r.sid] if x],
        steps=[
            Step(f"{_months_text(months)} falls in the band '{r.label}': {r.rate_text} p.a.", r.sid),
            Step(f"{months} instalments of {inr(monthly)} = {inr(paid)} paid in"),
            Step(f"Each instalment compounds quarterly until maturity; the first grows for {months} months, the last for 1 month → {inr(value)}"),
        ],
        method="Maturity = Σ instalment × (1 + rate/4)^(months remaining / 3), quarterly compounding.",
        assumptions=["Every instalment is paid on time.", "An illustration from the published rate, before tax (TDS). The bank's figure is final."],
    )
    return calc


def periodic_payout(rows: list[TableRow], amount: float, months: float | None, *, per_year: int = 12) -> Calculation:
    if not rows:
        raise CalcError("no tenure rows in this table")
    picked = [_band_for(rows, months)] if months else rows
    picked = [r for r in picked if r]
    if not picked:
        raise CalcError("no band for that tenure")
    label = {12: "a month", 4: "a quarter"}.get(per_year, f"per payout ({per_year} a year)")
    calc = Calculation(
        kind="periodic_payout",
        title="Regular interest payout",
        inputs=[("Amount", inr(amount))] + ([("Tenure", _months_text(months))] if months else []),
        result_label=f"Interest paid {label}",
        result_value="",
        columns=["Tenure band", "Rate (p.a.)", f"Payout {label}", "Payout a year"],
        method=f"Payout = amount × rate / {per_year}.",
        assumptions=["Interest is paid out, so it does not compound.", "Before tax (TDS). The bank's figure at booking is final."],
    )
    for r in picked:
        p = amount * r.rate / 100 / per_year
        calc.rows.append([r.label, r.rate_text, inr(p), inr(p * per_year)])
        calc.row_cites.append(r.sid)
        if r.sid:
            calc.cites.append(r.sid)
    first = amount * picked[0].rate / 100 / per_year
    best = max(picked, key=lambda r: r.rate)
    calc.values = {"payout": first, "per_year": first * per_year, "best_payout": amount * best.rate / 100 / per_year, "rate": picked[0].rate}
    if len(picked) == 1:
        calc.result_value = inr(first)
        calc.result_detail = f"{inr(first * per_year)} a year at {picked[0].rate_text} p.a."
        calc.steps.append(Step(f"{inr(amount)} × {picked[0].rate_text} / {per_year} = {inr(first)}", picked[0].sid))
    else:
        lo = min(picked, key=lambda r: r.rate)
        calc.result_value = f"{inr(amount * lo.rate / 100 / per_year)} to {inr(amount * best.rate / 100 / per_year)}"
        calc.result_detail = f"depending on tenure; highest at {best.rate_text} p.a. ({best.label})"
    return calc


def _months_text(months: float) -> str:
    if months % 12 == 0:
        y = int(months // 12)
        return f"{y} year{'s' if y != 1 else ''} ({int(months)} months)"
    return f"{months:g} months"


def fill(text: str, calcs: dict[str, Calculation]) -> str:
    """Replace {C1.total}-style references in model text with the computed, formatted value."""

    def sub(m: re.Match[str]) -> str:
        c = calcs.get(m.group(1))
        if not c or m.group(2) not in c.values:
            return m.group(0)
        v = c.values[m.group(2)]
        return f"{v:.2f}%" if m.group(2) in ("rate", "effective_rate") else inr(v)

    return re.sub(r"\{(C\d+)\.(\w+)\}", sub, text)


REF = re.compile(r"\{(C\d+)\.(\w+)\}")
