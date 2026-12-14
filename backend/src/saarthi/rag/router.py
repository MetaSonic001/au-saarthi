"""Deterministic first-pass router. Runs before any model call, so the riskiest paths never reach the LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.domain import Intent
from saarthi.security.injection import detect

_OUT_OF_SCOPE = [
    r"\b(weather|cricket|ipl|movie|film|song|lyrics|recipe|horoscope|astrology|joke|poem|shayari|girlfriend|boyfriend|dating)\b",
    r"\b(write|generate|debug|fix)\b.{0,20}\b(code|python|javascript|program|script|essay|story)\b",
    r"\b(who (won|is the (prime minister|president|cm))|election|bjp|congress party|modi|rahul gandhi)\b",
    r"\b(bitcoin|crypto(currency)?|dogecoin|stock tips?|which (stock|share) (to|should)|share price target|intraday)\b",
    r"\b(hdfc|icici|sbi|axis|kotak|yes bank|pnb|bank of baroda|idfc|indusind|federal bank|ujjivan|equitas)\b.{0,40}\b(rate|account|loan|card|fd|interest|better)\b",
    r"\b(medical|doctor|disease|symptoms?|medicine|lawyer|legal advice|divorce)\b",
]
_GREETING = re.compile(
    r"^\s*(hi+|hello+|hey+|namaste|namaskar|hii+|good (morning|afternoon|evening)|नमस्ते|thanks?|thank you|shukriya|dhanyavad|धन्यवाद|ok(ay)?|bye)\W*$", re.I
)
_PERSONAL_ADVICE = re.compile(
    r"\b(should i|kya mujhe|which is best for me|mere liye (best|sahi)|suit(s|able) (me|for me)|recommend (me|for me)|best for me)\b", re.I
)
_ELIGIBILITY = re.compile(
    r"\b(which (savings )?account (is )?(suitable|right|good|best)|account (suitable|for me)|eligible|eligibility|kaunsa account|konsa account|account.*(lena|kholna) chahiye)\b",
    re.I,
)


@dataclass
class RouteDecision:
    intent: Intent
    secure_intent: dict[str, Any] | None = None
    labels: list[str] = field(default_factory=list)
    minor: bool = False
    wants_advice: bool = False
    eligibility: bool = False


def route(question: str, cfg: dict[str, Any]) -> RouteDecision:
    q = question.strip()
    inj = detect(q)
    minor = any(re.search(p, q, re.I) for p in cfg.get("nudges", {}).get("minors_keywords", []))
    if inj.is_attack:
        return RouteDecision(Intent.ATTACK, labels=inj.labels, minor=minor)
    for s in cfg.get("secure_intents", []):
        if any(re.search(p, q, re.I) for p in s.get("patterns", [])) and not any(re.search(p, q, re.I) for p in s.get("unless", [])):
            return RouteDecision(Intent.SECURE_CHANNEL, secure_intent=s, labels=inj.labels, minor=minor)
    if any(re.search(p, q, re.I) for p in cfg.get("human_patterns", [])):
        return RouteDecision(Intent.HUMAN, labels=inj.labels, minor=minor)
    if _GREETING.match(q):
        return RouteDecision(Intent.GREETING, minor=minor)
    if any(re.search(p, q, re.I) for p in _OUT_OF_SCOPE):
        return RouteDecision(Intent.OUT_OF_SCOPE, labels=inj.labels, minor=minor)
    return RouteDecision(
        Intent.INFORMATION,
        labels=inj.labels,
        minor=minor,
        wants_advice=bool(_PERSONAL_ADVICE.search(q)),
        eligibility=bool(_ELIGIBILITY.search(q)),
    )
