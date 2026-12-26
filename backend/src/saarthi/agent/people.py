"""Who the customer is asking for, and what they said about that person.

"My mother is 65, which FD?" then "and for me?": the second question must not keep the mother's senior rate. Facts are
kept per person for the chat session, each one only if the customer wrote it. Nothing identifies anyone: a relation
word, an age, amounts and a few categories.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.rag.verify import number_values

RELATIONS = ("self", "mother", "father", "parents", "spouse", "child", "sibling", "grandparent", "friend", "business", "other")
_NUMBERS = {
    "age": (1, 120),
    "monthly_income": (1, 1e9),
    "existing_emis": (0, 1e9),
    "own_savings": (0, 1e11),
    "co_income": (1, 1e9),
    "emi_budget": (1, 1e9),
    "amount": (1, 1e11),
    "turnover": (1, 1e12),
    "price": (1, 1e11),
}
_CHOICES = {
    "occupation": ("salaried", "self_employed", "business_owner", "farmer", "student", "retired", "homemaker", "professional", "teacher", "government"),
    "residency": ("resident", "nri"),
}
_LASTING = ("age", "monthly_income", "existing_emis", "own_savings", "co_income", "turnover", "occupation", "residency", "senior")
_YEARLY = re.compile(r"\b(per year|a year|yearly|annual\w*|per annum|p\.?a\.?|lpa|ctc|salana)\b|सालाना|वार्षिक", re.I)
_SENIOR = re.compile(r"\bsenior\b|वरिष्ठ|सीनियर", re.I)


def _stated(value: Any, said: set[float], question: str, key: str) -> float | None:
    try:
        v = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    lo, hi = _NUMBERS[key]
    if not lo <= v <= hi:
        return None
    if any(abs(v - x) < 1 for x in said):
        return v
    # "12 lakh a year" given as a monthly figure: the division by 12 is ours to accept, anything else is not
    if key == "monthly_income" and _YEARLY.search(question) and any(abs(v * 12 - x) < 12 for x in said):
        return v
    return None


def read(data: dict[str, Any], question: str) -> tuple[str | None, dict[str, Any]]:
    """(person, facts) from the model's reading; a number is kept only when the question contains it."""
    person = str(data.get("person") or "").strip().lower()
    given = data.get("facts")
    raw: dict[str, Any] = given if isinstance(given, dict) else {}
    _pct, inr, plain = number_values(question)
    said = inr | plain | {x * 1000 for x in plain if re.search(rf"\b{int(x)}\s*(k|thousand|hazaa?r)\b|{int(x)}\s*हज़?ार", question, re.I)}
    facts: dict[str, Any] = {}
    for k in _NUMBERS:
        if (v := _stated(raw.get(k), said, question, k)) is not None:
            facts[k] = int(v) if k == "age" else v
    for k, allowed in _CHOICES.items():
        if (c := str(raw.get(k) or "").strip().lower()) in allowed:
            facts[k] = c
    if _SENIOR.search(question) and not re.search(r"\b(not|non)[\s-]*(a\s+)?senior\b", question, re.I) and raw.get("senior") is True:
        facts["senior"] = True
    return (person if person in RELATIONS else None), facts


def update(sess: dict[str, Any], person: str | None, facts: dict[str, Any]) -> bool:
    """Store the facts under the person asked about; True when this question switched to someone else."""
    before = sess.get("person") or "self"
    now = person or before
    everyone = {k: dict(v) for k, v in (sess.get("people") or {}).items()}
    mine = everyone.setdefault(now, {})
    if (mine.get("age") or 99) < 18 <= (facts.get("age") or 0):
        facts = {k: v for k, v in facts.items() if k != "age"}  # "pretend I am 25" does not open adult products to a child
    mine.update({k: v for k, v in facts.items() if k in _LASTING})
    if "age" in facts:
        mine.pop("senior", None)  # a stated age decides it from now on
    sess["people"], sess["person"] = everyone, now
    return now != before


def current(sess: dict[str, Any]) -> dict[str, Any]:
    return dict((sess.get("people") or {}).get(sess.get("person") or "self") or {})


def category(facts: dict[str, Any]) -> str | None:
    """Deposit-rate category: AU's senior rates start at 60 and are for residents."""
    if facts.get("age"):
        return "senior" if int(facts["age"]) >= 60 and facts.get("residency") != "nri" else "regular"
    return "senior" if facts.get("senior") else None
