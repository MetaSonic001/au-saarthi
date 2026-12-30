"""Deterministic tenure matching for rate tables.

Rate tables list tenure bands ("6 Months 1 Day to 12 Months"). Models often pick the neighbouring band for round
tenures (1 year = 12 months is inside "6 Months 1 Day to 12 Months", not "12 Months 1 Day to 15 Months"), so the
engine works out which rows contain the asked tenure and tells the model their ids.
"""

from __future__ import annotations

import re
from typing import Any

_DAYS_PER_MONTH = 365 / 12
_Y_UNIT = r"(?:years?|yrs?|y|saal|sal|varsh|वर्ष|साल)"
_M_UNIT = r"(?:months?|mos?|m|mahine|mahina|maheene|महीने|महीना)"
_W_UNIT = r"(?:weeks?|wks?|w|hafte|hafta|सप्ताह|हफ्ते)"
_D_UNIT = r"(?:days?|d|din|दिन)"
_COMPOUND_RE = re.compile(
    rf"(?<!₹)(?<!\$)(?<!\w)"
    rf"(?:"
    rf"(?P<y>\d+(?:\.\d+)?)\s*-?\s*{_Y_UNIT}(?:\s*(?:,|and)?\s*(?P<ym>\d+(?:\.\d+)?)\s*-?\s*{_M_UNIT})?(?:\s*(?:,|and)?\s*(?P<yd>\d+(?:\.\d+)?)\s*-?\s*{_D_UNIT})?"
    rf"|(?P<m>\d+(?:\.\d+)?)\s*-?\s*{_M_UNIT}(?:\s*(?:,|and)?\s*(?P<md>\d+(?:\.\d+)?)\s*-?\s*{_D_UNIT})?"
    rf"|(?P<w>\d+(?:\.\d+)?)\s*-?\s*{_W_UNIT}"
    rf"|(?P<d>\d+(?:\.\d+)?)\s*-?\s*{_D_UNIT}"
    rf")(?!\w)",
    re.I,
)
_CURRENCY_BEFORE = re.compile(r"(?:rs\.?|inr|₹|\$|usd)\s*$", re.I)
_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|mos?|weeks?|wks?|days?|y|m|w|d)\b", re.I)
_RANGE = re.compile(r"^(.*?)\s+to\s+(less than\s+|upto\s+|up to\s+)?(.*)$", re.I)
_FILLER = re.compile(r"\b(to|and|less|than|up|upto|above|below|days?|months?|years?|weeks?|from|over|of)\b|[-–,&]", re.I)


def _unit_kind(unit: str) -> str:
    u = unit.lower()
    if u.startswith(("y", "saal", "sal", "varsh")) or u in ("वर्ष", "साल"):
        return "y"
    if u.startswith(("w", "haft")) or u in ("सप्ताह", "हफ्ते"):
        return "w"
    if u.startswith(("d", "din")) or u == "दिन":
        return "d"
    return "m"


def _months(qty: float, unit: str) -> float:
    k = _unit_kind(unit)
    if k == "y":
        return qty * 12
    if k == "w":
        return (qty * 7) / _DAYS_PER_MONTH
    if k == "d":
        return qty / _DAYS_PER_MONTH
    return qty


_NON_TENURE_BEFORE = re.compile(r"(?:rs\.?|inr|₹|\$|usd|crore|lakh|cr|million|bn|sq)\s*$", re.I)
# "62 years old", "aged 60 years", "age 62 years", "62 years of age", "62 saal ki umar", "62 वर्ष की उम्र": an age, not a deposit tenure.
_AGE_BEFORE = re.compile(r"\b(?:age|aged)[:\s]+$", re.I)
_AGE_AFTER = re.compile(
    r"^\s*(?:old\b|of age\b|young\b|(?:ka|ki|ke)\s+(?:umar|umr|age)\b|(?:की|का|के)\s*उम्र|के\s+(?:हैं|हो)|k[ei]\s+hain\b|(?:का|की)\s+हू|k[ai]\s+(?:hoon|hun|hu)\b)",
    re.I,
)


