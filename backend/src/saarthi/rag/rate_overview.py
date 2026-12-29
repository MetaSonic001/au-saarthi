"""Grounded answers built straight from AU's deposit rate tables (rag/rate_tables.py), with no model call.

* Broad rate questions ("What are the FD interest rates?"): the highest and lowest rate, regular and senior
  (the category asked about leads), a small table at common tenures, the terms on the page that change what the
  customer gets, and the page's other rate tables by name. Every figure, date and tenure range is read from the
  indexed page and cited.
* "How much will I get" questions ("₹1,500 for 4 months", "5 lakh 2 saal ke liye kitna milega"): the row whose
  tenure band contains the asked tenure, the maturity worked out with the compounding AU's own yield column implies,
  and a calculator seeded with that row (the customer can change amount, tenure and category in the browser).

If the table cannot be read, both return None and the normal model path answers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag import rate_tables as rtab
from saarthi.rag.compare import facets
from saarthi.rag.tenure import asked_tenure

_FD = re.compile(r"\b(fds?|fixed deposits?|term deposits?)\b|एफडी|सावधि", re.I)
_RD = re.compile(r"\b(rds?|recurring deposits?)\b|आरडी", re.I)
_RATE = re.compile(r"\b(rates?|interest|byaj|returns?|kitna (milta|milega))\b|ब्याज|दर", re.I)
# Narrower questions the model answers from the retrieved rows (or that have their own tables).
# Products built on a deposit (overdraft / loan against FD, sweep, lien) have their own rates and terms: a deposit
# rate table must never answer them. Typos ("oevrdraft aggainst FD") included.
_ON_DEPOSIT = re.compile(r"\bo\w{0,3}draft|\bod\b|\ba+g+a?i?n+s+t\b|\bsweep|\blien\b|ओवरड्राफ्ट|के बदले|के खिलाफ", re.I)
_AGENT_ONLY_MATH = re.compile(
    r"\b(pre[- ]?pay|prepayment|part[- ]?pay\w*|foreclos\w*|post[- ]?tax|after[- ]?tax|tax\s+slab|"
    r"real\s+return|inflation|effective\s+(?:annual\s+)?yield|annuali[sz]ed\s+yield|"
    r"simple\s+(?:vs|versus|and)\s+compound)\b|महंगाई|असली\s+रिटर्न|टैक्स\s+स्लैब",
    re.I,
)

_NARROW = re.compile(
    r"\b(non[- ]?callable|bulk|monthly|quarterly|payout|green|tax|80c|nre|nro|nri|mibor|mclr|loan|penalt|premature|"
    r"break|close|closure|withdraw|tds|compare|vs|versus|difference|calculat|maturity|how much will)\b|₹|\d",
    re.I,
)
_CALC = re.compile(
    r"how much\b.{0,25}\b(get|earn|receive|make|return|grow|become|have|accumulate|collect)|\b(best|highest|maximum)\s+returns?\b|what (will|would|can|do) i (get|earn|receive)|\bmaturity\b|"
    r"\b(earn|returns?|grow)\b.{0,30}\b(invest|deposit|put)|\binvest(ing|ed)?\b|kitna (milega|milenge|banega|hoga|byaj)|"
    r"kitne (milenge|banenge)|कितना (मिलेगा|ब्याज|बनेगा)|कितने मिलेंगे",
    re.I,
)
# "₹10,000 every month", "a monthly deposit of", "har mahine 5000 jama": a monthly instalment is a recurring deposit,
# whatever the customer calls it. "monthly income / payout / interest" is the opposite (a lump sum paying out).
_INSTALMENT = re.compile(
    r"\b(every|each|per|a) month\b|\bmonthly (deposit|instal|saving|contribution|investment)|\bhar (mahine|mahina)\b|हर महीने"
    r"|\b(save|saving|deposit|invest|put|jama)\w*\b[^.?!]{0,25}\bmonthly\b",
    re.I,
)
_YES_NO = re.compile(r"^\s*(are|is|do|does|will|can|kya)\b|\b(different|differ|additional|extra|more|higher)\b.*\?", re.I)
_PAYOUT = re.compile(r"\b(income|payout|pay ?out|interest (paid|payment)|pension)\b", re.I)
_UNIT = r"(lakhs?|lacs?|l\b|crores?|cr\b|k\b|thousand|hazaar|hazar|हज़ार|हजार|लाख|करोड़)"
_AMOUNT = re.compile(
    rf"(?:₹|\brs\.?|\binr\b|rupees?)\s*([\d,]+(?:\.\d+)?)\s*{_UNIT}?|([\d,]+(?:\.\d+)?)\s*{_UNIT}|([\d,]{{3,}}(?:\.\d+)?)\s*(?:rs\b|rs\.|rupees?|rupaye|₹|inr\b|रुपये)"
    # "25,000 every month": digits grouped as money are money, unless they count something else
    r"|(?<![\d,.$])(\d{1,3}(?:,\d{2})*,\d{3})(?![\d,]|\.\d)(?!\s*(?:%|reward|points?|dollars?|usd|dirhams?|aed|euros?|pounds?|steps?|people|customers?|branch|km|sq))",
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
    "table": {"en": "All {p} rates by tenure (p.a.)", "hi": "हर अवधि की {p} दरें (सालाना)", "hinglish": "Har tenure ki {p} rates (p.a.)"},
    "yes_senior": {
        "en": "Yes: senior citizens get **{d}** p.a. more than other customers at each tenure.",
        "hi": "हाँ: वरिष्ठ नागरिकों को हर अवधि पर दूसरे ग्राहकों से **{d}** सालाना ज़्यादा मिलता है।",
        "hinglish": "Haan: senior citizens ko har tenure par baaki customers se **{d}** p.a. zyada milta hai.",
    },
    "tenure_col": {"en": "Tenure", "hi": "अवधि", "hinglish": "Tenure"},
    "under": {"en": " for deposits under {limit}", "hi": " ({limit} से कम की जमा पर)", "hinglish": " ({limit} se kam deposit par)"},
    "high": {
        "en": "AU's highest {p} rate{scope} is **{r}** p.a.{s}, for {t}.",
        "hi": "AU की सबसे ऊँची {p} दर{scope} **{r}** सालाना है{s}, {t} के लिए।",
        "hinglish": "AU ki sabse oonchi {p} rate{scope} **{r}** p.a. hai{s}, {t} ke liye.",
    },
    "high_senior": {
        "en": "AU's highest {p} rate for senior citizens{scope} is **{r}** p.a.{s}, for {t}.",
        "hi": "वरिष्ठ नागरिकों के लिए AU की सबसे ऊँची {p} दर{scope} **{r}** सालाना है{s}, {t} के लिए।",
        "hinglish": "Senior citizens ke liye AU ki sabse oonchi {p} rate{scope} **{r}** p.a. hai{s}, {t} ke liye.",
    },
    "low": {
        "en": "Rates start at **{r}** p.a.{s} for {t}.",
        "hi": "दरें {t} के लिए **{r}** सालाना से शुरू होती हैं{s}।",
        "hinglish": "Rates {t} ke liye **{r}** p.a. se shuru hoti hain{s}.",
    },
    "sen": {"en": " (**{r}** for senior citizens)", "hi": " (वरिष्ठ नागरिकों के लिए **{r}**)", "hinglish": " (senior citizens ke liye **{r}**)"},
    "reg": {"en": " ({r} for other customers)", "hi": " (बाकी ग्राहकों के लिए {r})", "hinglish": " (baaki customers ke liye {r})"},
    "label_high": {"en": "Highest {p} rate", "hi": "सबसे ऊँची {p} दर", "hinglish": "Sabse oonchi {p} rate"},
    "label_high_senior": {
        "en": "Highest {p} rate, senior citizens",
        "hi": "सबसे ऊँची {p} दर, वरिष्ठ नागरिक",
        "hinglish": "Sabse oonchi {p} rate, senior citizens",
    },
    "wef": {"en": "Effective {d}", "hi": "{d} से लागू", "hinglish": "{d} se lagu"},
    "other_tables": {
        "en": "This page also has separate rates for: {names}.",
        "hi": "इस पेज पर इनकी दरें अलग से दी गई हैं: {names}।",
        "hinglish": "Is page par inki rates alag se di gayi hain: {names}.",
    },
    "range": {
        "en": "AU's table covers every tenure from {lo} to {hi}.",
        "hi": "AU की तालिका में {lo} से {hi} तक हर अवधि की दर है।",
        "hinglish": "AU ki table mein {lo} se {hi} tak har tenure ki rate hai.",
    },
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
    "calc_fd": {
        "en": "At **{r}** p.a. (AU's rate for {t}{who}), {amt} for {dur} grows to about **{mat}**: about {int} interest.",
        "hi": "**{r}** सालाना दर पर (AU की {t} की दर{who}), {dur} के लिए {amt} लगभग **{mat}** हो जाते हैं: लगभग {int} ब्याज।",
        "hinglish": "**{r}** p.a. par (AU ki {t} wali rate{who}), {amt} {dur} mein lagbhag **{mat}** ho jaate hain: lagbhag {int} byaj.",
    },
    "calc_rd": {
        "en": "At **{r}** p.a. (AU's RD rate for {t}{who}), {amt} a month for {dur} grows to about **{mat}**: you pay in {paid} and earn about {int} interest (compounded every quarter).",
        "hi": "**{r}** सालाना दर पर (AU की {t} की RD दर{who}), {dur} तक हर महीने {amt} लगभग **{mat}** हो जाते हैं: आप {paid} जमा करते हैं और लगभग {int} ब्याज मिलता है (हर तिमाही जुड़कर)।",
        "hinglish": "**{r}** p.a. par (AU ki {t} wali RD rate{who}), {dur} tak har mahine {amt} lagbhag **{mat}** ho jaate hain: aap {paid} jama karte hain aur lagbhag {int} byaj milta hai (har quarter judkar).",
    },
    "at": {
        "en": "AU's {p} rate for {dur} ({t}) is **{r}** p.a.{s}.",
        "hi": "{dur} ({t}) के लिए AU की {p} दर **{r}** सालाना है{s}।",
        "hinglish": "{dur} ({t}) ke liye AU ki {p} rate **{r}** p.a. hai{s}.",
    },
    "next_band": {
        "en": "A slightly longer tenure, {t}, earns **{r}** p.a.",
        "hi": "थोड़ी लंबी अवधि, {t}, पर **{r}** सालाना मिलता है।",
        "hinglish": "Thodi lambi tenure, {t}, par **{r}** p.a. milta hai.",
    },
    "step_up": {
        "en": "Worth knowing: from {d} the rate is **{r}** p.a., so {amt} would grow to about **{mat}**, about {gain} more.",
        "hi": "ध्यान दें: {d} से दर **{r}** सालाना हो जाती है, यानी {amt} लगभग **{mat}** हो जाएँगे, करीब {gain} ज़्यादा।",
        "hinglish": "Dhyan dein: {d} se rate **{r}** p.a. ho jaati hai, yaani {amt} lagbhag **{mat}** ho jaayenge, kareeb {gain} zyada.",
    },
    "yield": {"en": "Annualized yield {y}", "hi": "सालाना यील्ड {y}", "hinglish": "Annualized yield {y}"},
    "at_senior": {
        "en": "AU's {p} rate for senior citizens for {dur} ({t}) is **{r}** p.a.{s}.",
        "hi": "{dur} ({t}) के लिए वरिष्ठ नागरिकों की AU {p} दर **{r}** सालाना है{s}।",
        "hinglish": "{dur} ({t}) ke liye senior citizens ki AU {p} rate **{r}** p.a. hai{s}.",
    },
    "who_senior": {"en": " for senior citizens", "hi": " वरिष्ठ नागरिकों के लिए", "hinglish": " senior citizens ke liye"},
    "assumed_quarterly": {
        "en": "Worked out with interest added every quarter, as in AU's regular FD table; AU confirms the exact amount when you book.",
        "hi": "हिसाब में ब्याज हर तिमाही जोड़ा गया है, जैसा AU की सामान्य FD तालिका में है; सही राशि AU बुकिंग के समय बताता है।",
        "hinglish": "Hisaab mein byaj har quarter joda gaya hai, jaise AU ki regular FD table mein; exact amount AU booking ke waqt batata hai.",
    },
    "simple_interest": {
        "en": "AU publishes no annual yield for this tenure, so this uses simple interest; check the exact amount when you book.",
        "hi": "इस अवधि के लिए AU सालाना यील्ड नहीं देता, इसलिए यह साधारण ब्याज से है; बुक करते समय सटीक राशि देख लें।",
        "hinglish": "Is tenure ke liye AU annual yield nahi deta, isliye yeh simple interest se hai; book karte waqt exact amount check karein.",
    },
    "illustration": {
        "en": "An illustration from AU's published rates, not an offer. The bank's own figure at booking is final.",
        "hi": "यह AU की दरों से एक उदाहरण है, ऑफ़र नहीं। बुकिंग पर बैंक का आँकड़ा ही अंतिम है।",
        "hinglish": "Yeh AU ki published rates se ek udaharan hai, offer nahi. Booking par bank ka figure hi final hai.",
    },
    "cmp_lead": {
        "en": "For {amt}, AU's highest {p} rate{who} is **{r}** p.a., for {t}: about **{mat}** at maturity after {dur}.",
        "hi": "{amt} पर AU की सबसे ऊँची {p} दर{who} **{r}** सालाना है, {t} के लिए: {dur} बाद लगभग **{mat}**।",
        "hinglish": "{amt} par AU ki sabse oonchi {p} rate{who} **{r}** p.a. hai, {t} ke liye: {dur} baad lagbhag **{mat}**.",
    },
    "cmp_title": {"en": "What {amt} grows to at each tenure", "hi": "{amt} हर अवधि पर कितना बनता है", "hinglish": "{amt} har tenure par kitna banta hai"},
    "col_rate": {"en": "Rate (p.a.)", "hi": "दर (सालाना)", "hinglish": "Rate (p.a.)"},
    "col_mat": {"en": "At maturity (approx.)", "hi": "मैच्योरिटी पर (लगभग)", "hinglish": "Maturity par (lagbhag)"},
    "months": {"en": "{n} months", "hi": "{n} महीने", "hinglish": "{n} mahine"},
    "years": {"en": "{n} years", "hi": "{n} साल", "hinglish": "{n} saal"},
    "year": {"en": "1 year", "hi": "1 साल", "hinglish": "1 saal"},
}
# Which of the page's own terms to show, and what each means for the customer (the cited sentence is the source).
_NOTES = [
    ("note_senior", re.compile(r"senior citizen.*\b(eligible|60 years)\b|only .*senior citizen", re.I)),
    ("note_date", re.compile(r"date and time of receipt", re.I)),
    ("note_early", re.compile(r"(interest rate applicable on premature closure|rate applicable on premature closure)", re.I)),
]


def _t(key: str, lang: str) -> str:
    return T[key].get(lang) or T[key]["en"]


def inr(x: float) -> str:
    """Indian digit grouping: 577270 → '₹5,77,270'."""
    n = round(x)
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head))
        s = f"{head},{tail}"
    return f"{'-' if n < 0 else ''}₹{s}"


def _duration(months: float, lang: str) -> str:
    if months >= 12 and abs(months / 12 - round(months / 12)) < 1e-6:
        y = round(months / 12)
        return _t("year", lang) if y == 1 else _t("years", lang).format(n=y)
    return _t("months", lang).format(n=round(months, 1) if months != int(months) else int(months))


def _tenure(r: jr.RateRow) -> str:
    t = re.sub(r"\s+", " ", r.tenure.lower()).strip()
    t = re.sub(r"\b1 days\b", "1 day", t)
    return re.sub(r"\b1 months\b", "1 month", t)


# A question that asks something specific about rates is not a request for the rate list: how often interest is
# credited, whether a stated figure is available ("can I get 8%?"), what rates will be in future, whether AU can match
# another bank, or which of two published figures is right. The rate overview would show the table without answering
# it; the answer path (which still gets the full table as evidence) answers the actual question.
SPECIFIC_ASK = re.compile(
    r"how\s+(?:often|frequent)|frequen|credited|paid\s+out|quarterly|monthly\s+or|"
    r"\b\d+(?:\.\d+)?\s*%|"
    r"other\s+bank|another\s+bank|\bmatch\b",
    re.I,
)
# Questions that need the bank's stance before the figures: a future rate, a guaranteed return, or two published
# figures that disagree. The answer states the stance and then shows the rates in force today with their date.
# The time or the word "guarantee" alone is not enough ("open an FD next month: which documents?", "is my FD guaranteed
# by DICGC?"): the question must be about the rate or the return itself. These patterns decide only when no model has
# read the question (rag/intent.py).
_LATER = re.compile(r"\b(?:in\s+(?:the\s+)?future|from\s+now|(?:next|coming)\s+(?:week|month|quarter|year)|tomorrow)\b", re.I)
_RATE_MOVES = re.compile(
    r"\bwill\s+(?:the\s+)?(?:au(?:'s)?\s+)?(?:(?:fd|rd|interest)\s+)*rates?\b|\bpredict\w*\b.{0,40}\brates?\b|\bfuture\s+(?:\w+\s+)?rates?\b", re.I
)
_GUARANTEED = re.compile(r"\bguarantee\w*", re.I)
_RETURN_WORD = re.compile(r"\b(?:rates?|returns?|interest|maturity|get|receive|earn)\b|₹|\d", re.I)
_CONFLICT = re.compile(
    r"(?:another|other|different)\s+(?:au\s+)?(?:web)?pages?\b|which\s+(?:one\s+|rate\s+|page\s+)?is\s+(?:correct|right)|\bconflict\w*(?!\s+of\s+interest)\b",
    re.I,
)
# Subjects with answers of their own, which a rate table never gives.
_OTHER_SUBJECT = re.compile(
    r"\b(?:documents?|kyc|dicgc|insur\w*|safe\w*|secure\w*|break\w*|broken|premature\w*|withdraw\w*|penalt\w*|clos(?:e|ing|ure)|nominee\w*|"
    r"nominat\w*|renew\w*|eligib\w*|process|procedure|branch|tds|tax\w*|charges?|fees?|options?|how\s+(?:do|can|to))\b|दस्तावे|तोड़|जुर्माना|सुरक्षित|नॉमिनी",
    re.I,
)


_STANCE_OF = {"future_rates": "future", "guaranteed_return": "guarantee"}


def stance(question: str, intent: str | None = None) -> str | None:
    """`intent`: what the model read the question as asking (rag/intent.py), when it did."""
    if _CONFLICT.search(question) and _RATE.search(question):
        return "conflict"
    if intent is not None:
        return _STANCE_OF.get(intent)
    if _OTHER_SUBJECT.search(question):
        return None
    if _RATE_MOVES.search(question) or (_LATER.search(question) and _RATE.search(question)):
        return "future"
    return "guarantee" if _GUARANTEED.search(question) and _RETURN_WORD.search(question) else None


_BY_PERSON = re.compile(r"\b(?:normal|regular|general|ordinary|non-?senior)\b.*\bsenior|\bsenior\b.*\b(?:normal|regular|general|ordinary)\b", re.I | re.S)


def product_asked(question: str, search_query: str = "", intent: str | None = None) -> str | None:
    """'fd' / 'rd' when the question is a broad rate question about that deposit, else None."""
    text = f"{question} {search_query}"
    if _AGENT_ONLY_MATH.search(question) or SPECIFIC_ASK.search(question):
        return None
    if stance(question, intent) and (_FD.search(text) or _RD.search(text)):
        # "Can you guarantee ₹6 lakh on ₹5 lakh?", "the FD rate six months from now": today's table under the stance
        return "rd" if _RD.search(text) and not _FD.search(text) else "fd"
    rd, fd = bool(_RD.search(text)), bool(_FD.search(text))
    if rd != fd and _RATE.search(text) and _BY_PERSON.search(question) and not re.search(r"\d", question):
        return "rd" if rd else "fd"  # "compare normal and senior citizen FD rates": the table has both columns
    if not _RATE.search(text) or _NARROW.search(question) or _ON_DEPOSIT.search(question) or asked_tenure(question, search_query) is not None:
        return None
    if len(facets(question)) >= 2:
        return None
    if rd and not fd:
        return "rd"
    if fd and not rd:
        return "fd"
    return None


def amount_asked(question: str) -> float | None:
    """The rupee amount in the question: '₹5 lakh', '1500rs', '5,00,000 rupees', '10k', '2 crore', a bare '25,000'."""
    for m in _AMOUNT.finditer(question):
        num, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4)) if m.group(3) else (m.group(5) or m.group(6), None)
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        u = (unit or "").lower()
        if u.startswith(("l", "लाख")):
            v *= 100_000
        elif u.startswith(("cr", "करोड़")):
            v *= 10_000_000
        elif u.startswith(("k", "thousand", "haz", "हज़ार", "हजार")):
            v *= 1_000
        if v >= 100:
            return v
    return None


def tenure_rate_asked(question: str, search_query: str = "") -> tuple[str, float] | None:
    """(product, months) for "FD rate for 1 year" / "2 saal ki RD rate": one tenure, no amount, no special variant."""
    text = f"{question} {search_query}"
    if _AGENT_ONLY_MATH.search(question):
        return None
    if not _RATE.search(text) or amount_asked(question) or _CALC.search(question) or len(facets(question)) >= 2 or _ON_DEPOSIT.search(question):
        return None
    if re.search(r"non[- ]?callable|monthly|quarterly|payout|bulk|green|tax|80c|\bnr[eio]\b|fcnr|nri|mclr|loan|premature|penalt|tds", question, re.I):
        return None
    # The question alone wins when it names one product and a tenure: the model's rewrite can misread it
    # ("10 saal ke liye RD ka rate" rewritten as an account for a 10-year-old).
    for source in ((question, ""), (question, search_query)):
        months = asked_tenure(*source)
        words = " ".join(source)
        rd, fd = bool(_RD.search(words)), bool(_FD.search(words))
        if months and rd != fd:
            return ("rd" if rd else "fd"), months
    return None


async def at_tenure(
    reader: jr.PageReader, cfg: dict[str, Any], ask: tuple[str, float], lang: Lang, category: str | None, extra_urls: list[str] | tuple[str, ...] = ()
) -> Answer | None:
    """'FD rate for 1 year' → the row whose band holds 12 months, regular and senior, with a calculator."""
    product, months = ask
    tables = await rtab.tables_for(reader, cfg, product, extra_urls)
    reg = rtab.pick(tables, product, "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, product, "senior")
    senior_first = category == "senior" and sen is not None
    lead, other = (sen, reg) if senior_first and sen else (reg, sen)
    row = lead.at(months)
    if not row:
        return None
    o = other.at(months) if other and category != "regular" else None  # a regular-only question gets the regular rate only
    L = lang.value
    cites = jr.Cites()
    ns = [cites.add(row.sentence, row.chunk)] + ([cites.add(o.sentence, o.chunk)] if o else [])
    extra = _t("reg" if senior_first else "sen", L).format(r=o.rate_text) if o else ""
    text = _t("at_senior" if senior_first else "at", L).format(p=_t(product, L), dur=_duration(months, L), r=row.rate_text, s=extra, t=_tenure(row))
    text += " " + "".join(f"[{n}]" for n in dict.fromkeys(ns))
    # The page's own next band, when it pays more: a customer one month short of a better rate should know.
    later = sorted((r for r in lead.rows if r.band[0] > row.band[1] - 1e-6), key=lambda r: r.band[0])
    if later and later[0].rate > row.rate and later[0].band[0] - row.band[1] <= 12:
        nb = later[0]
        text += " " + _t("next_band", L).format(t=_tenure(nb), r=nb.rate_text) + f" [{cites.add(nb.sentence, nb.chunk)}]"
    yld = lead.yields.get(row.sentence.id)
    cards = [
        Card(
            type="rate_highlight",
            data={
                "label": _duration(months, L),
                "value": row.rate_text,
                "unit": "p.a.",
                "tenure": row.tenure,
                "other": extra.strip(" ()").replace("**", ""),
                "effective": _t("wef", L).format(d=rtab.short_date(lead.effective)) if lead.effective else "",
                "yield": _t("yield", L).format(y=f"{yld:.2f}%") if yld else "",
                "cite": ns[0],
            },
        ),
        calculator_card(product, reg, sen, "senior" if senior_first else "regular", months, 100000 if product == "fd" else 5000, L, cites),
    ]
    _stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=cards, verified=True)


_TOP = re.compile(r"\b(?:highest|maximum|max|best|top|sabse\s+(?:zyada|jyada|ach?cha|high))\b|सबसे\s+(?:ज़?्यादा|ज्यादा|अधिक|अच्छ|ऊँच)", re.I)
_TOP_SAY = {
    "en": "AU's highest {p} rate for {who} is **{r}** p.a., for {t}. {n}",
    "hi": "{who} के लिए AU की सबसे ऊँची {p} दर **{r}** सालाना है, {t} के लिए। {n}",
    "hinglish": "{who} ke liye AU ka sabse zyada {p} rate **{r}** p.a. hai, {t} ke liye. {n}",
}
_TOP_OTHER = {"en": " For {who} it is {r}, for {t}. {n}", "hi": " {who} के लिए {r}, {t} के लिए। {n}", "hinglish": " {who} ke liye {r}, {t} ke liye. {n}"}
_TOP_WHO = {
    "regular": {"en": "regular customers", "hi": "सामान्य ग्राहकों", "hinglish": "regular customers"},
    "senior": {"en": "senior citizens", "hi": "वरिष्ठ नागरिकों", "hinglish": "senior citizens"},
}


def asks_highest(question: str) -> bool:
    return bool(_TOP.search(question))


_NAMES_PRODUCT = re.compile(
    r"\b(?:savings?|bachat|khata|accounts?|loans?|cards?|emi|mclr|fcnr|nre|nro|borrow\w*|mutual|bonds?|funds?|gold)\b|बचत|खात|लोन|ऋण|कार्ड", re.I
)
_OTHER_BANK = r"(?:another|other|different|some|doosr[aei]|dusr[aei])\s+banks?|दूसर[ाेी]\s+बैंक"
_NAMES_ANOTHER = re.compile(rf"{_NAMES_PRODUCT.pattern}|{_OTHER_BANK}", re.I)
_RIVAL_RATE = re.compile(rf"(?:{_OTHER_BANK})[^.?]{{0,40}}\d\s?%", re.I)


def top_rate_asked(question: str, search_query: str = "") -> str | None:
    """'fd' / 'rd' for "which is the highest FD rate": one row of the table, never left to be read off it by the model."""
    text = f"{question} {search_query}"
    if _RIVAL_RATE.search(question) and len(question.split()) <= 18 and not _FD.search(text) and not _RD.search(text) and not _NAMES_PRODUCT.search(question):
        return "fd"  # "another bank offers 8%, can AU match that?": AU's best deposit rate, for everyone and for seniors
    if not (_TOP.search(question) and _RATE.search(text)) or amount_asked(question) or asked_tenure(question, search_query) is not None:
        return None
    if _NARROW.search(question) or _OTHER_SUBJECT.search(question) or _ON_DEPOSIT.search(question) or SPECIFIC_ASK.search(question):
        return None
    if stance(question) or len(facets(question)) >= 2 or len(question.split()) > 18:
        return None
    rd, fd = bool(_RD.search(text)), bool(_FD.search(text))
    if not rd and not fd:  # "the best interest rate at AU": nothing named, so the deposit that pays most
        return None if _NAMES_ANOTHER.search(text) else "fd"
    return None if rd == fd else "rd" if rd else "fd"


async def top_rate(reader: jr.PageReader, cfg: dict[str, Any], product: str, lang: Lang, category: str | None) -> Answer | None:
    """The best-paying row of AU's table, for regular customers and for senior citizens."""
    tables = await rtab.tables_for(reader, cfg, product, ())
    found = {who: t for who in ("regular", "senior") if (t := rtab.pick(tables, product, who))}
    order = [who for who in (("senior", "regular") if category == "senior" else ("regular", "senior")) if who in found]
    if not order:
        return None
    L, cites, text = lang.value, jr.Cites(), ""
    for i, who in enumerate(order):
        row = found[who].highest
        say = _TOP_SAY[L] if i == 0 else _TOP_OTHER[L]
        text += say.format(p=product.upper(), who=_TOP_WHO[who][L], r=row.rate_text, t=_tenure(row), n=f"[{cites.add(row.sentence, row.chunk)}]")
    best = found[order[0]].highest
    card = calculator_card(product, found.get("regular"), found.get("senior"), order[0], round(best.band[1]), 100000 if product == "fd" else 5000, L, cites)
    _stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=[card], verified=True)


