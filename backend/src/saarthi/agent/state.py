"""Multi-turn banking slot memory, follow-up detection, and EN/HI/Hinglish clarification chips."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag import rate_overview as ro
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.tenure import _iter_tenures, asked_category, asked_tenure_days


class BankingSlots(BaseModel):
    """Coarse, non-PII banking parameters remembered across turns in one session."""

    product: str | None = None  # fd | rd | savings | savings_vs_fd | fd_vs_rd | emi
    amount: float | None = None
    tenure_months: float | None = None
    tenure_days: int | None = None
    customer_category: Literal["regular", "senior"] | None = None
    payout_mode: Literal["cumulative", "monthly", "quarterly"] | None = None
    tax_saver: bool | None = None
    loan_rate_pct: float | None = None
    loan_type: str | None = None  # personal | home | car | business | two_wheeler

    def is_empty(self) -> bool:
        return not any(
            getattr(self, f) is not None
            for f in ("product", "amount", "tenure_months", "tenure_days", "customer_category", "payout_mode", "tax_saver", "loan_rate_pct")
        )


class PendingClarification(BaseModel):
    """Tracks which missing slot(s) we asked the user for so the next turn resumes cleanly."""

    product: str
    missing_fields: list[str] = Field(default_factory=list)
    asked_at_turn: int = 0


_FD = re.compile(r"\b(fds?|fixed\s+deposits?|term\s+deposits?)\b|एफडी|सावधि", re.I)
_RD = re.compile(r"\b(rds?|recurring\s+deposits?)\b|आरडी", re.I)
_SAVINGS = re.compile(r"\b(savings?(?:\s+account)?|saving\s+account|bachat(?:\s+khata)?)\b|बचत\s*खात|सेविंग्स?|बचत", re.I)
_EMI = re.compile(r"\b(emi|equated\s+monthly\s+instal+ment|monthly\s+instal+ment)\b|ईएमआई|किश्त", re.I)
_PERSONAL_LOAN = re.compile(r"\bpersonal\s+loans?\b|पर्सनल\s+लोन", re.I)
_HOME_LOAN = re.compile(r"\b(home|housing)\s+loans?\b|होम\s+लोन|गृह\s+ऋण", re.I)
_CAR_LOAN = re.compile(r"\b(car|auto|vehicle)\s+loans?\b|कार\s+लोन", re.I)
_BUSINESS_LOAN = re.compile(r"\b(business|msme)\s+loans?\b|बिज़नेस\s+लोन|व्यवसाय\s+ऋण", re.I)
_TWO_WHEELER = re.compile(r"\b(two[- ]?wheeler|bike)\s+loans?\b", re.I)
_MONTHLY_PAYOUT = re.compile(r"\bmonthly\s+pay\s*-?out\b|मासिक\s+ब्याज|monthly\s+interest", re.I)
_QUARTERLY_PAYOUT = re.compile(r"\bquarterly\s+pay\s*-?out\b|तिमाही\s+ब्याज", re.I)
_CUMULATIVE = re.compile(r"\bcumulative\b|\bon\s+maturity\b|maturity\s+par", re.I)
_TAX_SAVER = re.compile(r"\b(tax[- ]?saver|80c)\b|टैक्स\s*सेवर", re.I)
_PCT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")

_SENIOR_PAT = re.compile(
    r"\b(senior(?:\s+citizens?)?|sr\.?\s*citizens?|60\+|above\s+60|60\s+years?\s+and\s+above|retired|pensioner)\b|वरिष्ठ\s*नागरिक|सीनियर\s*सिटीजन",
    re.I,
)
_REGULAR_PAT = re.compile(r"\b(regular|normal|non[- ]?senior|general\s+(?:customer|citizen)|not\s+(?:a\s+)?senior)\b|सामान्य\s*नागरिक", re.I)

_CALC_START_INTENT = re.compile(
    r"\b(put|invest|deposit|keep|park|open|book|calculate|calculator|how\s+much|maturity|interest\s+on|earn|return|emi|compare|vs\.?|versus|want\s+to\s+put|"
    r"karni|karna|karne|lagani|lagana|rakhni|rakhna|dalni|dalna|daalni|daalna|banwani|banwana)\b"
    r"|रखना|जमा|करनी\s+है|करना\s+है|कितना\s+मिलेगा|ब्याज|कैलकुलेटर|ईएमआई|तुलना",
    re.I,
)
_FOLLOWUP_CUE = re.compile(
    r"^\s*(?:and\s+|aur\s+|और\s+|what\s+(?:if|about)\s+|how\s+about\s+|make\s+it\s+|change\s+(?:it\s+)?to\s+|try\s+|for\s+|at\s+|if\s+i(?:'m|\s+am)\s+|kya\s+hoga\s+|agar\s+|तो\s+)?"
    r"(?:.*\b(?:senior|regular|years?|yrs?|months?|mos?|days?|saal|mahine|din|lakh|lac|crore|cr|k|monthly|quarterly|cumulative|payout|%|percent)\b|.*(?:वरिष्ठ|सीनियर|साल|महीने|दिन|लाख|करोड़|%))",
    re.I,
)
_EXCLUDE_CALC_CLARIFY = re.compile(
    r"\b(penalty|premature|break|early|close|closure|minimum|min\s+deposit|max|limit|documents?|kyc|pan|tds|tax\s+rule|"
    r"auto[- ]?renew|eligibility|eligible|how\s+to\s+open|steps|process|nominee|overdraft|loan\s+against|sweep|nri|nre|nro|fcnr|"
    r"pre[- ]?pay|prepayment|part[- ]?pay\w*|foreclos\w*|post[- ]?tax|after[- ]?tax|tax\s+slab|real\s+return|inflation|"
    r"effective\s+(?:annual\s+)?yield|annuali[sz]ed\s+yield|simple\s+(?:vs|versus|and)\s+compound|"
    # yes/no questions about who qualifies or what is promised are not a calculation to collect inputs for
    r"qualif\w*|guarantee\w*)\b"
    r"|पेनल्टी|समय\s+से\s+पहले|दस्तावेज़|नियम|महंगाई|असली\s+रिटर्न|टैक्स\s+स्लैब",
    re.I,
)
_BROAD_RATE_ONLY = re.compile(
    r"^\s*(?:what\s+(?:are|is)\s+(?:the\s+)?)?(?:au\s+)?(?:fd|rd|fixed\s+deposit|recurring\s+deposit|savings?)\s+(?:account\s+)?(?:interest\s+)?rates?\s*\??\s*$",
    re.I,
)


# A stated age: "I am 66", "I'm 62 years old", "age 70", "meri umar 65 saal", "मेरी उम्र 65"
_AGE = re.compile(
    r"\b(?:i\s*am|i'm|im|i\s+m|aged?|my\s+age\s+is|umar|umr)\s*(?:is\s*)?(\d{2,3})\b(?!\s*(?:lakh|lac|k\b|crore|thousand|%|per\s*cent|months?|weeks?|days?|hours?|min(?:ute)?s?\b|kms?\b|kilomet|met(?:er|re)s?|"
    r"miles?|kgs?\b|rs\b|rupees?|sure\b|certain|confident|[.,]\d))"
    r"|\b(\d{2,3})\s*(?:years?|yrs?|saal)\s*(?:old|ka|ki|ke)\b|उम्र\s*(\d{2,3})",
    re.I,
)


_THEIR_AGE = re.compile(  # "my father, 58", "my mother is 65", "मेरी माँ 65 साल की हैं"
    r"(\b(?:mother|mom|mum|mummy|maa?|father|dad|papa|parents?|wife|husband|uncle|aunt|grand\w+|nana|nani|dada|dadi)\b|माँ|मां|माता|पिता|पापा|दादा|दादी|नाना|नानी|पत्नी|पति)"
    r"(?:'s)?[\s,]*(?:(?:is|are|hai|hain|aged?|age|ki umar|की उम्र|हैं|है)\s+){0,2}([4-9]\d)(?![\d%]|[.,]\d|\s*(?:lakh|lac|k\b|crore|cr\b|thousand|हज़?ार|लाख|करोड़|months?|days?|महीन|दिन))"
    r"(?:\s*(?:years?|yrs?|saal|sal|साल|वर्ष)(?:\s*(?:old|ki|ka|ke|की|का|के))?(?:\s*(?:hain?|हैं|है))?)?",
    re.I,
)


def age_in_words(text: str) -> str:
    """Whose age it is, as AU's tables have it: from 60 the senior rates, before that the regular ones. An age is no tenure."""
    return _THEIR_AGE.sub(lambda m: f"{m[1]} {'senior citizen' if int(m[2]) >= 60 else 'regular customer'}", text)


