"""What the customer wants, decided before any shortcut answers.

The deterministic paths (rate tables, maturity, goals, EMI) are right about figures but recognise questions by their
words, and words mislead: "Is my FD guaranteed by DICGC?" is about deposit insurance, "I have ₹5 lakh, can I open an FD
of ₹2 lakh?" is not a savings goal. So the fast model reads the question (in the same call that rewrites it for search)
and returns an `Intent`; a shortcut may answer only when it serves that intent. The model never supplies a figure:
an amount or age it names is used only if the customer wrote it, and all arithmetic stays in the calculators.

`plain_ask` keeps the cost down: a question made only of rate/amount/tenure words has one reading and needs no model
call. Anything else is read by the model, so an unforeseen wording is not guessed at. Without a model (outage, budget
cap) the intent is None and the shortcuts fall back to their own, strict patterns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.rag import rate_overview as ro
from saarthi.rag.tenure import asked_tenure

INTENTS = frozenset({"rates", "future_rates", "guaranteed_return", "maturity", "goal", "monthly_income", "compare", "emi", "other"})

# Which intents each shortcut serves. "other" is in none of them: the answer path (search, then generate) handles it.
SERVES: dict[str, frozenset[str]] = {
    "compare_products": frozenset({"compare"}),
    "emi": frozenset({"emi"}),
    "goal": frozenset({"goal", "guaranteed_return"}),
    "income": frozenset({"monthly_income", "goal", "maturity"}),
    "loan_rates": frozenset({"rates", "compare"}),
    "maturity": frozenset({"maturity", "guaranteed_return", "compare"}),
    "rates": frozenset({"rates", "maturity", "compare", "future_rates", "guaranteed_return"}),
}


@dataclass(frozen=True)
class Intent:
    kind: str
    deposit: float | None = None  # the amount being deposited / borrowed, as the customer wrote it
    goal: float | None = None  # the amount they want to end up with
    age: int | None = None
    need: str = ""  # fact | howto | calculate | advise | compare
    area: str = ""  # product area, for choosing the agent's tools (agent/router.py)
    person: str | None = None  # who it is for, when the question says (agent/people.py)
    facts: dict[str, Any] = field(default_factory=dict)
    scope: str = "bank"  # bank | scam | privacy | other
    not_wanted: tuple[str, ...] = ()  # products they say they do not want, in their own terms ("credit card")
    also: bool = False  # it asks for something else too, which a single-purpose shortcut would leave out
    followup: bool = False  # it continues the answer before (a change to it, or a question about it)


_CHANGES_IT = re.compile(
    r"^\W*(?:and|or|what if|what about|how about|if|make it|over|for|with|but|aur|agar|toh?|और|अगर|तो)(?![\w\u0900-\u097f])|\binstead\b|\bke bajaye\b|के बजाय|"
    r"^\W*[\d०-९]+\s*(?:years?|yrs?|months?|saal|mahine|साल|महीने)",
    re.I,
)
_NEW_SUBJECT = re.compile(r"\b(?:fds?|rds?|deposits?|savings?|account|cards?|insurance|sip|locker|upi|forget)\b|एफडी|आरडी|खाता|कार्ड|बीमा|लॉकर", re.I)
_LOAN_WORD = re.compile(r"\b(?:loan|emi)\b|लोन|ऋण|ईएमआई", re.I)


def changes_plan(question: str, plan: list[dict[str, Any]]) -> bool:
    """A short change to the calculation before ("and over 15 years instead of 20?"), told by its wording alone.

    The model's own `followup` reading is sometimes missing, and then a shortcut would read the question without the
    figures it changes. A question that names another product, or a loan with its own amount, starts afresh."""
    # "What would the EMI be over 7 years?": a loan sum with a new tenure and no amount of its own changes the last one
    retimed = bool(_LOAN_WORD.search(question) and re.search(r"\d\s*(?:years?|yrs?|months?|saal|mahine|साल|महीने)", question, re.I))
    if not plan or len(question.split()) > 14 or not (_CHANGES_IT.search(question) or retimed) or _NEW_SUBJECT.search(question):
        return False
    return not (_LOAN_WORD.search(question) and amount_spans(question))


NEEDS = frozenset({"fact", "howto", "calculate", "advise", "compare"})


def allows(intent: Intent | None, shortcut: str) -> bool:
    """A shortcut answers one thing: it is used only when that is what the customer wants, and all they asked."""
    return intent is None or (intent.kind in SERVES[shortcut] and not intent.also)


def amount_spans(q: str) -> list[tuple[int, int, float]]:
    """(start, end, rupees) of each amount in the question."""
    return [(m.start(), m.end(), v) for m in ro._AMOUNT.finditer(q) if (v := ro.amount_asked(m.group(0))) and v >= 1000]


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else None
    except ValueError:
        return None


def parse(data: dict[str, Any], question: str) -> Intent | None:
    """The model's reading, kept only as far as the question supports it."""
    kind = str(data.get("intent") or "").strip().lower()
    if kind not in INTENTS:
        # a word of its own for the intent, but a clear reading otherwise: keep the reading
        if str(data.get("need") or "").strip().lower() not in NEEDS:
            return None
        kind = "other"
    said = [v for _, _, v in amount_spans(question)]

    def stated(key: str) -> float | None:
        v = _num(data.get(key))
        return next((x for x in said if v is not None and abs(x - v) < 1), None)

    area = str(data.get("area") or "").strip().lower()
    scope = str(data.get("scope") or "bank").strip().lower()
    if scope == "other" and (area or said):
        scope = "bank"  # it names a product or a sum, so it is ours to answer
    age = _num(data.get("age"))
    known = age is not None and 0 < age <= 120 and re.search(rf"(?<!\d){int(age)}(?!\d)", question)
    from saarthi.agent import people

    person, facts = people.read(data, question)
    need = str(data.get("need") or "").strip().lower()
    return Intent(
        kind,
        stated("deposit_amount"),
        stated("goal_amount"),
        int(age) if known and age is not None else None,
        need if need in NEEDS else "",
        area,
        person,
        facts,
        scope,
        tuple(str(x).strip().lower()[:40] for x in refused[:4] if str(x).strip()) if isinstance(refused := data.get("not_wanted"), list) else (),
        data.get("asks_more") is True,
        data.get("is_followup") is True,
    )


