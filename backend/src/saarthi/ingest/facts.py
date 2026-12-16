"""Facts table (rates, fees, limits, dates) and the conflict / stale radar.

A fact is a number with its unit and the sentence it came from. Facts power:
- the number check (every figure in an answer must appear in a cited sentence),
- the conflict radar (two pages give different values for the same thing),
- the stale detector (dates in the past, offers that have ended).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from saarthi.domain import Chunk, source_kind

_PCT = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{1,3})?)\s*%\s*\*?\s*(p\.?\s*a\.?|per annum)?", re.I)
_INR = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(lakh|lakhs|crore|crores|cr|k)?", re.I)
_DATE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/]+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s,\-/]+(\d{4})\b",
    re.I,
)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_QUALIFIERS = [
    ("senior", r"senior|sr\.?\s*citizen|60 years"),
    ("nri", r"\bnri|\bnre|\bnro"),
    ("bulk", r"₹\s*3\s*crore|3 crores? (and|or) above|greater than or equal to"),
    ("tax_saver", r"tax[\s-]?sav"),
    ("monthly", r"monthly"),
    ("quarterly", r"quarterly"),
]
_ATTRS = [
    ("interest_rate", r"interest|rate|roi|yield|returns?"),
    ("charge", r"charge|fee|penalt|cost|levied|gst"),
    ("min_balance", r"minimum (monthly |average |quarterly )?balance|\bamb\b|\bmab\b|\bqab\b"),
    ("limit", r"limit|maximum|up to|upto"),
    ("min_amount", r"minimum (deposit|amount|investment)"),
]


@dataclass
class Fact:
    key: str  # normalised "what is this number about" key
    attribute: str
    value: str  # as written, e.g. "7.40%"
    number: float
    unit: str  # "%", "INR"
    qualifiers: list[str]
    url: str
    sentence_id: str
    sentence: str
    seen_at: datetime


def parse_inr(num: str, scale: str | None) -> float:
    v = float(num.replace(",", ""))
    s = (scale or "").lower()
    if s.startswith("lakh"):
        v *= 1e5
    elif s.startswith(("crore", "cr")):
        v *= 1e7
    elif s == "k":
        v *= 1e3
    return v


def _attribute(text: str) -> str | None:
    t = text.lower()
    for name, pat in _ATTRS:
        if re.search(pat, t):
            return name
    return None


def _tenure(text: str) -> str:
    """Normalise a tenure phrase (table first cell) so rows of different pages line up."""
    m = re.search(r"(\d+\s*(?:days?|months?|years?|yrs?)[^|:]*?(?:to|-|–)\s*(?:less than\s*)?\d+\s*(?:days?|months?|years?|yrs?))", text, re.I)
    return re.sub(r"\s+", " ", m.group(1).lower()) if m else ""


def extract_facts(chunk: Chunk, product: str, now: datetime) -> list[Fact]:
    facts: list[Fact] = []
    for s in chunk.sentences:
        attr = _attribute(s.text) or _attribute(chunk.section)
        if not attr and re.search(r"%\s*\*?\s*(p\.?\s*a\.?|per annum)", s.text, re.I):
            attr = "interest_rate"  # "0.50% p.a. extra" is a rate even without the word
        if not attr:
            continue
        quals = [q for q, pat in _QUALIFIERS if re.search(pat, s.text + " " + chunk.section, re.I)]
        tenure = _tenure(s.text)
        for m in _PCT.finditer(s.text):
            if attr not in ("interest_rate", "charge"):
                continue
            value = m.group(0).strip()
            num = float(m.group(1))
            key = "|".join([product, attr, tenure, *sorted(quals), "pct"])
            facts.append(Fact(key, attr, value, num, "%", quals, chunk.url, s.id, s.text, now))
        for m in _INR.finditer(s.text):
            if attr == "interest_rate":
                continue  # rupee amounts in a rate sentence are worked examples or slabs, not the rate
            try:
                num = parse_inr(m.group(1), m.group(2))
            except ValueError:  # "₹,"-style artefacts with no digits
                continue
            key = "|".join([product, attr, *sorted(quals), "inr"])
            facts.append(Fact(key, attr, m.group(0).strip(), num, "INR", quals, chunk.url, s.id, s.text, now))
    return facts


_FAMILIES = [
    ("previous_quarter", r"previous-quarter|rates-previous"),  # historical tables never conflict with current ones
    ("fd", r"fixed-deposit|term-deposit|/fd\b|-fd\b"),
    ("rd", r"recurring-deposit|/rd\b"),
    ("savings", r"savings-account|savings-interest|savings"),
    ("current", r"current-account"),
    ("credit_card", r"credit-card"),
    ("debit_card", r"debit-card"),
    ("home_loan", r"home-loan"),
    ("car_loan", r"car-loan|vehicle-loan"),
    ("gold_loan", r"gold-loan"),
    ("business_loan", r"business-loan|msme"),
    ("personal_loan", r"personal-loan"),
    ("fcnr", r"fcnr|rfc"),
    ("mclr", r"mclr"),
]
_URL_QUALS = [("bulk", r"bulk"), ("nri", r"\bnri|nre|nro"), ("green", r"green"), ("tax_saver", r"tax")]


def product_of(url: str) -> str:
    """Product family from the URL, so a rates page and a product page about the same product line up."""
    path = re.sub(r"https?://[^/]+", "", url).lower()
    fam = next((name for name, pat in _FAMILIES if re.search(pat, path)), None)
    if fam is None:
        segs = [x for x in path.split("/") if x]
        fam = segs[-1] if segs else "home"
    quals = [q for q, pat in _URL_QUALS if re.search(pat, path)]
    return "+".join([fam, *quals])


@dataclass
class Conflict:
    key: str
    values: list[dict[str, str]]  # [{value, url, sentence, sentence_id}]
    severity: str

    @property
    def id(self) -> str:
        return hashlib.sha1(self.key.encode()).hexdigest()[:16]


def pages_agree(values: list[dict[str, Any]]) -> bool:
    """True when every page in a stored conflict lists the same set of figures, so it is not a real conflict."""
    per_url: dict[str, set[float]] = {}
    for v in values:
        m = re.search(r"\d+(?:\.\d+)?", str(v.get("value", "")).replace(",", ""))
        if m:
            per_url.setdefault(str(v.get("url")), set()).add(round(float(m.group(0)), 4))
    return len(per_url) >= 2 and len({frozenset(s) for s in per_url.values()}) == 1


def find_conflicts(facts: list[Fact], rate_aliases: dict[str, str] | None = None) -> list[Conflict]:
    """Same product + attribute + qualifiers + tenure on different pages with different values.

    Facts are only compared when the key is specific (has a tenure, or a single value per page), which keeps
    the radar from flagging "up to 7.40%" vs a 2-year row as a conflict.
    """
    rate_aliases = rate_aliases or {}
    by_key: dict[str, dict[str, set[str]]] = {}
    numbers: dict[str, dict[str, set[float]]] = {}
    sample: dict[tuple[str, str, str], Fact] = {}
    for f in facts:
        k = f.key
        for alias, target in rate_aliases.items():
            k = k.replace(alias, target)
        by_key.setdefault(k, {}).setdefault(f.url, set()).add(f.value)
        numbers.setdefault(k, {}).setdefault(f.url, set()).add(round(f.number, 4))
        sample[(k, f.url, f.value)] = f
    out: list[Conflict] = []
    for key, per_url in by_key.items():
        if len(per_url) < 2:
            continue
        nums = numbers[key]
        has_tenure = key.endswith("|pct") and bool(key.split("|")[2])
        if not has_tenure and any(len(v) > 1 for v in nums.values()):
            continue  # non-specific key with several values per page: not comparable
        if len({n for vals in nums.values() for n in vals}) <= 1:
            continue  # "₹1,50,000" and "Rs. 1.5 lakh" are the same amount
        if len({frozenset(vals) for vals in nums.values()}) <= 1:
            continue  # every page gives the same set (a row with regular + senior rates on both pages): they agree
        values = [
            {"value": v, "url": u, "sentence": sample[(key, u, v)].sentence, "sentence_id": sample[(key, u, v)].sentence_id, "source": source_kind(u)}
            for u, vals in per_url.items()
            for v in sorted(vals)
        ]
        severity = "high" if "interest_rate" in key or "charge" in key else "medium"
        kinds = {v["source"] for v in values}
        if kinds == {"blog"}:
            severity = "low"  # two blog posts disagreeing: worth a look, never blocks an answer
        elif "blog" in kinds:
            # A blog post quoting a different figure than a product page / document: the blog is probably out of
            # date. The answer already prefers the product page; the content team should update the blog.
            severity = "medium"
        out.append(Conflict(key, values, severity))
    return out


def stale_dates(chunk: Chunk, today: date) -> list[dict[str, str]]:
    """Sentences that talk about a validity/offer date that has passed."""
    out = []
    for s in chunk.sentences:
        if not re.search(r"valid|till|until|upto|up to|ends?|expir|last date|offer period|w\.e\.f", s.text, re.I):
            continue
        for m in _DATE.finditer(s.text):
            try:
                d = date(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
            except (ValueError, KeyError):
                continue
            if d < today and re.search(r"valid|till|until|ends?|expir|last date|offer", s.text, re.I):
                out.append({"sentence_id": s.id, "sentence": s.text, "date": d.isoformat(), "url": chunk.url})
    return out
