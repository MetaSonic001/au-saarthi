"""AU's products shown at their best, from AU's own pages: savings accounts in tiers by the balance to keep, FDs in
tiers by how long the money stays, and "why AU?".

These broad questions ("tell me about savings accounts", "what types of FD?") used to get two loose sentences. Here
each figure is read from the indexed page and cited; a line whose sentence is not on AU's page is left out. Showing is
not pushing (RBI dark-pattern rules): the condition stands next to the benefit, nothing is called best for the
customer, and the related idea stays a labelled suggestion.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag import account_list
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag import savings_overview as so

BASE = "https://www.au.bank.in/personal-banking"
_ABOUT = re.compile(
    r"\b(?:tell me|know|learn|explain|batao|bataiye|bata do|ja+n?ka+ri|details?|info\w*|about|overview|benefits?|features?|advantages?|fayd[ae]|types?|kinds?|options?|range|"
    r"which|kaun\s?\w*|choose|right|suits?|suitable|offers?|offered)\b|बता|जानकारी|फायदे|फ़ायदे|प्रकार|विकल्प|कौन",
    re.I,
)
_SAVINGS = re.compile(r"\bsavings?\s+(?:bank\s+)?(?:a/c|accounts?|khat\w+)|\bbachat\s+khat\w+|बचत\s*खात|सेविंग्स?\s*(?:अकाउंट|खात)", re.I)
_FD = re.compile(r"\b(?:fds?|fixed\s+deposits?)\b|एफडी|फिक्स्ड\s+डिपॉ", re.I)
# A narrower question than "show me the range": answered elsewhere
_NARROW = re.compile(
    r"\b(?:rds?|recurring|loans?|cards?|current|salary|kids?|child\w*|minor|women|ladies|student\w*|senior\w*|kisan|nr[eio]|fcnr|rfc|green|planet|tax\w*|sweep\w*|overdraft|od|"
    r"callable|bulk|digital|platinum|royale|eternity|ivy|aarambh|shakti|vikaas|swadesh|smart|bsbda|zero|documents?|kyc|open\w*|khol\w*|clos\w*|break\w*|withdraw\w*|"
    r"penalt\w*|charges?|fees?|tds|nominee|nominat\w*|transfer\w*|statement|passbook|cheque|lock\w*|limit\w*|safe\w*|insur\w*|difference|differs?|vs|versus|compar\w*|"
    r"between|or|than|mutual|gold|months?|years?|saal|mahin\w*|days?|apply|book\w*|renew\w*|joint|interest|rates?|minimum|balance|calculat\w*|matur\w*)\b"
    r"|ब्याज|दर|दस्तावेज|खोल|तोड़|शुल्क|वरिष्ठ|महिला|टैक्स|साल|महीन|बैलेंस|या\s|लोन",
    re.I,
)
_WHY = re.compile(
    r"\bwhy\b.{0,40}\b(?:au\b|this bank)|\bau\b.{0,30}\b(?:better than|kyu\w*|kyo\w*)\b|\b(?:kyu\w*|kyo\w*)\b.{0,25}\bau\b|"
    r"\bwhat(?:'s| is| makes)\b.{0,20}\b(?:special|good|different|great)\b.{0,20}\bau\b|\bau\b.{0,25}(?:क्यों|खास|ख़ास)|(?:क्यों|खास|ख़ास).{0,20}\bau\b",
    re.I,
)
_WHY_NOT = re.compile(
    r"\b(?:my|mera|meri|charged?|deduct\w*|declin\w*|fail\w*|reject\w*|block\w*|not work\w*|app|loan|card|down|slow|rates?|called|small)\b|मेर", re.I
)
_KEEP = re.compile(r"\b(?:keep|have|maintain|balance|with|rakh\w*|hai|paas)\b|रख|पास|है", re.I)


# What a broad question is made of. Any other word names something ("the AU Diamond Elite Super FD launched last week"),
# and an answer about the whole range would pass over it, or confirm a product AU does not have.
_PLAIN = re.compile(
    r"\b(?:au|bank\w*|small|finance|sfb|saarthi|a|an|the|your|my|me|i|we|you|us|to|of|in|on|at|for|with|by|from|and|all|any|some|more|is|are|am|be|do|does|did|can|could|"
    r"would|should|will|have|has|keep|keeping|got|get|want|need|please|pls|hi|hello|hey|what|whats|how|there|this|that|it|its|about|around|roughly|usually|different|various|"
    r"available|good|best|main|a/c|ac|account|accounts|deposit|deposits|lakhs?|lacs?|crores?|thousand|hazaa?r|rupees?|rs|inr|k|balance|maintain|"
    r"ke|ki|ka|ko|kya|hai|hain|mein|me|mere|mera|meri|mujhe|liye|bare|baare|par|se|aur|sab|sabhi|hota|hote|hoti|chahiye|paas|rakh\w*|karo|kar|do|de|dijiye|sakte|kitne|kitni)\b|[\d.,₹]+",
    re.I,
)


def _names_something(q: str) -> bool:
    rest = q
    for pat in (_SAVINGS, _FD, _ABOUT, _PLAIN):
        rest = pat.sub(" ", rest)
    return bool(re.search(r"[A-Za-z]{2,}", rest))


def asked(question: str) -> tuple[str, float | None] | None:
    """("savings" | "fd" | "why", the balance the customer keeps) for a broad "show me" question."""
    q = question
    if len(q.split()) > 18:
        return None
    if _WHY.search(q) and not _WHY_NOT.search(q) and len(q.split()) <= 12:
        return "why", None
    amount = ro.amount_asked(q)
    savings, fd = bool(_SAVINGS.search(q)), bool(_FD.search(q))
    if savings == fd or not _ABOUT.search(q) or _NARROW.search(q) or _names_something(q):
        return None
    if fd:
        return None if amount else ("fd", None)
    if amount and not _KEEP.search(q):
        return None
    return "savings", amount


# ------------------------------------------------------------------------------------------------------ savings tiers

_RUPEES = re.compile(r"(?:₹|INR|Rs\.?)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)?", re.I)
_LEVELS = ("none", "everyday", "premium")
_PREMIUM = 25_000  # AU's own programmes (Platinum and up) start here; everyday accounts ask for ₹10,000 or less

T: dict[str, dict[str, str]] = {
    "sav_lead": {
        "en": "AU has **{n} savings accounts**, from zero balance to premium, and pays **{lo} p.a.** on small balances, rising to **{hi}** on the part above {at}. {c}",
        "hi": "AU में **{n} बचत खाते** हैं, ज़ीरो बैलेंस से प्रीमियम तक, और छोटे बैलेंस पर **{lo} सालाना** ब्याज मिलता है, जो {at} से ऊपर के हिस्से पर **{hi}** तक जाता है। {c}",
        "hinglish": "AU mein **{n} savings accounts** hain, zero balance se premium tak, aur chhote balance par **{lo} p.a.** byaj milta hai, jo {at} se upar ke hisse par **{hi}** tak jaata hai. {c}",
    },
    "sav_amount": {
        "en": "With about **{amt}**, you meet the stated balance for **{fit} of the {of}** AU savings accounts whose pages give one, and it earns about **{int} a year**. {c}",
        "hi": "लगभग **{amt}** रखने पर आप उन {of} AU बचत खातों में से **{fit}** की बैलेंस शर्त पूरी करते हैं जिनके पेज पर यह लिखी है, और साल में लगभग **{int}** ब्याज मिलता है। {c}",
        "hinglish": "Lagbhag **{amt}** rakhne par aap un {of} AU savings accounts mein se **{fit}** ki balance shart poori karte hain jinke page par yeh likhi hai, aur saal mein lagbhag **{int}** byaj milta hai. {c}",
    },
    "none": {"en": "**No balance to keep ({n}):** {names}", "hi": "**बैलेंस रखना ज़रूरी नहीं ({n}):** {names}", "hinglish": "**Balance rakhna zaroori nahi ({n}):** {names}"},
    "everyday": {"en": "**Everyday, up to {top} ({n}):** {names}", "hi": "**रोज़मर्रा के, {top} तक ({n}):** {names}", "hinglish": "**Everyday, {top} tak ({n}):** {names}"},
    "premium": {"en": "**Premium, from {low} ({n}):** {names}", "hi": "**प्रीमियम, {low} से ({n}):** {names}", "hinglish": "**Premium, {low} se ({n}):** {names}"},
    "more": {"en": " and {k} more", "hi": " और {k} अन्य", "hinglish": " aur {k} aur"},
    "monthly": {"en": "Interest is worked out daily and credited monthly. [{n}]", "hi": "ब्याज रोज़ गिना जाता है और हर महीने जमा होता है। [{n}]", "hinglish": "Byaj roz calculate hota hai aur har mahine credit hota hai. [{n}]"},
    "sav_note": {
        "en": "Some accounts are for certain customers (salary, women, farmers, NRIs) or have conditions; the table has each one's own rule.",
        "hi": "कुछ खाते खास ग्राहकों (वेतनभोगी, महिलाएँ, किसान, NRI) के लिए हैं या उनमें शर्तें हैं; तालिका में हर खाते की अपनी शर्त है।",
        "hinglish": "Kuch accounts khaas customers (salary, women, kisan, NRI) ke liye hain ya unmein shartein hain; table mein har account ki apni shart hai.",
    },
    "fd_lead": {
        "en": "AU FDs pay up to **{r}** p.a., or **{s}** for senior citizens, for {t}. {c} Here is the top rate for each length of time:",
        "hi": "AU की FD पर **{r}** सालाना तक ब्याज मिलता है, और वरिष्ठ नागरिकों को **{s}** तक, {t} के लिए। {c} हर अवधि की सबसे ऊँची दर:",
        "hinglish": "AU ki FD par **{r}** p.a. tak byaj milta hai, aur senior citizens ko **{s}** tak, {t} ke liye. {c} Har avadhi ki sabse oonchi rate:",
    },
    "short": {"en": "Short: up to 1 year", "hi": "छोटी: 1 साल तक", "hinglish": "Short: 1 saal tak"},
    "medium": {"en": "Medium: 1 to 3 years", "hi": "मध्यम: 1 से 3 साल", "hinglish": "Medium: 1 se 3 saal"},
    "long": {"en": "Long: over 3 years", "hi": "लंबी: 3 साल से ज़्यादा", "hinglish": "Long: 3 saal se zyada"},
    "tier_row": {
        "en": "**{tier}:** {r} p.a. (seniors {s}) for {t}. ₹1 lakh grows to about **{m}** in {d}. [{n}]",
        "hi": "**{tier}:** {t} के लिए {r} सालाना (वरिष्ठ {s})। ₹1 लाख {d} में लगभग **{m}** होता है। [{n}]",
        "hinglish": "**{tier}:** {t} ke liye {r} p.a. (seniors {s}). ₹1 lakh {d} mein lagbhag **{m}** banta hai. [{n}]",
    },
    "types": {"en": "**Types of FD:** {x}", "hi": "**FD के प्रकार:** {x}", "hinglish": "**FD ke types:** {x}"},
    "fd_note": {
        "en": "Maturity figures are estimates before TDS at the regular rate. Closing an FD early usually costs a penalty, so pick a length you can leave untouched.",
        "hi": "मैच्योरिटी की रकम सामान्य दर पर, TDS से पहले का अनुमान है। FD समय से पहले बंद करने पर आम तौर पर जुर्माना लगता है, इसलिए उतनी अवधि चुनें जितनी रकम छोड़ सकें।",
        "hinglish": "Maturity ki rakam regular rate par, TDS se pehle ka estimate hai. FD jaldi band karne par aam taur par penalty lagti hai, isliye utni avadhi chunein jitni rakam chhod sakein.",
    },
    "why_lead": {"en": "Here is what AU's own pages show:", "hi": "AU के अपने पेजों के मुताबिक:", "hinglish": "AU ke apne pages ke mutabik:"},
    "why_fd": {
        "en": "**Fixed deposits:** up to **{r}** p.a., or **{s}** for senior citizens, for {t}. {c}",
        "hi": "**फिक्स्ड डिपॉज़िट:** {t} के लिए **{r}** सालाना तक, वरिष्ठ नागरिकों को **{s}** तक। {c}",
        "hinglish": "**Fixed deposits:** {t} ke liye **{r}** p.a. tak, senior citizens ko **{s}** tak. {c}",
    },
    "why_sav": {
        "en": "**Savings:** {lo} p.a. on small balances, up to {hi} on the part above {at}. Of {n} savings accounts, {z} say there is no balance to keep. {c}",
        "hi": "**बचत:** छोटे बैलेंस पर {lo} सालाना, {at} से ऊपर के हिस्से पर {hi} तक। {n} बचत खातों में से {z} में बैलेंस रखना ज़रूरी नहीं। {c}",
        "hinglish": "**Savings:** chhote balance par {lo} p.a., {at} se upar ke hisse par {hi} tak. {n} savings accounts mein se {z} mein balance rakhna zaroori nahi. {c}",
    },
    "why_open": {"en": "**Easy to open:** the digital savings account is paperless, over a video call. [{n}]", "hi": "**खोलना आसान:** डिजिटल बचत खाता वीडियो कॉल पर, बिना कागज़ के खुलता है। [{n}]", "hinglish": "**Kholna aasaan:** digital savings account video call par, bina kaagaz ke khulta hai. [{n}]"},
    "why_safe": {"en": "**Deposit insurance:** DICGC covers up to ₹5 lakh per depositor, per bank, principal and interest together. [{n}]", "hi": "**जमा बीमा:** DICGC हर बैंक में हर जमाकर्ता के मूलधन और ब्याज मिलाकर ₹5 लाख तक का बीमा देता है। [{n}]", "hinglish": "**Deposit insurance:** DICGC har bank mein har depositor ko principal aur byaj milakar ₹5 lakh tak cover karta hai. [{n}]"},
    "why_ask": {
        "en": "Rates can change, and other banks' rates aren't something I can compare. What would you like to look at first: savings, an FD, a loan or a card?",
        "hi": "दरें बदल सकती हैं, और दूसरे बैंकों की दरों से तुलना मैं नहीं कर सकता। पहले क्या देखना चाहेंगे: बचत खाता, FD, लोन या कार्ड?",
        "hinglish": "Rates badal sakti hain, aur doosre banks ki rates se compare main nahi kar sakta. Pehle kya dekhna chahenge: savings, FD, loan ya card?",
    },
}  # fmt: skip


def needed(line: str) -> float | None:
    """Rupees to keep, as an account's page states it: 0 for none, the smallest figure when there are choices."""
    if account_list._NONE.search(line) and not _RUPEES.search(line):
        return 0.0
    out = []
    for m in _RUPEES.finditer(line):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        out.append(v * (100_000 if unit.startswith("la") else 10_000_000 if unit.startswith("cr") else 1))
    return min(out) if out else None


