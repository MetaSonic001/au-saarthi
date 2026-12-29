"""How the amounts and words of a question are read, by its wording alone.

`plain_ask` says when a question is made only of rate, amount and tenure words: it then has one reading, and AU's tables
answer it without a model. The rest tells which amount is which: what they earn, what they put in, what they want to end with.
"""

from __future__ import annotations

import re

from saarthi.rag import rate_overview as ro
from saarthi.rag.tenure import asked_tenure


def amount_spans(q: str) -> list[tuple[int, int, float]]:
    """(start, end, rupees) of each amount in the question."""
    return [(m.start(), m.end(), v) for m in ro._AMOUNT.finditer(q) if (v := ro.amount_asked(m.group(0))) and v >= 1000]


_INCOME_BEFORE = re.compile(
    r"(?:\b(?:salary|income|earn(?:s|ing)?|take[- ]home|in[- ]hand|kama\w*|tankhwah|pagar)\b(?!\s+(?:on|from))|सैलरी|वेतन|तनख़?्वाह|कमाता|कमाती|आय)[^\d₹.?!]{0,25}(?:₹|rs\.?|inr)?\s*$",
    re.I,
)
_INCOME_AFTER = re.compile(
    r"^\s*(?:rs\.?|rupees|rupaye|रुपये)?\s*(?:(?:a|per|every|har|/|हर|प्रति)\s*)?(?:months?|mahin\w*|महीन\w*)?\s*(?:is|ki|ka|की|का|as|of|in)?\s*(?:my |meri |मेरी )?"
    r"(?:monthly |take[- ]home |in[- ]hand )?(?:salary|income|tankhwah|pagar|kama(?:ta|ti|te)|सैलरी|वेतन|आय|कमाता|कमाती)",
    re.I,
)
INCOME_AS_LOAN = "That amount is what the customer earns, not a loan. Use plan_loan_budget with it as monthly_income."


def is_income(text: str, amount: float) -> bool:
    """Whether the customer named this amount only as what they earn. It is then never the amount of a loan or a deposit."""
    said = [(a, b) for a, b, v in amount_spans(text) if abs(v - amount) < 1]
    said = said or [m.span() for m in re.finditer(r"(?<![\d.,])\d{4,8}(?![\d.,]*\d)", text) if abs(int(m[0]) - amount) < 1]  # "my salary is 95000"
    from_it = re.compile(r"\b(?:from|on)\s*(?:₹|rs\.?|inr)?\s*$", re.I)  # "earn a monthly income from ₹20 lakh": the money they have
    return bool(said) and all((_INCOME_BEFORE.search(text[:a]) and not from_it.search(text[:a])) or _INCOME_AFTER.search(text[b:]) for a, b in said)


# ---------------------------------------------------------------- when the model must be asked
_PLAIN = frozenset(
    """a an the of for on in at to by from with and or vs versus per is are was am be do does did can will would should i me my we
    you your it its this that there what whats which how much many get gets getting give gives offer offers offered pay pays
    paid earn receive show tell list all please know want about have has than if au small finance bank banks rate rates
    interest roi percent percentage fd fds fixed deposit deposits term rd rds recurring saving savings account accounts
    loan loans emi home housing car gold personal business two wheeler bike vehicle year years yr yrs month months day days annum pa
    lakh lakhs lac lacs crore crores cr rs inr rupee rupees thousand k one three four five six ten twelve senior seniors citizen
    citizens regular retail general normal customer customers current currently latest today todays now present highest lowest
    best maximum minimum max min balance maturity amount invest put tenure tenures table tables slab slabs
    different difference differ various across compare choose should return returns
    calculate calculator monthly quarterly bulk callable non green tax saver
    kya hai hain ka ki ke ko par pe mein main mai se aur ya liye kitna kitni kitne milega milegi milta milti byaj dar saal sal
    mahina mahine mahino mujhe mera meri mere chahiye batao bataiye abhi sabse zyada jyada kaun kaunsa kaunsi konsa lagega hoga
    क्या है हैं का की के को पर में से और या लिए कितना कितनी कितने मिलेगा मिलेगी मिलता मिलती ब्याज दर दरें साल वर्ष महीने महीना मुझे मेरा मेरी
    मेरे एफडी एफ़डी आरडी जमा सावधि आवर्ती बचत बैलेंस सेविंग सेविंग्स अकाउंट खाता खाते लोन ऋण होम गोल्ड कार पर्सनल लाख करोड़ रुपये वरिष्ठ नागरिक नागरिकों अभी सबसे ज़्यादा
    ज्यादा कौन सी सा ईएमआई होगी होगा लगेगा बैंक""".split()
)
_FIGURE = re.compile(r"\b(?:rates?|interest|roi|byaj|percent|emi|maturity|calculat\w+|slabs?|tables?)\b|%|ब्याज|दर|ईएमआई", re.I)
_WORD = re.compile(r"[a-z]+|[\u0900-\u0963\u0970-\u097f]+", re.I)


