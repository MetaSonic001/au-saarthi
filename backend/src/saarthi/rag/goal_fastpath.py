"""Savings-goal questions about a fixed deposit, answered from AU's own rate table (no model call, no stored rate).

One family of questions, many wordings:
  "Will ₹5 lakh become ₹6 lakh?" / "Can you guarantee ₹6 lakh at maturity on ₹5 lakh?"  -> shortest tenure that gets there
  "How long will it take to double ₹2 lakh in an FD?"                                     -> same, target = 2 x amount
  "Will ₹5 lakh in an FD for 2 years reach ₹6 lakh?"                                      -> that tenure, and if short, the one that does
  "I need ₹10 lakh in 3 years. How much should I put in an FD now?"                       -> deposit needed today

Every rate and tenure comes from the cited row of AU's published table; the arithmetic is the deposit calculator's
(compounding as AU's own yield implies). Figures are estimates before TDS: a rate is fixed only when the deposit is booked.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from saarthi.calculators.deposits import _fd_maturity_exact
from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Lang
from saarthi.domain import Intent as AnswerIntent
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag.intent import Intent, target_stated
from saarthi.rag.tenure import asked_tenure

_FD_OR_DEPOSIT = re.compile(r"\b(fds?|fixed\s+deposits?|term\s+deposits?|deposit|invest\w*|put|park|keep)\b|एफडी|जमा|निवेश", re.I)
_NOT_HERE = re.compile(
    r"\b(rds?|recurring|sip|emi|loans?|mortgage|savings?\s+account|mutual|ppf|nps|gold|non[- ]?callable|fcnr|nr[eio]|nri|"
    r"tax[- ]?saver|dicgc|insur\w*|monthly\s+(?:income|payout|interest)|every\s+month|per\s+month|a\s+month|each\s+month|har\s+mahine)\b",
    re.I,
)
_MULT = re.compile(r"\b(double|doubled|doubles|triple|tripled|triples|do\s*guna|teen\s*guna)\b|दोगुना|तीन\s*गुना", re.I)
_NEED_NOW = re.compile(
    r"\bhow\s+much\b[^?.]{0,40}\b(deposit|invest|put|park|keep|need|start)\b|\bkitna\b[^?.]{0,30}\b(daalun?|dalun?|daalna|lagaun?|lagana|jama|rakhu|rakhna)\b|कितना",
    re.I,
)
_MONTHLY = re.compile(r"\b(monthly|mahin[ae]|instal\w*)\b(?!.{0,6}\b(?:baad|mein|me)\b)|हर महीने|महीने का", re.I)
_NEED_TARGET = re.compile(r"\b(need|want|require|goal|target|plan\w*|chahiye|chahta|chahti)\b|चाहिए", re.I)


@dataclass(frozen=True)
class GoalAsk:
    principal: float | None  # today's deposit, when the customer names it
    target: float  # the maturity amount they want
    months: float | None  # a tenure they named


def _amounts(q: str) -> list[float]:
    out: list[float] = []
    for m in ro._AMOUNT.finditer(q):
        if (v := ro.amount_asked(m.group(0))) and v >= 1000:
            out.append(v)
    return out


def goal_asked(question: str, search_query: str = "", read: Intent | None = None) -> GoalAsk | None:
    """`read` is the model's reading (rag/intent.py): it says which stated amount is the deposit and which the goal."""
    q = question
    if _NOT_HERE.search(q) or not _FD_OR_DEPOSIT.search(q):
        return None
    amts = _amounts(q)
    months = asked_tenure(q)
    if read is not None and read.goal and read.deposit:
        return GoalAsk(read.deposit, read.goal, months) if read.goal > read.deposit else None
    if len(amts) >= 2:
        pair = target_stated(q)
        return GoalAsk(pair[0], pair[1], months) if pair else None
    if len(amts) == 1 and (m := _MULT.search(q)):
        k = 3 if re.search(r"trip|teen|तीन", m.group(0), re.I) else 2
        return GoalAsk(amts[0], amts[0] * k, months)
    if read is not None and read.kind == "goal" and read.goal and not read.deposit and len(amts) == 1 and months and not _MONTHLY.search(q):
        return GoalAsk(None, read.goal, months)  # in any wording: "20 lakh chahiye, aaj kitna dalun?"
    if len(amts) == 1 and months and _NEED_NOW.search(q) and _NEED_TARGET.search(q):
        return GoalAsk(None, amts[0], months)
    return None