def extract_category(text: str) -> Literal["regular", "senior"] | None:
    """Explicit customer category stated in a single turn (never inherits previous turns)."""
    from saarthi.rag.tenure import NEG_SENIOR

    if NEG_SENIOR.search(text):
        return "regular"
    if _SENIOR_PAT.search(text):
        return "senior"
    if _REGULAR_PAT.search(text):
        return "regular"
    if (m := _AGE.search(text)) and 18 <= (age := int(next(g for g in m.groups() if g))) <= 110:
        return "senior" if age >= 60 else "regular"  # AU's senior rates start at 60
    cat = asked_category(text)
    if cat == "senior":
        return "senior"
    if cat == "regular":
        return "regular"
    return None


def extract_loan_type(text: str) -> str | None:
    if _PERSONAL_LOAN.search(text):
        return "personal"
    if _HOME_LOAN.search(text):
        return "home"
    if _CAR_LOAN.search(text):
        return "car"
    if _BUSINESS_LOAN.search(text):
        return "business"
    if _TWO_WHEELER.search(text):
        return "two_wheeler"
    return None


_BARE_AMOUNT = re.compile(
    r"(?<![\d.])(\d[\d,]{2,11}(?:\.\d{1,2})?)(?![\d.,]*\s*(?:%|percent|days?\b|d\b|din|months?\b|mo\b|m\b|mahin|years?\b|yrs?\b|y\b|saal|sal\b|दिन|महीन|साल|वर्ष))",
    re.I,
)