def level(v: float) -> str:
    return "none" if v == 0 else "premium" if v >= _PREMIUM else "everyday"


def _refs(ns: list[int]) -> str:
    return "".join(f"[{n}]" for n in dict.fromkeys(ns))


# An account for one group of customers comes after the ones anybody can open
_FOR_SOME = re.compile(r"\b(?:government|institution|chartered|secretar\w*|salary|kids|kisan|women|senior|nri|programs?)\b", re.I)
_CRORE = 1e7


def _everyday(slabs: list[Any]) -> list[Any]:
    """The slabs a person's own savings fall in. A rate that starts at ₹25 crore is no headline for them."""
    return [s for s in slabs if s.rule == "incremental" and s.lo < _CRORE]


async def _savings(reader: Any, cfg: dict[str, Any], amount: float | None, lang: Lang) -> Answer | None:
    from saarthi.calculators.deposits import calc_savings_interest

    slabs, chunks = await so.discover_slabs_for(reader, cfg)
    found = await account_list.stated(reader, "savings")
    if len(slabs) < 2 or len(found) < 2:
        return None
    L, cites = lang.value, jr.Cites()
    retail = _everyday(slabs)
    if len(retail) < 2:
        return None
    slab_ns = [cites.add(*sc) for s in retail if (sc := so._find_sentence_chunk(chunks, s.sentence_id))]
    for c in cites.items:
        c.effective = slabs[0].effective
    known = [(n, ln, v) for n, ln in found if ln and (v := needed(ln[0].text)) is not None]
    fits = [k for k in known if amount is None or k[2] <= amount]
    lines = []
    for lv in _LEVELS:
        group = sorted((k for k in fits if level(k[2]) == lv), key=lambda k: (k[2], bool(_FOR_SOME.search(k[0]))))
        if not group:
            continue
        named = group[:4]
        names = ", ".join(f"{n} [{cites.add(*ln)}]" for n, ln, _ in named)
        if len(group) > len(named):
            names += T["more"][L].format(k=len(group) - len(named))
        lines.append("- " + T[lv][L].format(n=len(group), names=names, top=ro.inr(group[-1][2]), low=ro.inr(group[0][2])))
    low, high = min(retail, key=lambda s: s.rate), max(retail, key=lambda s: s.rate)
    if amount:
        year = calc_savings_interest(balance=amount, slabs=slabs, category="regular", citation=None).summary["annual_interest"]
        lead = T["sav_amount"][L].format(amt=ro.inr(amount), fit=len(fits), of=len(known), int=ro.inr(year), c=_refs(slab_ns[:4]))
    else:
        lead = T["sav_lead"][L].format(
            n=len(found), lo=f"{low.rate:.2f}%", hi=f"{high.rate:.2f}%", at=ro.inr(high.lo), c=_refs([slab_ns[0], slab_ns[-1]] if slab_ns else [])
        )
    tail = T["sav_note"][L]
    if dm := so._find_daily_monthly(chunks):
        tail = T["monthly"][L].format(n=cites.add(*dm)) + " " + tail
    order = {id(k[1]): k[2] for k in known}
    rows = [
        {"label": n, "cells": [{"text": ln[0].text.strip(" ·•*"), "cite": cites.add(*ln)}], "highlight": False}
        for n, ln in sorted(((n, ln) for n, ln in found if ln), key=lambda x: order.get(id(x[1]), 9e9))
    ]
    head = {"en": ("Account", "Balance to keep", "Savings accounts, lowest balance first"), "hi": ("खाता", "कितना बैलेंस रखना है", "बचत खाते, सबसे कम बैलेंस पहले"), "hinglish": ("Account", "Kitna balance rakhna hai", "Savings accounts, sabse kam balance pehle")}[L]  # fmt: skip
    slab_card = Card(
        type="comparison",
        title={"en": "Interest by balance (p.a.)", "hi": "बैलेंस के अनुसार ब्याज (सालाना)", "hinglish": "Balance ke hisaab se byaj (p.a.)"}[L],
        data={
            "columns": [ro._t("col_rate", L)],
            "first_column": {"en": "Balance", "hi": "बैलेंस", "hinglish": "Balance"}[L],
            "rows": [
                {
                    "label": so._short_slab_label(s),
                    "cells": [{"text": f"{s.rate:.2f}%", "cite": cites.add(*sc) if (sc := so._find_sentence_chunk(chunks, s.sentence_id)) else None}],
                }
                for s in retail
            ],
            "source": {"title": slabs[0].title, "url": slabs[0].url, "effective": rtab.short_date(slabs[0].effective)},
        },
    )
    list_card = Card(
        type="comparison",
        title=head[2],
        data={"columns": [head[1]], "first_column": head[0], "rows": rows, "source": {"title": head[2], "url": f"{BASE}/savings-account", "effective": None}},
    )
    return _answer("\n".join([lead, "", *lines, "", tail]), cites, [slab_card, list_card], lang)


