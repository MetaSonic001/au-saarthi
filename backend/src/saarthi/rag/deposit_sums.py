"""FD and RD sums for more than one amount or tenure in a question.

"FD of 245355 for 3 months and one for three years", "1 lakh and 5 lakh for 2 years", "2 lakh for 1 year and 3 lakh for
3 years": each deposit is worked out at its own row of AU's table and listed. The one-deposit shortcut
(rate_overview.calculate) answered the first and dropped the rest.

`plain` writes the numbers the way the shortcuts read them: "three years" → "3 years", "fd of 245355" → "fd of ₹245355".
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import Any

from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Intent, Lang
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag.tenure import tenure_spans

_WORDS = {
    **dict.fromkeys(("one", "a", "an", "ek", "एक"), 1), **dict.fromkeys(("two", "do", "दो"), 2), **dict.fromkeys(("three", "teen", "तीन"), 3),
    **dict.fromkeys(("four", "char", "chaar", "चार"), 4), **dict.fromkeys(("five", "paanch", "panch", "पांच", "पाँच"), 5),
    **dict.fromkeys(("six", "chhe", "chhah", "chah", "छह", "छः", "छे"), 6), **dict.fromkeys(("seven", "saat", "सात"), 7),
    **dict.fromkeys(("eight", "aath", "आठ"), 8), **dict.fromkeys(("nine", "nau", "नौ"), 9), **dict.fromkeys(("ten", "das", "दस"), 10),
    "eleven": 11, "twelve": 12, "fifteen": 15, "eighteen": 18, "twenty": 20,
}  # fmt: skip
_TIME = r"(?:years?|yrs?|saal|sal|months?|mahine|mahina|maheene|weeks?|hafte|days?|din|साल|वर्ष|महीने|महीना|हफ्ते|दिन)"
_WORD_TENURE = re.compile(rf"(?<![\w\u0900-\u097F])({'|'.join(sorted(_WORDS, key=len, reverse=True))})(\s+|-){_TIME}(?![\w\u0900-\u097F])", re.I)
_ODD_TENURE = [
    (re.compile(r"\bdedh\s+saal\b|डेढ़\s*साल", re.I), "18 months"),
    (re.compile(r"\b(?:dhai|adhai)\s+saal\b|ढाई\s*साल", re.I), "30 months"),
    (re.compile(r"\bhalf\s+(?:a\s+)?year\b", re.I), "6 months"),
]
_MONEY_TALK = re.compile(r"\b(?:fds?|rds?|deposits?|invest\w*|loans?|emis?|jama)\b|एफडी|आरडी|सावधि|जमा|लोन|ईएमआई", re.I)
_BARE = re.compile(rf"(?<![\w₹.,/\-\u0900-\u097F])(\d{{4,9}})(?![\w%]|[.,/\-]\d|\s*(?:%|{_TIME}|lakhs?|lacs?|crores?|rs\b|rupees?|rupaye|points?|km\b|लाख|करोड़|रुपये|रुपए))", re.I)
_NOT_MONEY = re.compile(r"(?:₹|rs\.?|inr|pin|pin\s*code|pincode|code|ref\w*|number|no\.?|id|otp|account|a/c|call|dial|year|since|in|form|section)\s*[:#]?\s*$", re.I)


def plain(question: str) -> str:
    """Number words before a time unit as digits, and a bare amount in a money question with its ₹."""
    q = question
    for pat, said in _ODD_TENURE:
        q = pat.sub(said, q)
    q = _WORD_TENURE.sub(lambda m: f"{_WORDS[m.group(1).lower()]}{m.group(0)[len(m.group(1)):]}", q)
    if not _MONEY_TALK.search(q):
        return q

    def money(m: re.Match[str]) -> str:
        if re.fullmatch(r"19\d\d|20[1-4]\d", m.group(1)) or m.group(1).startswith("0") or _NOT_MONEY.search(q[: m.start()]):
            return m.group(0)
        return f"₹{m.group(1)}"

    return _BARE.sub(money, q)


# Anything but "how much do I get": closing early, payouts, special tables, advice, a market investment. Others answer those.
_ELSE = re.compile(
    r"non[- ]?callable|\bmonthly\s+(?:income|interest|payout)|quarterly|payout|\bbulk|\bgreen\b|\btax|80c|\bnr[eio]\b|fcnr|\bloans?\b|\bemis?\b|\bsips?\b|mutual|equity|"
    r"\bearly\b|\bbefore\b|\balready\b|\bleft\b|\bremaining\b|\bbetter\b|\bshould\b|\bsuggest|\brecommend|\bbest\b|\bsplit|\bladder|\bbehtar\b|\btod|\bgoal\b|"
    r"\bcompare|\bvs\b|\bversus\b|inflation|\bsavings?\b|म्यूचुअल|बेहतर|लोन|कर्ज|\d\s*%",
    re.I,
)
_JOINED = re.compile(r"\s*(?:,|&|/|and|or|aur|ya|और|या|\s|fd|rd|of|ki|ka|की|का)*\s*", re.I)
_FILLER = re.compile(
    r"(?<![\w\u0900-\u097F])(?:fds?|rds?|fixed|recurring|term|deposits?|of|for|in|on|a|an|the|my|i|want|me|and|or|one|another|each|per|month|monthly|every|please|rs|rupees?|senior|citizens?|"
    r"returns?|ki|ka|ke|liye|mein|me|par|pe|aur|ya|har|एफडी|आरडी|की|का|के|लिए|में|पर|और|या|हर|महीने)(?![\w\u0900-\u097F])|[\W_]+",
    re.I,
)

Pairs = list[tuple[float, float]]  # (amount, months)


def _product(q: str) -> str | None:
    rd, fd = bool(ro._RD.search(q)), bool(ro._FD.search(q))
    if rd == fd:
        return None
    return "rd" if rd else "fd"


def _amount_spans(q: str) -> list[tuple[int, int, float]]:
    return [(m.start(), m.end(), v) for m in ro._AMOUNT.finditer(q) if (v := ro.amount_asked(m.group(0)))]


def just_a_deposit(question: str) -> bool:
    """"FD of 245355 for three years": a deposit, its tenure and nothing else, so what it earns is the question."""
    q = plain(question)
    spans = [(s, e) for s, e, _ in _amount_spans(q)] + [(s, e) for s, e, _ in tenure_spans(q)]
    if not _product(q) or len(spans) < 2:
        return False
    for s, e in sorted(spans, reverse=True):
        q = f"{q[:s]} {q[e:]}"
    return len(_FILLER.sub("", q)) < 3


def asked(question: str) -> tuple[str, Pairs] | None:
    """(product, deposits) when two to five deposits are named and only what they earn is asked."""
    q = plain(question)
    product = _product(q)
    if not product or _ELSE.search(q) or ro._OTHER_SUBJECT.search(q) or ro._ON_DEPOSIT.search(q) or ro._AGENT_ONLY_MATH.search(q):
        return None
    if product == "fd" and ro._INSTALMENT.search(q):
        return None  # "₹5,000 a month in an FD": not a lump sum
    amounts, tenures = _amount_spans(q), tenure_spans(q)
    pairs: Pairs
    if len(amounts) == 1 and len(tenures) >= 2:
        pairs = [(amounts[0][2], t) for _, _, t in tenures]
    elif len(tenures) == 1 and len(amounts) >= 2:
        # "1 lakh and 5 lakh": amounts side by side. "I have 10 lakh, put 2 lakh": only one of them is the deposit
        if not all(_JOINED.fullmatch(q[a[1] : b[0]]) for a, b in pairwise(amounts)):
            return None
        pairs = [(v, tenures[0][2]) for _, _, v in amounts]
    elif len(amounts) == len(tenures) >= 2:
        # each amount with its own tenure, in turn
        order = [k for _, k in sorted([(s, "a") for s, _, _ in amounts] + [(s, "t") for s, _, _ in tenures])]
        if order not in (["a", "t"] * len(amounts), ["t", "a"] * len(amounts)):
            return None
        pairs = [(a[2], t[2]) for a, t in zip(amounts, tenures, strict=True)]
    else:
        return None
    pairs = list(dict.fromkeys(pairs))
    if not 2 <= len(pairs) <= 5 or any(p < 500 or (product == "fd" and p >= rtab.RETAIL_FD_MAX_EXCLUSIVE) for p, _ in pairs):
        return None
    return product, pairs


def again(question: str, last: dict[str, Any] | None, category: str | None) -> tuple[str, Pairs] | None:
    """"And for a senior citizen?" right after such a list: the same deposits for them."""
    q = plain(question)
    if not last or not category or len(q.split()) > 12 or _amount_spans(q) or tenure_spans(q) or _ELSE.search(q) or ro._OTHER_SUBJECT.search(q):
        return None
    return str(last["product"]), [(float(p), float(m)) for p, m in last["pairs"]]


T: dict[str, dict[str, str]] = {
    "lead_fd": {"en": "Here is what each FD earns at AU's current rates{who}:", "hi": "AU की मौजूदा दरों पर{who} हर FD पर इतना मिलेगा:", "hinglish": "AU ki current rates par{who} har FD par itna milega:"},
    "lead_rd": {"en": "Here is what each RD grows to at AU's current rates{who}:", "hi": "AU की मौजूदा दरों पर{who} हर RD इतनी बनेगी:", "hinglish": "AU ki current rates par{who} har RD itni banegi:"},
    "fd": {
        "en": "**{amt} for {d}:** about **{mat}** at maturity, {int} of it interest, at {r} p.a.",
        "hi": "**{d} के लिए {amt}:** मैच्योरिटी पर लगभग **{mat}**, जिसमें {int} ब्याज है ({r} सालाना)।",
        "hinglish": "**{d} ke liye {amt}:** maturity par lagbhag **{mat}**, jismein {int} byaj hai ({r} p.a.).",
    },
    "rd": {
        "en": "**{amt} a month for {d}:** about **{mat}** at maturity. You pay in {paid} and earn {int}, at {r} p.a.",
        "hi": "**{d} तक हर महीने {amt}:** मैच्योरिटी पर लगभग **{mat}**। आप {paid} जमा करते हैं और {int} ब्याज मिलता है ({r} सालाना)।",
        "hinglish": "**{d} tak har mahine {amt}:** maturity par lagbhag **{mat}**. Aap {paid} jama karte hain aur {int} byaj milta hai ({r} p.a.).",
    },
    "note": {
        "en": "These are estimates before TDS. The rate on the day you book applies.",
        "hi": "ये TDS से पहले के अनुमान हैं। बुकिंग के दिन की दर लागू होगी।",
        "hinglish": "Ye TDS se pehle ke estimates hain. Booking ke din ki rate lagu hogi.",
    },
    "simple": {
        "en": "For {d}, AU publishes no annual yield, so that figure uses simple interest.",
        "hi": "{d} के लिए AU सालाना यील्ड नहीं देता, इसलिए वह रकम साधारण ब्याज से निकाली गई है।",
        "hinglish": "{d} ke liye AU annual yield nahi deta, isliye wo figure simple interest se hai.",
    },
    "senior": {
        "en": "Senior citizens (60 and above) get a higher rate.",
        "hi": "वरिष्ठ नागरिकों (60 और अधिक) को ज़्यादा दर मिलती है।",
        "hinglish": "Senior citizens (60 aur usse upar) ko zyada rate milti hai.",
    },
}  # fmt: skip


async def build(
    reader: jr.PageReader, cfg: dict[str, Any], ask: tuple[str, Pairs], lang: Lang, category: str | None, extra_urls: list[str] | tuple[str, ...] = ()
) -> Answer | None:
    from saarthi.calculators.deposits import calc_rd

    product, pairs = ask
    tables = await rtab.tables_for(reader, cfg, product, extra_urls)
    reg = rtab.pick(tables, product, "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, product, "senior")
    senior = category == "senior" and sen is not None
    lead = sen if senior and sen else reg
    L = lang.value
    cites = jr.Cites()
    lines: list[str] = []
    simple: list[str] = []
    for amount, months in pairs:
        row = lead.at(months)
        if not row:
            return None  # a tenure outside AU's table: the model explains, nothing is guessed
        n = cites.add(row.sentence, row.chunk)
        comp = lead.compounding(row)
        if product == "fd":
            mat = rtab.maturity(amount, row.rate, months, comp)
            paid, earned = amount, mat - amount
            if comp == 0:
                simple.append(ro._duration(months, L))
        else:
            try:
                got = calc_rd(monthly_deposit=amount, months=round(months), rate_pct=row.rate, compounding=comp or 4).summary
            except ValueError:
                return None
            mat, paid, earned = got["maturity"], got["total_principal"], got["total_interest"]
        line = T[product][L].format(amt=ro.inr(amount), d=ro._duration(months, L), mat=ro.inr(mat), int=ro.inr(earned), paid=ro.inr(paid), r=row.rate_text)
        lines.append(f"- {line} [{n}]")
    notes = [T["note"][L]]
    if simple:
        notes.append(T["simple"][L].format(d=", ".join(dict.fromkeys(simple))))
    if sen and not senior and category != "regular":
        notes.append(T["senior"][L])
    text = "\n".join([T[f"lead_{product}"][L].format(who=ro._t("who_senior", L) if senior else ""), "", *lines, "", " ".join(notes)])
    amount, months = pairs[-1]
    cards = [ro.calculator_card(product, reg, sen, "senior" if senior else "regular", months, amount, L, cites)]
    ro._stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=cards, verified=True)