def extract_slots_from_text(question: str, search_query: str = "") -> BankingSlots:
    """Deterministically extract banking slots from a user message (EN / HI / Hinglish)."""
    q = question.strip()
    combined = f"{q} {search_query}".strip()

    has_fd = bool(_FD.search(q))
    has_rd = bool(_RD.search(q))
    has_sav = bool(_SAVINGS.search(q))
    has_emi = bool(_EMI.search(q))
    loan_type = extract_loan_type(q) or extract_loan_type(combined)

    product: str | None = None
    if has_sav and has_fd:
        product = "savings_vs_fd"
    elif has_fd and has_rd:
        product = "fd_vs_rd"
    elif has_emi or (loan_type and re.search(r"\b(emi|instal+ment)\b|ईएमआई", combined, re.I)):
        product = "emi"
    elif has_fd:
        product = "fd"
    elif has_rd:
        product = "rd"
    elif has_sav:
        product = "savings"

    amount = ro.amount_asked(q)
    # Handle plain rupee numbers without unit when user replies to a clarification, e.g. "200000" or "50,000"
    if amount is None:
        m_plain = re.fullmatch(r"\s*(?:₹|rs\.?|inr)?\s*([\d,]{4,12}(?:\.\d{1,2})?)\s*", q, re.I)
        if m_plain:
            try:
                val = float(m_plain.group(1).replace(",", ""))
                if val >= 100:
                    amount = val
            except ValueError:
                pass
    # Bare number in a deposit/loan question, e.g. "RD of 5000 per month", "FD 200000 for 1 year":
    # 3+ digits, not a tenure / percentage / calendar year.
    if amount is None and product is not None:
        for m_bare in _BARE_AMOUNT.finditer(q):
            raw = m_bare.group(1)
            try:
                val = float(raw.replace(",", ""))
            except ValueError:
                continue
            if val < 500 or ("," not in raw and 1900 <= val <= 2100):
                continue
            amount = val
            break

    tenure_months = tf.parse_tenure_months(q, "", default=None)
    tenure_days = asked_tenure_days(q) if re.search(r"\b(days?|d|din)\b|दिन", q, re.I) else None
    if tenure_months is None and re.fullmatch(r"\s*(\d{1,3})\s*", q):
        # Bare number only treated carefully elsewhere when pending tenure
        pass

    cat = extract_category(q)
    payout: Literal["cumulative", "monthly", "quarterly"] | None = None
    if _MONTHLY_PAYOUT.search(q):
        payout = "monthly"
    elif _QUARTERLY_PAYOUT.search(q):
        payout = "quarterly"
    elif _CUMULATIVE.search(q):
        payout = "cumulative"

    rate_m = _PCT.search(q)
    loan_rate_pct: float | None = None
    if rate_m:
        try:
            rv = float(rate_m.group(1))
            if 0 < rv <= 40:
                loan_rate_pct = rv
        except ValueError:
            pass

    tax_saver = True if _TAX_SAVER.search(q) else None

    return BankingSlots(
        product=product,
        amount=amount,
        tenure_months=tenure_months,
        tenure_days=tenure_days,
        customer_category=cat,
        payout_mode=payout,
        tax_saver=tax_saver,
        loan_rate_pct=loan_rate_pct,
        loan_type=loan_type,
    )


