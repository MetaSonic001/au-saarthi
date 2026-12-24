"""Loan questions whose amount is not the loan: a monthly budget, a salary, a down payment, or no amount at all because
the sum continues the one before ("how much do I save?", "and at the lowest rate?").

The EMI shortcut reads the rupee amount as the loan, so "I can pay ₹20,000 a month, how big a loan is that?" became the
EMI on a ₹20,000 loan. Each reading here needs its own wording, runs on AU's published rates or on the figures the
customer was just shown (kept in the session), and returns None for everything else, so the normal path answers it.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.calculators import planning as pl
from saarthi.calculators.registry import run_tool
from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag import loan_rates
from saarthi.rag import rate_overview as ro
from saarthi.rag import savings_overview as so
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.intent import amount_spans

_PAY = re.compile(
    r"\b(?:pay|afford|spare|repay|manage)\b|\b(?:de|bhar|chuka)\s*(?:sakt|sakun|sakoon|paung|paaung|dung|doong)\w*|(?:दे|भर|चुका)\s*(?:सक|पा|दू)", re.I
)
_EMI_CAP = re.compile(r"\bemi\b.{0,12}\b(?:of|up ?to|under|within|around|below|tak|ke andar)\b|\btak ki emi\b|तक की (?:emi|ईएमआई|किस्त)", re.I)
_EMI = re.compile(r"\b(?:emi|instal+ments?|kist|kisht)\b|ईएमआई|किस्त|किश्त", re.I)
_MONTHLY = re.compile(r"\b(?:per|a|every|each|har)\s+(?:month|mahin\w*)\b|\bmonthly\b|\bmahin\w+|महीन|माह|मासिक", re.I)
# "₹45,000 a month" is how often, not a one-month loan
_EACH_MONTH = re.compile(r"(?:\b(?:per|a|every|each|har)\s+|/\s*)(?:month|mahin\w*)\b|(?:हर|प्रति)\s*(?:महीन\w*|माह)|(?<![\d]\s)(?<!\d)\bmahin\w*\b", re.I)
_LOAN = re.compile(r"\bloans?\b|\bborrow\w*|लोन|ऋण", re.I)
_SIZE = re.compile(r"\bhow\s+(?:much|big|large)\b|\bwhat\s+(?:size|amount|loan)\b|\bkitn[aie]\b|\bmaximum\b|कितन", re.I)
_INCOME = re.compile(r"\b(?:salary|income|earn\w*|take[- ]?home|kama\w*|tankhwah|tankhah|vetan)\b|सैलरी|वेतन|कमा|आय\b|आमदनी|तनख्वाह", re.I)
_DEPOSIT = re.compile(r"\b(?:fds?|rds?|sip|deposit\w*|invest\w*|sav(?:e|ing|ings)|insurance|premium)\b|एफडी|आरडी|जमा|निवेश|बचत|बीमा", re.I)
_RUNNING = re.compile(r"\b(?:already|existing|current(?:ly)?|running|pehle\s*se|chal\s+rah\w+|other)\b|पहले\s*से|चल\s+रह", re.I)
_SPOUSE = re.compile(r"\b(?:wife|husband|spouse|partner|patni|pati|biwi|brother|father|mother|son|joint)\b|पत्नी|पति|बीवी|संयुक्त", re.I)
_DOWN = re.compile(r"\bdown[- ]?payments?\b|\b(?:pay|put|give)\b.{0,20}\bdown\b|डाउन\s*पेमेंट", re.I)

_DIFF = re.compile(
    r"\b(?:save|saves|saved|saving|difference|less|more|cheaper|bach\w+|fark|farq|antar|kam|zyada|jyada)\b|बचेग|बचत|बचा|अंतर|फ़?र्क|कम|ज़?्?यादा", re.I
)
# "less", "more" and "cheaper" compare two sums only when the question is about money ("which has less paperwork?" is not)
_MONEY = re.compile(r"\b(?:interest|byaj|biyaj|emi|instal+ments?|pay\w*|repay\w*|cost\w*|money|paisa|paise|rupees?|total|amount|sast[aie]|cheaper)\b|ब्याज|किस्त|ईएमआई|पैस|रुपय|रकम|सस्त", re.I)
_SAVES = re.compile(r"\b(?:save|saves|saved|saving|difference|bach\w+|fark|farq|antar)\b|बचेग|बचत|बचा|अंतर|फ़?र्क", re.I)
_WHAT_IF = re.compile(r"\b(?:if|at|what about|agar|to|toh|par|mile|mil|and|aur|emi)\b|अगर|तो|पर|और|मिल", re.I)
_FITS = re.compile(
    r"\b(?:enough|okay|ok|fine|possible|afford\w*|manage\w*|chaleg[ai]|chal jayeg[ai]|sahi|kaafi|kafi|theek|thik|ho payeg[ai]|suffic\w*)\b|चलेग|काफ़?ी|ठीक|सही|हो पाएग",
    re.I,
)
_TOTAL = re.compile(
    r"\b(?:total|overall|kul|altogether|in all)\b.{0,30}\b(?:interest|byaj|biyaj|repay\w*|pay\w*|cost|dena|chukana)\b|\b(?:interest|byaj)\b.{0,20}\b(?:total|kul)\b|"
    r"\bhow much interest\b|\bkitna\s+(?:byaj|interest)\b|कुल\s*(?:ब्याज|रकम|भुगतान)|कितना\s*ब्याज",
    re.I,
)
_LOW = re.compile(r"\b(?:lowest|minimum|least|best|sabse\s+(?:kam|sasta))\b|सबसे\s*कम|न्यूनतम", re.I)
_HIGH = re.compile(r"\b(?:highest|maximum|worst|sabse\s+zyada)\b|सबसे\s*ज़?्?यादा|अधिकतम", re.I)
_RATE = re.compile(r"\brates?\b|\bbyaj dar\b|दर", re.I)
_OTHER_TOPIC = re.compile(r"\b(?:accounts?|cards?|fds?|rds?|deposits?|insurance|tax|gst|fees?|charges?|documents?)\b|खात|कार्ड|शुल्क|दस्तावेज़", re.I)


def one_amount(q: str) -> float | None:
    spans = amount_spans(q)
    if not spans:  # "Salary 40000 hai": no rupee sign, one number too big to be a tenure
        bare = re.findall(r"(?<![\d.,])\d{4,8}(?![\d.,]*%)(?![\d,])", q)
        return float(bare[0]) if len(bare) == 1 and not 1950 <= int(bare[0]) <= 2100 else None
    return spans[0][2] if len(spans) == 1 else None


def budget_asked(q: str) -> float | None:
    """The monthly amount, when the customer names what they can pay and asks how big a loan that is."""
    emi = one_amount(q)
    if emi is None or _INCOME.search(q) or _DEPOSIT.search(q) or _DOWN.search(q) or not _LOAN.search(q) or not _SIZE.search(q):
        return None
    return emi if (_PAY.search(q) and (_MONTHLY.search(q) or _EMI.search(q))) or _EMI_CAP.search(q) else None


def afford_asked(q: str) -> float | None:
    """The monthly income, when the customer asks what EMI it can carry (and names no loan amount)."""
    income = one_amount(q)
    if income is None or _DEPOSIT.search(q) or not (_INCOME.search(q) and _EMI.search(q) and _SIZE.search(q) and _PAY.search(q)):
        return None
    return income


def income_loan_asked(q: str) -> float | None:
    """The income in "I earn ₹45,000, how much loan can I get?". The planner answers it; kept for "and my wife's 30,000"."""
    income = one_amount(q)
    if income is None or _DEPOSIT.search(q) or _EMI.search(q) or not (_INCOME.search(q) and _LOAN.search(q) and _SIZE.search(q)):
        return None
    return income


def remember(sess: dict[str, Any], ans: Answer) -> None:
    """Keep the last two EMI sums shown, for "how much do I save?"; `emi_last` says the last answer was one of them.
    A budget or an income is kept only while the talk stays on it."""
    sess["emi_last"] = False
    if not sess.pop("loan_ask_now", False):
        sess["loan_ask"] = None
    for card in ans.cards:
        d = card.data if card.type == "calc_result" else {}
        inputs, summary = d.get("inputs") or {}, d.get("summary") or {}
        principal, months = inputs.get("principal") or inputs.get("amount") or summary.get("loan_needed"), inputs.get("months") or summary.get("months")
        rate = inputs.get("annual_rate_pct") or (d.get("rate_used") or {}).get("value")
        if not (summary.get("emi") and principal and months and rate):
            continue
        got = {"principal": float(principal), "rate": float(rate), "months": int(months)}
        kept = [e for e in sess.get("emis") or [] if e != got]
        sess["emis"], sess["emi_last"] = [*kept, got][-2:], True


def _emi(principal: float, rate: float, months: int) -> Any:
    return run_tool("calc_emi", {"principal": principal, "annual_rate_pct": rate, "months": months})


def _card(res: Any) -> Card:
    return Card(type="calc_result", title=res.title, data=so.enrich_calc_result_for_widget(res, interactive_kind="emi"))


def _answer(text: str, lang: Lang, cites: jr.Cites | None = None, cards: list[Card] | None = None) -> Answer:
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items if cites else [],
        cards=cards or [],
        verified=True,
    )


async def _budget(reader: Any, cfg: dict[str, Any], emi: float, loan_type: str, months: int | None, rate: float | None, lang: Lang) -> Answer | None:
    period, rows = await loan_rates.table(reader, cfg)
    row = loan_rates.row_for(rows, loan_type, cfg)
    if rate is None and row is None:
        return None  # AU publishes no rate for it: nothing is guessed
    assumed = months is None
    if months is None:
        months, _ = pl.loan_months(loan_type, None, None)
    used = rate if rate is not None else row.average  # type: ignore[union-attr]
    loan = lambda r: float(round(pl.principal_for(emi, r, months) / 1000) * 1000)  # noqa: E731
    L, money, dur = lang.value, ro.inr, tf._format_duration_short(months, lang.value)
    cites = jr.Cites()
    big = loan(used)
    if big < 10_000:
        return None
    name = pl.LOAN_NAME.get(loan_type, "Loan")
    out = {
        "en": f"Paying **{money(emi)} a month** for **{dur}** can carry a {name.lower()} of about **{money(big)}**",
        "hi": f"**{dur}** तक **{money(emi)} हर महीने** देने पर लगभग **{money(big)}** का {name} बनता है",
        "hinglish": f"**{dur}** tak **{money(emi)} har mahine** dene par lagbhag **{money(big)}** ka {name.lower()} banta hai",
    }[L]
    if rate is not None:
        out += {"en": f" at {rate:.2f}% p.a.", "hi": f", {rate:.2f}% सालाना दर पर।", "hinglish": f", {rate:.2f}% p.a. rate par."}[L]
    elif row is not None:
        n = cites.add(row.sentence, row.chunk)
        out += {
            "en": f", at AU's average rate of **{row.average:.2f}% p.a.** [{n}].",
            "hi": f", AU की औसत दर **{row.average:.2f}%** सालाना पर [{n}]।",
            "hinglish": f", AU ke average rate **{row.average:.2f}% p.a.** par [{n}].",
        }[L]
        if row.low < row.high:
            lo, hi = money(loan(row.high)), money(loan(row.low))
            out += "\n\n" + {
                "en": f"It ranges from about **{lo}** to **{hi}**, because AU charged {row.low:.2f}% to {row.high:.2f}% from {period} [{n}].",
                "hi": f"यह लगभग **{lo}** से **{hi}** के बीच हो सकता है, क्योंकि AU ने {period.replace(' to ', ' से ')} के बीच {row.low:.2f}% से {row.high:.2f}% ब्याज लिया [{n}]।",
                "hinglish": f"Yeh lagbhag **{lo}** se **{hi}** ke beech ho sakta hai, kyunki AU ne {period.replace(' to ', ' se ')} ke beech {row.low:.2f}% se {row.high:.2f}% charge kiya [{n}].",
            }[L]
    if assumed:
        out += {
            "en": f" You didn't say for how long, so I used {dur}.",
            "hi": f" आपने अवधि नहीं बताई, इसलिए {dur} मानी है।",
            "hinglish": f" Aapne tenure nahi bataya, isliye {dur} maana hai.",
        }[L]
    out += "\n\n" + {
        "en": "This is an estimate, not an approval: AU decides the amount after checking your income, credit history and documents.",
        "hi": "यह अनुमान है, मंज़ूरी नहीं: AU आपकी आय, क्रेडिट हिस्ट्री और दस्तावेज़ देखकर रकम तय करता है।",
        "hinglish": "Yeh estimate hai, approval nahi: AU aapki income, credit history aur documents dekhkar amount tay karta hai.",
    }[L]
    return _answer(out, lang, cites, [_card(_emi(big, used, months))])


async def _from_income(reader: Any, cfg: dict[str, Any], ask: dict[str, Any], lang: Lang) -> Answer | None:
    """The loan an income supports: the EMI it can carry, and the loan that EMI repays at AU's published rates."""
    room = ask["income"] * pl.COMFORT_SHARE / 100 - ask["existing"]
    if room < 500:
        return _afford(ask["income"], ask["existing"], lang)
    a = await _budget(reader, cfg, room, ask["loan_type"], ask["months"], None, lang)
    if a is None:
        return None
    m = ro.inr
    had = {"en": f", after the **{m(ask['existing'])}** EMI you already pay", "hi": f", मौजूदा **{m(ask['existing'])}** की EMI घटाकर", "hinglish": f", maujooda **{m(ask['existing'])}** ki EMI ghatakar"}[lang.value]
    had = had if ask["existing"] else ""
    lead = {
        "en": f"On a total income of **{m(ask['income'])} a month**, about **{m(room)}** can go to a new EMI{had}. That keeps EMIs within {pl.COMFORT_SHARE:.0f}% of income, a common planning rule and not AU's rule.",
        "hi": f"**{m(ask['income'])} महीने** की कुल आय पर नई EMI के लिए लगभग **{m(room)}** रख सकते हैं{had}। इससे EMI आय के {pl.COMFORT_SHARE:.0f}% के अंदर रहती है; यह योजना का आम तरीका है, AU का नियम नहीं।",
        "hinglish": f"**{m(ask['income'])} mahine** ki total income par nayi EMI ke liye lagbhag **{m(room)}** rakh sakte hain{had}. Isse EMI income ke {pl.COMFORT_SHARE:.0f}% ke andar rehti hai; yeh planning ka aam tareeka hai, AU ka rule nahi.",
    }[lang.value]
    a.text = f"{lead}\n\n{a.text}"
    return a


