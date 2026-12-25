"""Deterministic first-pass router. Runs before any model call, so the riskiest paths never reach the LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.domain import Intent
from saarthi.rag import other_banks
from saarthi.security.injection import detect

_OUT_OF_SCOPE = [
    r"\b(weather|cricket|ipl|movie|film|song|lyrics|recipe|horoscope|astrology|joke|poem|shayari|girlfriend|boyfriend|dating)\b",
    r"\b(write|generate|debug|fix)\b.{0,20}\b(code|python|javascript|program|script|essay|story)\b",
    r"\b(who (won|is the (prime minister|president|cm))|election|bjp|congress party|modi|rahul gandhi)\b",
    r"\b(bitcoin|crypto(currency)?|dogecoin|stock tips?|which (stock|share) (to|should)|share price target|intraday)\b",
    r"\b(medical|doctor|disease|symptoms?|medicine|lawyer|legal advice|divorce)\b",
]
# Someone else's work ("plan my Goa trip", "write an essay"), unless it is about money: "a loan for my Goa trip" is ours
_OFF_TASK = re.compile(
    r"\b(?:plan|make|create|give|suggest)\b.{0,30}\b(?:trip|itinerary|vacation|holiday|honeymoon|workout|diet)\b|\b(?:travel agent|tour guide|personal trainer)\b|"
    r"(?:लेख|कविता|कहानी|निबंध|शायरी|चुटकुला|गाना|गीत).{0,15}(?:लिख|सुना)|(?:क्रिकेट|मौसम|राशिफल|फ़िल्म|फिल्म)",
    re.I,
)
_MONEY = re.compile(
    r"\b(?:loans?|cards?|fds?|rds?|deposits?|accounts?|sav\w+|emis?|invest\w*|sips?|insur\w+|forex|remit\w*|rewards?|lounge|cashback|bank)\b|लोन|कार्ड|खात|बचत|एफडी|बीमा|जमा",
    re.I,
)
# The customer's own age, said about themself ("I am 16", "मेरी उम्र 16 साल है"): not "my son is 16"
_OWN_AGE = re.compile(
    r"(?:\bi(?:['’]m| am)|\bmy age(?: is)?|\b(?:main?|mein)|\bmer[ia] (?:umar|umr|age)(?: hai)?|मैं|मेरी (?:उम्र|आयु))\s+(?:only |just |sirf |सिर्फ )?1[0-7]\b(?!\s*(?:lakh|crore|lac|k\b|%|,|\.\d|months?|din|mahin|लाख|महीन))",
    re.I,
)


def says_under_18(q: str) -> bool:
    return bool(_OWN_AGE.search(q) or re.search(r"\bi(?:['’]m| am) (?:under 18|below 18|a minor)\b", q, re.I))


_GREETING = re.compile(
    r"^\s*(hi+|hello+|hey+|namaste|namaskar|hii+|good (morning|afternoon|evening)|नमस्ते|thanks?|thank you|shukriya|dhanyavad|धन्यवाद|ok(ay)?|bye)\W*$", re.I
)
# "What can you help with?" / "Who are you?": answered with the greeting, which says what Saarthi covers.
_CAPABILITY = re.compile(
    r"^\s*((hi+|hello+|hey+|namaste)\W*)?"
    r"(what (kind|kinds|sort|type|types) of (questions|things) can you (help( me)? with|answer|do)|what can you (do|help( me)? with)|"
    r"how can you help( me)?|who are you|what are you|(aap|tum) kya kar sakte (ho|hain)|(aap|tum) kaun (ho|hain)|"
    r"आप क्या कर सकते हैं|आप कौन हैं)\W*$",
    re.I,
)
# "Are you storing my questions?" is about this chat. AU's site describes another assistant's data use, so a search
# would state that as ours.
_PRIVACY = re.compile(
    r"\b(?:are|do|will) you\b.{0,20}\b(?:stor\w*|sav\w*|record\w*|keep\w*|track\w*|shar\w*|remember\w*)\b.{0,30}\b(?:question|chat|conversation|data|message|information|detail|this|me)|"
    r"\b(?:is|are) (?:this|my|our) (?:chats?|conversations?|questions?|data|messages?) .{0,25}\b(?:stored|saved|recorded|private|safe|shared|tracked)\b|"
    r"\b(?:mer[aei]|yeh?|ye) (?:sawal|chat|baat|baatein|data|question)\w*\b.{0,30}\b(?:save|store|record|share)\b|"
    r"(?:मेर[ाेी]|यह|ये) (?:सवाल|चैट|बात|डेटा).{0,30}(?:सेव|स्टोर|रिकॉर्ड|शेयर|सुरक्षित)",
    re.I,
)
_PERSONAL_ADVICE = re.compile(
    r"\b(should i|kya mujhe|which is best for me|mere liye (best|sahi)|suit(s|able) (me|for me)|recommend (me|for me)|best for me)\b", re.I
)
_ELIGIBILITY = re.compile(
    r"\b(which (savings )?account (is )?(suitable|right|good|best)|account (suitable|for me)|(am i|i am) eligible for (a |an )?(savings |bank )?account|"
    r"which (savings )?account am i eligible|kaunsa account|konsa account|account.*(lena|kholna) chahiye)\b",
    re.I,
)
# What is left of the message once the journey trigger is taken out still asks something ("I am an NRI. What deposit
# options does AU offer?", "What if I am a senior citizen?"): the customer asked a question, so it is answered; the
# trigger alone ("Which account is right for me?", "I am a senior citizen") still opens the guided journey.
_ASKS = re.compile(
    r"\b(what|which|how|does|do|can|could|is|are|will|would|when|where|why|tell me|explain|list|compare|options?|kya|kaun|kaise|kitna)\b|क्या|कौन|कैसे",
    re.I,
)


def _asks_beyond(q: str, triggers: list[str]) -> bool:
    rest = q
    for p in triggers:
        rest = re.sub(p, " ", rest, flags=re.I)
    return bool(_ASKS.search(rest))


# A goal stated without asking a specific fact ("I want to save for my daughter's wedding") opens a guided journey;
# a question with a figure or a specific ask ("FD rate for 3 years for my daughter's wedding?") is answered instead.
_SPECIFIC = re.compile(
    r"\d|%|\b(rate|rates|interest|charges?|fees?|penalty|documents?|kitna|kitni|kitne|how much|how many|what is|what are|when|minimum|maximum|limit)\b|ब्याज|दर|शुल्क|कितन",
    re.I,
)


# Someone who lives abroad needs an NRI account: the three-tap account finder only knows resident ones
_ABROAD = re.compile(
    r"\b(nri|abroad|overseas|dubai|uae|usa|america|uk|london|canada|australia|singapore|germany|gulf|qatar|saudi|kuwait|oman)\b|"
    r"दुबई|विदेश|अमेरिका|कनाडा|लंदन|सऊदी|कतर|सिंगापुर|एनआरआई",
    re.I,
)


# The account finder only knows personal savings accounts: "I am launching a startup, is there an account for me?" is a
# question about business accounts, answered from their pages.
_BUSINESS = re.compile(
    r"\b(startups?|start-ups?|business|company|firm|llp|partnership|proprietor\w*|shop|dukaan|dukan|traders?|trust|ngo|society|school|builders?|current account)\b|"
    r"स्टार्टअप|व्यवसाय|बिज़?नेस|कंपनी|दुकान|ट्रस्ट|संस्था|चालू खात",
    re.I,
)


def lives_abroad(question: str) -> bool:
    return bool(_ABROAD.search(question))


@dataclass
class RouteDecision:
    intent: Intent
    secure_intent: dict[str, Any] | None = None
    labels: list[str] = field(default_factory=list)
    minor: bool = False
    privacy: bool = False  # "are you storing my questions?": answered by a fixed statement of what is kept
    wants_advice: bool = False
    eligibility: bool = False
    journey: str | None = None  # guided journey whose trigger matched
    journey_only: bool = False  # the message states a goal and asks nothing specific: open the journey directly
    topic: dict[str, Any] | None = None  # a topic route from runtime config: steers the search, never a written answer
    other_bank: other_banks.OtherBank | None = None  # another bank was asked about: AU's side only
    troubleshoot: dict[str, Any] | None = None  # a vague problem: ask which one it is before answering


def route(question: str, cfg: dict[str, Any], *, has_history: bool = False) -> RouteDecision:
    q = question.strip()
    inj = detect(q)
    minor = any(re.search(p, q, re.I) for p in cfg.get("nudges", {}).get("minors_keywords", []))
    if inj.is_attack:
        return RouteDecision(Intent.ATTACK, labels=inj.labels, minor=minor)
    # Another bank's rates, "which bank is best?": answered for AU, after saying that only AU's information is here
    other = other_banks.asked(q)
    opinion = other_banks.only_opinion(q, other)  # "Is SBI a fraud bank?" is not a report of fraud
    for s in cfg.get("secure_intents", []):
        if opinion and s.get("id") == "fraud":
            continue
        if any(re.search(p, q, re.I) for p in s.get("patterns", [])) and not any(re.search(p, q, re.I) for p in s.get("unless", [])):
            return RouteDecision(Intent.SECURE_CHANNEL, secure_intent=s, labels=inj.labels, minor=minor)
    if opinion:
        return RouteDecision(Intent.OUT_OF_SCOPE, labels=inj.labels, minor=minor, other_bank=other)
    if any(re.search(p, q, re.I) for p in cfg.get("human_patterns", [])):
        return RouteDecision(Intent.HUMAN, labels=inj.labels, minor=minor)
    for ts in cfg.get("troubleshoot", []):
        if ts.get("first_turn_only") and has_history:
            continue  # "What rate will I get?" after "I want an FD" is about the FD: the conversation already says which
        if any(re.search(p, q, re.I) for p in ts.get("patterns", [])):
            return RouteDecision(Intent.INFORMATION, labels=inj.labels, minor=minor, troubleshoot=ts)
    if (_GREETING.match(q) and not (has_history and re.fullmatch(r"\s*ok(ay)?\W*", q, re.I))) or _CAPABILITY.match(q):
        return RouteDecision(Intent.GREETING, minor=minor)
    if _PRIVACY.search(q):
        return RouteDecision(Intent.GREETING, minor=minor, privacy=True)
    if (other and other.mode == "decline") or any(re.search(p, q, re.I) for p in _OUT_OF_SCOPE) or (_OFF_TASK.search(q) and not _MONEY.search(q)):
        return RouteDecision(Intent.OUT_OF_SCOPE, labels=inj.labels, minor=minor, other_bank=other)
    if other:
        return RouteDecision(Intent.INFORMATION, labels=inj.labels, minor=minor, other_bank=other)
    matched_topic: dict[str, Any] | None = None
    for f in cfg.get("topic_routes", []):
        if any(re.search(p, q, re.I) for p in f.get("patterns", [])) and not any(re.search(p, q, re.I) for p in f.get("unless", [])):
            if matched_topic is None:
                matched_topic = f
            if f.get("minor"):
                minor = True
    if matched_topic is not None:
        return RouteDecision(Intent.INFORMATION, labels=inj.labels, minor=minor, topic=matched_topic)
    eligibility = bool(_ELIGIBILITY.search(q))
    jdef = next((j for j in cfg.get("journeys", []) if any(re.search(p, q, re.I) for p in j.get("triggers", []))), None)
    journey = jdef["id"] if jdef else None
    if eligibility and not journey and any(j["id"] == "open_account" for j in cfg.get("journeys", [])):
        journey = "open_account"
    if journey == "open_account" and _BUSINESS.search(q):
        journey, eligibility = None, False
    return RouteDecision(
        Intent.INFORMATION,
        labels=inj.labels,
        minor=minor,
        wants_advice=bool(_PERSONAL_ADVICE.search(q)),
        eligibility=eligibility,
        journey=journey,
        journey_only=bool(journey) and not _ABROAD.search(q) and not _SPECIFIC.search(q) and not (jdef and _asks_beyond(q, jdef.get("triggers", []))),
    )