NUMBER_WORDS: dict[str, float] = {
    **dict.fromkeys(("one", "ek", "एक"), 1), **dict.fromkeys(("dedh", "डेढ़"), 1.5), **dict.fromkeys(("two", "do", "दो"), 2),
    **dict.fromkeys(("dhai", "ढाई"), 2.5), **dict.fromkeys(("three", "teen", "तीन"), 3), **dict.fromkeys(("four", "chaar", "char", "चार"), 4),
    **dict.fromkeys(("five", "paanch", "panch", "पांच", "पाँच"), 5), **dict.fromkeys(("six", "chhe", "छह"), 6),
    **dict.fromkeys(("ten", "das", "दस"), 10), **dict.fromkeys(("twelve", "barah", "बारह"), 12), **dict.fromkeys(("twenty", "bees", "बीस"), 20),
}  # fmt: skip
# "एक साल", "ek saal", "two years". Never "a year" ("7% a year") nor one month ("ek mahine mein"), which mostly say how often.
_IN_WORDS = re.compile(rf"(?<![\w\u0900-\u097f])({'|'.join(NUMBER_WORDS)})[\s-]+(?={_Y_UNIT}(?![\w\u0900-\u097f])|{_M_UNIT}(?![\w\u0900-\u097f]))", re.I)


def _in_digits(text: str) -> str:
    def digit(m: re.Match[str]) -> str:
        n, unit = NUMBER_WORDS[m[1].lower()], text[m.end() : m.end() + 1].lower()
        return m[0] if n == 1 and unit in "mम" else f"{n:g} "

    return _IN_WORDS.sub(digit, text)


def _iter_tenures(text: str) -> list[tuple[float, int]]:
    """Extract (months, integer_days) tuples from duration expressions in text (handles compound & shorthand units)."""
    out: list[tuple[float, int]] = []
    text = _in_digits(text or "")
    for m in _COMPOUND_RE.finditer(text):
        prefix = text[max(0, m.start() - 10) : m.start()]
        if _CURRENCY_BEFORE.search(prefix):
            continue
        if _AGE_BEFORE.search(prefix) or _AGE_AFTER.match(text[m.end() : m.end() + 24]):
            continue
        matched = m.group(0).strip()
        if matched[-1:].lower() == "m" and _NON_TENURE_BEFORE.search(prefix):
            continue
        # Guard against single-letter 'm' in phrases like "5m read" or "10m walk" (only when purely "Nm")
        if re.fullmatch(r"\d+(?:\.\d+)?\s*m", matched, re.I):
            after = text[m.end() : m.end() + 8]
            if re.match(r"\s+(?:read|wide|long|tall|high|deep|away|sprint|race|dash)\b", after, re.I):
                continue
        y = float(m.group("y") or 0)
        ym = float(m.group("ym") or 0)
        yd = float(m.group("yd") or 0)
        mo = float(m.group("m") or 0)
        md = float(m.group("md") or 0)
        w = float(m.group("w") or 0)
        d = float(m.group("d") or 0)
        total_mo = y * 12 + ym + mo + (w * 7 + yd + md + d) / _DAYS_PER_MONTH
        total_days = int(y * 365 + 1e-6) + int((ym + mo) * _DAYS_PER_MONTH + 1e-6) + int(w * 7 + 1e-6) + int(yd + md + d + 1e-6)
        if 0 < total_days <= 40 * 365:  # "70 years" is an age: nothing here runs that long
            out.append((round(total_mo, 3), total_days))
    return out


def asked_tenure(*texts: str) -> float | None:
    """Tenure in months from the question (or its English rewrite), when exactly one is asked."""
    found: set[float] = set()
    for t in texts:
        for mo, _ in _iter_tenures(t or ""):
            found.add(mo)
    return found.pop() if len(found) == 1 else None


_HOW_LONG = re.compile(  # "for 10 years", "10 साल के लिए", "10 saal ki FD", "10 year FD": how long, never how old
    r"\bfor\s+(?:a\s+|the\s+)?\d{1,2}[- ]?(?:years?|yrs?)\b(?!\s*old)|(?<!\d)\d{1,2}[- ]?(?:saal|sal|years?|yrs?|साल|वर्ष)\s+"
    r"(?:(?:ke|k|के)\s+(?:liye|लिए)|(?:(?:ki|ka|wali|wala|की|का|वाली|वाला)\s+)?(?:fds?|rds?|fixed|recurring|deposits?|tenure|loans?|emi|एफ़?डी|आरडी|लोन|जमा))",
    re.I,
)


def without_how_long(text: str) -> str:
    """The text with its deposit and loan times taken out, before an age is looked for."""
    return _HOW_LONG.sub(" ", text)


def names_a_time(text: str) -> bool:
    """One time or several ("compare a 1-year FD and a 2-year FD")."""
    return any(True for _ in _iter_tenures(text or ""))


def asked_tenure_days(*texts: str) -> int | None:
    """Tenure in integer days from the question (or its English rewrite), when exactly one is asked."""
    found: set[int] = set()
    for t in texts:
        for _, days in _iter_tenures(t or ""):
            found.add(days)
    return found.pop() if len(found) == 1 else None


def tenure_to_days(months: float) -> int:
    """Convert months to banking day count matching AU's table boundaries (365/12 days per month, floored)."""
    return int(months * _DAYS_PER_MONTH + 1e-6)


