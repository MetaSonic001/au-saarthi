"""AU's "rates of interest charged last quarter" table, by loan type (an RBI disclosure on AU's interest-rates pages).

Rows read "Product: D_Home Loan | Min of ROI: 7.55 | Max of ROI: 22.00 | Average of ROI: 12.83", under "From: 1st Jul'26
To 30th Sep'26". The page and the mapping from our loan types to AU's row labels are in runtime config
(rate_tables.loans_roi); the figures are read from the indexed page and cited.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from saarthi.conversion import journeys as jr

_ROW = re.compile(
    r"Product:\s*(?P<label>[^|]+?)\s*\|\s*Min of ROI:\s*(?P<lo>\d+(?:\.\d+)?)\s*\|\s*Max of ROI:\s*(?P<hi>\d+(?:\.\d+)?)\s*\|\s*Average of ROI:\s*(?P<avg>\d+(?:\.\d+)?)",
    re.I,
)
_PERIOD = re.compile(r"From:\s*(?P<a>.+?)\s+To\s+(?P<b>.+?)(?=\s+Product:|$)", re.I)


def _day(x: str) -> str:
    """'1 st Jul’26' -> '1 Jul’26' (as the page shows it)."""
    return re.sub(r"\b(\d{1,2})\s*(?:st|nd|rd|th)\b", r"\1", re.sub(r"\s+", " ", x)).strip()


@dataclass
class RoiRow:
    label: str  # "Home Loan" (AU's letter prefix "D_" removed)
    low: float
    high: float
    average: float
    sentence: Any
    chunk: Any


async def table(reader: jr.PageReader, cfg: dict[str, Any]) -> tuple[str, list[RoiRow]]:
    """`(period, rows)`; empty when the page isn't configured or can't be read."""
    url = ((cfg.get("rate_tables") or {}).get("loans_roi") or {}).get("url")
    if not url:
        return "", []
    try:
        chunks = await reader.chunks(url)
    except Exception:
        return "", []
    period, rows = "", []
    for c in chunks:
        for s in c.sentences:
            if not period and (p := _PERIOD.search(s.text)):
                period = f"{_day(p.group('a'))} to {_day(p.group('b'))}"
            for m in _ROW.finditer(s.text):
                label = re.sub(r"^[A-Z]_", "", m.group("label").strip()).strip()
                rows.append(RoiRow(label, float(m.group("lo")), float(m.group("hi")), float(m.group("avg")), s, c))
    return period, rows


def name_for(loan_type: str, row: RoiRow, cfg: dict[str, Any]) -> str:
    """How to name the row's loans to a customer (config `names`; AU's own label otherwise)."""
    return (((cfg.get("rate_tables") or {}).get("loans_roi") or {}).get("names") or {}).get(loan_type) or row.label


def row_for(rows: list[RoiRow], loan_type: str, cfg: dict[str, Any]) -> RoiRow | None:
    """The row for one of our loan types, by the label patterns in config."""
    pats = (((cfg.get("rate_tables") or {}).get("loans_roi") or {}).get("products") or {}).get(loan_type) or []
    return next((r for p in pats for r in rows if re.search(p, r.label, re.I)), None)


# ---------------------------------------------------------------- "What rates does AU charge on loans?"
_LOAN = re.compile(r"\bloans?\b|लोन|ऋण", re.I)
_RATE = re.compile(r"\b(interest|rates?|roi|byaj|biyaj)\b|ब्याज|दर", re.I)
_GENERAL = re.compile(
    r"\b(different|various|all|each|every|types?|kinds?|which|alag|alag-alag|sabhi|sab|har)\b|\bloans\b|\bloan\s+(?:ke\s+|ka\s+)?(?:interest\s+)?(?:rates?|byaj)\b|अलग|सभी|सब|हर|किस",
    re.I,
)
# A named loan type is answered from that loan's own pages, not this overview.
_SPECIFIC = re.compile(
    r"\b(home|housing|house|car|vehicle|auto|gold|personal|business|msme|two[\s-]?wheeler|bike|scooter|tractor|lap|property|"
    r"education|kisan|agri\w*|farm|micro|commercial|builder|svanidhi|solar|emi)\b|होम|गोल्ड|कार|पर्सनल|बिज़नेस|बिजनेस|गृह|वाहन",
    re.I,
)


# The word before "loan" in a question about loans in general. Any other word names a kind, one AU may not have ("boat loan").
_BEFORE_LOAN = re.compile(r"([^\W\d_]+)\s+loans?\b", re.I)
_NO_KIND = frozenset(
    "a an the your my any all each every other various different of for on by au aus bank banks s which what these those individual sabhi sab har alag ke ki ka kis kaun current latest interest rate rates types type kinds kind give offers about per and or to".split()
)


def kinds_named(question: str) -> list[str]:
    """The word before each "loan" that may name a kind: "boat loan", "home loan"."""
    return [m[1].lower() for m in _BEFORE_LOAN.finditer(question or "") if m[1].lower() not in _NO_KIND]


def overview_asked(question: str) -> bool:
    q = question or ""
    if kinds_named(q):
        return False
    return bool(_LOAN.search(q) and _RATE.search(q) and _GENERAL.search(q) and not _SPECIFIC.search(q))


_TXT = {
    "en": "These are the interest rates AU charged individual borrowers from {p}, by loan type (lowest, highest and average, % p.a.) [{n}]. "
    "Your own rate is set when the loan is approved; ask about a loan type for its details.",
    "hi": "{p} के बीच AU ने व्यक्तिगत उधारकर्ताओं से लोन के प्रकार के अनुसार ये ब्याज दरें लीं (न्यूनतम, अधिकतम और औसत, % सालाना) [{n}]। "
    "आपकी दर लोन मंज़ूर होने पर तय होती है; किसी लोन के बारे में और जानने के लिए उसका नाम पूछें।",
    "hinglish": "{p} ke beech AU ne individual borrowers se loan type ke hisaab se ye interest rates li (lowest, highest aur average, % p.a.) [{n}]. "
    "Aapka rate loan approve hone par tay hota hai; kisi loan ki details ke liye uska naam poochein.",
}
_COLS = {
    "en": ["Loan type", "Lowest", "Highest", "Average"],
    "hi": ["लोन का प्रकार", "न्यूनतम", "अधिकतम", "औसत"],
    "hinglish": ["Loan type", "Lowest", "Highest", "Average"],
}
_TITLE = {"en": "Rates AU charged last quarter", "hi": "पिछली तिमाही में AU की ब्याज दरें", "hinglish": "Pichhli quarter mein AU ke rates"}


async def build_overview(reader: jr.PageReader, cfg: dict[str, Any], lang: Any) -> Any:
    """AU's last-quarter loan-rate table, as published (row labels are AU's own), cited; None when it can't be read."""
    from saarthi.domain import Answer, AnswerStatus, Card, Intent

    period, rows = await table(reader, cfg)
    if len(rows) < 3 or not period:
        return None
    L = lang.value
    cites = jr.Cites()
    n = cites.add(rows[0].sentence, rows[0].chunk)
    for r in rows[1:]:
        cites.add(r.sentence, r.chunk)
    first = rows[0].chunk
    card = Card(
        type="table",
        title=_TITLE[L],
        data={
            "columns": _COLS[L],
            "rows": [[r.label, f"{r.low:.2f}%", f"{r.high:.2f}%", f"{r.average:.2f}%"] for r in rows],
            "source": {"n": n, "title": first.title, "url": first.url, "effective": period},
        },
    )
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=_TXT[L].format(p=period, n=n),
        citations=cites.items,
        cards=[card],
        verified=True,
    )