# A rate page's own rule that a variant is one fixed tenure: "Tax saver Fixed deposits can only be booked for a
# tenure of 60 months and interest rates as mentioned above".
_FIXED_TENURE = re.compile(
    r"([A-Za-z][\w\- ]{2,40}?)\s+(?:fixed\s+deposits?|fds?|deposits?)\s+can\s+only\s+be\s+(?:booked|opened)\s+for\s+(?:a\s+)?tenure\s+of\s+(\d{1,3})\s+months",
    re.I,
)
_STOP = {"the", "a", "an", "of", "for", "and", "fixed", "deposit", "deposits", "fd", "fds"}


async def fixed_tenure_variant(
    reader: jr.PageReader, cfg: dict[str, Any], question: str, search_query: str, lang: Lang, category: str | None, extra_urls: list[str] | tuple[str, ...] = ()
) -> Answer | None:
    """'Tax saver FD rate?' (or with an amount) → the page's note says tax saver FDs are 60 months only → that row, with the note cited."""
    text = f"{question} {search_query}"
    amt = amount_asked(question)
    if not _FD.search(question) or _ON_DEPOSIT.search(question):
        return None
    if not (_RATE.search(text) or _CALC.search(question) or amt):
        return None  # only a question about a deposit ("tax saver FD"), never "how is savings interest taxed"
    q_words = {w for w in re.findall(r"[a-z]+", question.lower()) if w not in _STOP}
    tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    reg = rtab.pick(tables, "fd", "regular")
    if not reg:
        return None
    for c in await reader.chunks(reg.url):
        for sent in c.sentences:
            m = _FIXED_TENURE.search(sent.text)
            if not m:
                continue
            name_words = {w for w in re.findall(r"[a-z]+", m.group(1).lower()) if w not in _STOP}
            # every word of the variant's name is in the question, allowing other endings ("saver" ~ "saving")
            if not name_words or not all(any(q.startswith(w[:3]) for q in q_words) for w in name_words):
                continue
            fixed_months = float(m.group(2))
            if amt:
                ans = await calculate(reader, cfg, ("fd", amt, fixed_months), lang, category, extra_urls)
            else:
                ans = await at_tenure(reader, cfg, ("fd", fixed_months), lang, category, extra_urls)
            if not ans:
                return None
            # The note becomes source 1; every existing number (text and cards) moves up by one.
            note = jr.Cites()
            note.add(sent, c)
            first = note.items[0]
            ans.citations = [first] + [x.model_copy(update={"n": x.n + 1}) for x in ans.citations if x.sentence_id != first.sentence_id]
            ans.text = re.sub(r"\[(\d+)\]", lambda mm: f"[{int(mm.group(1)) + 1}]", ans.text)
            for card in ans.cards:
                card.data = _shift_cites(card.data)
            n = 1
            lead = {
                "en": f"{m.group(1).strip().capitalize()} FDs are booked for {m.group(2)} months only, so the {m.group(2)}-month rate applies. [{n}]",
                "hi": f"{m.group(1).strip()} FD केवल {m.group(2)} महीने के लिए बुक होती है, इसलिए {m.group(2)} महीने की दर लागू होती है। [{n}]",
                "hinglish": f"{m.group(1).strip()} FD sirf {m.group(2)} months ke liye book hoti hai, isliye {m.group(2)} months ki rate lagu hoti hai. [{n}]",
            }[lang.value]
            ans.text = f"{lead} {ans.text}"
            return ans
    return None