# ---------------------------------------------------------------- when the model must be asked
_TOPIC = re.compile(
    r"\b(fds?|rds?|deposits?|savings?|loans?|emi|invest\w*|interest|rates?|returns?|byaj)\b|एफडी|आरडी|जमा|बचत|लोन|ऋण|ब्याज|ईएमआई|निवेश",
    re.I,
)
_PLAIN = frozenset(
    """a an the of for on in at to by from with and or vs versus per is are was am be do does did can will would should i me my we
    you your it its this that there what whats which how much many get gets getting give gives offer offers offered pay pays
    paid earn receive show tell list all please know want about have has than if au small finance bank banks rate rates
    interest roi percent percentage fd fds fixed deposit deposits term rd rds recurring saving savings account accounts
    loan loans emi home housing car gold personal business two wheeler bike vehicle year years yr yrs month months day days annum pa
    lakh lakhs lac lacs crore crores cr rs inr rupee rupees thousand k one three four five six ten twelve senior seniors citizen
    citizens regular retail general normal customer customers current currently latest today todays now present highest lowest
    best maximum minimum max min maturity amount invest put tenure tenures table tables slab slabs
    calculate calculator monthly quarterly bulk callable non green tax saver
    kya hai hain ka ki ke ko par pe mein main mai se aur ya liye kitna kitni kitne milega milegi milta milti byaj dar saal sal
    mahina mahine mahino mujhe mera meri mere chahiye batao bataiye abhi sabse zyada jyada kaun kaunsa kaunsi konsa lagega hoga
    क्या है हैं का की के को पर में से और या लिए कितना कितनी कितने मिलेगा मिलेगी मिलता मिलती ब्याज दर दरें साल वर्ष महीने महीना मुझे मेरा मेरी
    मेरे एफडी एफ़डी आरडी जमा सावधि आवर्ती बचत खाता खाते लोन ऋण होम गोल्ड कार पर्सनल लाख करोड़ रुपये वरिष्ठ नागरिक नागरिकों अभी सबसे ज़्यादा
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


def needs_reading(question: str) -> bool:
    """A shortcut could pick this question up, and its words leave room for another meaning."""
    return bool(_TOPIC.search(question) or amount_spans(question)) and not plain_ask(question)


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


_OF_DEPOSIT = re.compile(r"\b(?:fds?|rds?|fixed\s+deposits?|recurring\s+deposits?)\s+(?:of|for|with|worth)\s*$", re.I)
_IN_DEPOSIT = re.compile(
    r"^\s*(?:(?:rs\.?|rupees|rupaye)\s*)?(?:(?:ka|ki|का|की)\s+)?(?:(?:in|into|mein|me|में)\s+)?(?:(?:an?|the|au)\s+)*"
    r"(?:fds?|rds?|fixed\s+deposits?|recurring\s+deposits?|एफडी)(?!\w)",
    re.I,
)


def deposit_stated(q: str) -> float | None:
    """The amount tied to the deposit by the wording: "an FD of ₹4 lakh", "₹4 lakh in an FD"."""
    hits = [v for s, e, v in amount_spans(q) if _OF_DEPOSIT.search(q[:s]) or _IN_DEPOSIT.search(q[e:])]
    return hits[0] if len(hits) == 1 else None


def focus(question: str, intent: Intent | None) -> str:
    """The question as the shortcuts read it: with two amounts, only the one being deposited (never for a goal, which
    needs both), and without a number the model read as something other than the customer's age."""
    q = question
    if intent is not None and intent.age is None:
        from saarthi.agent.state import _AGE

        q = _AGE.sub(" ", q)
    spans = amount_spans(q)
    is_goal = intent.kind in SERVES["goal"] if intent is not None else target_stated(q) is not None
    if len(spans) >= 2 and not is_goal:
        keep = intent.deposit if intent is not None and intent.deposit is not None else deposit_stated(q)
        if keep is not None:
            for s, e, v in reversed(spans):
                if v != keep:
                    q = f"{q[:s]} {q[e:]}"
    return re.sub(r"\s{2,}", " ", q).strip() if q != question else question