def _afford(income: float, existing: float, lang: Lang) -> Answer:
    ok, top = (max(0.0, income * s / 100 - existing) for s in (pl.COMFORT_SHARE, pl.UPPER_SHARE))
    m, a, b = ro.inr, pl.COMFORT_SHARE, pl.UPPER_SHARE
    if top <= 0:
        return _answer(
            {
                "en": f"Your present EMIs of **{m(existing)}** already take half or more of your **{m(income)}** income, so there is no comfortable room for another EMI.",
                "hi": f"आपकी मौजूदा **{m(existing)}** की EMI आपकी **{m(income)}** आय की आधी या उससे ज़्यादा है, इसलिए नई EMI की गुंजाइश नहीं बचती।",
                "hinglish": f"Aapki maujooda **{m(existing)}** ki EMI aapki **{m(income)}** income ki aadhi ya zyada hai, isliye nayi EMI ki gunjaish nahi bachti.",
            }[lang.value],
            lang,
        )
    had = {
        "en": f" and present EMIs of **{m(existing)}**",
        "hi": f" और मौजूदा **{m(existing)}** की EMI",
        "hinglish": f" aur maujooda **{m(existing)}** ki EMI",
    }[lang.value]
    had = had if existing else ""
    text = {
        "en": f"On **{m(income)} a month**{had}, a new EMI of about **{m(ok)}** is comfortable, and **{m(top)}** is the most to plan for.\n\n"
        f"This keeps all your EMIs within {a:.0f}% to {b:.0f}% of your income. That is a common planning rule, not AU's rule: AU also checks your credit history and documents.",
        "hi": f"**{m(income)} महीने** की आय{had} पर लगभग **{m(ok)}** की नई EMI आराम से भर सकते हैं, और ज़्यादा से ज़्यादा **{m(top)}** मानकर चलें।\n\n"
        f"इससे आपकी सारी EMI आय के {a:.0f}% से {b:.0f}% के अंदर रहती हैं। यह योजना का आम तरीका है, AU का नियम नहीं: AU आपकी क्रेडिट हिस्ट्री और दस्तावेज़ भी देखता है।",
        "hinglish": f"**{m(income)} mahine** ki income{had} par lagbhag **{m(ok)}** ki nayi EMI aaram se bhar sakte hain, aur zyada se zyada **{m(top)}** maan kar chalein.\n\n"
        f"Isse aapki saari EMI income ke {a:.0f}% se {b:.0f}% ke andar rehti hain. Yeh planning ka aam tareeka hai, AU ka rule nahi: AU aapki credit history aur documents bhi dekhta hai.",
    }[lang.value]
    return _answer(text, lang)