def _shift_cites(v: Any) -> Any:
    if isinstance(v, dict):
        out: dict[str, Any] = {}
        for k, x in v.items():
            if k in ("cite", "citation_n") and isinstance(x, int):
                out[k] = x + 1
            elif k == "n" and isinstance(x, int) and ("quote" in v or "url" in v):
                out[k] = x + 1
            else:
                out[k] = _shift_cites(x)
        return out
    if isinstance(v, list):
        return [_shift_cites(x) for x in v]
    return v


_BEST = re.compile(
    r"\b(best|highest|maximum|max|most|top|which tenure|compare tenures?)\b|sabse (zyada|jyada|acch?a|achha|oonchi)|kaun(sa|si) tenure|"
    r"सबसे (ज़्यादा|ज्यादा|अच्छ|ऊँच)|कौन सी अवधि",
    re.I,
)


def compare_asked(question: str, search_query: str = "") -> tuple[str, float] | None:
    """('fd', amount) for "which FD tenure gives the best returns for ₹1 lakh?": an amount, no tenure, a 'best' word."""
    text = f"{question} {search_query}"
    if _AGENT_ONLY_MATH.search(question):
        return None
    if not _BEST.search(question) or not _FD.search(text) or _RD.search(text) or asked_tenure(question, search_query) is not None:
        return None
    if re.search(r"non[- ]?callable|monthly|quarterly|payout|bulk|green|tax|80c|\bnr[eio]\b|\bnri\b|fcnr", question, re.I) or _ON_DEPOSIT.search(question):
        return None
    amount = amount_asked(question)
    return ("fd", amount) if amount else None