def merge_slots(prev: BankingSlots, patch: BankingSlots) -> BankingSlots:
    """Pure atomic merge of newly stated slots onto prior session slots."""
    data = prev.model_dump()
    patch_data = patch.model_dump(exclude_none=True)

    new_prod = patch_data.get("product")
    if new_prod and prev.product and new_prod != prev.product:
        # Switching from deposit to EMI or vice versa drops incompatible product-specific fields.
        if new_prod == "emi" or prev.product == "emi":
            data["payout_mode"] = None
            data["tax_saver"] = None
            if new_prod != "emi":
                data["loan_rate_pct"] = None
                data["loan_type"] = None
        if new_prod == "savings":
            data["payout_mode"] = None
            data["tax_saver"] = None

    # Updating tenure_months clears stale exact tenure_days unless newly given, and vice versa.
    if "tenure_months" in patch_data and "tenure_days" not in patch_data:
        data["tenure_days"] = None
    if "tenure_days" in patch_data and "tenure_months" not in patch_data:
        data["tenure_months"] = None

    data.update(patch_data)
    return BankingSlots.model_validate(data)


def is_slot_followup(
    question: str,
    prev: BankingSlots,
    patch: BankingSlots,
    pending: PendingClarification | None = None,
) -> bool:
    """True when a short turn modifies one or more slots of an active calculation/comparison."""
    if prev.is_empty() or not prev.product:
        return False
    if _EXCLUDE_CALC_CLARIFY.search(question):
        return False
    words = question.strip().split()
    if len(words) > 12:
        return False
    # If user explicitly named a completely unrelated topic, don't force slot reuse.
    has_patch = any(
        getattr(patch, f) is not None for f in ("amount", "tenure_months", "tenure_days", "customer_category", "payout_mode", "loan_rate_pct", "tax_saver")
    )
    if pending and (has_patch or len(words) <= 4):
        return True
    if not has_patch:
        return False
    # If they restated only a modifier (no new product) or a short "what if ..." / "and for ..." / "aur ... ke liye?"
    if patch.product is None:
        return True
    if patch.product == prev.product and _FOLLOWUP_CUE.search(question):
        return True
    return False


