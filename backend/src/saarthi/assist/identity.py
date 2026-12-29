"""Which non-resident account or deposit a sentence is about.

An NRE savings account, an NRE fixed deposit, an NRO deposit and an FCNR deposit follow different rules on tax and on taking
the money abroad, and AU describes them on neighbouring pages in nearly the same words. A claim on those points needs a
source about that very product: the right words on another product's page are not evidence.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.rag.claims import NOT_STATED, NOT_STATED_HI

_HOLDER = {
    "NRE": re.compile(r"\bNRE\b|non[- ]?resident external|एनआरई", re.I),
    "NRO": re.compile(r"\bNRO\b|non[- ]?resident ordinary|एनआरओ", re.I),
    "FCNR": re.compile(r"\bFCNR\b|foreign currency non[- ]?resident|एफसीएनआर", re.I),
    "RFC": re.compile(r"\bRFC\b|resident foreign currency", re.I),
}
_DEPOSIT = re.compile(r"\b(?:fixed|term|recurring)[- ]deposits?\b|\bdeposits?\b(?!\s+(?:money|cash|funds))|\bfds?\b|\brds?\b|एफ़?डी|जमा", re.I)
_SAVINGS = re.compile(r"\bsavings?\b|बचत|सेविंग", re.I)
_RULE = re.compile(r"\btax\w*|\btds\b|\bexempt\w*|\brepatriat\w*|टैक्स|कर[- ]मुक्त|टीडीएस", re.I)  # the points on which they differ
_TAX = re.compile(r"\btax\w*|\btds\b|\bexempt\w*|टैक्स|टीडीएस", re.I)
_UNTAXED = re.compile(
    r"tax[- ]?free|\bexempt|\b(?:not|no|nor|without|isn'?t|aren'?t|never)\b[^.]{0,45}\b(?:tax\w*|tds)\b|\btax\w*\b[^.]{0,25}\b(?:nahi\w*|free)\b"
    r"|टैक्स[^।]{0,30}(?:नहीं|मुक्त|फ्री)|कर[- ]मुक्त",
    re.I,
)


def holders(text: str) -> set[str]:
    return {name for name, pat in _HOLDER.items() if pat.search(text)}


def kinds(text: str) -> set[str]:
    return {k for k, pat in (("deposit", _DEPOSIT), ("savings", _SAVINGS)) if pat.search(text)}


def asked_rule(question: str) -> tuple[set[str], str] | None:
    """The products and "deposit" or "savings" when a question is about such a rule for them."""
    who = holders(question)
    if not who or not _RULE.search(question):
        return None
    k = kinds(question)
    return who, next(iter(k)) if len(k) == 1 else ""


def is_about(sentence: str, place: str, who: str, kind: str) -> bool:
    """`place` is the page's title, section and address: they say what "these deposits" means."""
    named = holders(sentence) or holders(place)
    if who not in named:
        return False
    return not kind or kind in (kinds(sentence) or kinds(place))


def on_tax(text: str) -> bool:
    return bool(_TAX.search(text))


def place_of(sentence: Any, chunk: Any) -> str:
    """What says which product a sentence is about: the nearest line above it that names one ("NRE Fixed Deposits", then
    "Interest is tax-free in India"), else the page's title, section and address."""
    above = ""
    for s in chunk.sentences:
        if s.id == sentence.id:
            break
        if holders(s.text):
            above = s.text
    return above or f"{chunk.title} {chunk.section} {chunk.url}"


def _kind_of(name: str, claim: str, question: str) -> str:
    """ "deposit" or "savings", from the words said of this product: "NRE savings interest is tax-free, and so is FCNR (B)"
    speaks of no FCNR savings account. "" when the words do not settle it."""
    if name == "FCNR":
        return ""  # always a deposit
    starts = sorted((m.start(), n) for n, pat in _HOLDER.items() for m in pat.finditer(claim))
    if len({n for _, n in starts}) > 1:
        ends = [*(at for at, _ in starts[1:]), len(claim)]
        k = set().union(*(kinds(claim[at:end]) for (at, n), end in zip(starts, ends, strict=True) if n == name))
    else:
        k = kinds(claim) or kinds(question)
    return next(iter(k)) if len(k) == 1 else ""


def problem(claim: str, question: str, cited: list[tuple[str, str]]) -> str:
    """Why these sources (sentence, place) do not prove this claim, or ""."""
    if not _RULE.search(claim) or not cited or NOT_STATED.search(claim) or NOT_STATED_HI.search(claim):
        return ""  # that AU's pages do not say something is no rule about a product
    who = holders(claim) or holders(question)
    if not who:
        return ""
    for name in sorted(who):
        kind = _kind_of(name, claim, question)
        fits = [(s, p) for s, p in cited if is_about(s, p, name, kind)]
        product = f"{name} {({'deposit': 'fixed deposits', 'savings': 'savings accounts'}).get(kind, 'accounts')}"
        if not fits:
            return f"its source is not about {product}: cite a sentence about {product}, or say that AU's pages do not confirm it"
        on_tax = [s for s, _ in fits if _TAX.search(s)]
        if len(who) == 1 and _TAX.search(claim) and on_tax and not any(bool(_UNTAXED.search(s)) == bool(_UNTAXED.search(claim)) for s in on_tax):
            return f"its source says the opposite about tax on {product}"
    return ""