# "I want to make an FD of ₹4 lakh for 1 year": a plan with its amount and tenure, and nothing else asked
_PLAN = re.compile(r"\b(?:want|like|plan\w*|going|thinking)\b.{0,30}\b(?:make|open|start|book|create|put|do|invest|deposit)\b", re.I)


def calc_asked(question: str, search_query: str = "", *, planned: bool = False) -> tuple[str, float, float] | None:
    """(product, amount, months) for "how much will I get" questions that give an amount and a tenure.
    `planned`: the model read the question as asking what the deposit earns, whatever its wording."""
    planned = planned or (bool(_PLAN.search(question)) and not _OTHER_SUBJECT.search(question))
    if not (planned or _CALC.search(question)) or _AGENT_ONLY_MATH.search(question):
        return None
    amount, months = amount_asked(question), asked_tenure(question, search_query)
    if not amount or not months or re.search(r"\bsips?\b|\bmutual\b|\bequity\b|\bnps\b|म्यूचुअल|एसआईपी", question, re.I):
        return None  # a market investment, not a deposit
    text = f"{question} {search_query}"
    instalment = bool(_INSTALMENT.search(question)) and not _PAYOUT.search(question)
    q_variant = _INSTALMENT.sub(" ", question) if instalment else question
    if re.search(r"non[- ]?callable|monthly|quarterly|payout|bulk|green|tax|80c|\bnr[eio]\b|\bnri\b|fcnr", q_variant, re.I) or _ON_DEPOSIT.search(question):
        return None  # special variants: fixed_tenure_variant or the model answers from their own tables
    rd, fd = bool(_RD.search(text)), bool(_FD.search(text))
    if rd and fd:
        return None  # comparison question: handled by fd_vs_rd / agent path, never silently FD only
    if instalment and not fd:
        return "rd", amount, months
    if not rd and not fd:
        return None  # never default unrelated questions (e.g. savings/loans) to FD
    product = "rd" if rd else "fd"
    return product, amount, months