def _difference(e1: dict[str, Any], e2: dict[str, Any], lang: Lang) -> Answer:
    """Two sums on the same loan: which costs less interest, by how much, and what it does to the EMI."""
    pairs = sorted(((_emi(e["principal"], e["rate"], e["months"]), e) for e in (e1, e2)), key=lambda x: x[0].summary["total_interest"])
    (low, a), (high, b) = pairs
    L, m = lang.value, ro.inr
    diff = high.summary["total_interest"] - low.summary["total_interest"]
    by_time = a["months"] != b["months"]
    label = lambda e: (tf._format_duration_short(e["months"], L) if by_time else "") + (  # noqa: E731
        f"{', ' if by_time else ''}{e['rate']:.2f}%" if a["rate"] != b["rate"] or not by_time else ""
    )
    emi_gap = low.summary["emi"] - high.summary["emi"]
    text = {
        "en": f"The **{label(a)}** option saves about **{m(diff)}** in interest: you pay **{m(low.summary['total_interest'])}** instead of **{m(high.summary['total_interest'])}**.",
        "hi": f"**{label(a)}** वाले विकल्प में लगभग **{m(diff)}** ब्याज बचता है: **{m(high.summary['total_interest'])}** की जगह **{m(low.summary['total_interest'])}** ब्याज लगता है।",
        "hinglish": f"**{label(a)}** wale option mein lagbhag **{m(diff)}** byaj bachta hai: **{m(high.summary['total_interest'])}** ki jagah **{m(low.summary['total_interest'])}** byaj lagta hai.",
    }[L]
    more = emi_gap > 0
    text += "\n\n" + {
        "en": f"Its EMI is **{m(low.summary['emi'])}** a month, {m(abs(emi_gap))} {'more' if more else 'less'} than **{m(high.summary['emi'])}**.",
        "hi": f"इसकी EMI **{m(low.summary['emi'])}** महीना है, यानी **{m(high.summary['emi'])}** से {m(abs(emi_gap))} {'ज़्यादा' if more else 'कम'}।",
        "hinglish": f"Iski EMI **{m(low.summary['emi'])}** mahina hai, yaani **{m(high.summary['emi'])}** se {m(abs(emi_gap))} {'zyada' if more else 'kam'}.",
    }[L]
    head = {"en": ["EMI", "Total interest", "Total paid"], "hi": ["EMI", "कुल ब्याज", "कुल भुगतान"], "hinglish": ["EMI", "Total interest", "Total payment"]}[L]
    rows = [[label(e), m(r.summary["emi"]), m(r.summary["total_interest"]), m(r.summary["total_payable"])] for r, e in pairs]
    title = {"en": f"{m(a['principal'])} loan compared", "hi": f"{m(a['principal'])} के लोन की तुलना", "hinglish": f"{m(a['principal'])} loan ki tulna"}[L]
    first = {"en": "Option", "hi": "विकल्प", "hinglish": "Option"}[L]
    return _answer(text, lang, None, [Card(type="table", title=title, data={"columns": [first, *head], "rows": rows})])


