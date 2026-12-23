"""Questions about other banks. Saarthi speaks only for AU: it says so in one line and answers for AU.

It never states another bank's rates or rules, never ranks banks and never runs one down (ASCI code, chapter IV: a
comparison may not denigrate a competitor). Using another bank alongside AU ("send money from HDFC to AU", "move my home
loan from SBI") is an ordinary AU question and gets no such line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# pattern → the name to show; insurers and fund houses that share a bank's name are AU's partners, not competitors
_PARTNER = r"(?!\s*(?:lombard|prudential|pru|life|ergo|general|mutual|amc|securities|direct|insurance|mf)\b)"
_NAMES: list[tuple[str, str]] = [
    (r"\bhdfc\b" + _PARTNER + r"|एचडीएफसी", "HDFC Bank"),
    (r"\bicici\b" + _PARTNER + r"|आईसीआईसीआई", "ICICI Bank"),
    (r"\bsbi\b" + _PARTNER + r"|\bstate bank\b|एसबीआई|स्टेट बैंक", "SBI"),
    (r"\baxis\b" + _PARTNER + r"|एक्सिस", "Axis Bank"),
    (r"\bkotak\b" + _PARTNER + r"|कोटक", "Kotak Mahindra Bank"),
    (r"\byes bank\b|यस बैंक", "YES Bank"),
    (r"\bpnb\b|\bpunjab national\b|पीएनबी|पंजाब नेशनल", "PNB"),
    (r"\bbank of baroda\b|\bbob bank\b|बैंक ऑफ बड़ौदा", "Bank of Baroda"),
    (r"\bcanara\b|केनरा", "Canara Bank"),
    (r"\bunion bank\b", "Union Bank"),
    (r"\bbank of india\b(?<!reserve bank of india)", "Bank of India"),
    (r"\bidfc\b", "IDFC FIRST Bank"),
    (r"\bidbi\b", "IDBI Bank"),
    (r"\bindusind\b", "IndusInd Bank"),
    (r"\bfederal bank\b", "Federal Bank"),
    (r"\brbl\b", "RBL Bank"),
    (r"\bbandhan bank\b", "Bandhan Bank"),
    (r"\bujjivan\b", "Ujjivan"),
    (r"\bequitas\b", "Equitas"),
    (r"\bjana (?:small|bank)\b", "Jana Bank"),
    (r"\bsuryoday\b", "Suryoday"),
    (r"\bunity (?:small|bank)\b", "Unity Bank"),
    (r"\bmuthoot\b|मुथूट", "Muthoot"),
    (r"\bmanappuram\b", "Manappuram"),
    (r"\bbajaj finance\b|\bbajaj finserv\b", "Bajaj Finance"),
    (r"\bpost office\b(?=.{0,30}\b(?:fd|rd|rate|scheme|deposit|se|than)\b)|\bpost office (?:fd|rd|scheme)", "the Post Office"),
]
_OTHERS = re.compile(
    r"\b(?:other|another|any other|different|rival|competitor|dusr[aei]|doosr[aei]|kisi aur|koi aur|baaki|private|government|sarkari)\s+banks?\b|"
    r"\bcompetitors?\b|(?:दूसर[ेा]|अन्य|बाकी|किसी और|सरकारी)\s+बैंक",
    re.I,
)
# "Which is the best bank in India?", "India ka sabse accha bank kaunsa hai?": a ranking, which is not Saarthi's to give
_RANKING = re.compile(
    r"\b(?:best|top|safest|worst|no\.?\s*1|number one)\s+(?:\w+\s+){0,2}banks?\b(?!\s*(?:account|a/c|fd|locker|card|branch))|\bwhich banks?\b.{0,30}\b(?:best|better|good|safe\w*|highest|most)\b|"
    r"\bsabse\s+(?:acch?a|achh?a|safe|bada|badiya|badhiya|kharab)\s+bank\b|\bkaun\s?sa\s+bank\b.{0,30}\b(?:acch?a|achh?a|best|better|behtar|safe|zyada)\b|सबसे\s+(?:अच्छा|बढ़िया|सुरक्षित|बड़ा|ख़?राब)\s+बैंक|कौन\s?सा\s+बैंक.{0,30}(?:अच्छा|बेहतर|सुरक्षित|बढ़िया|ज़्यादा)",
    re.I,
)
# Another bank as part of doing something with AU, or already the customer's own story
_USING = re.compile(
    r"\b(?:transfer\w*|send|sent|bhej\w*|move|moving|shift\w*|switch\w*|port|refinanc\w*|take\s?over|balance transfer|top.?up|link\w*|add|pay|paid|payment|"
    r"neft|rtgs|imps|upi|atms?|cheques?|autopay|mandate|beneficiary|payee|reject\w*|declin\w*|already have|i have an?|existing|chal rah[ai])\b|"
    r"ट्रांसफ़?र|भेज|एटीएम|यूपीआई|चेक|रिजेक्ट|चल रह[ाी]",
    re.I,
)
_JUDGE = re.compile(
    r"\b(?:better|best|worse|worst|vs\.?|versus|compar\w*|than|differen\w*|beat|match|instead|higher|lower|cheaper|behtar|acch?[aei]|achh?[aei]|zyada|jyada|kam|sasta|"
    r"mukable|muqable|tulna|safe\w*|trust\w*|why)\b|बेहतर|अच्छ|ज़्यादा|तुलना|मुकाबल|सुरक्षित|क्यों|या\s",
    re.I,
)
_CONTACT = re.compile(
    r"\b(?:customer care|helpline|toll.?free|phone number|contact|ifsc|branch(?:es)?|login|net\s?banking|app|statement|balance check)\b|हेल्पलाइन|कस्टमर केयर|शाखा",
    re.I,
)
_SMEAR = re.compile(
    r"\b(?:fraud\w*|scam\w*|cheat\w*|loot\w*|chor|thieves|corrupt\w*|collaps\w*|bankrupt\w*|fail(?:ed|ing)?|going to sink|doob\w*|shut(?:ting)? down|crisis|npa|lawsuit|"
    r"ceo|owner|politic\w*|bakwas|ghatiya|bekar|useless|pathetic|hate)\b|धोखा|घोटाला|चोर|डूब|बेकार|घटिया|बकवास",
    re.I,
)
_PRODUCT = re.compile(
    r"\b(?:fds?|rds?|rates?|interest|loans?|cards?|accounts?|savings?|deposits?|nri|insurance|sip|lockers?|byaj)\b|लोन|खात|कार्ड|जमा|बचत|ब्याज|एफडी|दर\b", re.I
)
_AU = re.compile(r"\bau\b|एयू", re.I)


@dataclass(frozen=True)
class OtherBank:
    names: tuple[str, ...]  # empty when only "another bank" or a ranking was meant
    mode: str  # "answer": AU's side of it; "decline": nothing AU can say (another bank's helpline, or an attack on it)

    def shown(self, lang: str) -> str:
        if not self.names:
            return {"en": "other banks", "hi": "दूसरे बैंकों", "hinglish": "doosre banks"}[lang]
        joiner = {"en": " or ", "hi": " या ", "hinglish": " ya "}[lang]
        return joiner.join(self.names[:3])


def asked(question: str) -> OtherBank | None:
    q = question or ""
    names = tuple(dict.fromkeys(n for p, n in _NAMES if re.search(p, q, re.I)))
    ranking = bool(_RANKING.search(q))
    if not (names or ranking or _OTHERS.search(q)):
        return None
    judged = ranking or bool(_JUDGE.search(q) or _SMEAR.search(q))
    if _USING.search(q) and not (judged and not re.search(r"\b(?:transfer|send|bhej\w*|take\s?over)\b|ट्रांसफ़?र|भेज", q, re.I)):
        return None
    about_au = bool(_AU.search(q))
    if not about_au and (_SMEAR.search(q) or (names and _CONTACT.search(q) and not judged)):
        return OtherBank(names, "decline")
    if ranking and not names and not about_au and not _PRODUCT.search(q):
        return OtherBank((), "decline")  # "Which is the best bank?" on its own: ask what they need
    return OtherBank(names, "answer")


def for_au(question: str, other: OtherBank) -> str:
    """The same question asked of AU, when only the other bank was named: "HDFC FD rate?" → "AU FD rate?"."""
    if other.mode != "answer" or _AU.search(question):
        return question
    if _RANKING.search(question):
        return re.sub(r"\bbanks?\b|बैंक", "AU", question, count=1, flags=re.I)
    q = question
    for p, _ in _NAMES:
        q = re.sub(rf"(?:{p})(?:\s+bank\b)?", "AU", q, flags=re.I)
    q = _OTHERS.sub("AU", q)
    return re.sub(r"\bAU(?:\s+bank)?(?:\s*(?:,|/|or|and|vs\.?|versus|ya|aur|या|और)\s*AU(?:\s+bank)?)+", "AU", q, flags=re.I)


_LEAD = {
    "en": "I only have AU's information, so I can't speak for {b}. Here's what I can tell you about AU.",
    "hi": "मेरे पास सिर्फ़ AU की जानकारी है, {b} की नहीं। AU में आपके लिए यह है:",
    "hinglish": "Mere paas sirf AU ki jaankari hai, {b} ki nahi. AU mein aapke liye yeh hai:",
}
_DECLINE = {
    "en": "I only have AU's information, so I can't comment on {b}. For that, please use the official website or helpline. "
    "If you'd like to see what AU offers, tell me what you need: a deposit, an account, a card or a loan.",
    "hi": "मेरे पास सिर्फ़ AU की जानकारी है, इसलिए {b} पर कुछ कहना सही नहीं होगा। उसके लिए उनकी आधिकारिक वेबसाइट या हेल्पलाइन देखें। "
    "AU में आपको क्या चाहिए, बताइए: FD, खाता, कार्ड या लोन?",
    "hinglish": "Mere paas sirf AU ki jaankari hai, isliye {b} par kuch kehna sahi nahi hoga. Uske liye unki official website ya helpline dekhein. "
    "AU mein aapko kya chahiye, bataiye: FD, account, card ya loan?",
}


_RANK = {
    "en": "I only have AU's information, so I can't rank banks for you. The right one depends on what you need. "
    "Tell me what that is, a deposit, an account, a card or a loan, and I'll show you exactly what AU offers for it.",
    "hi": "मेरे पास सिर्फ़ AU की जानकारी है, इसलिए बैंकों की रैंकिंग बताना सही नहीं होगा। सही बैंक आपकी ज़रूरत पर निर्भर करता है। "
    "आपको क्या चाहिए, बताइए: FD, खाता, कार्ड या लोन? AU में उसके लिए क्या है, वह दरों और शर्तों के साथ मिल जाएगा।",
    "hinglish": "Mere paas sirf AU ki jaankari hai, isliye banks ki ranking batana sahi nahi hoga. Sahi bank aapki zaroorat par depend karta hai. "
    "Aapko kya chahiye, bataiye: FD, account, card ya loan? AU mein uske liye kya hai, woh rates aur conditions ke saath mil jaayega.",
}
# Losing money or being called is about the customer's safety, whichever bank it was: those keep the emergency channels
_HAPPENED = re.compile(r"\b(?:my|me|mine|i|mera|mere|meri|mujhe|money|paise|paisa|call\w*|otp|sms|link|transaction)\b|मेर[ेाी]|मुझ|पैस|कॉल", re.I)


def only_opinion(question: str, other: OtherBank | None) -> bool:
    return other is not None and other.mode == "decline" and not _HAPPENED.search(question)


def lead(other: OtherBank, lang: str) -> str:
    return _LEAD[lang].format(b=other.shown(lang))


def decline(other: OtherBank, lang: str) -> str:
    if not other.names:
        return _RANK[lang]
    return _DECLINE[lang].format(b=other.shown(lang))


def note(other: OtherBank) -> str:
    """What the answer model is told: the opening line is added by us, so every such answer has it."""
    return (
        f"OTHER BANK. The customer mentioned {other.shown('en')}. Your reply already opens with a line saying you only have AU's information, so do not repeat "
        "that or name the other bank again, except to say 'the 7% you mentioned' for a figure they gave. Answer for AU only, as AU's own customer-service "
        "person would: what AU offers for this need, with AU's figures, tenures or conditions from the tools and SOURCES (for an FD or RD: AU's one-year rate and its "
        "highest rate with that tenure, a `lookup_rate` call for each, never a rate from `search_au`). If they gave a figure, say from which tenure AU's published rate is above it and where it is not: plain facts, no "
        "verdict. Never say or hint that another bank is worse, never rank banks, never call AU the best. End with one friendly question that lets you "
        "work out AU's figure for them (amount, tenure, need): no pressure, no urgency, never ask for a phone number or personal details."
    )