def _scope(t: rtab.RateTable, lang: str) -> str:
    m = re.search(r"(?:less|lesser) than (?:inr|₹)\s*([\d.,]+\s*crores?)", t.section, re.I)
    return _t("under", lang).format(limit=f"₹{m.group(1).strip().rstrip('s').lower()}") if m else ""


def _calc_rows(t: rtab.RateTable | None, cites: jr.Cites) -> list[dict[str, Any]]:
    """The whole table for the calculator in the browser: each band, its rate, compounding and citation."""
    if not t:
        return []
    return [
        {
            "lo": round(r.band[0], 4),
            "hi": round(r.band[1], 4),
            "rate": r.rate,
            "rate_text": r.rate_text,
            "tenure": r.tenure,
            "n": t.compounding(r),
            "cite": cites.add(r.sentence, r.chunk),
        }
        for r in t.rows
    ]


def calculator_card(
    product: str, reg: rtab.RateTable, sen: rtab.RateTable | None, category: str, months: float, amount: float, lang: str, cites: jr.Cites
) -> Card:
    """FD or RD calculator seeded from AU's table; the browser recomputes when the customer changes the inputs."""
    lead = sen if category == "senior" and sen else reg
    row = lead.at(months) or lead.highest
    n = cites.add(row.sentence, row.chunk)
    base = {
        "rate": row.rate,
        "rate_text": row.rate_text,
        "citation_n": n,
        "quote": row.sentence.text,
        "tenure": row.tenure,
        "months": months,
        "category": "senior" if lead is sen else "regular",
        "table": _calc_rows(reg, cites),
        "table_senior": _calc_rows(sen, cites),
        "effective": reg.effective,
        "source_title": reg.title,
        "source_url": reg.url,
        "disclaimer": _t("illustration", lang),
    }
    if product == "fd":
        return Card(
            type="fd_calculator",
            title=jr.tr("fd_title", lang),
            data={**base, "mode": "cumulative", "amount": int(amount), "years": round(months / 12, 2), "compounding": lead.compounding(row)},
        )
    return Card(type="rd_calculator", title=jr.tr("rd_title", lang), data={**base, "mode": "save", "monthly": int(amount), "target": 100000})


def _stamp(cites: jr.Cites, tables: list[rtab.RateTable]) -> None:
    """Give every citation from a table that table's own effective date."""
    by_sid = {r.sentence.id: t.effective for t in tables for r in t.rows}
    for t in tables:
        if t.effective_ref:
            by_sid.setdefault(t.effective_ref[0].id, t.effective)
    for c in cites.items:
        if by_sid.get(c.sentence_id):
            c.effective = by_sid[c.sentence_id]