def same_goal_for(question: str, last: dict | None, category: str | None) -> bool:  # type: ignore[type-arg]
    """"In my father's name, he is 68?" right after a goal: the same sum for someone else. An amount starts a new one."""
    if not last or not category or not (last.get("months") or last.get("principal")) or len(question.split()) > 14:
        return False
    return not _amounts(question) and not _NOT_HERE.search(question)


T: dict[str, dict[str, str]] = {
    "reach": {
        "en": "At AU's current rate, **{p}** grows to about **{m}** in **{d}** ({t}, **{r}** p.a.), the shortest published tenure that reaches **{g}**.",
        "hi": "AU की मौजूदा दर पर **{p}** लगभग **{d}** में **{m}** हो जाता है ({t}, **{r}** सालाना); **{g}** तक पहुँचने वाली यह सबसे छोटी अवधि है।",
        "hinglish": "AU ki current rate par **{p}** lagbhag **{d}** mein **{m}** ho jata hai ({t}, **{r}** p.a.); **{g}** tak pahunchne wali yeh sabse chhoti tenure hai.",
    },
    "short_all": {
        "en": "At AU's current rates no single FD tenure takes **{p}** to **{g}**: the most it reaches is about **{m}** in **{d}** ({t}, **{r}** p.a.).",
        "hi": "AU की मौजूदा दरों पर कोई भी FD अवधि **{p}** को **{g}** तक नहीं पहुँचाती: अधिकतम लगभग **{m}**, **{d}** में ({t}, **{r}** सालाना)।",
        "hinglish": "AU ki current rates par koi bhi FD tenure **{p}** ko **{g}** tak nahi pahunchati: maximum lagbhag **{m}**, **{d}** mein ({t}, **{r}** p.a.).",
    },
    "at_tenure": {
        "en": "In **{d}** at **{r}** p.a. ({t}), **{p}** grows to about **{m}**: {verdict}",
        "hi": "**{d}** में **{r}** सालाना ({t}) पर **{p}** लगभग **{m}** होता है: {verdict}",
        "hinglish": "**{d}** mein **{r}** p.a. ({t}) par **{p}** lagbhag **{m}** hota hai: {verdict}",
    },
    "yes": {"en": "that reaches **{g}**.", "hi": "यह **{g}** तक पहुँचता है।", "hinglish": "yeh **{g}** tak pahunchta hai."},
    "no": {"en": "about **{s}** short of **{g}**.", "hi": "**{g}** से लगभग **{s}** कम।", "hinglish": "**{g}** se lagbhag **{s}** kam."},
    "need": {
        "en": "To have **{g}** in **{d}**, put about **{n}** in an AU FD today ({t}, **{r}** p.a.).",
        "hi": "**{d}** में **{g}** चाहिए, तो आज AU की FD में लगभग **{n}** जमा करने होंगे ({t} की FD पर **{r}** सालाना ब्याज)।",
        "hinglish": "**{d}** mein **{g}** chahiye, toh aaj AU ki FD mein lagbhag **{n}** daalne honge ({t} ki FD par **{r}** saalana byaj).",
    },
    "need_senior": {
        "en": " A senior citizen would need about **{n}** (**{r}** p.a.).",
        "hi": " अगर FD वरिष्ठ नागरिक के नाम पर हो, तो लगभग **{n}** ही काफ़ी हैं (**{r}** सालाना)।",
        "hinglish": " Senior citizen ko lagbhag **{n}** chahiye (**{r}** p.a.).",
    },
    "estimate": {
        "en": "This is an estimate at today's published rates, before TDS, not a guarantee: the rate is fixed when you book, and AU's figure at booking is final.",
        "hi": "यह आज की दरों पर, TDS कटने से पहले का हिसाब है, गारंटी नहीं। असली दर FD खुलवाने के दिन तय होती है और AU की बताई रकम ही मान्य होगी।",
        "hinglish": "Yeh aaj ki published rates par TDS se pehle ka estimate hai, guarantee nahi: rate booking ke time fix hoti hai aur AU ka figure hi final hai.",
    },
    "table": {"en": "What {p} grows to, by tenure", "hi": "{p} अवधि के अनुसार कितना होगा", "hinglish": "{p} tenure ke hisaab se kitna banega"},
    "table_need": {"en": "Deposit needed today for {g}", "hi": "{g} के लिए आज ज़रूरी जमा", "hinglish": "{g} ke liye aaj zaroori deposit"},
    "rate": {"en": "Rate (p.a.)", "hi": "दर (सालाना)", "hinglish": "Rate (p.a.)"},
    "maturity": {"en": "Maturity", "hi": "परिपक्वता राशि", "hinglish": "Maturity"},
    "deposit": {"en": "Deposit today", "hi": "आज जमा", "hinglish": "Aaj deposit"},
    "tenure": {"en": "Tenure", "hi": "अवधि", "hinglish": "Tenure"},
}


