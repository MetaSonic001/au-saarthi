"""Deterministic tenure matching for rate tables.

Rate tables list tenure bands ("6 Months 1 Day to 12 Months"). Models often pick the neighbouring band for round
tenures (1 year = 12 months is inside "6 Months 1 Day to 12 Months", not "12 Months 1 Day to 15 Months"), so the
engine works out which rows contain the asked tenure and tells the model their ids.
"""

from __future__ import annotations

import re

_DAYS_PER_MONTH = 365 / 12
_UNIT = r"(years?|yrs?|saal|sal|varsh|वर्ष|साल|months?|mahine|mahina|maheene|महीने|महीना|days?|din|दिन)"
_QTY = re.compile(rf"(\d+(?:\.\d+)?)\s*-?\s*{_UNIT}\b", re.I)
_PART = re.compile(r"(\d+)\s*(years?|months?|days?)\b", re.I)
_RANGE = re.compile(r"^(.*?)\s+to\s+(less than\s+|upto\s+|up to\s+)?(.*)$", re.I)


def _months(qty: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith(("y", "saal", "sal", "varsh")) or u in ("वर्ष", "साल"):
        return qty * 12
    if u.startswith(("d", "din")) or u == "दिन":
        return qty / _DAYS_PER_MONTH
    return qty


def asked_tenure(*texts: str) -> float | None:
    """Tenure in months from the question (or its English rewrite), when exactly one is asked."""
    found: set[float] = set()
    for t in texts:
        for m in _QTY.finditer(t or ""):
            found.add(round(_months(float(m.group(1)), m.group(2)), 3))
    return found.pop() if len(found) == 1 else None


def _duration(text: str) -> float | None:
    parts = _PART.findall(text)
    if not parts:
        return None
    return sum(_months(float(q), u) for q, u in parts)


def row_band(sentence: str) -> tuple[float, float] | None:
    """(low, high] in months for a table row whose first cell is a tenure range, e.g. "Tenures: 18 months 1 days to 24 months | …"."""
    first = sentence.split("|", 1)[0]
    if ":" in first:
        head, first = first.split(":", 1)
        if not re.search(r"tenu|period|term|duration|maturity", head, re.I):
            return None
    m = _RANGE.match(first.strip())
    if not m:
        return None
    lo, hi = _duration(m.group(1)), _duration(m.group(3))
    if lo is None or hi is None or hi < lo:
        return None
    if m.group(2) and "less" in m.group(2).lower():
        hi -= 1e-3
    return lo, hi


def matching_rows(question: str, search_query: str, sentences: dict[str, str]) -> list[str]:
    """Ids of table rows whose tenure band contains the asked tenure (empty when no single tenure is asked)."""
    want = asked_tenure(question, search_query)
    if want is None:
        return []
    out = []
    for sid, text in sentences.items():
        band = row_band(text)
        if band and band[0] - 1e-6 <= want <= band[1] + 1e-6:
            out.append(sid)
    return out