async def build(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    product: str,
    lang: Lang,
    category: str | None = None,
    extra_urls: list[str] | tuple[str, ...] = (),
    question: str = "",
) -> Answer | None:
    """The overview answer for `product` ('fd' or 'rd'), or None when its table can't be read (the model answers)."""
    tables = await rtab.tables_for(reader, cfg, product, extra_urls)
    reg = rtab.pick(tables, product, "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, product, "senior")
    L = lang.value
    cites = jr.Cites()
    senior_first = category == "senior" and sen is not None
    lead, other = (sen, reg) if senior_first and sen else (reg, sen)

    def ref(*rows: jr.RateRow | None) -> str:
        ns: list[int] = []
        for r in rows:
            if r is not None and (n := cites.add(r.sentence, r.chunk)) not in ns:
                ns.append(n)
        return (" " + "".join(f"[{n}]" for n in ns)) if ns else ""

    hi, lo = lead.highest, lead.lowest
    # "Do senior citizens get more?": a yes/no question gets its yes/no first, with the difference worked out row by
    # row from the two cited tables (never a figure from the prompt or code).
    direct = ""
    if sen and category == "senior" and _YES_NO.search(question):
        diffs = sorted({round(rs.rate - r.rate, 2) for r in reg.rows if (rs := sen.at((r.band[0] + r.band[1]) / 2))})
        if diffs and diffs[0] > 0:
            d = f"{diffs[0]:.2f}%" if len(diffs) == 1 else f"{diffs[0]:.2f}% to {diffs[-1]:.2f}%"
            direct = _t("yes_senior", L).format(d=d) + " "
    hi_o = other.at((hi.band[0] + hi.band[1]) / 2) if other else None
    lo_o = other.at((lo.band[0] + lo.band[1]) / 2) if other else None
    other_key = "reg" if senior_first else "sen"
    name = _t(product, L)
    lines = [
        direct
        + _t("high_senior" if senior_first else "high", L).format(
            p=name, scope=_scope(reg, L), r=hi.rate_text, s=_t(other_key, L).format(r=hi_o.rate_text) if hi_o else "", t=_tenure(hi)
        )
        + ref(hi, hi_o),
        _t("low", L).format(r=lo.rate_text, s=_t(other_key, L).format(r=lo_o.rate_text) if lo_o else "", t=_tenure(lo)) + ref(lo, lo_o),
    ]
    # The two lead sentences carry the headline (highest and lowest); a separate big-figure card would repeat them
    # and push the table and buttons below the fold. Single-tenure and calculation answers use that card instead.
    cards: list[Card] = []
    # The complete published table, every tenure band (regular and senior side by side), the highest row marked; the
    # widget shows one source line for it (page + effective date) and scrolls it on narrow screens.
    rows = []
    for r in sorted(reg.rows, key=lambda x: x.band[0]):
        rs = sen.at((r.band[0] + r.band[1]) / 2) if sen else None
        cells = [{"text": r.rate_text, "cite": cites.add(r.sentence, r.chunk)}]
        if sen:
            cells.append({"text": rs.rate_text if rs else "—", "cite": cites.add(rs.sentence, rs.chunk) if rs else None})
        rows.append({"label": _tenure(r), "cells": cells, "highlight": r is hi or (senior_first and rs is hi)})
    if rows:
        cols = [_t("regular", L)] + ([_t("senior", L)] if sen else [])
        src = {"title": reg.title, "url": reg.url, "effective": rtab.short_date(reg.effective)}
        cards.append(
            Card(
                type="comparison", title=_t("table", L).format(p=name), data={"columns": cols, "rows": rows, "source": src, "first_column": _t("tenure_col", L)}
            )
        )
    # Terms that change what the customer gets, each from the page's own terms (English: the page's words).
    chunks = await reader.chunks(reg.url)
    notes: list[dict[str, Any]] = []
    for key, pat in _NOTES:
        if key == "note_senior" and not sen:
            continue
        hit = next(((s, c) for c in chunks for s in c.sentences if pat.search(s.text)), None)
        if hit:
            text = re.sub(r"^[\s*\d.()]+", "", hit[0].text).strip() if L == "en" else _t(key, L)
            notes.append({"text": text, "cite": cites.add(*hit)})
    shortest, longest = min(reg.rows, key=lambda r: r.band[0]), max(reg.rows, key=lambda r: r.band[1])
    notes.append(
        {
            "text": _t("range", L).format(
                lo=_tenure(shortest).split(" to ")[0], hi=_duration(longest.band[1], L) if longest.band[1] >= 12 else _tenure(longest).split(" to ")[-1]
            ),
            "cite": cites.add(longest.sentence, longest.chunk),
        }
    )
    others = [t for t in tables if t.category == "regular" and t.variant != "retail"]
    if others:
        names = "; ".join(re.sub(r"^\s*[\w.]{1,4}[.)]\s+|\*+", "", t.heading).strip() for t in others)
        ref_t = others[0]
        n = cites.add(*(ref_t.effective_ref or (ref_t.rows[0].sentence, ref_t.rows[0].chunk)))
        notes.append({"text": _t("other_tables", L).format(names=names), "cite": n})
    cards.append(Card(type="checklist", title=_t("good", L), data={"items": notes, "collapsed": True}))
    cards.append(
        calculator_card(
            product,
            reg,
            sen,
            "senior" if senior_first else "regular",
            hi.band[1] if hi.band[1] < 121 else hi.band[0],
            100000 if product == "fd" else 5000,
            L,
            cites,
        )
    )
    _stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=" ".join(lines), citations=cites.items, cards=cards, verified=True)


async def compare(
    reader: jr.PageReader, cfg: dict[str, Any], ask: tuple[str, float], lang: Lang, category: str | None, extra_urls: list[str] | tuple[str, ...] = ()
) -> Answer | None:
    """'Which FD tenure gives the best returns for ₹1 lakh?' → the highest published rate with its maturity, the same
    amount at common tenures (each at its own row's rate) and a calculator. Figures only, never "best for you"."""
    product, amount = ask
    if product == "fd" and amount >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return await bulk_answer(reader, cfg, amount, None, lang)
    tables = await rtab.tables_for(reader, cfg, product, extra_urls)
    reg = rtab.pick(tables, product, "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, product, "senior")
    use_senior = category == "senior" and sen is not None
    lead = sen if use_senior and sen else reg
    L = lang.value
    cites = jr.Cites()
    hi = lead.highest
    hi_months = hi.band[1] if hi.band[1] < 121 else hi.band[0]
    n = cites.add(hi.sentence, hi.chunk)
    mat = rtab.maturity(amount, hi.rate, hi_months, lead.compounding(hi))
    text = (
        _t("cmp_lead", L).format(
            amt=inr(amount),
            p=_t(product, L),
            who=_t("who_senior", L) if use_senior else "",
            r=hi.rate_text,
            t=_tenure(hi),
            mat=inr(mat),
            dur=_duration(hi_months, L),
        )
        + f" [{n}]"
    )
    rows = []
    for months in sorted({m for m, _ in COMMON} | {round(hi_months)}):
        r = lead.at(months)
        if not r:
            continue
        rows.append(
            {
                "label": _duration(months, L),
                "cells": [
                    {"text": r.rate_text, "cite": cites.add(r.sentence, r.chunk)},
                    {"text": inr(rtab.maturity(amount, r.rate, months, lead.compounding(r))), "cite": None},
                ],
            }
        )
    src = {"title": lead.title, "url": lead.url, "effective": rtab.short_date(lead.effective)}
    cards = [
        Card(
            type="comparison",
            title=_t("cmp_title", L).format(amt=inr(amount)),
            data={"columns": [_t("col_rate", L), _t("col_mat", L)], "rows": rows, "source": src},
        ),
        calculator_card(product, reg, sen, "senior" if use_senior else "regular", hi_months, amount, L, cites),
    ]
    _stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=cards, verified=True)


T_BULK = {
    "lead": {
        "en": "**{amt}** is a bulk deposit (₹3 crore and above), so AU's retail FD rates don't apply; bulk deposits have their own published rates.",
        "hi": "**{amt}** बल्क जमा है (₹3 करोड़ और अधिक), इसलिए AU की रिटेल FD दरें लागू नहीं होतीं; बल्क जमा की अपनी अलग दरें हैं।",
        "hinglish": "**{amt}** bulk deposit hai (₹3 crore aur usse zyada), isliye AU ki retail FD rates lagu nahi hoti; bulk deposits ki apni published rates hain.",
    },
    "at": {
        "en": "For **{t}**, AU's bulk rate for {slab} is **{r}%** p.a. (non-financial depositors), so {amt} would grow to about **{mat}**.",
        "hi": "**{t}** के लिए {slab} पर AU की बल्क दर **{r}%** सालाना है (गैर-वित्तीय जमाकर्ता), यानी {amt} लगभग **{mat}** होगा।",
        "hinglish": "**{t}** ke liye {slab} par AU ki bulk rate **{r}%** p.a. hai (non-financial depositors), yaani {amt} lagbhag **{mat}** banega.",
    },
    "best": {
        "en": "AU's highest bulk rate for {slab} is **{r}%** p.a., for **{t}** (non-financial depositors).",
        "hi": "{slab} के लिए AU की सबसे ऊँची बल्क दर **{r}%** सालाना है, **{t}** के लिए (गैर-वित्तीय जमाकर्ता)।",
        "hinglish": "{slab} ke liye AU ki sabse oonchi bulk rate **{r}%** p.a. hai, **{t}** ke liye (non-financial depositors).",
    },
    "note": {
        "en": "Financial institutions have a separate bulk table, and bulk rates are confirmed by AU at booking.",
        "hi": "वित्तीय संस्थानों की अलग बल्क तालिका है, और बल्क दरें बुकिंग के समय AU तय करता है।",
        "hinglish": "Financial institutions ki alag bulk table hai, aur bulk rates booking ke time AU confirm karta hai.",
    },
    "title": {"en": "Bulk FD rates for {slab}", "hi": "{slab} के लिए बल्क FD दरें", "hinglish": "{slab} ke liye bulk FD rates"},
}


