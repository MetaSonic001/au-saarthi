"""Words that widen a claim beyond its figures.

"16 lounge visits, free for all cardholders" can have the right figure and still be wrong: the source never says "all". Such
words decide whether a customer qualifies or pays, so each needs its own backing in the cited source: who is covered, no
limit, no condition, an exemption, a refund, other people, another country. A fee that is waived only on a condition is
never said to be simply waived.
"""

from __future__ import annotations

import re

from saarthi.rag.claims import NOT_STATED, NOT_STATED_HI

_NONE = r"\bno\b|\bnil\b|\bzero\b|without|\bnot (?:required|needed|mandatory|applicable)|waive|\bfree\b"
# (what the claim says, what its source must then say, how it is told to the writer)
_WIDER: list[tuple[re.Pattern[str], re.Pattern[str], str]] = [
    (re.compile(claim, re.I), re.compile(source, re.I), told)
    for claim, source, told in (
        (
            r"\b(?:all|every|any)\s+(?:\w+\s+){0,2}?(?:card\s?holders?|customers?|depositors?|borrowers?|applicants?|transactions?|deposits?|pumps?|stations?|branches|airports?)\b"
            r"|\b(?:open|available)\s+to\s+(?:anyone|everyone|all)\b|\bsabhi\s+(?:customers?|card\s?holders?|deposits?)|सभी\s+(?:ग्राहक|कार्ड|जमा)",
            r"\ball\b|\bevery\b|\bany\b|\beach\b|\banyone\b|\beveryone\b|irrespective|सभी|हर",
            "that it holds for all",
        ),
        (
            r"\bno\s+(?:upper\s+|maximum\s+)?(?:limit|cap)\b|\bunlimited\b|without\s+(?:any\s+|a\s+|an\s+)?(?:upper\s+|maximum\s+)?(?:limit|cap)\b|\bkoi (?:limit|cap) nahi",
            r"\bno\s+(?:\w+\s+){0,2}?(?:limit|cap|restriction)|\bunlimited\b|without\s+(?:any\s+)?(?:\w+\s+)?(?:limit|cap|restriction)|any\s+(?:number|amount)",
            "that there is no limit",
        ),
        (
            r"\b(?:no|without(?:\s+any|\s+an?)?)\s+(?:minimum\s+)?(?:spends?|spending|income(?:\s+proof)?|salary|conditions?|documents?|collateral|guarantor|credit\s+(?:score|check))\b",
            _NONE,
            "that nothing is required",
        ),
        (
            r"\bexempt\w*|\b(?:does|do|will)(?:n['’]t|\s+not)\s+apply\b",
            r"exempt|not\s+(?:\w+\s+)?(?:appl|liable|subject|levied|charged|taxable|payable)|\bn[o']t?\s+(?:\w+\s+){0,2}(?:tax|penalty|charge|fee|tds)|" + _NONE,
            "an exemption",
        ),
        (r"\brefund(?:ed|able|s)?\b", r"refund|revers|return|credited back|cashback", "a refund"),
        (r"\b(?:guests?|companions?|spouse|family(?:\s+members?)?|add-?on)\b", r"guest|companion|spouse|famil|add-?on|supplementary|accompan|child|parent|relative|nomin", "that others are covered"),
        (r"\bguarante\w+|\binstant(?:ly)?\s+(?:approv\w+|sanction\w*)|\bfor\s+(?:life|ever)\b|\bforever\b", r"guarante|instant|lifetime|life\s?time|for life|assured", "a promise"),
    )
]  # fmt: skip
_NOT = re.compile(r"(?:\b(?:not|never|cannot|no|nor)\b|n['’]t\b)[^.;,]{0,30}$", re.I)  # "AU does not guarantee approval" promises nothing
_COUNTRY = r"(?:UAE|Dubai|USA?|UK|Canada|Australia|Singapore|Saudi(?:\s+Arabia)?|Qatar|Oman|Kuwait|Bahrain)"
_TAX_ABROAD = re.compile(
    rf"\b(?:tax[- ]?free|exempt|not\s+(?:\w+\s+)?tax\w*|no\s+tax)\b(?:(?!\bbut\b|\bwhile\b)[^.;,]){{0,40}}\bin\s+(?:both\s+)?(?:India\s+and\s+(?:in\s+)?)?(?:the\s+)?({_COUNTRY})\b",
    re.I,
)
_WAIVED = re.compile(r"\b(?:fees?|charges?)\b[^.;]{0,40}\b(?:is|are|gets?)\s+(?:also\s+)?(?:fully\s+)?waived\b", re.I)
_CONDITION = re.compile(
    r"\b(?:if|when|once|on\s+(?:spend|₹|rs)|after|upon|subject|provided|for\s+spend|with\s+(?:₹|rs)|spend\w*|above|minimum|condition\w*)\b", re.I
)


_TOP = re.compile(r"\b(?:highest|maximum|best|top|sabse\s+(?:zyada|jyada|ach?cha))\b|सबसे\s+(?:ज़?्यादा|ज्यादा|अधिक|ऊँच|अच्छ)", re.I)
_SAYS_TOP = re.compile(r"\b(?:up\s*to|upto|highest|maximum|max)\b", re.I)
_PART_OF_TABLE = re.compile(r"\b(?:regular|other customers|senior|\d+[- ]?(?:days?|months?|years?)|tenures?)\b|वरिष्ठ|महीन|साल", re.I)
_PCT = re.compile(r"(\d{1,2}(?:\.\d+)?)\s?%")


SAVINGS = re.compile(r"\b(?:savings?|bachat)\b|बचत|सेविंग", re.I)


def not_the_top(claim: str, cited: list[str], table: list[str]) -> str | None:
    """ "The highest rate is 6.75%", read off one row while another row of the same table pays more."""
    if not _TOP.search(claim) or not (said := [float(x) for x in _PCT.findall(claim)]):
        return None
    if _PART_OF_TABLE.search(claim) or any(_SAYS_TOP.search(c) for c in cited):
        return None
    top = max((float(x) for row in table for x in _PCT.findall(row)), default=0.0)
    return f"it is not the highest: another row of the same table has {top:g}%" if top > max(said) else None


def problems(claim: str, backing: str) -> list[str]:
    """What a sentence says beyond its cited sources. `backing`: the text of those sources with the lines next to them."""
    if not backing.strip() or NOT_STATED_HI.search(claim):
        return []
    said = NOT_STATED.sub(" ", claim)  # "AU's pages do not say whether guests are covered" claims nothing
    out = [
        f"its source does not say {told}: '{m[0]}'"
        for pat, needs, told in _WIDER
        if (m := pat.search(said)) and not _NOT.search(said[: m.start()]) and not needs.search(backing)
    ]
    if (m := _TAX_ABROAD.search(said)) and not re.search(rf"\b{m[1]}\b", backing, re.I):
        out.append(f"its source says nothing about tax in {m[1]}: say it for India only")
    if (m := _WAIVED.search(said)) and not _CONDITION.search(said) and re.search(r"waiv[^.]*\bspen|spen[^.]*\bwaiv", backing, re.I):
        out.append("the waiver has a condition in its source: say it in the same sentence, or leave the waiver out")
    return out