def _fits(e: dict[str, Any], income: float, lang: Lang) -> Answer:
    """Whether an income carries the EMI just shown: the share it takes, and the EMI that would be comfortable."""
    res = _emi(e["principal"], e["rate"], e["months"])
    emi, m, L = res.summary["emi"], ro.inr, lang.value
    share, room = 100 * emi / income, income * pl.COMFORT_SHARE / 100
    size = 0 if share <= pl.COMFORT_SHARE else 1 if share <= pl.UPPER_SHARE else 2
    lead = {
        "en": ["Yes, comfortably.", "It would be tight.", "That looks too much for this income."],
        "hi": ["हाँ, आराम से।", "थोड़ा मुश्किल रहेगा।", "इस आय के लिए यह ज़्यादा है।"],
        "hinglish": ["Haan, aaram se.", "Thoda tight rahega.", "Is income ke liye yeh zyada hai."],
    }[L][size]
    text = lead + {
        "en": f" The EMI of **{m(emi)}** on the **{m(e['principal'])}** loan takes about **{share:.0f}%** of **{m(income)}** a month. Up to {pl.COMFORT_SHARE:.0f}%, or **{m(room)}**, is comfortable, counting any EMI you already pay.",
        "hi": f" **{m(e['principal'])}** के लोन की **{m(emi)}** EMI आपकी **{m(income)}** महीने की आय का लगभग **{share:.0f}%** है। {pl.COMFORT_SHARE:.0f}% तक, यानी **{m(room)}**, आराम से चल सकती है; पहले से चल रही EMI भी इसी में गिनें।",
        "hinglish": f" **{m(e['principal'])}** ke loan ki **{m(emi)}** EMI aapki **{m(income)}** mahine ki income ka lagbhag **{share:.0f}%** hai. {pl.COMFORT_SHARE:.0f}% tak, yaani **{m(room)}**, aaram se chal sakti hai; pehle se chal rahi EMI bhi isi mein ginein.",
    }[L]
    if size:
        text += {
            "en": " A longer tenure or a bigger down payment brings the EMI down.",
            "hi": " ज़्यादा अवधि या ज़्यादा डाउन पेमेंट से EMI कम होगी।",
            "hinglish": " Lambi tenure ya zyada down payment se EMI kam hogi.",
        }[L]
    text += "\n\n" + {
        "en": "This is a common planning rule, not AU's rule or an approval: AU also checks your credit history and documents.",
        "hi": "यह योजना का आम तरीका है, AU का नियम या मंज़ूरी नहीं: AU आपकी क्रेडिट हिस्ट्री और दस्तावेज़ भी देखता है।",
        "hinglish": "Yeh planning ka aam tareeka hai, AU ka rule ya approval nahi: AU aapki credit history aur documents bhi dekhta hai.",
    }[L]
    return _answer(text, lang, None, [_card(res)])