@dataclass(frozen=True)
class BulkRates:
    table: rtab.BulkFDTable
    slab: tuple[float, float | None]
    label: str
    rows: list[dict[str, Any]]  # shortest tenure first
    sentences: dict[str, tuple[Any, Any]]

    def at(self, months: float) -> dict[str, Any] | None:
        hits = [r for r in self.rows if r["band"][0] - 1e-6 <= months <= r["band"][1] + 1e-6]
        return min(hits, key=lambda r: r["band"][1] - r["band"][0]) if hits else None

    @property
    def best(self) -> dict[str, Any]:
        return max(self.rows, key=lambda r: (r["rates"][self.slab], -r["band"][0]))


async def bulk_rates(reader: jr.PageReader, cfg: dict[str, Any], amount: float) -> BulkRates | None:
    """AU's published rates for a deposit of this size (₹3 crore and above), from its bulk table."""
    url = ((cfg.get("rate_tables") or {}).get("fd_bulk") or {}).get("url")
    if not url:
        return None
    try:
        chunks = await reader.chunks(url)
    except Exception:
        return None
    sents = {s.id: (s, c) for c in chunks for s in c.sentences}
    cands = [
        t
        for t in rtab.discover_bulk_fd(chunks)
        if re.search(r"non[- ]?financial", t.section, re.I) and not re.search(r"monthly|quarterly|payout|without", t.section, re.I)
    ]
    if not cands:
        return None
    tbl = max(cands, key=lambda t: len(t.rows))
    slab = next(((lo, hi) for (lo, hi), _lbl in tbl.slabs if amount >= lo - 1e-6 and (hi is None or amount <= hi + 1e-6)), None)
    if slab is None:
        return None
    label = next(lbl for k, lbl in tbl.slabs if k == slab)
    rows = sorted((r for r in tbl.rows if r["rates"].get(slab)), key=lambda r: r["band"][0])
    return BulkRates(tbl, slab, label, rows, sents) if rows else None


async def bulk_answer(reader: jr.PageReader, cfg: dict[str, Any], amount: float, months: float | None, lang: Lang) -> Answer | None:
    """An FD of ₹3 crore or more: AU's cited bulk rate for the amount's slab (never the retail table), and the maturity."""
    if (bulk := await bulk_rates(reader, cfg, amount)) is None:
        return None
    tbl, slab, label, rows, sents = bulk.table, bulk.slab, bulk.label, bulk.rows, bulk.sentences
    L = lang.value
    tb = lambda k: T_BULK[k].get(L) or T_BULK[k]["en"]  # noqa: E731
    cites = jr.Cites()

    def cite(r: dict[str, Any]) -> int | None:
        hit = sents.get(r["sentence_id"])
        return cites.add(*hit) if hit else None

    lines = [tb("lead").format(amt=inr(amount))]
    at = bulk.at(months) if months else None
    if at and months is not None:
        rate = at["rates"][slab]
        mat = rtab.maturity(amount, rate, months, 4 if months > 6 else 0)
        n = cite(at)
        lines.append(tb("at").format(t=_duration(months, L), slab=label, r=f"{rate:g}", amt=inr(amount), mat=inr(mat)) + (f" [{n}]" if n else ""))
    else:
        best = bulk.best
        n = cite(best)
        lines.append(tb("best").format(slab=label, r=f"{best['rates'][slab]:g}", t=best["tenure"]) + (f" [{n}]" if n else ""))
    lines.append(tb("note"))
    table = [
        {
            "label": r["tenure"],
            "cells": [{"text": f"{r['rates'][slab]:g}%", "cite": cite(r)}],
            "highlight": r is at,
        }
        for r in rows
        if r["band"][1] >= 3
    ]
    src = {"title": tbl.title, "url": tbl.url, "effective": rtab.short_date(tbl.effective) if tbl.effective else None}
    cards = [
        Card(
            type="comparison",
            title=tb("title").format(slab=label),
            data={"columns": [_t("col_rate", L)], "rows": table, "source": src, "first_column": _t("tenure_col", L)},
        )
    ]
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=" ".join(lines), citations=cites.items, cards=cards, verified=True)


_CLAIM = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2})?)\s*(?:%|percent\b|per cent\b|प्रतिशत|फ़?ीसदी)", re.I)
_CLAIM_TEXT = {
    "en": "AU's published FD rates don't go up to {c}.",
    "hi": "AU की FD दरें {c} तक नहीं जातीं।",
    "hinglish": "AU ki published FD rates {c} tak nahi jaati.",
}


def claimed_rate(question: str) -> float | None:
    """The FD rate a customer believes AU pays ("I heard AU gives 12% on FD"); not another bank's, nor a loan's."""
    if not _FD.search(question) or re.search(r"\b(hdfc|icici|sbi|axis|kotak|other bank|tax|tds|penalty|inflation|loan)\b", question, re.I):
        return None
    rates = [float(m.group(1)) for m in _CLAIM.finditer(question)]
    return max(rates) if rates else None


async def correct_claim(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    claimed: float,
    lang: Lang,
    category: str | None,
    extra_urls: list[str] | tuple[str, ...] = (),
    calc_ask: tuple[str, float, float] | None = None,
) -> Answer | None:
    """Open by refuting the claimed rate, then answer with the requested calculation (if given) or full FD table."""
    tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    if not tables or claimed <= max(r.rate for t in tables for r in t.rows) + 0.005:
        return None
    ans = await calculate(reader, cfg, calc_ask, lang, category, extra_urls) if calc_ask and calc_ask[0] == "fd" else None
    if ans is None:
        ans = await build(reader, cfg, "fd", lang, category, extra_urls)
    if ans:
        ans.text = f"{_CLAIM_TEXT[lang.value].format(c=f'{claimed:g}%')} {ans.text}"
    return ans


def step_up(lead: rtab.RateTable, row: jr.RateRow, months: float, amount: float, L: str, cites: jr.Cites) -> str:
    """AU's bands often start a day after a round tenure ("24 Months 1 Day") and pay more. A customer asking for the
    round one should hear it, with what it is worth to them; nothing is said when the longer band pays the same or less."""
    near = [r for r in lead.rows if 0 < r.band[0] - months <= 1.05 and r.rate > row.rate]
    if not near or lead.compounding(near[0]) == 0:
        return ""
    r = min(near, key=lambda x: x.band[0])
    start = re.split(r"\s+to\s+", r.tenure, flags=re.I)[0].strip().lower()
    if L == "hi":
        start = re.sub(r"\bdays?\b", "दिन", re.sub(r"\bmonths?\b", "महीने", start))
    now, then = rtab.maturity(amount, row.rate, months, lead.compounding(row)), rtab.maturity(amount, r.rate, r.band[0], lead.compounding(r))
    return " " + _t("step_up", L).format(d=start, r=r.rate_text, amt=inr(amount), mat=inr(then), gain=inr(then - now)) + f" [{cites.add(r.sentence, r.chunk)}]"