def missing_slots_for(question: str, slots: BankingSlots, *, is_followup: bool = False) -> list[str]:
    """Identify missing required slots when the user clearly intends a calculation (not a general rate overview)."""
    if not slots.product:
        return []
    if _EXCLUDE_CALC_CLARIFY.search(question):
        return []
    if _BROAD_RATE_ONLY.match(question) and not is_followup:
        return []
    # Only ask for missing slots when the user signalled a calculation/deposit intent or is replying to a prior slot flow.
    if not is_followup and not _CALC_START_INTENT.search(question):
        return []

    if len({m for m, _ in _iter_tenures(question)}) >= 2:
        return []  # "a 1-year FD and a 2-year FD": the tenures are given (two of them), so nothing to ask
    missing: list[str] = []
    if slots.product == "fd":
        if slots.amount is None:
            missing.append("amount")
        if slots.tenure_months is None and slots.tenure_days is None and not slots.tax_saver:
            missing.append("tenure")
    elif slots.product == "rd":
        if slots.amount is None:
            missing.append("amount")
        if slots.tenure_months is None and slots.tenure_days is None:
            missing.append("tenure")
    elif slots.product == "emi":
        if slots.amount is None:
            missing.append("amount")
        if slots.tenure_months is None:
            missing.append("tenure")
        if slots.loan_rate_pct is None:
            missing.append("rate")
    elif slots.product in ("savings_vs_fd", "fd_vs_rd"):
        if slots.amount is None:
            missing.append("amount")
    return missing


