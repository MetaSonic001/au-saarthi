"""3-tier hierarchical memory, negation/preference tracking, and async rolling compaction.

Tier 1: Typed non-PII constraints (`preferences`, `avoid_products`, `memory_ref`, `is_multi_part`) + per-person facts.
Tier 2: Rolling compact summary (<= 160 tokens), stored under a SEPARATE cache key (`sess_sum:<sid>`) with monotonic
        turn count so background `rt.defer(...)` compaction can NEVER clobber concurrent `_remember()` writes.
Tier 3: Last K verbatim turns (compact Q + 1-line A with key figures preserved).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

import structlog

log = structlog.get_logger(__name__)

_PRODUCT_NEG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("credit_card", re.compile(r"\bcredit\s*cards?\b|क्रेडिट\s*कार्ड", re.I)),
    ("personal_loan", re.compile(r"\bpersonal\s*loans?\b|पर्सनल\s*लोन", re.I)),
    ("loan", re.compile(r"\bloans?\b|लोन|कर्ज़|कर्ज", re.I)),
    ("mutual_funds", re.compile(r"\b(?:mutual\s*funds?|sips?)\b|म्यूचुअल\s*फंड", re.I)),
    ("insurance", re.compile(r"\binsurance\b|बीमा", re.I)),
    ("fd", re.compile(r"\b(?:fds?|fixed\s*deposits?)\b|एफडी", re.I)),
    ("rd", re.compile(r"\b(?:rds?|recurring\s*deposits?)\b|आरडी", re.I)),
)
_NEG_CLAUSE = re.compile(
    r"(?:avoid|don'?t\s+want|do\s+not\s+want|no\s+thanks?\s+to|not\s+interested\s+in|skip|hate|stay\s+away\s+from|"
    r"without|don'?t\s+need|never|nahi\s+chahiye|nahin\s+chahiye|mat\s+batao|nahi\s+lena|avoid\s+karna|"
    r"नहीं\s+चाहिए|मत\s+बताओ|नहीं\s+लेना|बचना\s+चाहता|बचना\s+चाहती)"
    r"[^.!?;।\n]{0,45}",
    re.I,
)
_PREF_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("risk", "low", re.compile(r"\b(?:low\s*risk|safe(?:r)?\s+(?:option|investment|return)|no\s*risk|risk[- ]?free|guaranteed\s+principal)\b|कम\s*जोखिम|सुरक्षित", re.I)),
    ("risk", "high", re.compile(r"\b(?:high\s*risk|aggressive|higher\s*returns?)\b|ज़्यादा\s*जोखिम", re.I)),
    ("liquidity", "high", re.compile(r"\b(?:liquid|anytime\s+withdraw|no\s+lock[- ]?in|instant\s+access)\b|जब\s+चाहे\s+निकाल", re.I)),
)
_MEMORY_REF = re.compile(
    r"\b(?:earlier|first\s+message|previously|before|told\s+you|mentioned|remind\s+me|what\s+i\s+said|"
    r"i\s+wanted\s+to\s+avoid|my\s+preference|based\s+on\s+(?:what|my)|as\s+i\s+said|"
    r"same\s+(?:fd|rd|amount|tenure|deposit|loan)|and\s+(?:for|what\s+would)\s+(?:i|me))\b"
    r"|pehle\s+(?:bataya|kaha|bola)|pichhle\s+message|yaad\s+dila|wahi\s+(?:fd|rd|loan)"
    r"|पहले\s+(?:बताया|कहा|बोला)|याद\s+दिला|वही\s+(?:FD|RD|लोन)",
    re.I,
)
_MULTI_PART = re.compile(
    r"(?:,\s*and\s+(?:also\s+|remind|tell|what|how|which)|;\s*(?:also|and)|"
    r"\b(?:also|plus)\s+(?:remind|tell\s+me|what|how)\b|"
    r"\band\s+(?:remind\s+me|tell\s+me\s+what\s+i)\b)",
    re.I,
)
_ACTION_TAG_MAP: dict[str, tuple[str, ...]] = {
    "credit_card": ("credit_card", "credit-card", "cc_", "card_"),
    "personal_loan": ("personal_loan", "personal-loan", "pl_"),
    "loan": ("loan", "home_loan", "personal_loan", "car_loan", "gold_loan", "business_loan"),
    "mutual_funds": ("mutual_fund", "sip", "invest"),
    "insurance": ("insurance", "life_ins", "health_ins"),
    "fd": ("fd", "fixed_deposit", "fixed-deposit"),
    "rd": ("rd", "recurring_deposit", "recurring-deposit"),
}

MAX_SUMMARY_CHARS = 650
COMPACT_SYSTEM = (
    "Update the banking chat summary in <= 120 words, plain English bullet lines. "
    "Keep exact rupee amounts, ages, incomes, EMIs, tenure choices, products asked, explicit user preferences, "
    "avoided products, and unanswered questions. Never include OTP/PIN/CVV/password/account/card/Aadhaar/PAN numbers "
    "or personal names. Output ONLY the updated summary text."
)


def summary_key(session_id: str) -> str:
    """Dedicated cache key for rolling summary so background compaction never races `_remember()`."""
    return "sess_sum:" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


def extract_preferences_and_avoidances(text: str) -> tuple[dict[str, str], list[str]]:
    """Extract coarse non-PII preferences and explicitly negated/avoided products (EN/HI/Hinglish)."""
    prefs: dict[str, str] = {}
    for key, val, pat in _PREF_PATTERNS:
        if pat.search(text or ""):
            prefs[key] = val
    avoided: list[str] = []
    for clause in _NEG_CLAUSE.finditer(text or ""):
        span = clause.group(0)
        for pid, pat in _PRODUCT_NEG_PATTERNS:
            if pat.search(span) and pid not in avoided:
                avoided.append(pid)
    return prefs, avoided


def strip_negated_clauses(text: str) -> str:
    """Remove negated product mentions before `detect_product` so 'avoid credit cards' doesn't select credit cards."""
    return _NEG_CLAUSE.sub(" ", text or "")