def plain_ask(question: str) -> bool:
    """Only rate / amount / tenure words and at most one amount: the shortcuts' reading is the only one. "Tell me about
    savings accounts" and "I want a home loan of ₹70 lakh" use such words too but ask for no rate or sum: the model reads those."""
    q = re.sub(r"['’]s\b", "", question.lower())
    if not _FIGURE.search(q) and asked_tenure(q) is None:
        return False
    return len(amount_spans(question)) < 2 and all(w in _PLAIN or len(w) == 1 for w in _WORD.findall(q))


# ---------------------------------------------------------------- which amount is which, by the wording alone
# Two amounts are a goal only when the wording makes the larger one the result of the smaller: "become ₹6 lakh", "will I
# get ₹6 lakh", "₹6 lakh ban jayega". "I have ₹5 lakh, can I open an FD of ₹2 lakh?" is not.
_TARGET_BEFORE = re.compile(
    r"\b(?:becom\w+|grow\w*(?:\s+(?:in)?to)?|(?:turn|grow|convert|make)\w*\b[^?.]{0,30}\b(?:in)?to|reach\w*|worth|cross|guarantee\w*(?:\s+me)?|"
    r"(?:target|goal|corpus)(?:\s+(?:is|of|amount|to|save|have|get|a)){0,4}|"
    r"(?:to|will|would|can|could|shall|ll)\s+(?:i\s+|it\s+|they\s+|my\s+money\s+)?(?:be|get|make|have|receive|earn))"
    r"(?:\s+(?:up|back|about|around|approximately|nearly|at\s+least|a|an|the|total|of)){0,3}\s*$",
    re.I,
)
_TARGET_AFTER = re.compile(
    r"^\s*(?:rs\.?|rupees|rupaye)?\s*(?:tak\s+)?(?:at\s+maturity|ban\s+(?:jaye|jayega|jaega|sakta)|ho\s+(?:jaye|jayega|jaega)|banega|milega|milenge|"
    r"(?:target|goal|corpus)\b|बन|हो\s+जा|मिलेगा|मिलेंगे|बनेगा)",
    re.I,
)
_IS_DEPOSIT = re.compile(r"^\s*(?:rupees\s+)?(?:in(?:to)?\s+)?(?:an?\s+)?(?:fds?|fixed\s+deposits?|deposits?|एफडी)(?!\w)", re.I)


def target_stated(q: str) -> tuple[float, float] | None:
    """(principal, target) when the wording ties the larger amount to the outcome."""
    spans = amount_spans(q)
    if len(spans) < 2:
        return None
    s, e, target = max(spans, key=lambda x: x[2])
    principal = next((v for _, _, v in spans if v < target), None)
    if principal is None or _IS_DEPOSIT.search(q[e:]) or not (_TARGET_BEFORE.search(q[:s]) or _TARGET_AFTER.search(q[e:])):
        return None
    return principal, target