def build_clarification(
    slots: BankingSlots,
    missing: list[str],
    lang: Lang,
) -> Answer:
    """Return a short EN/HI/Hinglish clarification prompt with tap-to-answer suggestion chips."""
    L = lang.value
    prod_lbl = {
        "fd": {"en": "FD", "hi": "FD", "hinglish": "FD"}[L],
        "rd": {"en": "RD", "hi": "RD", "hinglish": "RD"}[L],
        "emi": {"en": "EMI", "hi": "EMI", "hinglish": "EMI"}[L],
        "savings_vs_fd": {"en": "Savings vs FD comparison", "hi": "बचत बनाम FD तुलना", "hinglish": "Savings vs FD comparison"}[L],
        "fd_vs_rd": {"en": "FD vs RD comparison", "hi": "FD बनाम RD तुलना", "hinglish": "FD vs RD comparison"}[L],
    }.get(slots.product or "fd", "FD")

    amt_txt = ro.inr(slots.amount) if slots.amount is not None else ""
    primary_missing = missing[0]

    options: list[dict[str, str]] = []
    if primary_missing == "tenure":
        if slots.product == "emi":
            options = [
                {
                    "label": {"en": "1 year", "hi": "1 साल", "hinglish": "1 saal"}[L],
                    "ask": {"en": "for 1 year", "hi": "1 साल के लिए", "hinglish": "1 saal ke liye"}[L],
                },
                {
                    "label": {"en": "3 years", "hi": "3 साल", "hinglish": "3 saal"}[L],
                    "ask": {"en": "for 3 years", "hi": "3 साल के लिए", "hinglish": "3 saal ke liye"}[L],
                },
                {
                    "label": {"en": "5 years", "hi": "5 साल", "hinglish": "5 saal"}[L],
                    "ask": {"en": "for 5 years", "hi": "5 साल के लिए", "hinglish": "5 saal ke liye"}[L],
                },
                {
                    "label": {"en": "10 years", "hi": "10 साल", "hinglish": "10 saal"}[L],
                    "ask": {"en": "for 10 years", "hi": "10 साल के लिए", "hinglish": "10 saal ke liye"}[L],
                },
            ]
        else:
            options = [
                {
                    "label": {"en": "12 months", "hi": "12 महीने", "hinglish": "12 mahine"}[L],
                    "ask": {"en": "for 12 months", "hi": "12 महीने के लिए", "hinglish": "12 mahine ke liye"}[L],
                },
                {
                    "label": {"en": "18 months", "hi": "18 महीने", "hinglish": "18 mahine"}[L],
                    "ask": {"en": "for 18 months", "hi": "18 महीने के लिए", "hinglish": "18 mahine ke liye"}[L],
                },
                {
                    "label": {"en": "24 months", "hi": "24 महीने", "hinglish": "24 mahine"}[L],
                    "ask": {"en": "for 24 months", "hi": "24 महीने के लिए", "hinglish": "24 mahine ke liye"}[L],
                },
                {
                    "label": {"en": "36 months", "hi": "36 महीने", "hinglish": "36 mahine"}[L],
                    "ask": {"en": "for 36 months", "hi": "36 महीने के लिए", "hinglish": "36 mahine ke liye"}[L],
                },
            ]
        text = {
            "en": f"Sure — to calculate your **{prod_lbl}**" + (f" for **{amt_txt}**" if amt_txt else "") + ", what tenure do you have in mind?",
            "hi": f"ज़रूर — **{prod_lbl}**" + (f" (**{amt_txt}**)" if amt_txt else "") + ": कितने समय के लिए सोच रहे हैं?",
            "hinglish": f"Bilkul — **{prod_lbl}**"
            + (f" (**{amt_txt}**)" if amt_txt else "")
            + " calculate karne ke liye kitne time ke liye rakhna chahte hain?",
        }[L]
    elif primary_missing == "rate":
        options = [
            {"label": "9% p.a.", "ask": "at 9% p.a."},
            {"label": "11% p.a.", "ask": "at 11% p.a."},
            {"label": "14% p.a.", "ask": "at 14% p.a."},
            {"label": "18% p.a.", "ask": "at 18% p.a."},
        ]
        text = {
            "en": f"Sure — what annual interest rate should I use for the **{amt_txt or prod_lbl}** EMI calculation?",
            "hi": f"ज़रूर — **{amt_txt or prod_lbl}** की EMI किस सालाना ब्याज दर पर निकालें?",
            "hinglish": f"Bilkul — **{amt_txt or prod_lbl}** EMI calculation ke liye kaunsa annual interest rate use karun?",
        }[L]
    else:  # amount
        if slots.product == "rd":
            options = [
                {"label": "₹1,000/mo", "ask": "₹1,000 per month"},
                {"label": "₹5,000/mo", "ask": "₹5,000 per month"},
                {"label": "₹10,000/mo", "ask": "₹10,000 per month"},
                {"label": "₹25,000/mo", "ask": "₹25,000 per month"},
            ]
        else:
            options = [
                {"label": "₹50,000", "ask": "₹50,000"},
                {"label": "₹1 lakh", "ask": "₹1 lakh"},
                {"label": "₹5 lakh", "ask": "₹5 lakh"},
                {"label": "₹10 lakh", "ask": "₹10 lakh"},
            ]
        text = {
            "en": f"Sure — how much would you like to put into your **{prod_lbl}**?",
            "hi": f"ज़रूर — आप **{prod_lbl}** में कितनी राशि जमा करना चाहते हैं?",
            "hinglish": f"Bilkul — aap **{prod_lbl}** mein kitni amount rakhna chahte hain?",
        }[L]

    followups = [o["ask"] for o in options]
    card = Card(type="chooser", title="", data={"id": f"clarify_{primary_missing}", "options": options})
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        cards=[card],
        followups=followups,
        verified=True,
    )


def load_slots(sess: dict[str, Any]) -> BankingSlots:
    raw = sess.get("slots")
    if isinstance(raw, dict):
        try:
            return BankingSlots.model_validate(raw)
        except Exception:
            return BankingSlots()
    return BankingSlots()


def load_pending(sess: dict[str, Any]) -> PendingClarification | None:
    raw = sess.get("pending")
    if isinstance(raw, dict):
        try:
            return PendingClarification.model_validate(raw)
        except Exception:
            return None
    return None


def save_slots(sess: dict[str, Any], slots: BankingSlots | None, pending: PendingClarification | None = None) -> None:
    if slots is not None and not slots.is_empty():
        sess["slots"] = slots.model_dump(exclude_none=True)
    if pending is not None:
        sess["pending"] = pending.model_dump()
    else:
        sess.pop("pending", None)