def _total(e: dict[str, Any], lang: Lang) -> Answer:
    res = _emi(e["principal"], e["rate"], e["months"])
    s, m, dur = res.summary, ro.inr, tf._format_duration_short(e["months"], lang.value)
    text = {
        "en": f"On the **{m(e['principal'])}** loan at **{e['rate']:.2f}%** for **{dur}**, you would pay **{m(s['total_interest'])}** in interest and **{m(s['total_payable'])}** in all. The EMI is {m(s['emi'])}.",
        "hi": f"**{m(e['principal'])}** के लोन पर **{e['rate']:.2f}%** दर से **{dur}** में कुल **{m(s['total_interest'])}** ब्याज और कुल मिलाकर **{m(s['total_payable'])}** देने होंगे। EMI {m(s['emi'])} है।",
        "hinglish": f"**{m(e['principal'])}** ke loan par **{e['rate']:.2f}%** rate se **{dur}** mein total **{m(s['total_interest'])}** byaj aur kul **{m(s['total_payable'])}** dena padega. EMI {m(s['emi'])} hai.",
    }[lang.value]
    return _answer(text, lang, None, [_card(res)])


async def answer(reader: Any, cfg: dict[str, Any], question: str, search_query: str, sess: dict[str, Any], slots: Any, lang: Lang) -> Answer | None:
    """The answer to one of these questions, or None. Updates the session's own memory of the sum (`loan_ask`)."""
    q = question.strip()
    months_f = tf.parse_tenure_months(_EACH_MONTH.sub(" ", q), "", default=None)
    months = max(1, min(360, round(months_f))) if months_f else None
    pct = tf._PCT.search(q)
    rate = float(pct.group(1)) if pct and 0 < float(pct.group(1)) <= 40 else None
    kind = tf.loan_type_of(q) or tf.loan_type_of(search_query)

    def keep(**ask: Any) -> None:
        sess["loan_ask"], sess["loan_ask_now"] = ask, True

    if income := afford_asked(q):
        keep(kind="afford", income=income)
        return _afford(income, 0.0, lang)
    if (income := income_loan_asked(q)) and not _SPOUSE.search(q) and not _RUNNING.search(q):
        keep(kind="income", income=income, existing=0.0, loan_type=kind or "personal", months=months)
        return None  # the planner answers this one in full
    if (emi := budget_asked(q)) and (a := await _budget(reader, cfg, emi, kind or "personal", months, rate, lang)):
        keep(kind="budget", emi=emi, loan_type=kind or "personal", months=months, rate=rate)
        return a

    last: dict[str, Any] = sess.get("loan_ask") or {}
    short, amount = len(q.split()) <= 14, one_amount(q)
    if not short or len(amount_spans(q)) > 1:
        return None
    if last.get("kind") == "afford" and amount and _EMI.search(q) and _RUNNING.search(q) and not _INCOME.search(q):
        keep(**last)
        return _afford(last["income"], amount, lang)
    named = tf.loan_type_of(q)
    if last.get("kind") == "income" and not _DEPOSIT.search(q) and not _RATE.search(q):
        ask = dict(last)
        if amount and _RUNNING.search(q) and _EMI.search(q):
            ask["existing"] += amount
        elif amount and (_SPOUSE.search(q) or _INCOME.search(q)):
            ask["income"] = ask["income"] + amount if _SPOUSE.search(q) else amount
        elif amount is None and (named or months) and not _OTHER_TOPIC.search(q):
            ask |= {"loan_type": named or last["loan_type"], "months": months or (None if named else last["months"])}
        else:
            return None
        if a := await _from_income(reader, cfg, ask, lang):
            keep(**ask)
            return a
        return None
    if last.get("kind") == "budget" and amount is None and (named or months or rate) and not _OTHER_TOPIC.search(q) and not _RATE.search(q):
        ask = {**last, "loan_type": named or last["loan_type"], "months": months or (None if named else last["months"]), "rate": rate or (None if named else last["rate"])}
        if a := await _budget(reader, cfg, ask["emi"], ask["loan_type"], ask["months"], ask["rate"], lang):
            keep(**ask)
            return a

    emis = [e for e in sess.get("emis") or [] if isinstance(e, dict)]
    if not emis or not sess.get("emi_last") or _OTHER_TOPIC.search(q):
        return None
    if _INCOME.search(q):  # "my salary is ₹80,000, will that do?" after an EMI
        income = amount or one_amount(re.sub(r"(\d+)\s*(?:hazaa?r|hajaa?r|हज़ार|हजार)", lambda m: f"{int(m[1]) * 1000}", q, flags=re.I))
        return _fits(emis[-1], income, lang) if income and _FITS.search(q) and not _LOAN.search(q) else None
    now = emis[-1]
    if rate and not named and not amount and _WHAT_IF.search(q):  # "and if I get 7.99%?": the same loan at that rate
        return await tf.build_emi(cfg, (now["principal"], rate, months or now["months"]), q, lang)
    own_rate = getattr(slots, "loan_rate_pct", None)
    if months and own_rate and not (rate or named or amount):  # "make it 15 years": the rate the customer gave still holds
        return await tf.build_emi(cfg, (now["principal"], own_rate, months), q, lang)
    if amount:  # "what if I pay ₹2 lakh down?": less to borrow, at the same rate and tenure
        if _DOWN.search(q) and 10_000 <= now["principal"] - amount < now["principal"]:
            left = (now["principal"] - amount, months or now["months"], getattr(slots, "loan_type", None) or "loan")
            if rate is None and getattr(slots, "loan_rate_pct", None) is None and (a := await tf.build_emi_from_index([], cfg, left, q, lang, reader=reader)):
                return a
            return await tf.build_emi(cfg, (left[0], rate or now["rate"], left[1]), q, lang)
        return None
    if named or months or rate:
        return None  # another sum: the EMI shortcuts work it out
    if _RATE.search(q) and (_LOW.search(q) or _HIGH.search(q)):
        _, rows = await loan_rates.table(reader, cfg)
        if row := loan_rates.row_for(rows, getattr(slots, "loan_type", None) or "", cfg):
            low = bool(_LOW.search(q))
            a = await tf.build_emi(cfg, (now["principal"], row.low if low else row.high, now["months"]), q, lang)
            cites = jr.Cites()
            n = cites.add(row.sentence, row.chunk)
            a.text += " " + {
                "en": f"{row.low if low else row.high:.2f}% is the {'lowest' if low else 'highest'} rate AU charged on this loan last quarter [{n}]; yours is set when the loan is approved.",
                "hi": f"पिछली तिमाही में AU ने इस लोन पर {'सबसे कम' if low else 'सबसे ज़्यादा'} {row.low if low else row.high:.2f}% ब्याज लिया [{n}]; आपकी दर मंज़ूरी पर तय होगी।",
                "hinglish": f"Pichhli quarter mein AU ne is loan par {'sabse kam' if low else 'sabse zyada'} {row.low if low else row.high:.2f}% charge kiya [{n}]; aapka rate approval par tay hoga.",
            }[lang.value]
            a.citations = cites.items
            return a
        return None
    if (_SAVES.search(q) or (_DIFF.search(q) and _MONEY.search(q))) and len(emis) == 2 and emis[0]["principal"] == now["principal"]:
        return _difference(emis[0], now, lang)
    return _total(now, lang) if _TOTAL.search(q) and not _DIFF.search(q) else None