def _t(k: str, L: str) -> str:
    return T[k].get(L) or T[k]["en"]


def _end_month(t: rtab.RateTable, r: jr.RateRow) -> float:
    """The longest whole-month tenure inside the band (its upper end), so a band's figure is what it can reach."""
    m = math.floor(r.band[1] + 1e-6)
    return float(m) if m >= 1 and t.at(m) is r else float(r.band[1])


def _maturity(t: rtab.RateTable, r: jr.RateRow, p: float, months: float) -> float:
    return _fd_maturity_exact(p, r.rate, months / 12.0, t.compounding(r))


async def build_goal(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: GoalAsk,
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    category: str | None = None,
) -> Answer | None:
    if max(ask.principal or 0, ask.target) >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return None  # bulk deposits have their own table; the model and agent handle those
    tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    reg = rtab.pick(tables, "fd", "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, "fd", "senior")
    lead = sen if category == "senior" and sen else reg
    L = lang.value
    cites = jr.Cites()
    dur = lambda m: ro._duration(m, L)  # noqa: E731
    sen_tag = {"en": ", senior-citizen rate", "hi": ", वरिष्ठ नागरिक दर", "hinglish": ", senior citizen rate"}[L] if lead is sen else ""
    ten = lambda r: ro._tenure(r) + sen_tag  # noqa: E731
    rows = sorted((r for r in lead.rows if _end_month(lead, r) >= 6), key=lambda r: r.band[0])
    if not rows:
        return None
    lines: list[str] = []
    table: list[dict[str, Any]] = []
    seed_months, seed_amount = rows[-1].band[1], ask.principal or ask.target

    if ask.principal is None:  # deposit needed today for a target in a named tenure
        assert ask.months is not None
        r = lead.at(ask.months)
        if not r:
            return None
        n = cites.add(r.sentence, r.chunk)
        need = math.ceil(ask.target / _maturity(lead, r, 1.0, ask.months) / 100) * 100
        lines.append(_t("need", L).format(g=ro.inr(ask.target), d=dur(ask.months), n=ro.inr(need), t=ten(r), r=r.rate_text) + f" [{n}]")
        if lead is reg and sen and (rs := sen.at(ask.months)):
            ns = cites.add(rs.sentence, rs.chunk)
            need_s = math.ceil(ask.target / _maturity(sen, rs, 1.0, ask.months) / 100) * 100
            lines.append(_t("need_senior", L).format(n=ro.inr(need_s), r=rs.rate_text) + f" [{ns}]")
        seed_months, seed_amount = ask.months, need
        for x in rows:
            m = _end_month(lead, x)
            dep = math.ceil(ask.target / _maturity(lead, x, 1.0, m) / 100) * 100
            table.append(
                {
                    "label": dur(m),
                    "cells": [{"text": x.rate_text, "cite": cites.add(x.sentence, x.chunk)}, {"text": ro.inr(dep)}],
                    "highlight": x is r,
                }
            )
        title, cols = _t("table_need", L).format(g=ro.inr(ask.target)), [_t("rate", L), _t("deposit", L)]
    else:
        p, g = ask.principal, ask.target
        first = None
        for x in rows:
            m = _end_month(lead, x)
            mat = _maturity(lead, x, p, m)
            table.append({"row": x, "m": m, "mat": mat})
            if first is None and mat >= g:
                first = table[-1]
        if ask.months and (r := lead.at(ask.months)):
            mat = _maturity(lead, r, p, ask.months)
            verdict = _t("yes", L).format(g=ro.inr(g)) if mat >= g else _t("no", L).format(g=ro.inr(g), s=ro.inr(g - mat))
            n = cites.add(r.sentence, r.chunk)
            lines.append(_t("at_tenure", L).format(d=dur(ask.months), r=r.rate_text, t=ten(r), p=ro.inr(p), m=ro.inr(mat), verdict=verdict) + f" [{n}]")
            seed_months = ask.months
            if mat >= g:
                first = None  # already answered
        if first is not None:
            n = cites.add(first["row"].sentence, first["row"].chunk)
            lines.append(
                _t("reach", L).format(p=ro.inr(p), m=ro.inr(first["mat"]), d=dur(first["m"]), t=ten(first["row"]), r=first["row"].rate_text, g=ro.inr(g))
                + f" [{n}]"
            )
            seed_months = seed_months if ask.months else first["m"]
        elif not ask.months or lead.at(ask.months) is None:
            best = max(table, key=lambda x: x["mat"])
            n = cites.add(best["row"].sentence, best["row"].chunk)
            lines.append(
                _t("short_all", L).format(p=ro.inr(p), g=ro.inr(g), m=ro.inr(best["mat"]), d=dur(best["m"]), t=ten(best["row"]), r=best["row"].rate_text)
                + f" [{n}]"
            )
            seed_months = best["m"]
        hit = first["row"] if first else None
        table = [
            {
                "label": dur(x["m"]),
                "cells": [{"text": x["row"].rate_text, "cite": cites.add(x["row"].sentence, x["row"].chunk)}, {"text": ro.inr(x["mat"])}],
                "highlight": x["row"] is hit,
            }
            for x in table
        ]
        title, cols = _t("table", L).format(p=ro.inr(p)), [_t("rate", L), _t("maturity", L)]
    lines.append(_t("estimate", L))
    src = {"title": lead.title, "url": lead.url, "effective": rtab.short_date(lead.effective)}
    cards = [
        Card(type="comparison", title=title, data={"columns": cols, "rows": table, "source": src, "first_column": _t("tenure", L)}),
        ro.calculator_card("fd", reg, sen, "senior" if lead is sen else "regular", seed_months, seed_amount, L, cites),
    ]
    ro._stamp(cites, tables)
    return Answer(
        status=AnswerStatus.ANSWERED, intent=AnswerIntent.INFORMATION, lang=lang, text=" ".join(lines), citations=cites.items, cards=cards, verified=True
    )


# ---------------------------------------------------------------- RD: monthly saving for a target
_RD_Q = re.compile(r"\b(rds?|recurring\s+deposits?)\b|आरडी", re.I)
_MONTHLY_SAVE = re.compile(
    r"\b(every\s+month|each\s+month|per\s+month|a\s+month|monthly|har\s+mahine|mahine)\b|हर\s+महीने|प्रति\s+माह|महीने",
    re.I,
)
# The ask is the instalment ("how much should I save a month"), not the maturity ("how much will I get").
_HOW_MUCH = re.compile(
    r"\bhow\s+much\b[^?.]{0,30}\b(save|deposit|invest|put|keep|pay)\b|\bwhat\s+(?:monthly\s+)?(?:amount|instal?ments?)\b"
    r"|\b(kitna|kitne|kitni)\b[^?.]{0,20}\b(jama|save|invest|daalu\w*|dalu\w*|bachau\w*)\b"
    r"|\b(jama|save|invest)\b[^?.]{0,20}\b(kitna|kitne|kitni)\b|कितना[^?।]{0,20}(जमा|बचत|निवेश)|(जमा|बचत|निवेश)[^?।]{0,20}कितना",
    re.I,
)

T.update(
    {
        "rd_need": {
            "en": "To have **{g}** in **{d}**, save about **{n} a month** in an AU RD ({t}, **{r}** p.a.).",
            "hi": "**{d}** में **{g}** पाने के लिए AU RD में हर महीने लगभग **{n}** जमा करें ({t}, **{r}** सालाना)।",
            "hinglish": "**{d}** mein **{g}** paane ke liye AU RD mein har mahine lagbhag **{n}** jama karein ({t}, **{r}** p.a.).",
        },
        "rd_need_senior": {
            "en": " A senior citizen would need about **{n} a month** (**{r}** p.a.).",
            "hi": " वरिष्ठ नागरिक को हर महीने लगभग **{n}** चाहिए (**{r}** सालाना)।",
            "hinglish": " Senior citizen ko har mahine lagbhag **{n}** chahiye (**{r}** p.a.).",
        },
        "rd_paid": {
            "en": "You pay in {p} and earn about {i} interest.",
            "hi": "आप कुल {p} जमा करते हैं और लगभग {i} ब्याज मिलता है।",
            "hinglish": "Aap kul {p} jama karte hain aur lagbhag {i} interest milta hai.",
        },
    }
)


def rd_goal_asked(question: str, search_query: str = "") -> tuple[float, float] | None:
    """`(target_inr, months)` for "I want ₹2 lakh in 2 years through an RD: how much a month?"."""
    q = question
    if not _RD_Q.search(q) or not _MONTHLY_SAVE.search(q) or not _HOW_MUCH.search(q):
        return None
    amts = _amounts(q)
    months = asked_tenure(q)
    if len(amts) != 1 or not months or not 3 <= months <= 120:
        return None
    return amts[0], months


async def build_rd_goal(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: tuple[float, float],
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    category: str | None = None,
) -> Answer | None:
    from saarthi.calculators.deposits import _rd_factor

    target, months = ask
    tables = await rtab.tables_for(reader, cfg, "rd", extra_urls)
    reg = rtab.pick(tables, "rd", "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, "rd", "senior")
    lead = sen if category == "senior" and sen else reg
    r = lead.at(months)
    if not r:
        return None
    L = lang.value
    cites = jr.Cites()
    n = cites.add(r.sentence, r.chunk)
    m = round(months)
    monthly = math.ceil(target / _rd_factor(r.rate, m, lead.compounding(r)) / 10) * 10
    tag = {"en": ", senior-citizen rate", "hi": ", वरिष्ठ नागरिक दर", "hinglish": ", senior citizen rate"}[L] if lead is sen else ""
    lines = [_t("rd_need", L).format(g=ro.inr(target), d=ro._duration(months, L), n=ro.inr(monthly), t=ro._tenure(r) + tag, r=r.rate_text) + f" [{n}]"]
    if lead is reg and sen and (rs := sen.at(months)):
        ns = cites.add(rs.sentence, rs.chunk)
        ms = math.ceil(target / _rd_factor(rs.rate, m, sen.compounding(rs)) / 10) * 10
        lines.append(_t("rd_need_senior", L).format(n=ro.inr(ms), r=rs.rate_text) + f" [{ns}]")
    lines.append(_t("rd_paid", L).format(p=ro.inr(monthly * m), i=ro.inr(target - monthly * m)))
    lines.append(_t("estimate", L))
    card = ro.calculator_card("rd", reg, sen, "senior" if lead is sen else "regular", months, monthly, L, cites)
    card = card.model_copy(update={"data": {**card.data, "target": int(target)}})
    ro._stamp(cites, tables)
    return Answer(
        status=AnswerStatus.ANSWERED, intent=AnswerIntent.INFORMATION, lang=lang, text=" ".join(lines), citations=cites.items, cards=[card], verified=True
    )
