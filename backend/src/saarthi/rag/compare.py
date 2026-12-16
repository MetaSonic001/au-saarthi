"""Comparison questions ("compare A and B", "A vs B", "difference between A and B") name two or three products.

Searched as one query, the words of both products dilute each other and pages that mention several products (app
feature lists, charge PDFs) win over each product's own page. Each product is searched and scored on its own instead.
"""

from __future__ import annotations

import re

_LEAD = re.compile(
    r"^\s*(?:please\s+)?(?:can you\s+)?(?:compare|comparison (?:of|between)|differences? between|difference of|"
    r"what(?:'s| is) the difference between|which is better[,:]?|tulna karo|farak batao)\s+",
    re.I,
)
_SPLIT = re.compile(r"\s+(?:vs\.?|versus|or|with|and|aur|ya)\s+|\s*,\s*", re.I)
_TAIL = re.compile(r"\s*(?:\?|\.|!|—|-\s).*$|\s+(?:for me|in simple words|which is better|kaun sa behtar)\b.*$", re.I)
_GENERIC = {
    "savings",
    "saving",
    "current",
    "salary",
    "account",
    "accounts",
    "fd",
    "fds",
    "rd",
    "rds",
    "fixed",
    "recurring",
    "deposit",
    "deposits",
    "credit",
    "debit",
    "card",
    "cards",
    "loan",
    "loans",
    "home",
    "car",
    "personal",
    "business",
    "scheme",
    "plan",
}
_ABBR = {"fd": "fixed deposit FD", "rd": "recurring deposit RD", "sa": "savings account", "ca": "current account"}
_STOP = {"the", "a", "an", "my", "au", "bank", "small", "finance"}


def facets(question: str) -> list[str]:
    """The products a comparison question names, each as a full search phrase; [] when it is no comparison.

    "Compare AU Royale savings account and AU Digital savings account" → both phrases.
    "Royale vs Digital savings account" → "Royale savings account", "Digital savings account" (shared head noun).
    """
    q = question.strip()
    lead = _LEAD.match(q)
    if not lead and not re.search(r"\s(?:vs\.?|versus)\s", q, re.I):
        return []
    body = _TAIL.sub("", q[lead.end() :] if lead else q).strip()
    parts = [p.strip(" .?") for p in _SPLIT.split(body) if p and p.strip(" .?")]
    parts = [p for p in parts if {w.lower() for w in p.split()} - _STOP]
    if not 2 <= len(parts) <= 3:
        return []
    # Shared head noun: "Royale vs Digital savings account": the last part carries the noun the others leave out.
    last = parts[-1].split()
    head: list[str] = []
    for w in reversed(last):
        if w.lower().strip(".,") not in _GENERIC:
            break
        head.insert(0, w)
    out = []
    for p in parts[:-1]:
        if head and head[-1].lower() not in p.lower().split() and len(head) < len(last):
            p = f"{p} {' '.join(head)}"
        out.append(p)
    out.append(parts[-1])
    out = [_ABBR.get(o.lower(), o) for o in out]
    return out if len({o.lower() for o in out}) == len(out) else []
