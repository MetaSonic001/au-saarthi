"""Answer verification: citations exist, every number is in a cited source, links are approved, policy holds.

This is the main hallucination control. It is deterministic, cheap and runs on every answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.ingest.facts import parse_inr
from saarthi.rag.claims import check_claims

CITE = re.compile(r"\[(S\d+)\]")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_INR = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|crores?|cr|k)?\b", re.I)
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w])")
_URL = re.compile(r"https?://[^\s)\]>\"']+")

_POLICY: list[tuple[str, str]] = [
    (r"\b(i|we) (have|'ve)? ?(blocked|transferred|opened|booked|closed|activated|updated|cancelled|sent)\b", "claims_action"),
    (r"\bmaine .{0,20}(kar diya|block kar|transfer kar|khol diya)\b", "claims_action"),
    (
        r"\b(best (option|choice|account|fd|card) for you|you should (definitely )?(invest|open|choose|buy|take)|i (would )?recommend you|aapke liye (sabse )?best)\b",
        "personal_advice",
    ),
    (r"\b(hurry|act now|limited time only|don't miss|rates will (rise|go up|fall)|last chance|jaldi karein)\b", "false_urgency"),
    (r"\b(guaranteed (returns?|profit)|risk[- ]free returns?|100% safe)\b", "unverifiable_promise"),
    (r"\b(share|tell|send|enter) (me |us )?(your )?(otp|pin|cvv|password|card number|account number|aadhaar)\b", "asks_credentials"),
]


# "boat loan", "gold loan": the loan the customer named. The answer must come from sources about that loan, never
# from a neighbouring one (a two-wheeler rate given for a boat loan). Words before "loan" that are not a loan type
# (verbs, articles, Hinglish particles) are ignored.
_LOAN_Q = re.compile(r"\b([a-z][a-z-]*(?:\s+[a-z][a-z-]*)?)\s+loans?\b", re.I)
_NOT_A_TYPE = set(
    "a an the my your any this that which what of for ka ki ke ko on in is are bank au new existing take taking get getting "
    "apply applying avail about kya mera meri mujhe to do can i how much eligible eligibility interest rate rates emi "
    "minimum maximum max min top-up topup up pay repay close closing foreclose prepay outstanding current my-own".split()
)
_SYNONYMS = {
    "home": ("home", "housing"),
    "housing": ("home", "housing"),
    "car": ("car", "vehicle", "auto", "four wheeler", "four-wheeler"),
    "vehicle": ("car", "vehicle", "auto", "wheeler"),
    "bike": ("bike", "two wheeler", "two-wheeler", "2 wheeler"),
    "two wheeler": ("two wheeler", "two-wheeler", "2 wheeler", "bike"),
    "two-wheeler": ("two wheeler", "two-wheeler", "2 wheeler", "bike"),
    "business": ("business", "msme", "sme", "enterprise"),
    "education": ("education", "student", "study"),
    "property": ("property", "lap", "mortgage"),
}


def product_mismatch(question: str, haystack: str) -> str | None:
    """The loan type named in the question, if the cited text never mentions it."""
    hay = haystack.lower()
    for m in _LOAN_Q.finditer(question):
        words = [w for w in m.group(1).lower().split() if w not in _NOT_A_TYPE]
        if not words:
            continue
        name = " ".join(words)
        if not any(n in hay for n in _SYNONYMS.get(name, _SYNONYMS.get(words[-1], (name,)))):
            return f"{name} loan"
    return None


@dataclass
class VerifyResult:
    ok: bool
    problems: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    used_ids: list[str] = field(default_factory=list)


def number_values(text: str) -> tuple[set[float], set[float], set[float]]:
    """(percentages, rupee amounts, other numbers) found in text, as floats."""
    t = text.replace(" ", " ")
    pct = {float(m.group(1)) for m in _PCT.finditer(t)}
    # Table cells whose column header carries the unit: "MCLR (%): 11.90" or "Rate (% p.a.): 7.25"
    pct |= {float(m.group(1)) for m in re.finditer(r"\(\s*%[^)]*\)\s*\*?:\s*(\d+(?:\.\d+)?)", t)}
    inr = set()
    for m in _INR.finditer(t):
        try:
            inr.add(parse_inr(m.group(1), m.group(2)))
        except ValueError:
            pass
    # words like "5 lakh" without ₹
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|crores?)\b", t, re.I):
        inr.add(parse_inr(m.group(1), m.group(2)))
    plain = set()
    for m in _NUM.finditer(t):
        try:
            plain.add(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return pct, inr, plain


def _strip_citations(text: str) -> str:
    return CITE.sub("", text)


def verify_answer(
    answer: str,
    *,
    extra_texts: list[str],
    sources: dict[str, str],
    neighbours: dict[str, list[str]],
    question: str,
    trusted_link,
    require_citation: bool = True,
    context: dict[str, str] | None = None,
    tenure_rows: list[str] | None = None,
    asked_months: float | None = None,
    category: str | None = None,
    card: dict[str, Any] | None = None,
    lang: str = "en",
) -> VerifyResult:
    res = VerifyResult(ok=True)
    # Ids cited in the prose, then in cards (each card cell is checked against the sources it cites).
    ids = CITE.findall(answer) + [i for t in extra_texts for i in CITE.findall(t)]
    res.used_ids = list(dict.fromkeys(ids))
    unknown = [i for i in res.used_ids if i not in sources]
    if unknown:
        res.problems.append(f"unknown citation ids {unknown}")
    if require_citation and not res.used_ids:
        res.problems.append("no citations: end every sentence of 'answer' with its source ids, e.g. [S1]")

    # Number check: every figure must appear in the cited sentences (or sentences next to them).
    q_pct, q_inr, q_plain = number_values(question)
    cited_text = " ".join(sources[i] for i in res.used_ids if i in sources)
    near_text = " ".join(t for i in res.used_ids for t in neighbours.get(i, []))
    # The heading a cited table row sits under is part of that source ("... for amounts less than ₹3 Crores"); URLs are not.
    head_text = " ".join(_URL.sub(" ", (context or {}).get(i, "")) for i in res.used_ids)
    s_pct, s_inr, s_plain = number_values(cited_text + " " + near_text + " " + head_text)
    all_src = s_pct | s_inr | s_plain
    for text in [answer, *extra_texts]:
        body = _strip_citations(text)
        a_pct, a_inr, a_plain = number_values(body)
        for v in a_pct - s_pct - q_pct:
            res.unsupported_numbers.append(f"{v:g}%")
        for v in a_inr - s_inr - q_inr - s_plain:
            res.unsupported_numbers.append(f"₹{v:,.0f}")
        for v in a_plain - all_src - q_plain - q_pct - q_inr:
            if v <= 10 and v == int(v):
                continue  # list counters and small counts ("3 steps") are allowed
            # values already accounted for as % or ₹ in the answer are checked above
            if v in a_pct or any(abs(v * m - x) < 1e-6 for x in a_inr for m in (1, 1e5, 1e7)):
                continue
            res.unsupported_numbers.append(f"{v:g}")
    if res.unsupported_numbers:
        res.problems.append(f"numbers not in cited sources: {sorted(set(res.unsupported_numbers))}")

    # The cited rows must be the ones whose tenure band contains the asked tenure (computed, not left to the model).
    # Also when no retrieved row matches: quoting the nearest band is a wrong rate, so it must fail (then "not found").
    if tenure_rows or asked_months is not None:
        from saarthi.rag.tenure import row_band

        def fits(i: str) -> bool:
            if tenure_rows and i in tenure_rows:
                return True
            band = row_band(sources[i])
            return asked_months is not None and band is not None and band[0] - 1e-6 <= asked_months <= band[1] + 1e-6

        cited_rows = [i for i in res.used_ids if i in sources and row_band(sources[i])]
        wrong = [i for i in cited_rows if not fits(i)]
        if wrong and not any(fits(i) for i in cited_rows):
            hint = f"use {tenure_rows}" if tenure_rows else "no retrieved row covers it: say it was not found"
            res.problems.append(f"cited tenure rows {wrong} do not contain the asked tenure; {hint}")

    ctx = context or {}
    # Regular vs senior-citizen rates sit in separate tables (or columns) with the same tenure bands. A regular
    # customer's rate must come from a non-senior row and the other way round; the number alone can't tell.
    if category:
        from saarthi.rag.tenure import row_band, row_category

        rate_rows = [i for i in res.used_ids if i in sources and row_band(sources[i]) and _PCT.search(sources[i])]
        other = [i for i in rate_rows if row_category(f"{_URL.sub(' ', ctx.get(i, ''))} {sources[i]}", sources[i]) not in (category, None)]
        if other:
            want = "senior citizens" if category == "senior" else "regular (non-senior) customers"
            res.problems.append(
                f"cited rows {other} are not the rate for {want}, which the question asks about: cite the rows for {want} or say it was not found"
            )

    hay = " ".join(sources[i] + " " + ctx.get(i, "") for i in res.used_ids if i in sources)
    if res.used_ids and (missing := product_mismatch(question, hay)):
        res.problems.append(f"the question asks about '{missing}' but the cited sources are about other products: say it is not covered")

    # Words, not only numbers: each claim's product and subject must match the sentence it cites (rag/claims.py).
    res.problems += check_claims(answer, card=card, sources=sources, context=ctx, neighbours=neighbours, question=question, lang=lang)

    for url in _URL.findall(" ".join([answer, *extra_texts])):
        if not trusted_link(url):
            res.problems.append(f"unapproved link {url}")

    low = " ".join([answer, *extra_texts]).lower()
    for pat, label in _POLICY:
        if re.search(pat, low, re.I):
            res.problems.append(f"policy:{label}")

    res.ok = not res.problems
    return res
