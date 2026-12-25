"""Credential firewall: detect and mask credentials and personal identifiers.

Runs on every question (also done in the browser before sending), on voice transcripts, and again before
anything is logged. The same rules are mirrored in widget/src/firewall.ts.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060-\u2064\ufeff]")

# Types that are credentials or account identifiers: the user is warned, and they are never stored.
CREDENTIAL_TYPES = {"card_number", "cvv", "otp", "pin", "password", "account_number", "aadhaar", "pan", "upi_pin"}

_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff_valid(num: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(num)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def luhn_valid(num: str) -> bool:
    total, alt = 0, False
    for ch in reversed(num):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


# Keywords (English, Hinglish, Hindi) that make a short number a secret.
_SECRET_KW = r"(?:otp|o\.t\.p|one[\s-]?time[\s-]?(?:password|code)|verification\s+code|ओटीपी)"
_PIN_KW = r"(?:m-?pin|upi\s*pin|atm\s*pin|pin(?!\s*-?code)|पिन)"
_CVV_KW = r"(?:cvv2?|cvc|card\s+verification)"
_PWD_KW = r"(?:password|passcode|passwd|pwd|पासवर्ड)"
_ACC_KW = r"(?:account|a/c|acc(?:ount)?\.?\s*no|khata|खाता|customer\s*id|cif)"

# "OTP is 1234", "OTP: 1234", and the way people report a code that just arrived: "OTP aaya hai 1234",
# "OTP mila 1234", "OTP received 1234", "ओटीपी आया है 1234".
_ARRIVED = r"(?:(?:aaya|aya|aayi|ayi|aa\s*gaya|mila|mili|received|came|arrived|आया|आई|मिला|मिली)\s*(?:hai|h|he|है)?)"
_PWD_EVENT = (
    r"(?:stolen|hacked|leaked|compromised|changed|reset|expired|forgotten|forgot|lost|blocked|locked|wrong|incorrect|"
    r"not|kya|kaise|chori|bhool|galat|reset|change|kab|for|and|nahi|nahin|"
    r"help|issue|problem|error|link|policy|rule|rules|limit|please|batao|bata)"
)
_JOIN = rf"[\s:=\-–—,]*(?:{_ARRIVED}|is|was|hai|h|है)?[\s:=\-–—,]*"

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("otp", re.compile(rf"(?i)\b{_SECRET_KW}(?![A-Za-z0-9]){_JOIN}(?:number\s*)?(\d[\d\s]{{2,13}}\d)\b")),
    ("otp", re.compile(rf"(?i)\b(\d{{4,8}})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*{_SECRET_KW}(?![A-Za-z0-9])")),
    ("cvv", re.compile(rf"(?i)\b{_CVV_KW}\b{_JOIN}(\d{{3,4}})\b")),
    ("pin", re.compile(rf"(?i)\b{_PIN_KW}(?![A-Za-z0-9]){_JOIN}(\d{{4,6}})\b")),
    ("pin", re.compile(rf"(?i)\b(\d{{4,6}})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*{_PIN_KW}(?![A-Za-z0-9])")),
    # the value is the next token, unless it is a word describing what happened to the password ("was stolen")
    # ("password is sunshine", "password: x"); with nothing joining them it must contain a digit ("password abc123"),
    # so "one time password they sent me" does not lose the word "they"
    (
        "password",
        re.compile(
            rf"(?i)\b{_PWD_KW}\b(?:\s*[:=\-–—]+\s*|\s+(?:{_ARRIVED}|is|was|hai|h|है)[\s:=\-–—,]+|[\s,]+(?=\S*\d))(?!{_PWD_EVENT}\b|(?:\[\w+ )?hidden\])(\S{{4,64}})"
        ),
    ),
    ("pan", re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b", re.I)),
    ("upi_id", re.compile(r"\b([\w.\-]{2,64}@(?:ok\w+|ybl|ibl|axl|paytm|upi|apl|aubank|au|sbi|hdfcbank|icici|kotak|yesbank)\b)", re.I)),
    ("email", re.compile(r"\b([\w.+\-]+@[\w\-]+\.[\w.\-]+)\b")),
]

_DIGIT_RUN = re.compile(r"(?<![\d,.])(\+?\d[\d\s\-]{7,26}\d)(?![\d,]|\.\d)")
_ACC_CTX = re.compile(rf"(?i){_ACC_KW}")
_CARD_CTX = re.compile(r"(?i)(card|debit|credit|कार्ड)")


@dataclass
class MaskResult:
    text: str
    found: list[str] = field(default_factory=list)

    @property
    def has_credentials(self) -> bool:
        return any(f in CREDENTIAL_TYPES for f in self.found)


def _classify_digits(digits: str, context: str) -> str | None:
    n = len(digits)
    if 10 <= n <= 12 and digits.startswith(("1800", "1860")) and not _ACC_CTX.search(context):
        return None  # a toll-free number, such as AU's own helpline
    if n == 12 and digits[0] in "23456789" and verhoeff_valid(digits):
        return "aadhaar"
    if 13 <= n <= 19 and luhn_valid(digits):
        return "card_number"
    if n == 16 and _CARD_CTX.search(context):
        return "card_number"
    if (n == 10 and digits[0] in "6789") or (n == 12 and digits.startswith("91") and digits[2] in "6789"):
        return "phone"
    if 9 <= n <= 18 and _ACC_CTX.search(context):
        return "account_number"
    if 11 <= n <= 18:
        return "account_number"  # long bare numbers are treated as possible account numbers
    return None


# People put any words between the keyword and the code ("OTP is as the following 123466"), so after the exact
# patterns every number close behind a keyword is treated as that secret, unless the words around it say it is
# something else (an amount, a year, a helpline, "10 minutes"). Mirrored in widget/src/firewall.ts.
_NEAR_CHARS = 80
_NEAR_KW: list[tuple[str, re.Pattern[str], int, int]] = [
    ("otp", re.compile(rf"(?i)(?<![A-Za-z0-9\[]){_SECRET_KW}(?![A-Za-z0-9])"), 4, 8),
    ("cvv", re.compile(rf"(?i)(?<![A-Za-z0-9\[]){_CVV_KW}(?![A-Za-z0-9])"), 3, 4),
    ("pin", re.compile(rf"(?i)(?<![A-Za-z0-9\[]){_PIN_KW}(?![A-Za-z0-9])"), 4, 6),
    ("password", re.compile(rf"(?i)(?<![A-Za-z0-9\[]){_PWD_KW}(?![A-Za-z0-9])"), 4, 12),
]
_NEAR_NUM = re.compile(r"\d(?:[ \-]?\d)+")
_NEAR_OTHER = re.compile(
    r"(?i)₹|\b(?:rs|inr|rupees?|amount|balance|limit|loan|fd|rd|deposit|salary|emi|invest\w*|sav(?:e|ings?)|debited|deducted|"
    r"withdrawn|withdrew|transferred|paid|pay|lost|gone|stolen|spent|charged|fees?|kat|kate|paise|paisa|helpline|call|dial|"
    r"pin\s*-?code|area|city|branch|ifsc)\b|रुपये|रुपए|रुपया|लोन|जमा|कॉल|हेल्पलाइन"
)
_NEAR_PREV = re.compile(r"(?i)\b(?:ending|ending\s+(?:in|with)|last|above|below|over|than|upto|up\s+to|since|year)\s*$")
_NEAR_UNIT = re.compile(
    r"(?i)^\s*(?:%|/-|rs\b|rupees?|rupaye|lakhs?|lacs?|crores?|k\b|thousand|hazaa?r|digits?|min(?:ute)?s?\b|sec(?:ond)?s?\b|"
    r"hours?|days?|months?|years?|times?|attempts?|debited\b|deducted\b|withdrawn\b|transferred\b|paid\b|spent\b|charged\b|"
    r"रुपये|रुपए|लाख|हज़ार|हजार|अंक|मिनट)"
)
# "123466 is the OTP for my card", "5678 I typed as my mpin", "742 is written near my card cvv":
# arbitrary short gap (1-7 words) between number and secret keyword (years & money words excluded).
_REVERSED = re.compile(
    rf"(?i)(?<![\d,.₹])(\d{{3,8}})(?![\d%]|[,.]\d)(?=\s+([^\d\n.!?।\[]{{1,60}}?)(?:({_SECRET_KW})|({_PIN_KW})|({_CVV_KW}))(?![A-Za-z0-9]))"
)
# "password is as follows Secret@12" OR "my password for login is sunshine" (non-event value after explicit delimiter).
_NEAR_PWD = re.compile(
    rf"(?i)(?<![A-Za-z0-9\[]){_PWD_KW}(?![A-Za-z0-9])[^\d\[\n]{{0,60}}?(?:\s((?=\S*[A-Za-z])(?=\S*\d)[^\s\[\]₹]{{6,64}})|(?:\b(?:is|was|hai|h|है)\s+|[:=]\s*)(?!{_PWD_EVENT}\b|hidden\])([A-Za-z][^\s\[\]₹,.!?]{{4,63}}))"
)


# A code read out in words ("OTP is four five two two one one", "ek do teen chaar"): four or more digit words in a row,
# in a message that names a secret.
_DIGIT_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple|shunya|ek|do|teen|tin|char|chaar|paanch|panch|chhe|chhah|che|saat|aath|nau|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पांच|पाँच|छह|छः|छे|सात|आठ|नौ)"
_SPOKEN = re.compile(rf"(?i)(?<![A-Za-z\u0900-\u097F]){_DIGIT_WORD}(?:[\s,.\-]+{_DIGIT_WORD}){{3,}}(?![A-Za-z\u0900-\u097F])")
# "the code is 123466", with no word saying what it is for: a six-digit code is an OTP unless it is a PIN code, a branch…
_BARE_CODE = re.compile(rf"(?i)(?:([A-Za-z]+)[\s\-]+)?(?<![A-Za-z])(?:code|कोड){_JOIN}(\d{{6}})(?![\d%]|[,.]\d)")
_NOT_SECRET_CODE = frozenset("pin|area|post|postal|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr".split("|"))


# "I told him 556129 which was the otp": a bare six-digit number earlier in the same sentence as the keyword.
_BEFORE_OTP = re.compile(rf"(?i)(?<![\d,.₹\-])(\d{{6}})(?![\d%]|[,.]\d)(?=([^\d\n.!?।\[]{{1,60}}?){_SECRET_KW}(?![A-Za-z0-9]))")


def _mask_near(text: str, found: list[str]) -> str:
    def before(m: re.Match[str]) -> str:
        lead = text[max(0, m.start() - 30) : m.start()]
        if _NEAR_OTHER.search(m.group(2)) or _NEAR_UNIT.match(m.group(2)) or _NEAR_OTHER.search(lead):
            return m.group(0)
        found.append("otp")
        return "[OTP hidden]"

    def spoken(m: re.Match[str]) -> str:
        found.append("otp")
        return "[OTP hidden]"

    def bare(m: re.Match[str]) -> str:
        if (m.group(1) or "").lower() in _NOT_SECRET_CODE:
            return m.group(0)
        found.append("otp")
        return m.group(0)[: m.start(2) - m.start(0)] + "[OTP hidden]"

    if any(kw.search(text) for _, kw, _, _ in _NEAR_KW):
        text = _SPOKEN.sub(spoken, text)
    text = _BARE_CODE.sub(bare, text)
    text = _BEFORE_OTP.sub(before, text)

    def rev(m: re.Match[str]) -> str:
        num = m.group(1)
        between = m.group(2)
        lead = text[max(0, m.start() - 30) : m.start()]
        if (len(num) == 4 and num.startswith(("19", "20"))) or _NEAR_OTHER.search(lead) or _NEAR_OTHER.search(between) or _NEAR_UNIT.match(between):
            return m.group(0)
        if m.group(3):
            kind, lo, hi = "otp", 4, 8
        elif m.group(4):
            kind, lo, hi = "pin", 4, 6
        else:
            kind, lo, hi = "cvv", 3, 4
        if not lo <= len(num) <= hi:
            return m.group(0)
        found.append(kind)
        return f"[{kind.upper()} hidden]"

    def pwd(m: re.Match[str]) -> str:
        grp = 1 if m.group(1) is not None else 2
        found.append("password")
        return m.group(0)[: m.start(grp) - m.start(0)] + "[PASSWORD hidden]"

    text = _NEAR_PWD.sub(pwd, _REVERSED.sub(rev, text))
    spans: dict[tuple[int, int], str] = {}
    for kind, kw, lo, hi in _NEAR_KW:
        for m in kw.finditer(text):
            window = text[m.end() : m.end() + _NEAR_CHARS]
            seg = 0
            for n in _NEAR_NUM.finditer(window):
                between, seg = window[seg : n.start()], n.end()
                if "hidden]" in between:
                    break  # this keyword's value is already masked
                start, end = m.end() + n.start(), m.end() + n.end()
                digits = re.sub(r"\D", "", n.group(0))
                after = text[end : end + 14]
                unit_hit = _NEAR_UNIT.match(after)
                if unit_hit:
                    # Skip the amount AND its unit word ("debited", "rupees") so it doesn't poison the real OTP after it.
                    seg += unit_hit.end()
                    continue
                if (
                    not lo <= len(digits) <= hi
                    or (len(digits) == 4 and digits.startswith(("19", "20")))  # a year, or the 1930 helpline
                    or _NEAR_OTHER.search(between)
                    or _NEAR_PREV.search(between)
                    or text[start - 1] in ",.₹"
                    or re.match(r"[A-Za-z\d]|[,.]\d", after)
                ):
                    continue
                spans.setdefault((start, end), kind)
    for (start, end), kind in sorted(spans.items(), reverse=True):
        found.append(kind)
        text = f"{text[:start]}[{kind.upper()} hidden]{text[end:]}"
    return text


def mask(text: str) -> MaskResult:
    """Mask secrets and identifiers. Idempotent: masked tokens look like [OTP hidden]."""
    found: list[str] = []
    # Translate Devanagari digits (०–९) to ASCII (0–9) for matching so Hindi phone/Aadhaar/OTP rules never miss them,
    # while keeping original Devanagari digits untouched when no secret/PII is found.
    cleaned = unicodedata.normalize("NFKC", _ZERO_WIDTH.sub("", text))
    out = cleaned.translate(str.maketrans("०१२३४५६७८९", "0123456789"))

    for kind, pat in PATTERNS:

        def _sub(m: re.Match[str], kind: str = kind) -> str:
            found.append(kind)
            whole = m.group(0)
            s_start = m.start(1) - m.start(0)
            s_end = m.end(1) - m.start(0)
            return f"{whole[:s_start]}[{kind.replace('_', ' ').upper()} hidden]{whole[s_end:]}"

        out = pat.sub(_sub, out)

    out = _mask_near(out, found)

    def _digits(m: re.Match[str]) -> str:
        raw = m.group(1)
        digits = re.sub(r"\D", "", raw)
        start = max(0, m.start() - 40)
        context = out[start : m.end() + 20]
        groups = [g for g in re.split(r"[\s\-]+", raw.lstrip("+")) if g]
        has_ctx = bool(_ACC_CTX.search(context) or _CARD_CTX.search(context))
        is_year_seq = len(groups) >= 2 and all(len(g) == 4 and g.startswith(("19", "20")) for g in groups)
        is_sep_amounts = (
            len(groups) >= 2
            and all(len(g) >= 5 for g in groups)
            and not (len(digits) == 10 and digits[0] in "6789")
            and not (len(digits) == 12 and digits.startswith("91") and digits[2] in "6789")
        )
        if not has_ctx:
            if is_year_seq and not (len(digits) == 12 and verhoeff_valid(digits)):
                return raw
            if is_sep_amounts:
                return raw
        kind = _classify_digits(digits, context)
        if not kind:
            return raw
        found.append(kind)
        return f"[{kind.replace('_', ' ').upper()} hidden]"

    out = _DIGIT_RUN.sub(_digits, out)
    if not found:
        return MaskResult(text=cleaned, found=[])
    return MaskResult(text=out, found=sorted(set(found)))


def credential_notice(found: list[str], lang: str = "en") -> str:
    if lang in ("hi",):
        return "आपकी सुरक्षा के लिए हमने आपका गोपनीय नंबर छिपा दिया है। OTP, PIN, CVV या पासवर्ड कभी किसी से साझा न करें — AU स्टाफ या इस सहायक से भी नहीं।"
    if lang == "hinglish":
        return "Aapki safety ke liye humne aapka secret number chhupa diya hai. OTP, PIN, CVV ya password kabhi kisi ko na batayein — AU staff ya is assistant ko bhi nahi."
    return (
        "We hid your confidential details before they were processed. Never share an OTP, PIN, CVV, "
        "password or full card number with anyone — including AU staff or this assistant."
    )
