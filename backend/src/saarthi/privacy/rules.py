"""The exact layer: keywords, shapes and check digits that mark a secret or a personal identifier.

Runs on every question (also done in the browser before sending), on voice transcripts, and again before
anything is logged. The same rules are mirrored in widget/src/firewall.ts.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060-\u2064\ufeff]")

_NATIVE_DIGIT = re.compile("[०-९০-৯੦-੯૦-૯୦-୯௦-௯౦-౯೦-೯൦-൯]")

# Types that are credentials or account identifiers: the user is warned, and they are never stored.
CREDENTIAL_TYPES = {"card_number", "cvv", "expiry", "otp", "pin", "password", "account_number", "aadhaar", "pan", "upi_pin", "id_number"}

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
_SECRET_KW = r"(?:[o0][\s.]{0,2}t[\s.]{0,2}p(?:s|p)?|one[\s\-]?time[\s\-]?(?:password|code|pin)|verification\s+code|ओ[\s.]{0,2}टी[\s.]{0,2}पी)"
_PIN_KW = r"(?:[mt]-?pin|m\s+pin|upi\s*pin|atm\s*pin|pin(?!\s*-?code)|पिन)"
_CVV_KW = r"(?:cvv2?|cvc|card\s+verification|सी\s?वी\s?वी)"
_PWD_KW = r"(?:password|passcode|passwd|pwd|पासवर्ड)"
_ACC_KW = r"(?:account|a/c|acc(?:ount)?\.?\s*no|khata|खाता|customer\s*id|cif)"

# "OTP is 1234", "OTP: 1234", and the way people report a code that just arrived: "OTP aaya hai 1234",
# "OTP mila 1234", "OTP received 1234", "ओटीपी आया है 1234".
_ARRIVED = r"(?:(?:aaya|aya|aayi|ayi|aa\s*gaya|mila|mili|received|came|arrived|आया|आई|मिला|मिली)\s*(?:hai|h|he|है)?)"
_PWD_EVENT = (
    r"(?:stolen|hacked|leaked|compromised|changed|reset|expired|forgotten|forgot|lost|blocked|locked|wrong|incorrect|"
    r"not|kya|kaise|chori|bhool|galat|reset|change|kab|for|and|nahi|nahin|"
    r"help|issue|problem|error|link|policy|rule|rules|limit|please|batao|bata|"
    r"here|yahan|yaha|yeh|ye|this|as|the|below|following|यह|यहाँ|यहां)"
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

_DIGIT_RUN = re.compile(r"(?<![\d,.])(\+?\d[\d\s\-]{7,26}\d)(?!\d|[,.]\d)")
_ACC_CTX = re.compile(rf"(?i){_ACC_KW}")
_CARD_CTX = re.compile(r"(?i)(card|debit|credit|कार्ड)")


# A secret already hidden, usually by the browser before sending.
HIDDEN = re.compile(r"\[(?:OTP|(?:UPI )?PIN|CVV|password|EXPIRY|CARD NUMBER|ACCOUNT NUMBER|AADHAAR|PAN|ID NUMBER) hidden\]", re.I)

_FILLER = re.compile(
    r"(?i)(?<![A-Za-z\u0900-\u0963\u0966-\u097F])(?:otps?|m?pin|cvv|password|code|number|no|card|atm|upi|aadhaa?r|pan|account|my|the|this|that|is|are|was|it|its|here|"
    r"and|write|take|note|use|enter|down|please|pls|sir|madam|hi|hello|ok|bank|got|received|i|have|you|go|mera|meri|mere|hai|h|yeh?|lo|le|yahan?|raha|rahi|"
    r"aaya|aayi|likho|likh|karo|मेरा|मेरी|ओटीपी|पिन|पासवर्ड|कोड|नंबर|यह|ये|यहाँ|यहां|है|रहा|लो|आया|लिखिए|लिखो|कृपया)(?![A-Za-z\u0900-\u0963\u0966-\u097F])|[\W_]+"
)


def only_secret(masked: str) -> bool:
    """Nothing is asked: the message holds a hidden secret and at most words around it ("write my OTP is here: [OTP hidden]")."""
    return bool(HIDDEN.search(masked)) and len(_FILLER.sub("", re.sub(r"\[[A-Za-z ]+ hidden\]", " ", masked))) < 4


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
    r"hours?|days?|months?|years?|times?|attempts?|रुपये|रुपए|लाख|हज़ार|हजार|अंक|मिनट)"
)
# "123466 is the OTP for my card": only linking words may stand between the number and the keyword.
_REVERSED = re.compile(
    rf"(?i)(?<![\d,.₹])(\d{{4,8}})\s+(?:(?:is|was|hai|h|the|this|my|mera|meri|a|code|number|as|for|from|credit|debit|card|bank|au|atm|है|मेरा|मेरी)\s+){{1,7}}"
    rf"(?:({_SECRET_KW})|({_PIN_KW}))(?![A-Za-z0-9])"
)
# "password is as follows Secret@12": the value is a later word that mixes letters with digits.
_NEAR_PWD = re.compile(rf"(?i)(?<![A-Za-z0-9\[]){_PWD_KW}(?![A-Za-z0-9])[^\d\[\n]{{0,60}}?\s((?=\S*[A-Za-z])(?=\S*\d)[^\s\[\]₹]{{6,64}})")


# A code read out in words ("OTP is four five two two one one", "ek do teen chaar"): four or more digit words in a row,
# in a message that names a secret.
_DIGIT_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple|shunya|ek|do|teen|tin|char|chaar|paanch|panch|chhe|chhah|che|saat|aath|nau|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पांच|पाँच|छह|छः|छे|सात|आठ|नौ)"
_SPOKEN = re.compile(rf"(?i)(?<![A-Za-z\u0900-\u0963\u0966-\u097F]){_DIGIT_WORD}(?:[\s,.\-]+{_DIGIT_WORD}){{3,}}(?![A-Za-z\u0900-\u0963\u0966-\u097F])")
# "the code is 123466", with no word saying what it is for: a six-digit code is an OTP unless it is a PIN code, a branch…
_BARE_CODE = re.compile(rf"(?i)(?:([A-Za-z]+)[\s\-]+)?(?<![A-Za-z])(?:code|कोड){_JOIN}(\d{{6}})(?![\d%]|[,.]\d)")
_NOT_SECRET_CODE = frozenset(
    "pin|area|post|postal|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr|hsn|sac|mcc|bsr|purpose|state|gst|category".split(
        "|"
    )
)


# "I told him 556129 which was the otp": a bare six-digit number earlier in the same sentence as the keyword.
_BEFORE_OTP = re.compile(rf"(?i)(?<![\d,.₹\-])(\d{{6}})(?![\d%]|[,.]\d)(?=([^\d\[]{{1,60}}?){_SECRET_KW}(?![A-Za-z0-9]))")


# Ways people write a secret that the rules above miss: a glued or spelt-out keyword, digits split by dots, "the code I got
# by SMS is …", identity document numbers. Group 1 is kept and group 2 hidden. Mirrored line by line in widget/src/firewall.ts
# (so no lookbehind); tests/data/masking_cases.json runs against both. The last item says which words nearby veto it.
_EXTRA: list[tuple[str, re.Pattern[str], str]] = [
    ("otp", re.compile(r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])otps?)(\d{4,8})(?!\d)""", re.I), ""),
    (
        "otp",
        re.compile(
            rf"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[]){_SECRET_KW}(?![A-Za-z0-9])[^\d\n\[]{{0,40}}?)(\d(?:\s?[.,_\/\-]\s?\d|\s\d){{3,7}})(?!\d)""",
            re.I,
        ),
        "",
    ),
    (
        "otp",
        re.compile(
            rf"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[]){_SECRET_KW}(?![A-Za-z0-9])[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{{3}}[,.]\d{{3}})(?!\d)""",
            re.I,
        ),
        "",
    ),
    (
        "otp",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my|mera|meri|the|मेरा)\s+opt(?:\s+(?:no|number|code))?[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{4,8})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "",
    ),
    (
        "otp",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my|mera|meri|login|security|access|auth|authentication|मेरा|मेरी)\s+(?:code|कोड)[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{4,8})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "other",
    ),
    ("otp", re.compile(r"""(^|[^\dA-Za-z,.₹\/+\-])(0\d{5})(?![\d%\/]|[,.\-]\d)""", re.I), "code"),
    ("otp", re.compile(r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:codes?|कोड)[^\d\n.!?।\[]{1,45}?)(\d{6})(?![\d%]|[,.]\d)""", re.I), "all"),
    (
        "otp",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:sms|texted|a\s+text|text\s+message|msg|messaged?|verify|verification|log\s?in|एसएमएस|मैसेज|लॉगिन)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])[^\d\n\[]{1,45}?)(\d{6})(?![\d%]|[,.]\d)""",
            re.I,
        ),
        "all",
    ),
    (
        "otp",
        re.compile(
            r"""(^|[^\d,.₹A-Za-z\-])(\d{6})(?![\d%]|[,.]\d)(?=[^\d\n\[]{1,45}?[^A-Za-z0-9\u0900-\u0963\u0966-\u097F](?:sms|texted|a\s+text|text\s+message|msg|messaged?|verify|log\s?in|एसएमएस|मैसेज|लॉगिन)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))""",
            re.I,
        ),
        "all",
    ),
    (
        "cvv",
        re.compile(
            r"""((?:digits?|number|code)[^\d\n]{0,12}(?:on|at|behind)\s+(?:the\s+)?back[^\d\n\[]{0,20}?)(\d{3,4})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "",
    ),
    ("cvv", re.compile(r"""((?:card|कार्ड)\s+(?:ke|के)\s+(?:peeche|piche|पीछे)[^\d\n\[]{0,20}?)(\d{3})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I), ""),
    (
        "password",
        re.compile(
            rf"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[]){_PWD_KW}\s+(?:(?:is|hai|है)\s+)?(?:here|yahan?(?:\s+hai)?|ye?h?\s+(?:raha|rahi|hai)|as\s+follows|below|यहाँ(?:\s+है)?|यह\s+रहा)\s*[:=\-]+\s*)([^\s\[]\S{{3,63}})""",
            re.I,
        ),
        "",
    ),
    (
        "password",
        re.compile(
            rf"""(user\s*(?:name|id)\s*(?:is|hai|:)?\s*(?!(?:and|or|aur|ya|password)(?![A-Za-z]))[^\s\[]+\s+(?:and\s+|aur\s+)?{_PWD_KW}\s+)(?!{_PWD_EVENT}(?![A-Za-z]))([^\s\[]\S{{3,63}})""",
            re.I,
        ),
        "",
    ),
    ("pan", re.compile(r"""(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{5}[ \-]\d{4}[ \-]?[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])"""), ""),
    (
        "pan",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])pan(?:\s*(?:card|no|number|is|hai|:))*\s*)([A-Z]{5}[ \-]?\d{4}[ \-]?[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "",
    ),
    (
        "account_number",
        re.compile(
            r"""((?:(?:customer|cust|client|user|login|net\s?banking)\s*id|cif)(?:\s*(?:no|number))?\.?[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{6,12})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "",
    ),
    ("id_number", re.compile(r"""((?:passport|पासपोर्ट)[^\d\n\[]{0,25}?)([A-Z]\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I), ""),
    ("id_number", re.compile(r"""((?:voter|epic)[^\d\n\[]{0,25}?)([A-Z]{3}\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I), ""),
    (
        "id_number",
        re.compile(
            r"""(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{2}[ \-]?\d{2}[ \-]?(?:19|20)\d{2}[ \-]?\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I
        ),
        "",
    ),
    # its number, a business tax number (GSTIN, TAN), a date of birth and a name given in so many words
    (
        "cvv",
        re.compile(
            rf"""(^|[^\d,.₹])(\d{{3,4}})(?=\s+(?:(?:is|was|hai|h|है)\s+)?(?:(?:my|the|mera|मेरा)\s+)?{_CVV_KW}(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))""", re.I
        ),
        "",
    ),
    (
        "id_number",
        re.compile(r"""(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I),
        "",
    ),
    ("id_number", re.compile(r"""(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{4}\d{5}[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""", re.I), ""),
    (
        "date_of_birth",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:dob|d\.o\.b\.?|date\s+of\s+birth|birth\s?date|born\s+on|janm\s?(?:din|tithi|tarikh|tareekh)|जन्म\s?(?:तिथि|तारीख|दिन))[^\d\n\[]{0,15}?)(\d{1,2}[\/.\- ]\d{1,2}[\/.\- ](?:19|20)\d{2})(?!\d)""",
            re.I,
        ),
        "",
    ),
    (
        "name",
        re.compile(
            r"""((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my\s+name\s+is|mera\s+na+m|मेरा\s+नाम)\s+)((?!(?:hai|h|है|and|aur|और|i|me|not|on|in|is|the|a|an|wrong|spelt|spelled|misspelled|changed|change|different|missing|printed|incorrect|galat|nahi|kaise|kya|badalna|still|shown|showing|from|main|mujhe|want|need|with|please|which|what|looking|मुझे|मैं)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))[A-Za-z\u0900-\u0963\u0970-\u097F]{2,20}(?:\s+(?!(?:hai|h|है|and|aur|और|i|me|not|on|in|is|the|a|an|wrong|spelt|spelled|misspelled|changed|change|different|missing|printed|incorrect|galat|nahi|kaise|kya|badalna|still|shown|showing|from|main|mujhe|want|need|with|please|which|what|looking|मुझे|मैं)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))[A-Za-z\u0900-\u0963\u0970-\u097F]{2,20})?)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])""",
            re.I,
        ),
        "",
    ),
]
_CODE_OTHER = re.compile(
    r"(?i)\b(?:pin\s?code|pincode|area|post(?:al)?|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr|"
    r"hsn|sac|mcc|bsr|purpose|state|gst|category|merchant|application|reference|ref|complaint|ticket|request|account|a/c)\b|पिन\s*कोड"
)
_MONEY_NEAR = re.compile(r"(?i)\b(?:debit(?!\s+card)|credited|sent|bheja|bheje|refund|cashback|price|cost|worth)\b")
_LOSS_AFTER = re.compile(
    r"(?i)^\s*(?:(?:is|are|was|were|got|has|have|been|bhi|से|se)\s+){0,3}(?:gone|lost|stolen|debit\w*|deduct\w*|withdraw\w*|taken|kat|kate|kata|nikal\w*|chal[ae]|ud|कट|निकल|गायब|चले)"
)
# "my OTP for the loan is 023442": a topic word in between, but "is" ties the number to the keyword
_LINKED = re.compile(r"(?i)(?:\b(?:is|was|are|hai)|है|[:=])\s*$|^\s*for\s+(?!an?\s)(?:[a-z]+\s+){1,4}$")
_CLAUSE = re.compile(r"(?i)\b(?:and|but|aur|lekin|so|then|limit|amount|maximum|minimum|fees?|charges?)\b|[,;.!?।\n]|और|लेकिन")
# another question after the number says nothing about the number: "log in with 731904 and what is the FD rate?"
_NEXT_ASK = re.compile(r"(?i)(?:\b(?:and|aur|but)\b|[,;.!?।\n])\s*(?=(?:what|how|which|show|tell|please|check|is|kya|batao)\b)")
_ONLY_CODE = re.compile(r"\W*\d(?:[\s\-]?\d){3,7}\W*")


def _extra(text: str, found: list[str]) -> str:
    for kind, pat, guard in _EXTRA:

        def sub(m: re.Match[str], kind: str = kind, guard: str = guard, text: str = text) -> str:
            at = m.start(2)
            around = text[max(0, m.start() - 25) : at]
            after = _NEXT_ASK.split(text[m.end(2) : m.end(2) + 25])[0]
            if guard and _CODE_OTHER.search(around):
                return m.group(0)
            if guard in ("all", "other") and (_NEAR_OTHER.search(around) or _MONEY_NEAR.search(around) or _NEAR_UNIT.match(after)):
                return m.group(0)
            if guard == "all" and (m.group(2).endswith("000") or _NEAR_OTHER.search(after) or _MONEY_NEAR.search(after) or _LOSS_AFTER.match(after)):
                return m.group(0)
            found.append(kind)
            born = f" (born {m.group(2)[-4:]})" if kind == "date_of_birth" else ""  # the age decides rates and products
            return f"{m.group(1)}[{kind.replace('_', ' ').upper()} hidden]{born}"

        text = pat.sub(sub, text)
    return text


# "my OTPs are 023442 and 556677": the second code, once the first is hidden.
_SECOND = re.compile(r"(?i)(\[OTP hidden\]\s*(?:and|or|aur|ya|&|/|,|और|या)\s*)(\d{4,8})(?![A-Za-z0-9%\u0900-\u0963\u0966-\u097F]|[,.]\d)")


def _second(text: str) -> str:
    def sub(m: re.Match[str]) -> str:
        after = _NEXT_ASK.split(text[m.end() : m.end() + 40])[0]
        if m.group(2).endswith("000") or _NEAR_UNIT.match(after) or _LOSS_AFTER.match(after) or _NEAR_OTHER.search(after) or _MONEY_NEAR.search(after):
            return m.group(0)
        return f"{m.group(1)}[OTP hidden]"

    return _SECOND.sub(sub, text)


def mentions_secret(text: str) -> bool:
    return any(kw.search(text) or f"[{kind.upper()} hidden]" in text for kind, kw, _, _ in _NEAR_KW)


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
        if len(m.group(1)) == 4 and m.group(1).startswith(("19", "20")):
            return m.group(0)
        kind = "otp" if m.group(2) else "pin"
        found.append(kind)
        return f"[{kind.upper()} hidden]" + m.group(0)[len(m.group(1)) :]

    def pwd(m: re.Match[str]) -> str:
        found.append("password")
        return m.group(0)[: m.start(1) - m.start(0)] + "[PASSWORD hidden]"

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
                if (
                    not lo <= len(digits) <= hi
                    or (len(digits) == 4 and digits.startswith(("19", "20")))  # a year, or the 1930 helpline
                    or (_NEAR_OTHER.search(between) and not (_LINKED.search(between) and not _CLAUSE.search(between)))
                    or _LOSS_AFTER.match(text[end : end + 40])
                    or _NEAR_PREV.search(between)
                    or text[start - 1] in ",.₹"
                    or re.match(r"[A-Za-z\d]|[,.]\d", after)
                    or _NEAR_UNIT.match(after)
                ):
                    continue
                spans.setdefault((start, end), kind)
    for (start, end), kind in sorted(spans.items(), reverse=True):
        found.append(kind)
        text = f"{text[:start]}[{kind.upper()} hidden]{text[end:]}"
    return text


_EXPIRY = re.compile(r"(?<![\d/.\-])(?:0?[1-9]|1[0-2])\s?[/\-]\s?(?:20)?[2-4]\d(?![\d/%]|[\-.]\d)")


# "expires December 2027", "valid till 12 27"
_EXPIRY_SAID = re.compile(
    r"((?:\bexp(?:iry|ires?|iring)?|\bvalid(?:\s+(?:till|thru|through|up\s?to|until))?|एक्सपायरी|वैध)(?![A-Za-z])[^\d\n\[]{0,15}?)"
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,'’\-]*(?:20)?[2-4]\d|(?:0?[1-9]|1[0-2])[\s.]+(?:20)?[2-4]\d|(?:0[1-9]|1[0-2])[2-4]\d)(?![\d%])",
    re.I,
)


def mask(text: str, before: str = "") -> MaskResult:
    """Mask secrets and identifiers. Idempotent: masked tokens look like [OTP hidden].
    `before` is the customer's previous message: after "my OTP is", a message that is only a number is that OTP."""
    found: list[str] = []
    typed = unicodedata.normalize("NFKC", _ZERO_WIDTH.sub("", text))
    # ०१२३ → 0123, in every Indian script (one character each); text with nothing to hide is returned as typed
    out = plain = _NATIVE_DIGIT.sub(lambda m: str((ord(m.group(0)) & 0x7F) - 0x66), typed)

    if before and _ONLY_CODE.fullmatch(out) and not re.search(r"000\W*$", out) and mentions_secret(before):
        return MaskResult(text="[OTP hidden]", found=["otp"])
    out = _extra(out, found)

    for kind, pat in PATTERNS:

        def _sub(m: re.Match[str], kind: str = kind) -> str:
            found.append(kind)
            whole = m.group(0)
            s_start = m.start(1) - m.start(0)
            s_end = m.end(1) - m.start(0)
            return f"{whole[:s_start]}[{kind.replace('_', ' ').upper()} hidden]{whole[s_end:]}"

        out = pat.sub(_sub, out)

    out = _second(_mask_near(out, found))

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
    if {"card_number", "cvv"} & set(found) or "[CARD NUMBER hidden]" in out:  # the expiry date goes with the card it was typed beside
        out, n = _EXPIRY.subn("[EXPIRY hidden]", out)
        out, in_words = _EXPIRY_SAID.subn(r"\1[EXPIRY hidden]", out)
        found += ["expiry"] * bool(n + in_words)
    return MaskResult(text=typed if out == plain else out, found=sorted(set(found)))


def credential_notice(found: list[str], lang: str = "en") -> str:
    if lang in ("hi",):
        return "आपकी सुरक्षा के लिए हमने आपका गोपनीय नंबर छिपा दिया है। OTP, PIN, CVV या पासवर्ड कभी किसी से साझा न करें — AU स्टाफ या इस सहायक से भी नहीं।"
    if lang == "hinglish":
        return "Aapki safety ke liye humne aapka secret number chhupa diya hai. OTP, PIN, CVV ya password kabhi kisi ko na batayein — AU staff ya is assistant ko bhi nahi."
    return (
        "We hid your confidential details before they were processed. Never share an OTP, PIN, CVV, "
        "password or full card number with anyone — including AU staff or this assistant."
    )