# ----------------------------------------------------------------------------------------------------------- FD tiers

# Kinds of FD: (AU's page, the sentence on it that says what the kind is, its name). Shown only when the sentence is there.
_KINDS: list[tuple[str, re.Pattern[str], dict[str, str]]] = [
    ("fixed-deposits/regular-fixed-deposits", re.compile(r"interest to be paid out every month", re.I),
     {"en": "Regular (interest at maturity or every month)", "hi": "रेगुलर (ब्याज मैच्योरिटी पर या हर महीने)", "hinglish": "Regular (byaj maturity par ya har mahine)"}),
    ("fixed-deposits/5-year-tax-saving-fixed-deposit", re.compile(r"tax saving fixed deposit is a scheme", re.I),
     {"en": "5-year tax saver (section 80C, locked in)", "hi": "5 साल की टैक्स सेवर (धारा 80C, लॉक-इन)", "hinglish": "5-year tax saver (section 80C, lock-in)"}),
    ("au-planet-first-fixed-deposit", re.compile(r"specifically finances environmentally friendly|green deposit.{0,3} means", re.I),
     {"en": "Planet First green FD (funds green projects)", "hi": "Planet First ग्रीन FD (हरित परियोजनाओं के लिए)", "hinglish": "Planet First green FD (green projects ke liye)"}),
    ("fixed-deposits/sweep-in-facility", re.compile(r"\blink\w*\b.{0,60}\bsavings\b", re.I),
     {"en": "Sweep-in (linked to your account)", "hi": "स्वीप-इन (आपके खाते से जुड़ी)", "hinglish": "Sweep-in (aapke account se judi)"}),
    ("au-fcnr", re.compile(r"must be a non\s*-?\s*resident indian", re.I),
     {"en": "FCNR (foreign currency, for NRIs)", "hi": "FCNR (विदेशी मुद्रा, NRI के लिए)", "hinglish": "FCNR (foreign currency, NRIs ke liye)"}),
]  # fmt: skip


