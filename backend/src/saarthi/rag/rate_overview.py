"""A complete, grounded answer to a broad rate question ("What are the FD interest rates?").

The model used to answer these from whichever table rows retrieval returned, so answers mixed tables (non-callable
₹1 crore+ rows next to retail rows), skipped senior-citizen rates and the highest rate, or recited a whole table.
This builds the answer from AU's own rate tables (`rate_tables` in the runtime config), every number quoted from a
table row and cited: the highest and lowest rate for regular customers and senior citizens, the rates at common
tenures as a small table, and the two terms that matter most (who counts as a senior citizen, rate on the date of
deposit / early closure). No model call, so it is instant and still works when the LLM is busy.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag.compare import facets
from saarthi.rag.tenure import asked_tenure

_FD = re.compile(r"\b(fds?|fixed deposits?|term deposits?)\b|एफडी|सावधि", re.I)
_RD = re.compile(r"\b(rds?|recurring deposits?)\b|आरडी", re.I)
_RATE = re.compile(r"\b(rates?|interest|byaj|returns?|kitna (milta|milega))\b|ब्याज|दर", re.I)
# Narrower questions the model answers from the retrieved rows (or that have their own tables).
_NARROW = re.compile(
    r"\b(non[- ]?callable|bulk|monthly|quarterly|payout|green|tax|80c|nre|nro|nri|mibor|mclr|loan|penalt|premature|"
    r"break|close|closure|withdraw|tds|compare|vs|versus|difference|calculat|maturity|how much will)\b|₹|\d",
    re.I,
)
COMMON = [(12, "y1"), (24, "y2"), (36, "y3"), (60, "y5")]

T: dict[str, dict[str, str]] = {
    "fd": {"en": "FD", "hi": "FD", "hinglish": "FD"},
    "rd": {"en": "RD", "hi": "RD", "hinglish": "RD"},
    "y1": {"en": "1 year", "hi": "1 साल", "hinglish": "1 saal"},
    "y2": {"en": "2 years", "hi": "2 साल", "hinglish": "2 saal"},
    "y3": {"en": "3 years", "hi": "3 साल", "hinglish": "3 saal"},
    "y5": {"en": "5 years", "hi": "5 साल", "hinglish": "5 saal"},
    "good": {"en": "Good to know", "hi": "ध्यान रखें", "hinglish": "Dhyan rakhein"},
    "regular": {"en": "Regular", "hi": "सामान्य", "hinglish": "Regular"},
    "senior": {"en": "Senior citizen", "hi": "वरिष्ठ नागरिक", "hinglish": "Senior citizen"},
    "table": {"en": "Rates at common tenures (p.a.)", "hi": "आम अवधियों पर दरें (सालाना)", "hinglish": "Common tenures par rates (p.a.)"},
    "under3": {"en": " for deposits under ₹3 crore", "hi": " (₹3 करोड़ से कम की जमा पर)", "hinglish": " (₹3 crore se kam deposit par)"},
    "high": {
        "en": "AU's highest {p} rate{scope} is **{r}** p.a.{s}, for {t}.",
        "hi": "AU की सबसे ऊँची {p} दर{scope} **{r}** सालाना है{s}, {t} के लिए।",
        "hinglish": "AU ki sabse oonchi {p} rate{scope} **{r}** p.a. hai{s}, {t} ke liye.",
    },
    "low": {
        "en": "Rates start at **{r}** p.a.{s} for {t}.",
        "hi": "दरें {t} के लिए **{r}** सालाना से शुरू होती हैं{s}।",
        "hinglish": "Rates {t} ke liye **{r}** p.a. se shuru hoti hain{s}.",
    },
    "sen": {"en": " (**{r}** for senior citizens)", "hi": " (वरिष्ठ नागरिकों के लिए **{r}**)", "hinglish": " (senior citizens ke liye **{r}**)"},
    "note_senior": {
        "en": "Senior citizen rates are only for resident Indian senior citizens, as AU's terms describe.",
        "hi": "वरिष्ठ नागरिक दरें केवल निवासी भारतीय वरिष्ठ नागरिकों के लिए हैं, जैसा AU की शर्तों में लिखा है।",
        "hinglish": "Senior citizen rates sirf resident Indian senior citizens ke liye hain, jaisa AU ki terms mein likha hai.",
    },
    "note_date": {
        "en": "The rate you get is the one in force on the date AU receives your money.",
        "hi": "आपको वही दर मिलती है जो AU को पैसा मिलने की तारीख पर लागू हो।",
        "hinglish": "Aapko wahi rate milti hai jo AU ko paisa milne ki date par lagu ho.",
    },
    "note_early": {
        "en": "Closing the deposit early earns a lower rate than the one booked.",
        "hi": "जमा समय से पहले बंद करने पर बुक की गई दर से कम दर मिलती है।",
        "hinglish": "Deposit jaldi band karne par book ki gayi rate se kam rate milti hai.",
    },
    "more_fd": {
        "en": "Monthly payout FDs and non-callable FDs (₹1 crore and above) have their own rates in AU's full rate table.",
        "hi": "मासिक भुगतान FD और नॉन-कॉलेबल FD (₹1 करोड़ और अधिक) की दरें AU की पूरी दर तालिका में अलग दी गई हैं।",
        "hinglish": "Monthly payout FD aur non-callable FD (₹1 crore aur upar) ki rates AU ki poori rate table mein alag di gayi hain.",
    },
    "more_rd": {
        "en": "Every RD tenure from 3 months to 10 years is in AU's full rate table.",
        "hi": "3 महीने से 10 साल तक हर RD अवधि की दर AU की पूरी दर तालिका में है।",
        "hinglish": "3 mahine se 10 saal tak har RD tenure ki rate AU ki poori rate table mein hai.",
    },
}
_NOTES = [
    ("note_senior", re.compile(r"senior citizen.*\b(eligible|60 years)\b|only .*senior citizen", re.I)),
    ("note_date", re.compile(r"date and time of receipt", re.I)),
    ("note_early", re.compile(r"(interest rate applicable on premature closure|rate applicable on premature closure)", re.I)),
]


def _t(key: str, lang: str) -> str:
    return T[key].get(lang) or T[key]["en"]


def product_asked(question: str, search_query: str = "") -> str | None:
    """'fd' / 'rd' when the question is a broad rate question about that deposit, else None."""
    text = f"{question} {search_query}"
    if not _RATE.search(text) or _NARROW.search(question) or asked_tenure(question, search_query) is not None:
        return None
    if len(facets(question)) >= 2:
        return None
    rd, fd = bool(_RD.search(text)), bool(_FD.search(text))
    if rd and not fd:
        return "rd"
    if fd and not rd:
        return "fd"
    return None


def _tenure(r: jr.RateRow) -> str:
    return re.sub(r"\s+", " ", r.tenure.lower()).strip()


async def build(reader: jr.PageReader, cfg: dict[str, Any], product: str, lang: Lang) -> Answer | None:
    """The overview answer for `product` ('fd' or 'rd'), or None when its table can't be read (the model answers)."""
    tables = cfg.get("rate_tables") or {}
    reg_t, sen_t = tables.get(product), tables.get(f"{product}_senior")
    if not reg_t:
        return None
    chunks = await reader.chunks(reg_t["url"])
    reg = jr.table_rows(chunks, reg_t["section"], reg_t["column"])
    if len(reg) < 3:
        return None
    sen: list[jr.RateRow] = []
    if sen_t:
        sen = jr.table_rows(chunks if sen_t["url"] == reg_t["url"] else await reader.chunks(sen_t["url"]), sen_t["section"], sen_t["column"])
    L = lang.value
    cites = jr.Cites()

    def ref(*rows: jr.RateRow | None) -> str:
        ns: list[int] = []
        for r in rows:
            if r is not None and (n := cites.add(r.sentence, r.chunk)) not in ns:
                ns.append(n)
        return (" " + "".join(f"[{n}]" for n in ns)) if ns else ""

    def at(rows: list[jr.RateRow], months: float) -> jr.RateRow | None:
        return next((r for r in rows if r.band[0] - 1e-6 <= months <= r.band[1] + 1e-6), None)

    hi = max(reg, key=lambda r: r.rate)
    lo = min(reg, key=lambda r: r.rate)
    hi_s = at(sen, (hi.band[0] + hi.band[1]) / 2) if sen else None
    lo_s = at(sen, (lo.band[0] + lo.band[1]) / 2) if sen else None
    scope = _t("under3", L) if re.search(r"(less|lesser) than (inr|₹)\s*3\s*crore", f"{hi.chunk.section}", re.I) else ""
    name = _t(product, L)
    lines = [
        _t("high", L).format(p=name, scope=scope, r=hi.rate_text, s=_t("sen", L).format(r=hi_s.rate_text) if hi_s else "", t=_tenure(hi)) + ref(hi, hi_s),
        _t("low", L).format(r=lo.rate_text, s=_t("sen", L).format(r=lo_s.rate_text) if lo_s else "", t=_tenure(lo)) + ref(lo, lo_s),
    ]
    # Common tenures as a small table, every cell cited (the widget shows it as a compact comparison table).
    rows = []
    for months, key in COMMON:
        r, rs = at(reg, months), at(sen, months)
        if not r:
            continue
        cells = [{"text": r.rate_text, "cite": cites.add(r.sentence, r.chunk)}]
        if sen:
            cells.append({"text": rs.rate_text if rs else "—", "cite": cites.add(rs.sentence, rs.chunk) if rs else None})
        rows.append({"label": _t(key, L), "cells": cells})
    cards: list[Card] = []
    if rows:
        cols = [_t("regular", L)] + ([_t("senior", L)] if sen else [])
        cards.append(Card(type="comparison", title=_t("table", L), data={"columns": cols, "rows": rows}))
    # Terms that change what the customer gets, each quoted from the page's own terms, as a short list after the table.
    notes: list[dict[str, Any]] = []
    for key, pat in _NOTES:
        if key == "note_senior" and not sen:
            continue
        hit = next(((s, c) for c in chunks for s in c.sentences if pat.search(s.text)), None)
        if hit:
            notes.append({"text": _t(key, L), "cite": cites.add(*hit)})
    notes.append({"text": _t(f"more_{product}", L), "cite": None})
    cards.append(Card(type="checklist", title=_t("good", L), data={"items": notes}))
    text = " ".join(lines)

    # The calculator opens from its own button, seeded with the highest-rate row (cited like the rest).
    n = cites.add(hi.sentence, hi.chunk)
    calc_months = hi.band[1] if hi.band[1] < 121 else hi.band[0]
    base = {"rate": hi.rate, "rate_text": hi.rate_text, "citation_n": n, "quote": hi.sentence.text, "tenure": hi.tenure, "months": calc_months}
    if product == "fd":
        cards.append(
            Card(
                type="fd_calculator",
                title=jr.tr("fd_title", L),
                data={
                    **base,
                    "mode": "cumulative",
                    "amount": 100000,
                    "years": round(calc_months / 12, 2),
                    "compounding": 4,
                    "disclaimer": jr.tr("fd_disclaimer", L),
                },
            )
        )
    else:
        cards.append(
            Card(
                type="rd_calculator",
                title=jr.tr("rd_title", L),
                data={**base, "mode": "save", "monthly": 5000, "target": 100000, "disclaimer": jr.tr("rd_disclaimer", L)},
            )
        )
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=cards,
        verified=True,
    )