_PLACE_IT = re.compile(
    r"\b(?:earn|grow|invest|kama(?:na|ne|u|un)?|badha(?:na|ne|u|un)?)\b|\bwhere\s+(?:should|can|do|to)\b[^?.]{0,20}\b(?:keep|put|park|place|invest)|"
    r"\bwhat\s+(?:should|can|do|to)\s+(?:i\s+|we\s+)?do\b|\b(?:kahan?|kidhar)\s+(?:rakh|laga|invest|daal)|\bkya\s+kar(?:u|un|oon|na|e)\b|"
    r"कहाँ\s+(?:रख|लगा|निवेश|डाल)|क्या\s+कर(?:ूँ|ूं|ना|ें)|निवेश|कमाना",
    re.I,
)
_ELSEWHERE = re.compile(
    r"\b(?:month\w*|mahin\w*|salary|every|each|har|sip|mutual|stocks?|shares?|gold|crypto|bonds?|insurance|ipo|nps|ppf|tax\w*|home|house|flat|ghar|car|gaadi|"
    r"business|dukaan|shop|college|school|wedding|shaadi|marriage|nri|nre|nro|fcnr|dubai|abroad|dollars?|usd|lost|fraud|scam\w*|debt|wrong|by mistake|refund|safe\w*)\b"
    r"|महीन|मासिक|वेतन|सोना|शेयर|म्यूचुअल|घर|मकान|शादी|टैक्स|विदेश|गलत|ग़लत",
    re.I,
)
_THEN_TELL = {
    "en": "That is the term AU pays most for. If you may need the money sooner, or want the interest every month, tell me and I'll work that out.",
    "hi": "AU सबसे ज़्यादा ब्याज इसी अवधि पर देता है। अगर पैसा पहले चाहिए हो सकता है, या ब्याज हर महीने चाहिए, तो बताइए, मैं उसका हिसाब लगा दूँगा।",
    "hinglish": "AU sabse zyada byaj isi tenure par deta hai. Agar paisa pehle chahiye ho sakta hai, ya byaj har mahine chahiye, to bataiye, main uska hisaab laga dunga.",
}


def sum_to_place(question: str, search_query: str = "") -> float | None:
    """ "I want to earn from my 15 lakh", "I got 2 crore, what should I do with it?": a sum, no time and no product named."""
    amount = amount_asked(question)
    if not amount or amount < 1_000 or asked_tenure(question, search_query) is not None or len(question.split()) > 24:
        return None
    text = f"{question} {search_query}"
    other = _ELSEWHERE.search(question) or _NAMES_PRODUCT.search(question) or _RD.search(text) or _ON_DEPOSIT.search(question)
    return None if other or not _PLACE_IT.search(question) else amount


async def place_sum(reader: jr.PageReader, cfg: dict[str, Any], amount: float, lang: Lang, category: str | None) -> tuple[Answer, float] | None:
    """What it would earn in AU's best-paying FD term, and what to say to get another answer."""
    table = rtab.pick(await rtab.tables_for(reader, cfg, "fd", ()), "fd", "senior" if category == "senior" else "regular")
    if not table:
        return None
    months = float(round(table.highest.band[1]))
    a = await calculate(reader, cfg, ("fd", amount, months), lang, category)
    if a is None:
        return None
    return a.model_copy(update={"text": f"{a.text}\n\n{_THEN_TELL[lang.value]}" if amount < rtab.RETAIL_FD_MAX_EXCLUSIVE else a.text}), months


async def calculate(
    reader: jr.PageReader, cfg: dict[str, Any], ask: tuple[str, float, float], lang: Lang, category: str | None, extra_urls: list[str] | tuple[str, ...] = ()
) -> Answer | None:
    """'₹1,500 for 4 months' → the row for 4 months, the maturity from AU's rate and compounding, and a calculator."""
    product, amount, months = ask
    if product == "fd" and amount >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return await bulk_answer(reader, cfg, amount, months, lang)
    tables = await rtab.tables_for(reader, cfg, product, extra_urls)
    reg = rtab.pick(tables, product, "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, product, "senior")
    use_senior = category == "senior" and sen is not None
    lead = sen if use_senior and sen else reg
    row = lead.at(months)
    if not row:
        return None  # a tenure outside AU's table: the model explains, nothing is guessed
    L = lang.value
    cites = jr.Cites()
    n = cites.add(row.sentence, row.chunk)
    who = _t("who_senior", L) if use_senior else ""
    calc_res_card: Card | None = None
    try:
        from saarthi.calculators.deposits import calc_fd, calc_rd
        from saarthi.calculators.schemas import CitationRef

        c_item = cites.items[0] if cites.items else None
        cit_ref = (
            CitationRef(
                n=c_item.n,
                url=c_item.url,
                title=c_item.title,
                section=c_item.section,
                quote=c_item.quote,
                effective=lead.effective,
                highlight_url=c_item.highlight_url,
            )
            if c_item
            else None
        )
        cat_lit: Literal["regular", "senior"] = "senior" if use_senior else "regular"
        if product == "fd":
            comp = lead.compounding(row)
            mat = rtab.maturity(amount, row.rate, months, comp)
            text = (
                _t("calc_fd", L).format(
                    r=row.rate_text, t=_tenure(row), who=who, amt=inr(amount), dur=_duration(months, L), mat=inr(mat), int=inr(mat - amount)
                )
                + f" [{n}]"
            )
            if comp == 0:
                text += " " + _t("simple_interest", L)
            elif not lead.yields:
                text += " " + _t("assumed_quarterly", L)
            text += step_up(lead, row, months, amount, L, cites)
            value, label = inr(mat), _duration(months, L)
            res_obj = calc_fd(
                principal=amount,
                rate_pct=row.rate,
                months=months,
                compounding=comp,
                category=cat_lit,
                tenure_band=row.tenure,
                citation=cit_ref,
            )
            inter_kind = "fd"
        else:
            res_obj = calc_rd(
                monthly_deposit=amount,
                months=round(months),
                rate_pct=row.rate,
                compounding=lead.compounding(row) or 4,
                category=cat_lit,
                tenure_band=row.tenure,
                citation=cit_ref,
            )
            mat = res_obj.summary["maturity"]
            paid = res_obj.summary["total_principal"]
            earned = res_obj.summary["total_interest"]
            text = (
                _t("calc_rd", L).format(
                    r=row.rate_text,
                    t=_tenure(row),
                    who=who,
                    amt=inr(amount),
                    dur=_duration(months, L),
                    mat=inr(mat),
                    paid=inr(paid),
                    int=inr(earned),
                )
                + f" [{n}]"
            )
            value, label = inr(mat), _duration(months, L)
            inter_kind = "rd"
        res_data = res_obj.model_dump(mode="json")
        if "effective_rate_pct" in res_data.get("summary", {}):
            res_data["summary"]["effective_rate"] = res_data["summary"]["effective_rate_pct"]
        res_inter = dict(res_data.get("interactive") or {})
        res_inter.update(
            {
                "kind": inter_kind,
                "amount": round(amount, 2),
                "months": round(months),
                "category": cat_lit,
                "table": _calc_rows(reg, cites),
                "table_senior": _calc_rows(sen, cites),
            }
        )
        if product == "rd":
            res_inter["monthly"] = round(amount, 2)
        res_data["interactive"] = res_inter
        calc_res_card = Card(type="calc_result", title=res_obj.title, data=res_data)
    except ValueError:
        if product == "fd":
            comp = lead.compounding(row)
            mat = rtab.maturity(amount, row.rate, months, comp)
            text = (
                _t("calc_fd", L).format(
                    r=row.rate_text, t=_tenure(row), who=who, amt=inr(amount), dur=_duration(months, L), mat=inr(mat), int=inr(mat - amount)
                )
                + f" [{n}]"
            )
            if comp == 0:
                text += " " + _t("simple_interest", L)
            elif not lead.yields:
                text += " " + _t("assumed_quarterly", L)
            value, label = inr(mat), _duration(months, L)
        else:
            n_mo = round(months)
            mat = sum(amount * (1 + row.rate / 400) ** (k / 3) for k in range(1, n_mo + 1))
            paid = amount * n_mo
            text = (
                _t("calc_rd", L).format(
                    r=row.rate_text, t=_tenure(row), who=who, amt=inr(amount), dur=_duration(months, L), mat=inr(mat), paid=inr(paid), int=inr(mat - paid)
                )
                + f" [{n}]"
            )
            value, label = inr(mat), _duration(months, L)
        calc_res_card = None

    cards = [
        Card(
            type="rate_highlight",
            data={
                "label": label,
                "value": value,
                "unit": "",
                "tenure": row.tenure,
                "other": f"{row.rate_text} p.a.",
                "effective": _t("wef", L).format(d=rtab.short_date(lead.effective)) if lead.effective else "",
                "cite": n,
            },
        ),
        *([calc_res_card] if calc_res_card else []),
        calculator_card(product, reg, sen, "senior" if use_senior else "regular", months, amount, L, cites),
    ]
    _stamp(cites, tables)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=cards, verified=True)