async def _sentence(reader: Any, url: str, pat: re.Pattern[str]) -> tuple[Any, Any] | None:
    return next(((s, c) for c in await reader.chunks(url) for s in c.sentences if pat.search(s.text)), None)


def _tiers(t: rtab.RateTable) -> list[tuple[str, jr.RateRow]]:
    groups: dict[str, list[jr.RateRow]] = {"short": [], "medium": [], "long": []}
    for r in t.rows:
        groups["short" if r.band[1] <= 12 else "medium" if r.band[1] <= 36 else "long"].append(r)
    return [(k, max(rs, key=lambda r: (r.rate, -r.band[0]))) for k, rs in groups.items() if rs]


async def _fd(reader: Any, cfg: dict[str, Any], lang: Lang) -> Answer | None:
    tables = await rtab.tables_for(reader, cfg, "fd")
    reg, sen = rtab.pick(tables, "fd", "regular"), rtab.pick(tables, "fd", "senior")
    if not reg or not sen:
        return None
    L, cites = lang.value, jr.Cites()
    top, s_top = reg.highest, sen.highest
    lead = T["fd_lead"][L].format(
        r=top.rate_text, s=s_top.rate_text, t=ro._tenure(top), c=_refs([cites.add(top.sentence, top.chunk), cites.add(s_top.sentence, s_top.chunk)])
    )
    lines = []
    for k, row in _tiers(reg):
        # the whole years or months people actually book: the end of the band, or its start for the 5-to-10-year one
        months = row.band[1] if row.band[1] <= 60 else row.band[0]
        s_row = sen.at(months)
        if not s_row:
            continue
        mat = rtab.maturity(100_000, row.rate, months, reg.compounding(row))
        lines.append(
            "- "
            + T["tier_row"][L].format(
                tier=T[k][L],
                r=row.rate_text,
                s=s_row.rate_text,
                t=ro._tenure(row),
                m=ro.inr(mat),
                d=ro._duration(round(months), L),
                n=cites.add(row.sentence, row.chunk),
            )
        )
    kinds = []
    for path, pat, name in _KINDS:
        if hit := await _sentence(reader, f"{BASE}/term-deposits/{path}", pat):
            kinds.append(f"{name[L]} [{cites.add(*hit)}]")
    body = [lead, "", *lines]
    if len(kinds) >= 2:
        body += ["", T["types"][L].format(x="; ".join(kinds) + ("।" if L == "hi" else "."))]
    body += ["", T["fd_note"][L]]
    cards = [ro.calculator_card("fd", reg, sen, "regular", round(top.band[1]), 100000, L, cites)]
    ro._stamp(cites, tables)
    return _answer("\n".join(body), cites, cards, lang)