def update_session_constraints(sess: dict[str, Any], text: str) -> tuple[dict[str, str], list[str]]:
    """Merge newly stated preferences & avoided products into the session dict."""
    new_prefs, new_avoid = extract_preferences_and_avoidances(text)
    prefs = dict(sess.get("preferences") or {})
    prefs.update(new_prefs)
    avoid = list(dict.fromkeys([*(sess.get("avoid_products") or []), *new_avoid]))
    if prefs:
        sess["preferences"] = prefs
    if avoid:
        sess["avoid_products"] = avoid
    return prefs, avoid


def has_memory_ref(text: str) -> bool:
    return bool(_MEMORY_REF.search(text or ""))


def is_multi_part(text: str) -> bool:
    return bool(_MULTI_PART.search(text or ""))


def prior_verified_inr(turns: list[dict[str, Any]] | None) -> set[float]:
    """Extract only rupee amounts (>= ₹100) from earlier verified, answered turns.

    Used strictly on explicit memory-recall turns so prose recall of a previously verified figure
    isn't falsely rejected, without ever loosening rate/percentage provenance checks.
    """
    if not turns:
        return set()
    from saarthi.rag.verify import number_values

    out: set[float] = set()
    for t in turns:
        if not isinstance(t, dict) or t.get("status") != "answered" or not t.get("verified"):
            continue
        _, inr, _ = number_values(str(t.get("a") or ""))
        out.update(v for v in inr if v >= 100)
    return out


def should_skip_shortcut(text: str, *, has_history: bool) -> bool:
    if not has_history:
        return False
    return has_memory_ref(text) or is_multi_part(text)


def filter_avoided_actions(actions: list[Any], avoided_products: list[str] | set[str]) -> list[Any]:
    """Remove CTA buttons that pitch a product the user explicitly asked to avoid."""
    if not actions or not avoided_products:
        return actions
    needles = [n for tag in avoided_products for n in _ACTION_TAG_MAP.get(tag, (tag,))]
    out = []
    for a in actions:
        aid = str(getattr(a, "id", "") or (a.get("id") if isinstance(a, dict) else "")).lower()
        prod = str(getattr(a, "product", "") or (a.get("product") if isinstance(a, dict) else "")).lower()
        label = str(getattr(a, "label", "") or (a.get("label") if isinstance(a, dict) else "")).lower()
        url = str(getattr(a, "url", "") or (a.get("url") if isinstance(a, dict) else "")).lower()
        hay = f"{aid} {prod} {label} {url}"
        if any(n.replace("_", " ") in hay or n in hay for n in needles):
            continue
        out.append(a)
    return out


def fallback_compact(existing_summary: str, older_turns: list[dict[str, Any]]) -> str:
    """Zero-cost deterministic compaction when the LLM isn't called or fails."""
    lines = [ln.strip() for ln in (existing_summary or "").splitlines() if ln.strip()]
    for t in older_turns:
        q = str(t.get("q") or "").strip()[:100]
        a = re.sub(r"\s+", " ", str(t.get("a") or "")).strip()[:90]
        if not q:
            continue
        line = f"- Q: {q}" + (f" -> {a}" if a else "")
        if line not in lines:
            lines.append(line)
    joined = "\n".join(lines)
    while len(joined) > MAX_SUMMARY_CHARS and len(lines) > 1:
        lines.pop(0)
        joined = "\n".join(lines)
    return joined[:MAX_SUMMARY_CHARS]


async def compact_session_async(
    rt: Any,
    session_id: str,
    _session_key_fn: Any,
    turns_snapshot: list[dict[str, Any]],
    *,
    keep_recent: int = 3,
) -> None:
    """Background task (`rt.defer`): write rolling summary to its own cache key (zero race with `_remember`)."""
    if not session_id or len(turns_snapshot) <= keep_recent + 1:
        return
    try:
        skey = summary_key(session_id)
        prev = await rt.cache.get(skey)
        prev_text = str(prev.get("text") or "").strip() if isinstance(prev, dict) else ""
        prev_seq = int(prev.get("turn_seq") or 0) if isinstance(prev, dict) else 0
        older = turns_snapshot[:-keep_recent]
        turn_seq = len(turns_snapshot)
        if turn_seq <= prev_seq:
            return
        new_summary = ""
        if not rt.llm_is_fake and getattr(rt.settings, "llm_model_fast", None):
            try:
                transcript = "\n".join(f"User: {t.get('q', '')[:200]}\nBot: {str(t.get('a', ''))[:200]}" for t in older[-4:])
                res = await rt.llm.chat(
                    [
                        {"role": "system", "content": COMPACT_SYSTEM},
                        {"role": "user", "content": f"PREVIOUS SUMMARY:\n{prev_text or '(none)'}\n\nOLDER TURNS TO FOLD:\n{transcript}"},
                    ],
                    model=rt.settings.llm_model_fast,
                    json_mode=False,
                    max_tokens=180,
                    timeout=5.0,
                )
                cand = (res.text or "").strip()
                if cand:
                    new_summary = cand[:MAX_SUMMARY_CHARS]
            except Exception as exc:
                log.debug("memory.compact_llm_fallback", error=repr(exc))
        if not new_summary:
            new_summary = fallback_compact(prev_text, older[-4:])
        await rt.cache.set(skey, {"text": new_summary, "turn_seq": turn_seq}, rt.settings.session_ttl_s)
    except Exception as exc:
        log.warning("memory.compact_failed", error=repr(exc))
