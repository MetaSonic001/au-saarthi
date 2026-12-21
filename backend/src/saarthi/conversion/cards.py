"""Answer → action layer: approved buttons, cited calculators, eligibility finder, labelled suggestions.

Everything shown here is either fixed, compliance-approved config (button text and links) or quoted from a
cited sentence (rates). Nothing is pre-selected, nothing is added by default, and offers switch off for
minors and during secure-channel, fraud and complaint flows (RBI dark-pattern safeguards).
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.conversion.products import button, localize
from saarthi.domain import ActionButton, Card, Citation, Suggestion

_FD_Q = re.compile(r"\b(fd|fixed deposit|term deposit|एफडी|सावधि)\b", re.I)
_RD_Q = re.compile(r"\b(rd|recurring deposit)\b", re.I)
_RATE = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")


def pick_actions(ids: list[str], cfg: dict[str, Any], *, suppressed: set[str], limit: int, lang: str = "en", product: str | None = None) -> list[ActionButton]:
    out: list[ActionButton] = []
    for i in ids:
        if i in suppressed or any(b.id == i for b in out):
            continue
        b = button(cfg, i, lang, kind="primary" if not out else "secondary", product=product)
        if b:
            out.append(b)
        if len(out) >= limit:
            break
    return out


def candidate_actions(query: str, topic: str, cfg: dict[str, Any], limit: int = 6) -> list[dict[str, str]]:
    """Pre-filter approved actions by topic overlap so the model sees a short, relevant list."""
    text = f"{query} {topic}".lower()
    scored = []
    for a in cfg.get("actions", []):
        score = sum(1 for t in a.get("topics", []) if t in text)
        label = localize(a["label"], "en")
        score += sum(0.3 for w in re.findall(r"\w+", label.lower()) if len(w) > 3 and w in text)
        if score > 0:
            scored.append((score, a))
    scored.sort(key=lambda x: -x[0])
    return [{"id": a["id"], "label": localize(a["label"], "en")} for _, a in scored[:limit]]


def channel_card(secure_intent: dict[str, Any], cfg: dict[str, Any]) -> tuple[Card, list[ActionButton]]:
    chans = {c["id"]: c for c in cfg.get("channels", [])}
    items = []
    buttons = []
    for cid in secure_intent.get("channels", []):
        c = chans.get(cid)
        if not c:
            continue
        items.append({"id": cid, "label": c["label"], "hint": c.get("hint", ""), "url": c["url"]})
        buttons.append(ActionButton(id=cid, label=c["label"], url=c["url"], kind="channel", description=c.get("hint", "")))
    return Card(
        type="channels", title="Official channels", data={"items": items, "note": "No offers are shown during card-block, fraud or complaint help."}
    ), buttons


_TENURE_Q = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|saal|sal|varsh|वर्ष|साल|months?|mahine|महीने)", re.I)


def _years_in(text: str) -> float | None:
    """'2 years', '18 months', '3 saal' -> years for the illustration (0.25-10)."""
    m = _TENURE_Q.search(text or "")
    if not m:
        return None
    n = float(m.group(1))
    if m.group(2).lower().startswith(("month", "mahine", "महीने")):
        n /= 12
    return round(n, 2) if 0.25 <= n <= 10 else None


_TENURE = re.compile(r"\b\d+\s*(?:days?|months?|years?)\b", re.I)
_NOT_FD_RATE = re.compile(r"\bup\s*to\b|\btds\b|\btax\b|savings|deducted|penalty|bulk|crore|\bcr\b", re.I)


def fd_calculator_card(question: str, search_query: str, citations: list[Citation]) -> Card | None:
    """An illustrative FD calculator seeded with a rate quoted from a cited sentence."""
    if not (_FD_Q.search(question) or _FD_Q.search(search_query)) or _RD_Q.search(search_query):
        return None
    for c in citations:
        if not re.search(r"interest|rate|p\.?a|per annum|yield", c.quote, re.I):
            continue
        # Only a row of a tenure rate table can seed the calculator: "Tenures: 24 Months 1 Day to 30 Months | Interest
        # Rates (per annum): 7.60% | …". A headline ("FD rates up to 7.40%*"), a tax rule ("10% of the Total Interest
        # Earned will be deducted") or a savings rate is not an FD rate for any tenure.
        if "|" not in c.quote or not _TENURE.search(c.quote.split("|", 1)[0]) or _NOT_FD_RATE.search(c.quote):
            continue
        m = _RATE.search(c.quote.split("|", 1)[1])
        if not m:
            continue
        rate = float(m.group(1))
        if not 2.0 <= rate <= 10.0:
            continue
        return Card(
            type="fd_calculator",
            title="FD returns · illustration",
            data={
                "rate": rate,
                "rate_text": m.group(0),
                "tenure": c.quote.split("|", 1)[0].split(":", 1)[-1].strip(),
                "citation_n": c.n,
                "quote": c.quote,
                "amount": 100000,
                "years": _years_in(question) or _years_in(search_query) or 1,
                "compounding": 4,
                "disclaimer": "Illustration only, assuming quarterly compounding as on a cumulative FD. Actual maturity, TDS and premature-withdrawal penalties are as per AU's terms — check the cited page or AU's FD calculator.",
            },
        )
    return None


def eligibility_card(cfg: dict[str, Any], lang: str) -> Card:
    e = cfg.get("eligibility", {})
    labels = e.get("option_labels", {})
    qs = []
    for q in e.get("questions", []):
        qs.append(
            {
                "id": q["id"],
                "label": q["label"].get(lang, q["label"]["en"]),
                "options": [{"id": o, "label": labels.get(o, {}).get(lang, labels.get(o, {}).get("en", o))} for o in q["options"]],
            }
        )
    return Card(
        type="eligibility",
        title={"hi": "आप किन खातों के लिए पात्र हो सकते हैं", "hinglish": "Aap kin accounts ke liye eligible ho sakte hain"}.get(
            lang, "Accounts you may be eligible for"
        ),
        data={"questions": qs, "note": "3 quick taps · no personal details · general information, not advice"},
    )


def match_eligibility(cfg: dict[str, Any], answers: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    for p in cfg.get("eligibility", {}).get("products", []):
        match = p.get("match", {})
        ok = all(answers.get(k) in v for k, v in match.items() if k in answers)
        reasons = [k for k, v in match.items() if answers.get(k) in v]
        if ok and reasons:
            out.append({"name": p["name"], "url": p["url"], "matched_on": reasons})
    return out


def suggestion_for(topic: str, question: str, shown: set[str], cfg: dict[str, Any], lang: str = "en") -> Suggestion | None:
    """A labelled, optional related idea below the answer. Never above it, never pre-selected."""
    t = f"{topic} {question}".lower()
    rules = [
        (
            r"\b(fd|fixed deposit)\b",
            {
                "en": "Saving a fixed amount every month instead? You can compare with a Recurring Deposit.",
                "hi": "हर महीने तय रकम बचाना चाहते हैं? आप रेकरिंग डिपॉज़िट से तुलना कर सकते हैं।",
                "hinglish": "Har mahine fixed amount bachana hai? Aap Recurring Deposit se compare kar sakte hain.",
            },
            "rd_page",
        ),
        (
            r"\b(rd|recurring)\b",
            {
                "en": "Have a lump sum to park? You can also look at Fixed Deposits.",
                "hi": "एकमुश्त रकम है? आप फिक्स्ड डिपॉज़िट भी देख सकते हैं।",
                "hinglish": "Ek saath rakam hai? Aap Fixed Deposits bhi dekh sakte hain.",
            },
            "book_fd",
        ),
        (
            r"\bsavings? account\b",
            {
                "en": "Want to open one without visiting a branch? AU offers video KYC.",
                "hi": "शाखा गए बिना खाता खोलना चाहते हैं? AU वीडियो KYC देता है।",
                "hinglish": "Branch gaye bina account kholna hai? AU video KYC deta hai.",
            },
            "video_banking",
        ),
    ]
    for pat, text, aid in rules:
        if re.search(pat, t) and aid not in shown:
            b = button(cfg, aid, lang, kind="secondary", product="rd" if aid == "rd_page" else "fd" if aid == "book_fd" else "savings")
            if b:
                return Suggestion(text=text.get(lang) or text["en"], action=b)
    return None