# ------------------------------------------------------------------------------------------------------------- why AU

_VIDEO = re.compile(r"paperless.{0,60}video", re.I)
_DICGC = re.compile(r"DICGC up to (?:₹|Rs\.? ?)?5 lakh per depositor per bank, covering principal and interest", re.I)


async def _why(reader: Any, cfg: dict[str, Any], lang: Lang) -> Answer | None:
    L, cites, lines = lang.value, jr.Cites(), []
    tables = await rtab.tables_for(reader, cfg, "fd")
    reg, sen = rtab.pick(tables, "fd", "regular"), rtab.pick(tables, "fd", "senior")
    if reg and sen:
        a, b = reg.highest, sen.highest
        lines.append(
            T["why_fd"][L].format(r=a.rate_text, s=b.rate_text, t=ro._tenure(a), c=_refs([cites.add(a.sentence, a.chunk), cites.add(b.sentence, b.chunk)]))
        )
    slabs, chunks = await so.discover_slabs_for(reader, cfg)
    retail = _everyday(slabs)
    found = await account_list.stated(reader, "savings")
    zero = [ln for _, ln in found if ln and needed(ln[0].text) == 0]
    if len(retail) >= 2 and zero:
        lo, hi = min(retail, key=lambda s: s.rate), max(retail, key=lambda s: s.rate)
        ns = [cites.add(*sc) for s in (lo, hi) if (sc := so._find_sentence_chunk(chunks, s.sentence_id))]
        lines.append(
            T["why_sav"][L].format(lo=f"{lo.rate:.2f}%", hi=f"{hi.rate:.2f}%", at=ro.inr(hi.lo), n=len(found), z=len(zero), c=_refs([*ns, cites.add(*zero[0])]))
        )
    if hit := await _sentence(reader, f"{BASE}/savings-account/digital-savings-account", _VIDEO):
        lines.append(T["why_open"][L].format(n=cites.add(*hit)))
    if hit := await _sentence(reader, "https://www.au.bank.in/blogs/top-5-ways-to-earn-returns-through-savings-account", _DICGC):
        lines.append(T["why_safe"][L].format(n=cites.add(*hit)))
    if len(lines) < 2:
        return None
    ro._stamp(cites, tables)
    return _answer("\n".join([T["why_lead"][L], "", *(f"- {x}" for x in lines), "", T["why_ask"][L]]), cites, [], lang)


