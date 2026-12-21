"""Deterministic tenure matching for rate tables.

Rate tables list tenure bands ("6 Months 1 Day to 12 Months"). Models often pick the neighbouring band for round
tenures (1 year = 12 months is inside "6 Months 1 Day to 12 Months", not "12 Months 1 Day to 15 Months"), so the
engine works out which rows contain the asked tenure and tells the model their ids.
"""

from __future__ import annotations

import re

_DAYS_PER_MONTH = 365 / 12
_UNIT = r"(years?|yrs?|saal|sal|varsh|वर्ष|साल|months?|mahine|mahina|maheene|महीने|महीना|days?|din|दिन)"
# "62 years old", "aged 62 years", "62 saal ki umar", "62 वर्ष की उम्र": an age, not a deposit tenure.
_QTY = re.compile(
    rf"(?<![\d.])(?<!\bage )(?<!\baged )(\d+(?:\.\d+)?)\s*-?\s*{_UNIT}\b(?!\s*(old\b|of age|young|(ka|ki|ke)\s+(umar|umr|age)\b|(की|का|के)\s*उम्र))",
    re.I,
)
_PART = re.compile(r"(\d+)\s*(years?|months?|days?)\b", re.I)
_RANGE = re.compile(r"^(.*?)\s+to\s+(less than\s+|upto\s+|up to\s+)?(.*)$", re.I)
_FILLER = re.compile(r"\b(to|and|less|than|up|upto|above|below|days?|months?|years?|from|over|of)\b|[-–,&]", re.I)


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
    is_row = "|" in sentence and "%" in sentence
    if ":" in first:
        head, first = first.split(":", 1)
        if not re.search(r"tenu|period|term|duration|maturity", head, re.I) and not is_row:
            return None
    m = _RANGE.match(first.strip())
    if not m:
        single = _duration(first) if is_row else None
        leftover = _FILLER.sub(" ", _PART.sub(" ", first))
        return (single, single) if single and not re.findall(r"[^\W\d_]{2,}", leftover) else None
    # A row's tenure cell holds only the range ("6 Months 1 Day to 12 Months"); prose that happens to contain
    # "3 months to 10 years" ("…an RD for tenures starting from 3 months to 10 years") is not a table row.
    leftover = _FILLER.sub(" ", _PART.sub(" ", first))
    if len(re.findall(r"[^\W\d_]{2,}", leftover)) > 1:
        return None
    lo, hi = _duration(m.group(1)), _duration(m.group(3))
    if lo is None or hi is None or hi < lo:
        return None
    if m.group(2) and "less" in m.group(2).lower():
        hi -= 1e-3
    return lo, hi


_SENIOR = re.compile(r"(?<!non-)(?<!non )(?<!non)\bsenior|\bsr\.?\s*citizen|वरिष्ठ|\b60\s*(\+|plus|years? and above)|\bbuzurg|बुजुर्ग", re.I)
_REGULAR = re.compile(
    # "normal FD", "regular savings account": a product type, not the customer group (no match there).
    r"\b(regular|general|normal|non[- ]?senior|ordinary|other than senior|below 60|under 60|aam)\b"
    r"(?!\s+(fds?|rds?|fixed|recurring|term|deposits?|savings?|accounts?|current|loans?|cards?)\b)"
    r"(\s+(customers?|public|citizens?|depositors?|rate|log|logon))?"
    r"|सामान्य|आम (ग्राहक|लोग)",
    re.I,
)


def asked_category(*texts: str) -> str | None:
    """'senior' or 'regular' when the first text that names exactly one of them does; None otherwise.
    Pass the question first, then its rewrite: an explicit word in the question wins over carried-over context."""
    for t in texts:
        s, r = bool(_SENIOR.search(t or "")), bool(_REGULAR.search(t or ""))
        if s != r:
            return "senior" if s else "regular"
    return None


_SLAB = re.compile(r"non[- ]?callable|\bbulk\b|>=\s*(inr|₹|rs\.?)?\s*\d|\bgreen\b|\bfcnr\b|tax[- ]?saver|\bnri\b only", re.I)


def row_category(text: str, row: str = "") -> str | None:
    """'senior' when a rate row (or the heading it sits under) is about senior citizens, 'regular' when not, and
    None when the row itself carries both rates ("ROI p.a.: 6.35% | Senior Citizen ROI p.a.: 6.85%")."""
    row = row or text
    if _SENIOR.search(row) and len(re.findall(r"\d(?:\.\d+)?\s*%", row)) >= 2:
        return None
    return "senior" if _SENIOR.search(text or "") else "regular"


def special_slab(heading: str, question: str) -> bool:
    """A table for a special variant (non-callable, ≥ ₹1 crore, bulk, green, FCNR) the customer didn't ask about."""
    m = _SLAB.search(heading or "")
    return bool(m) and not re.search(r"crore|bulk|non[- ]?callable|green|fcnr|tax|nri", question or "", re.I)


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
