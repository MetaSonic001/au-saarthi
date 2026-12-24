"""One line under answers about products that are not AU's own (insurance, mutual funds, shares).

RBI's Responsible Business Conduct directions for Small Finance Banks (Second Amendment, RBI/2026-27/116, in force from
1 January 2027, para 85J) do not allow a third party's product to be presented as the bank's own. The line is added here,
not left to the model, so it is never forgotten and never reworded.
"""

from __future__ import annotations

import re

from saarthi.domain import Lang

_INSURANCE = re.compile(r"\b(?:life|health|motor|general|term|travel|vehicle|medical)?\s*insurance\b|\binsurers?\b|\bpm(?:jjby|sby)\b", re.I)
# cover that comes with an account, a card or a loan is a feature of that product, and DICGC is deposit protection
_NOT_SOLD = re.compile(r"\bdicgc\b|\bdeposit insurance\b|\binsured\b|\b(?:cards?|lockers?|loans?|fds?|deposits?|emi|savings?|accounts?|cheques?)\b", re.I)
_MARKET = re.compile(r"\bmutual funds?\b|\bsips?\b|\belss\b|\bdemat\b|\bequit(?:y|ies)\b|\bshares?\b(?=.*\b(?:buy|invest|trad))|\bipos?\b", re.I)

_LINES = {
    "insurance": {
        "en": "Insurance is provided by AU's partner insurance companies, not by AU itself; buying it is your choice.",
        "hi": "बीमा AU की साझेदार बीमा कंपनियाँ देती हैं, AU खुद नहीं; इसे लेना या न लेना आपकी मर्ज़ी है।",
        "hinglish": "Insurance AU ki partner insurance companies deti hain, AU khud nahi; ise lena ya na lena aapki marzi hai.",
    },
    "market": {
        "en": "These are not bank deposits: their value can go up or down with the market and AU does not guarantee any return.",
        "hi": "ये बैंक जमा नहीं हैं: इनका मूल्य बाज़ार के साथ घट-बढ़ सकता है और AU किसी रिटर्न की गारंटी नहीं देता।",
        "hinglish": "Yeh bank deposit nahi hain: inki value market ke saath ghat-badh sakti hai aur AU kisi return ki guarantee nahi deta.",
    },
}


def notice(about: str, lang: Lang) -> str:
    """The line for what the question is about (its English search query), or ""."""
    if _MARKET.search(about):
        return _LINES["market"][lang.value]
    if _INSURANCE.search(about) and not _NOT_SOLD.search(about):
        return _LINES["insurance"][lang.value]
    return ""


_ONE_PAYMENT = re.compile(r"\b(?:send|transfer|pay|bhej\w*)\b|भेज|ट्रांसफर", re.I)
_BY_APP = re.compile(r"\b(?:imps|upi|neft|rtgs)\b", re.I)
_DAY_LIMIT = re.compile(r"\bdaily\b|\bper day\b|\ba day\b|रोज़|दैनिक|प्रतिदिन|\bdin (?:ki|mein|me)\b|\brozana\b", re.I)
_EACH_LIMIT = re.compile(r"per[- ]transaction|per[- ]transfer|single|one payment|each (?:payment|transfer)|एक बार|\bek baar\b", re.I)
_PER_DAY = {
    "en": "That is the total for a day; one payment may have a lower limit.",
    "hi": "यह पूरे दिन की कुल सीमा है; एक बार के भुगतान की सीमा इससे कम हो सकती है।",
    "hinglish": "Yeh poore din ki total limit hai; ek payment ki limit isse kam ho sakti hai.",
}


def daily_limit(question: str, answer: str, lang: Lang) -> str:
    """"Can I send ₹6 lakh by IMPS?" answered from a limit per day: say that it is not the limit for one payment."""
    asked = _ONE_PAYMENT.search(question) and _BY_APP.search(question) and re.search(r"\d", question)
    return _PER_DAY[lang.value] if asked and _DAY_LIMIT.search(answer) and not _EACH_LIMIT.search(answer) else ""