def _answer(text: str, cites: jr.Cites, cards: list[Card], lang: Lang) -> Answer:
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=cards, verified=True)


async def build(reader: Any, cfg: dict[str, Any], ask: tuple[str, float | None], lang: Lang) -> Answer | None:
    kind, amount = ask
    ans = await _savings(reader, cfg, amount, lang) if kind == "savings" else await (_fd if kind == "fd" else _why)(reader, cfg, lang)
    if ans:
        ans.followups = [q[lang.value] for q in _NEXT[kind]]
    return ans


_ASK_FD = {"en": "What types of FD does AU offer?", "hi": "FD के प्रकार बताओ", "hinglish": "FD ke types batao"}
_ASK_SAVINGS = {"en": "Tell me about AU savings accounts", "hi": "बचत खाते के बारे में बताओ", "hinglish": "AU savings account ke bare mein batao"}
_ASK_SUM = {
    "en": "How much will ₹1 lakh earn in an FD for 2 years?",
    "hi": "₹1 लाख की FD पर 2 साल में कितना मिलेगा?",
    "hinglish": "₹1 lakh ki FD par 2 saal mein kitna milega?",
}
_ASK_MONTHLY = {
    "en": "I have ₹10 lakh and want monthly income",
    "hi": "मेरे पास ₹10 लाख हैं, हर महीने आय चाहिए",
    "hinglish": "Mere paas ₹10 lakh hain, monthly income chahiye",
}
_NEXT = {"savings": [_ASK_FD, _ASK_SUM], "fd": [_ASK_SUM, _ASK_MONTHLY, _ASK_SAVINGS], "why": [_ASK_SAVINGS, _ASK_FD, _ASK_MONTHLY]}