def _duration(text: str) -> float | None:
    parts = _PART.findall(text)
    if not parts:
        return None
    return sum(_months(float(q), u) for q, u in parts)


def _duration_days(text: str) -> int | None:
    parts = _PART.findall(text)
    if not parts:
        return None
    # Sum months separately from years/days so int(months * 365/12) matches exact table boundaries:
    # e.g. 1m15d = 30+15 = 45, 1m16d = 30+16 = 46, 3m = 91, 3m1d = 92, 6m = 182, 6m1d = 183, 12m = 365, 12m1d = 366.
    y = m = w = d = 0.0
    for q, u in parts:
        val = float(q)
        k = _unit_kind(u)
        if k == "y":
            y += val
        elif k == "m":
            m += val
        elif k == "w":
            w += val
        else:
            d += val
    return int(y * 365 + 1e-6) + int(m * _DAYS_PER_MONTH + 1e-6) + int(w * 7 + 1e-6) + int(d + 1e-6)


def _extract_band_cell(sentence: str) -> tuple[str, bool] | None:
    first = sentence.split("|", 1)[0]
    is_row = "|" in sentence and "%" in sentence
    if ":" in first:
        head, first = first.split(":", 1)
        if not re.search(r"tenu|period|term|duration|maturity", head, re.I) and not is_row:
            return None
    return first.strip(), is_row


def row_band(sentence: str) -> tuple[float, float] | None:
    """(low, high] in months for a table row whose first cell is a tenure range, e.g. "Tenures: 18 months 1 days to 24 months | …"."""
    extracted = _extract_band_cell(sentence)
    if not extracted:
        return None
    first, is_row = extracted
    m = _RANGE.match(first)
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


def row_band_days(sentence: str) -> tuple[int, int] | None:
    """(lo_days, hi_days] inclusive integer days for a tenure-band table row. Zero dead zones between AU bands."""
    extracted = _extract_band_cell(sentence)
    if not extracted:
        return None
    first, is_row = extracted
    m = _RANGE.match(first)
    if not m:
        single = _duration_days(first) if is_row else None
        leftover = _FILLER.sub(" ", _PART.sub(" ", first))
        return (single, single) if single and not re.findall(r"[^\W\d_]{2,}", leftover) else None
    leftover = _FILLER.sub(" ", _PART.sub(" ", first))
    if len(re.findall(r"[^\W\d_]{2,}", leftover)) > 1:
        return None
    lo, hi = _duration_days(m.group(1)), _duration_days(m.group(3))
    if lo is None or hi is None or hi < lo:
        return None
    if m.group(2) and "less" in m.group(2).lower():
        hi -= 1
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


# "I am not a senior citizen", "isn't a senior", "senior citizen nahi hoon": the customer is a regular customer
NEG_SENIOR = re.compile(
    r"(?:\bnot|n't|\bno|\bnahi\w*|\bnever)\s+(?:an?\s+|yet\s+(?:an?\s+)?)?(?:senior(?:\s+citizens?)?|sr\.?\s*citizens?)\b"
    r"|\bnon[- ]?senior|\bsenior(?:\s+citizens?)?\s+(?:nahi\w*|nahin|nhi)\b|वरिष्ठ\s*नागरिक\s*नहीं|सीनियर\s*सिटीजन\s*नहीं",
    re.I,
)


def asked_category(*texts: str) -> str | None:
    """'senior' or 'regular' when the first text that names exactly one of them does; None otherwise.
    Pass the question first, then its rewrite: an explicit word in the question wins over carried-over context."""
    for t in texts:
        if NEG_SENIOR.search(t or ""):
            return "regular"
        s, r = bool(_SENIOR.search(t or "")), bool(_REGULAR.search(t or ""))
        if s != r:
            return "senior" if s else "regular"
    return None


_SLAB = re.compile(
    r"non[- ]?callable|\bbulk\b|>=\s*(inr|₹|rs\.?)?\s*\d|\bgreen\b|\bfcnr\b|tax[- ]?saver|\bnri\b only"
    r"|greater\s+than\s+or\s+equal\s+to|crores?\s*(?:and|&)\s+above",
    re.I,
)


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


def special_row(chunk: Any, text: str, asked: str) -> bool:
    """A rate row from such a table. The agent never sees one unasked: a 7.70% for ₹1 crore is not a customer's rate."""
    if not special_slab(f"{chunk.title} {chunk.section}", asked) or not re.search(r"\d\s*%", text):
        return False
    return max((float(n.replace(",", "")) for n in re.findall(r"\d[\d,]{7,}", asked)), default=0) < 1e7
