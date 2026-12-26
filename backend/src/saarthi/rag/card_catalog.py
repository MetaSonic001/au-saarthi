"""Dynamic credit-card catalog lookup & consistent Education Loan policy helper.

Reads AU's real indexed card pages (never hardcoded fees/rates) to prevent cross-card citation bleed,
and provides one consistent Education Loan response policy with actionable alternative CTAs.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.domain import ActionButton

_CARD_SLUGS: tuple[tuple[str, str], ...] = (
    ("zenith+", "zenith-plus"),
    ("zenith plus", "zenith-plus"),
    ("zenith", "zenith-credit-card"),
    ("vetta", "vetta-credit-card"),
    ("altura plus", "altura-plus-credit-card"),
    ("altura+", "altura-plus-credit-card"),
    ("altura", "altura-credit-card"),
    ("nomo", "nomo-credit-card"),
    ("lit", "lit-credit-card"),
    ("ixigo", "ixigo-au-credit-card"),
    ("instapay", "instapay-credit-card"),
    ("paytm", "paytm-au-credit-card"),
    ("cheq", "cheq-au-credit-card"),
    ("zaggle", "au-zaggle-credit-card"),
    ("tejas", "tejas-credit-card"),
    ("kosmo", "kosmo-credit-card"),
    ("ananta", "ananta-credit-card"),
    ("laksya", "laksya-credit-card"),
    ("prathama", "prathama-credit-card"),
    ("spont", "au-spont-credit-card"),
    ("xcite ace", "xcite-ace-credit-card"),
    ("xcite", "xcite-credit-card"),
    ("abc biz", "abc-biz-credit-card"),
    ("abc pro", "abc-pro-credit-card"),
    ("traverse", "traverse-credit-card"),
)

_EDU_LOAN_Q = re.compile(
    r"(?:\b(?:education|student|study)\s+loans?\b|\b(?:higher|abroad)\s+stud(?:y|ies)\b|\b(?:masters|mba|college\s+fees?)\b.*(?:loan|fund|au))"
    r"|एजुकेशन\s*लोन|शिक्षा\s*ऋण|पढ़ाई\s+के\s+लिए\s+लोन",
    re.I,
)


def detect_card_slugs(text: str) -> list[str]:
    """Return ordered unique URL slugs for AU credit card variants named in text."""
    low = (text or "").lower()
    out: list[str] = []
    matched_tokens: list[tuple[int, int]] = []
    for name, slug in sorted(_CARD_SLUGS, key=lambda x: -len(x[0])):
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", low):
            if any(not (m.end() <= a or m.start() >= b) for a, b in matched_tokens):
                continue
            matched_tokens.append((m.start(), m.end()))
            if slug not in out:
                out.append(slug)
            break
    return out


def filter_card_chunks(chunks: list[Any], named_slugs: list[str]) -> list[Any]:
    """When specific card(s) are named, demote unrelated card-variant pages (e.g. traverse during Vetta vs Altura+)."""
    if not named_slugs or not chunks:
        return chunks
    keep_primary: list[Any] = []
    keep_shared: list[Any] = []
    other_card: list[Any] = []
    for item in chunks:
        ch = getattr(item, "chunk", item)
        url = str(getattr(ch, "url", "") or "").lower()
        is_card_variant_page = "/credit-cards/" in url and not url.endswith("/credit-cards")
        if any(slug in url for slug in named_slugs):
            keep_primary.append(item)
        elif not is_card_variant_page:
            keep_shared.append(item)  # MITC / SOC / overview apply across variants
        else:
            other_card.append(item)
    return keep_primary + keep_shared + (other_card if not keep_primary else [])


def is_education_loan_query(text: str) -> bool:
    return bool(_EDU_LOAN_Q.search(text or ""))


def education_loan_note(lang: str) -> str:
    """Single consistent factual policy line for Education Loan across all paths/languages."""
    return {
        "en": (
            "Note: AU Small Finance Bank does not currently publish a dedicated retail Education Loan product page or rate table "
            "on its website (only a legacy Schedule of Charges PDF). For education funding, you can also explore AU's Personal Loan "
            "or Gold Loan options, or confirm current availability with an AU branch."
        ),
        "hi": (
            "ध्यान दें: AU Small Finance Bank की वेबसाइट पर अभी अलग retail Education Loan product page या ब्याज दर तालिका प्रकाशित नहीं है "
            "(केवल एक पुराना Schedule of Charges PDF उपलब्ध है)। पढ़ाई के खर्च के लिए आप AU का Personal Loan या Gold Loan देख सकते हैं, "
            "या नज़दीकी AU शाखा से ताज़ा जानकारी ले सकते हैं।"
        ),
        "hinglish": (
            "Dhyan dein: AU Small Finance Bank ki website par abhi alag retail Education Loan product page ya rate table published nahi hai "
            "(sirf ek purana Schedule of Charges PDF hai). Padhai ke kharch ke liye aap AU ka Personal Loan ya Gold Loan options dekh sakte hain, "
            "ya AU branch se latest availability confirm kar sakte hain."
        ),
    }.get(lang, "")


def education_loan_actions(lang: str) -> list[ActionButton]:
    """Always attach clear, verified AU next-step CTAs for Education Loan inquiries."""
    labels = {
        "en": ("Explore AU Personal Loan", "Explore AU Gold Loan"),
        "hi": ("AU Personal Loan देखें", "AU Gold Loan देखें"),
        "hinglish": ("AU Personal Loan dekhein", "AU Gold Loan dekhein"),
    }.get(lang, ("Explore AU Personal Loan", "Explore AU Gold Loan"))
    return [
        ActionButton(
            id="edu_alt_personal_loan",
            label=labels[0],
            url="https://www.au.bank.in/personal-banking/personal-loan",
            kind="primary",
            role="learn",
            product="personal_loan",
        ),
        ActionButton(
            id="edu_alt_gold_loan",
            label=labels[1],
            url="https://www.au.bank.in/personal-banking/gold-loan",
            kind="secondary",
            role="learn",
            product="gold_loan",
        ),
    ]
