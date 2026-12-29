"""Something went wrong for the customer, or someone may be cheating them.

The model reads what happened into a few facts (`Situation`), as the first line of its one reply. Code decides from those
facts, never from a keyword:

- what state a payment is in, and separately which security risks there are. One does not exclude the other: a payment
  can have failed and also be one the customer never made;
- what is said and which official channels are shown. The wording is fixed, and the time limits for a failed payment are
  read from AU's own Customer Compensation Policy, so they change when AU changes them.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from saarthi.domain import Chunk, Sentence
from saarthi.rag.messages import msg

MARK = "@CASE"
Known = Literal["yes", "no", "unknown"]


_MONEY_LEFT = re.compile(
    r"\b(?:debit\w*|deduct\w*|cut|taken|took|gone|went|left|charged?|lost|lose|money|amount|balance|refund\w*|back|kat\w*|kaa?t\w*|gay[aei]\w*|chal[aei]\w*|nikal\w*|"
    r"paise|paisa|wapas)\b|₹|\brs\b|कट|काट|गए|गये|गया पैस|चले|निकल|डेबिट|पैस|रुपय|रुपए|वापस|रिफंड",
    re.I,
)


class Payment(StrEnum):
    FAILED = "payment.failed"
    NOT_RECEIVED = "payment.not_received"  # it left the account, or shows success, and the other side has nothing
    PENDING = "payment.pending"
    DISPUTED = "payment.disputed"  # it went through; the customer wants it back
    UNKNOWN = "payment.unknown_status"


class Risk(StrEnum):
    UNAUTHORISED = "security.unauthorised_transaction"
    TRICKED = "security.tricked_into_paying"
    SHARED = "security.details_shared"
    SCAM = "security.scam_attempt"
    CODE = "security.unexpected_code"


class Situation(BaseModel):
    """What the customer said happened. Anything they did not say stays unknown."""

    model_config = ConfigDict(extra="ignore")

    payment: Literal["failed", "pending", "success", "unknown", "none"] = "none"
    method: Literal["upi", "imps", "card", "atm", "other", "unknown"] = "unknown"
    to: Literal["person", "merchant", "unknown"] = "unknown"
    debited: Known = "unknown"
    credited: Known = "unknown"
    authorised: Literal["yes", "no", "tricked", "unknown"] = "unknown"
    asked_for_details: Known = "unknown"  # someone wants an OTP, PIN, password, card details or money
    shared_details: Known = "unknown"
    contact: Literal["call", "message", "link", "request", "app", "none", "unknown"] = "unknown"
    unexpected_code: Known = "unknown"  # an OTP they did not ask for
    also_asks: Known = "unknown"  # the message holds another question, which the model answers after the line

    @field_validator("*", mode="before")
    @classmethod
    def _known_word(cls, value: Any, info: Any) -> Any:
        """A word outside the list says nothing we can act on."""
        word = {True: "yes", False: "no"}.get(value, value) if isinstance(value, bool) else str(value).strip().lower()
        field_ = cls.model_fields[info.field_name]
        return word if word in getattr(field_.annotation, "__args__", ()) else field_.default

    @classmethod
    def read(cls, line: str) -> Situation | None:
        """The facts in "@CASE {...}"; None when the line cannot be read."""
        data: dict[str, Any] = {}
        for part in re.findall(r"\{[^{}]*\}", line):  # now and then in two pieces: {"payment":"failed"}{"also_asks":"yes"}
            try:
                data |= json.loads(part)
            except ValueError:
                return None
        return cls.model_validate(data) if data else None

    def with_own_secret(self) -> Situation:
        """They typed their own code or card number here, beside a payment of theirs. Nobody asked them for it: that alone is
        no scam and no unexpected code. Anyone who did ask reached them somehow, and then `contact` says how."""
        if self.payment == "none" or self.contact not in ("none", "unknown"):
            return self
        return self.model_copy(update={"asked_for_details": "unknown", "unexpected_code": "unknown"})

    def as_said(self, question: str) -> Situation:
        """Money is said to have left, or not to have, only when their own words speak of it; else the reply covers both, which is true either way."""
        if self.debited == "unknown" or self.payment != "failed" or not re.search(r"[a-z\u0900-\u097f]", question, re.I) or _MONEY_LEFT.search(question):
            return self
        return self.model_copy(update={"debited": "unknown"})

    @property
    def payment_state(self) -> Payment | None:
        if self.payment == "none":
            return None
        if self.payment == "failed":
            return Payment.FAILED
        if self.payment != "pending" and self.credited == "no" and self.authorised not in ("no", "tricked"):
            return Payment.NOT_RECEIVED
        if self.payment == "pending":
            return Payment.PENDING
        if self.authorised in ("no", "tricked") or self.shared_details == "yes":
            return None  # money that went to a cheat is no payment to follow up
        return Payment.DISPUTED if self.payment == "success" else Payment.UNKNOWN

    @property
    def risks(self) -> list[Risk]:
        """The most urgent first."""
        out = []
        if self.authorised == "no":
            out.append(Risk.UNAUTHORISED)
        if self.authorised == "tricked":
            out.append(Risk.TRICKED)
        if self.shared_details == "yes":
            out.append(Risk.SHARED)
        elif self.asked_for_details == "yes" or (self.contact in ("call", "message", "link", "request", "app") and not out and self.payment_state is None):
            out.append(Risk.SCAM)
        if self.unexpected_code == "yes" and not out:
            out.append(Risk.CODE)
        return out


# ---------------------------------------------------------------------- AU's own time limits for a failed payment
@dataclass
class Limit:
    days: int  # after the day of the payment
    per_day: int  # rupees for each day of delay
    sentence: Sentence
    chunk: Chunk
    edition: str = ""  # of the policy, as printed on it: "May 2026"


_SYSTEM = {
    "upi": re.compile(r"Unified Payments Interface", re.I),
    "imps": re.compile(r"Immediate Payment (?:System|Service)", re.I),
    "atm": re.compile(r"Automated Teller Machines?", re.I),
    "card": re.compile(r"Card Transaction", re.I),
}
_EDITION = re.compile(r"Policy\W+((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*)\W{0,3}(20\d\d)")
_HEADING = re.compile(r"^\W*(?:Description:\s*)?\d+\.?\s*(?:\|\s*)?(?:Description[^:]*:\s*)?[A-Z]")
_INCIDENT = {
    ("upi", "person"): r"beneficiary account is not credited",
    ("upi", "merchant"): r"not received at merchant",
    ("imps", "person"): r"beneficiary account is not credited",
    ("atm", "unknown"): r"cash not dispensed",
    ("card", "merchant"): r"Point of Sale",
}


async def limits(reader: Any, cfg: dict[str, Any], s: Situation) -> dict[str, Limit]:
    """AU's limit for this kind of payment, by who was paid. Empty when AU's policy does not state one that can be read."""
    url = str((cfg.get("payment_problems") or {}).get("policy_url") or "")
    if not url or s.method not in _SYSTEM:
        return {}
    wanted = {to: re.compile(pat, re.I) for (method, to), pat in _INCIDENT.items() if method == s.method and (s.to in (to, "unknown") or method == "atm")}
    out: dict[str, Limit] = {}
    here = False
    chunks = await reader.chunks(url)
    dated = _EDITION.search(chunks[0].text) if chunks else None
    edition = f"{dated[1]} {dated[2]}" if dated else ""
    for chunk in chunks:
        for sentence in chunk.sentences:
            text = sentence.text
            if named := next((m for m, pat in _SYSTEM.items() if pat.search(text)), ""):
                here = named == s.method
            elif here and len(text) < 90 and _HEADING.search(text) and "T +" not in text:
                here = False  # the next payment system of the table
            if not here:
                continue
            days, pay = re.findall(r"T\s*\+\s*(\d+)\s*days?", text), re.search(r"(\d+)\s*/-\s*per day", text)
            if not pay or not days or len(set(days)) != 1:
                continue
            for to, pat in wanted.items():
                if to not in out and pat.search(text):
                    out[to] = Limit(int(days[0]), int(pay[1]), sentence, chunk, edition)
    return out


# ---------------------------------------------------------------------- what is said
_SAY: dict[str, dict[str, str]] = {
    Risk.UNAUTHORISED: {
        "en": "You did not make this payment, so report it to AU right now and ask them to block your card and UPI. Then call 1930, the national cyber crime helpline. The sooner it is reported, the better the chance of limiting the loss.",
        "hi": "यह भुगतान आपने नहीं किया है, इसलिए अभी AU को इसकी जानकारी दें और अपना कार्ड और UPI ब्लॉक करवाएँ। फिर राष्ट्रीय साइबर क्राइम हेल्पलाइन 1930 पर कॉल करें। जितनी जल्दी रिपोर्ट करेंगे, नुकसान रोकने की संभावना उतनी ज़्यादा होगी।",
        "hinglish": "Yeh payment aapne nahi kiya hai, isliye abhi AU ko report kijiye aur apna card aur UPI block karwaiye. Phir national cyber crime helpline 1930 par call kijiye. Jitni jaldi report karenge, nuksaan rokne ka chance utna zyada hoga.",
    },
    Risk.TRICKED: {
        "en": "It sounds like you were tricked into this payment, which is fraud. Call 1930, the national cyber crime helpline, right now and report it to AU too. The sooner it is reported, the better the chance of limiting the loss.",
        "hi": "लगता है आपसे धोखे से भुगतान करवाया गया है, और यह धोखाधड़ी है। अभी राष्ट्रीय साइबर क्राइम हेल्पलाइन 1930 पर कॉल करें और AU को भी रिपोर्ट करें। जितनी जल्दी रिपोर्ट करेंगे, नुकसान रोकने की संभावना उतनी ज़्यादा होगी।",
        "hinglish": "Lagta hai aapse dhokhe se payment karwaya gaya hai, aur yeh fraud hai. Abhi national cyber crime helpline 1930 par call kijiye aur AU ko bhi report kijiye. Jitni jaldi report karenge, nuksaan rokne ka chance utna zyada hoga.",
    },
    Risk.SHARED: {
        "en": "Act now, because the details you shared can be used to take your money. Block your card and UPI in the AU 0101 app or through customer care, then change your PIN and passwords. If any money has gone, call 1930 straight away.",
        "hi": "अभी कदम उठाएँ, क्योंकि आपकी दी हुई जानकारी से आपके पैसे निकाले जा सकते हैं। AU 0101 ऐप या ग्राहक सेवा से अपना कार्ड और UPI ब्लॉक करें, फिर अपना PIN और पासवर्ड बदलें। अगर पैसे गए हैं, तो तुरंत 1930 पर कॉल करें।",
        "hinglish": "Abhi action lijiye, kyunki aapki di hui details se aapke paise nikaale ja sakte hain. AU 0101 app ya customer care se apna card aur UPI block kijiye, phir apna PIN aur password badliye. Agar paise gaye hain, to turant 1930 par call kijiye.",
    },
    "scam_request": {
        "en": "This looks like a scam. Decline the request and don't enter your UPI PIN: a PIN is only for sending money, never for receiving it. If you already entered it and money left your account, tell AU right away. Report it here:",
        "hi": "यह धोखाधड़ी लगती है। इस अनुरोध को अस्वीकार करें और अपना UPI PIN न डालें: PIN सिर्फ़ पैसे भेजने के लिए होता है, पाने के लिए कभी नहीं। अगर आपने PIN डाल दिया है और खाते से पैसे चले गए हैं, तो तुरंत AU को बताएँ। यहाँ रिपोर्ट करें:",
        "hinglish": "Yeh scam lagta hai. Is request ko decline kijiye aur apna UPI PIN mat daaliye: PIN sirf paise bhejne ke liye hota hai, paane ke liye kabhi nahi. Agar aapne PIN daal diya hai aur account se paise chale gaye hain, to turant AU ko bataiye. Yahan report kijiye:",
    },
    "scam_link": {
        "en": "This looks like a scam. Don't open any link in it again, and don't type an OTP, PIN, CVV, password or card details on a page it leads to. AU never asks for these through a link or a message. If you already entered something, block your card and UPI now. Report it here:",
        "hi": "यह धोखाधड़ी लगती है। इसमें दिया कोई लिंक दोबारा न खोलें, और उससे खुले पेज पर OTP, PIN, CVV, पासवर्ड या कार्ड की जानकारी न भरें। AU लिंक या मैसेज से यह सब कभी नहीं माँगता। अगर आपने कुछ भर दिया है, तो अभी अपना कार्ड और UPI ब्लॉक करें। यहाँ रिपोर्ट करें:",
        "hinglish": "Yeh scam lagta hai. Ismein diya koi link dobara mat kholiye, aur us page par OTP, PIN, CVV, password ya card details mat bhariye. AU link ya message se yeh sab kabhi nahi maangta. Agar aapne kuch bhar diya hai, to abhi apna card aur UPI block kijiye. Yahan report kijiye:",
    },
    "shared_and_lost": {
        "en": "Then change your PIN and passwords, because the details you shared can be used again.",
        "hi": "इसके बाद अपना PIN और पासवर्ड बदलें, क्योंकि आपकी दी हुई जानकारी का दोबारा इस्तेमाल हो सकता है।",
        "hinglish": "Iske baad apna PIN aur password badliye, kyunki aapki di hui details dobara use ho sakti hain.",
    },
    Risk.CODE: {
        "en": "Don't share that code with anyone, including bank staff. An OTP you did not ask for can mean that someone is trying to use your details. If you see a payment or login that is not yours, report it to AU right away.",
        "hi": "वह कोड किसी को न बताएँ, बैंक के कर्मचारी को भी नहीं। बिना माँगे आया OTP इस बात का संकेत हो सकता है कि कोई आपकी जानकारी इस्तेमाल करने की कोशिश कर रहा है। अगर कोई ऐसा भुगतान या लॉगिन दिखे जो आपका नहीं है, तो तुरंत AU को रिपोर्ट करें।",
        "hinglish": "Woh code kisi ko mat bataiye, bank staff ko bhi nahi. Bina maange aaya OTP is baat ka sign ho sakta hai ki koi aapki details use karne ki koshish kar raha hai. Agar koi aisa payment ya login dikhe jo aapka nahi hai, to turant AU ko report kijiye.",
    },
    Payment.FAILED: {
        "en": "Your money was taken but the payment did not go through. That is a failed payment, and on its own it is not a sign of fraud.",
        "hi": "आपके पैसे कटे, लेकिन भुगतान पूरा नहीं हुआ। यह एक असफल भुगतान है, और सिर्फ़ इससे धोखाधड़ी का संकेत नहीं मिलता।",
        "hinglish": "Aapke paise kate, lekin payment poora nahi hua. Yeh ek failed payment hai, aur sirf isse fraud ka sign nahi milta.",
    },
    "failed_unsaid": {  # they did not say whether money left
        "en": "A payment that did not go through is not, on its own, a sign of fraud. If no money left your account, you can simply try again. If money did leave, it is a failed payment and it should come back.",
        "hi": "जो भुगतान पूरा नहीं हुआ, सिर्फ़ उससे धोखाधड़ी का संकेत नहीं मिलता। अगर पैसे नहीं कटे, तो आप फिर से भुगतान कर सकते हैं। अगर पैसे कटे हैं, तो यह असफल भुगतान है और पैसा वापस आना चाहिए।",
        "hinglish": "Jo payment poora nahi hua, sirf usse fraud ka sign nahi milta. Agar paise nahi kate, to aap phir se payment kar sakte hain. Agar paise kate hain, to yeh failed payment hai aur paisa wapas aana chahiye.",
    },
    Payment.NOT_RECEIVED: {
        "en": "Your payment has not reached the other side yet. That is usually a payment problem, and on its own it is not a sign of fraud.",
        "hi": "आपका भुगतान अभी सामने वाले तक नहीं पहुँचा है। यह आमतौर पर भुगतान की समस्या होती है, और सिर्फ़ इससे धोखाधड़ी का संकेत नहीं मिलता।",
        "hinglish": "Aapka payment abhi saamne wale tak nahi pahuncha hai. Yeh aam taur par payment ki problem hoti hai, aur sirf isse fraud ka sign nahi milta.",
    },
    "not_debited": {
        "en": "The payment failed and no money was taken, so there is nothing to get back. You can try the payment again.",
        "hi": "भुगतान असफल रहा और पैसे नहीं कटे, इसलिए कुछ वापस आना बाकी नहीं है। आप फिर से भुगतान कर सकते हैं।",
        "hinglish": "Payment fail hua aur paise nahi kate, isliye kuch wapas aana baaki nahi hai. Aap phir se payment kar sakte hain.",
    },
    Payment.PENDING: {
        "en": "This payment is still being processed. Check its status in the app you paid from, and don't pay again until it shows success or failed.",
        "hi": "यह भुगतान अभी प्रोसेस हो रहा है। जिस ऐप से भुगतान किया था उसमें स्थिति देखें, और जब तक सफल या असफल न दिखे, दोबारा भुगतान न करें।",
        "hinglish": "Yeh payment abhi process ho raha hai. Jis app se payment kiya tha usmein status dekhiye, aur jab tak success ya failed na dikhe, dobara payment mat kijiye.",
    },
    Payment.UNKNOWN: {
        "en": "First check the payment's status in the app you paid from. It will show whether it succeeded, failed or is still pending.",
        "hi": "पहले उस ऐप में भुगतान की स्थिति देखें जिससे भुगतान किया था। वहाँ दिखेगा कि भुगतान सफल हुआ, असफल रहा या अभी बाकी है।",
        "hinglish": "Pehle us app mein payment ka status dekhiye jisse payment kiya tha. Wahan dikhega ki payment success hua, fail hua ya abhi pending hai.",
    },
    "disputed_person": {
        "en": "A payment that went through is not reversed automatically. Tell AU at once, raise a complaint on that transaction in the app you paid from, and ask the person who received it to send it back.",
        "hi": "जो भुगतान पूरा हो चुका है, वह अपने आप वापस नहीं होता। तुरंत AU को बताएँ, जिस ऐप से भुगतान किया था उसमें उस लेन-देन पर शिकायत दर्ज करें, और जिसे पैसे मिले हैं उससे लौटाने को कहें।",
        "hinglish": "Jo payment poora ho chuka hai, woh apne aap wapas nahi hota. Turant AU ko bataiye, jis app se payment kiya tha usmein us transaction par complaint daliye, aur jise paise mile hain usse wapas karne ko kahiye.",
    },
    "disputed_merchant": {
        "en": "A payment that went through is not reversed automatically. Ask the seller for a refund first. If they refuse or don't reply, raise a dispute on that transaction in the app you paid from, or with AU.",
        "hi": "जो भुगतान पूरा हो चुका है, वह अपने आप वापस नहीं होता। पहले विक्रेता से रिफंड माँगें। अगर वे मना करें या जवाब न दें, तो जिस ऐप से भुगतान किया था उसमें या AU के पास उस लेन-देन पर शिकायत दर्ज करें।",
        "hinglish": "Jo payment poora ho chuka hai, woh apne aap wapas nahi hota. Pehle seller se refund maangiye. Agar woh mana karein ya jawab na dein, to jis app se payment kiya tha usmein ya AU ke paas us transaction par dispute daliye.",
    },
    "limit_person": {
        "en": "If {method} money does not reach the other person, AU's policy{edition} is an automatic reversal within {days} of the payment, and ₹{pay} for each day of delay after that. {cite}",
        "hi": "अगर {method} का पैसा सामने वाले तक नहीं पहुँचता, तो AU की नीति{edition} के अनुसार वह भुगतान के {days} के अंदर अपने आप लौटना चाहिए, और उसके बाद देरी के हर दिन के ₹{pay} मिलते हैं। {cite}",
        "hinglish": "Agar {method} ka paisa saamne wale tak nahi pahunchta, to AU ki policy{edition} ke hisaab se woh payment ke {days} ke andar apne aap wapas aana chahiye, aur uske baad deri ke har din ke ₹{pay} milte hain. {cite}",
    },
    "limit_merchant": {
        "en": "If a shop or website does not get the payment confirmation, AU's policy{edition} is an automatic reversal within {days}, and ₹{pay} for each day of delay after that. {cite}",
        "hi": "अगर दुकान या वेबसाइट को भुगतान की पुष्टि नहीं मिलती, तो AU की नीति{edition} के अनुसार पैसा {days} के अंदर अपने आप लौटना चाहिए, और उसके बाद देरी के हर दिन के ₹{pay} मिलते हैं। {cite}",
        "hinglish": "Agar shop ya website ko payment confirmation nahi milta, to AU ki policy{edition} ke hisaab se paisa {days} ke andar apne aap wapas aana chahiye, aur uske baad deri ke har din ke ₹{pay} milte hain. {cite}",
    },
    "limit_unknown": {
        "en": "If an ATM took the money but gave no cash, AU's policy{edition} is a reversal within {days}, and ₹{pay} for each day of delay after that. {cite}",
        "hi": "अगर ATM ने पैसे काटे लेकिन कैश नहीं दिया, तो AU की नीति{edition} के अनुसार पैसा {days} के अंदर लौटना चाहिए, और उसके बाद देरी के हर दिन के ₹{pay} मिलते हैं। {cite}",
        "hinglish": "Agar ATM ne paise kaate lekin cash nahi diya, to AU ki policy{edition} ke hisaab se paisa {days} ke andar wapas aana chahiye, aur uske baad deri ke har din ke ₹{pay} milte hain. {cite}",
    },
    "not_back": {
        "en": "If it is not back by then, raise a complaint in the app you paid from or with AU, and keep the transaction ID ready.",
        "hi": "अगर तब तक पैसा न लौटे, तो जिस ऐप से भुगतान किया था उसमें या AU के पास शिकायत दर्ज करें, और ट्रांज़ैक्शन ID तैयार रखें।",
        "hinglish": "Agar tab tak paisa wapas na aaye, to jis app se payment kiya tha usmein ya AU ke paas complaint daliye, aur transaction ID taiyaar rakhiye.",
    },
    "ask_au": {
        "en": "Ask AU when to expect the money back, or raise a complaint in the app you paid from. Keep the transaction ID ready.",
        "hi": "पैसा कब लौटेगा, यह AU से पूछें, या जिस ऐप से भुगतान किया था उसमें शिकायत दर्ज करें। ट्रांज़ैक्शन ID तैयार रखें।",
        "hinglish": "Paisa kab wapas aayega, yeh AU se poochiye, ya jis app se payment kiya tha usmein complaint daliye. Transaction ID taiyaar rakhiye.",
    },
    "in_case": {
        "en": "If money left your account without your permission, or you gave someone a code or password, report it to AU and call 1930 straight away.",
        "hi": "अगर आपकी अनुमति के बिना खाते से पैसे गए हैं, या आपने किसी को कोड या पासवर्ड दिया है, तो तुरंत AU को रिपोर्ट करें और 1930 पर कॉल करें।",
        "hinglish": "Agar aapki permission ke bina account se paise gaye hain, ya aapne kisi ko code ya password diya hai, to turant AU ko report kijiye aur 1930 par call kijiye.",
    },
}  # fmt: skip
_DAYS = {"en": ("{} day", "{} days"), "hi": ("{} दिन", "{} दिनों"), "hinglish": ("{} din", "{} din")}
_NEXT = {
    "shared": {"en": "I already shared the OTP", "hi": "मैंने OTP बता दिया है", "hinglish": "Maine OTP bata diya hai"},
    "gone": {"en": "Money was taken without my permission", "hi": "मेरी अनुमति के बिना पैसे कट गए", "hinglish": "Meri permission ke bina paise kat gaye"},
}
SECURITY_CHANNELS = ["report_fraud", "helpline", "cybercrime"]
PAYMENT_CHANNELS = ["helpline", "grievance"]


@dataclass
class Handling:
    """What the policy decides for one situation."""

    text: str  # with the ids of its sources
    channels: list[str]
    labels: list[str]  # for the logs and the console
    ask_next: list[str] = field(default_factory=list)
    secure: bool = False
    more: bool = False  # the message also asks something the model answers


def in_case(lang: str) -> str:
    return _SAY["in_case"][lang]


def handle(s: Situation, lang: str, found: dict[str, Limit], cite: Any) -> Handling | None:
    """`cite` turns a sentence of AU's into the id its source is listed under. None: nothing here to act on."""
    state, risks = s.payment_state, s.risks
    if state is None and not risks:
        return None
    say = lambda key: _SAY[key][lang]  # noqa: E731
    lost = {Risk.UNAUTHORISED, Risk.TRICKED} & set(risks)
    scam = say("scam_link") if s.contact in ("link", "message") else say("scam_request") if s.contact == "request" else msg("scam", lang)
    parts = [scam if r is Risk.SCAM else say("shared_and_lost" if r is Risk.SHARED and lost else r) for r in risks]
    if state is not None:
        parts.append(_payment(s, state, lang, found, cite))
    channels = [*(SECURITY_CHANNELS if risks else []), *(PAYMENT_CHANNELS if state is not None else [])]
    ask = []
    if Risk.SCAM in risks and s.shared_details == "unknown":
        ask.append(_NEXT["shared"][lang])
    if not lost and s.debited != "no" and state in (None, Payment.UNKNOWN):
        ask.append(_NEXT["gone"][lang])
    if len(parts) > 1 or s.also_asks == "yes":  # "report it here:" belongs above the buttons, not above the next paragraph
        parts = [re.sub(r":$", "।" if lang == "hi" else ".", p) for p in parts]
    return Handling(
        "\n\n".join(parts), list(dict.fromkeys(channels)), [*risks, *([state] if state else [])], ask, secure=bool(risks), more=s.also_asks == "yes"
    )


def _payment(s: Situation, state: Payment, lang: str, found: dict[str, Limit], cite: Any) -> str:
    say = lambda key: _SAY[key][lang]  # noqa: E731
    if state is Payment.DISPUTED:
        return say("disputed_merchant" if s.to == "merchant" else "disputed_person")
    if state is Payment.FAILED and s.debited == "no":
        return say("not_debited")
    lines: list[str] = []
    for to, limit in found.items():
        one, many = _DAYS[lang]
        edition = f" ({limit.edition})" if limit.edition and not lines else ""  # said once
        days = (one if limit.days == 1 else many).format(limit.days)
        lines.append(say(f"limit_{to}").format(method=s.method.upper(), days=days, pay=limit.per_day, cite=cite(limit), edition=edition))
    lines.append(say("not_back" if lines else "ask_au"))
    opening = "failed_unsaid" if state is Payment.FAILED and s.debited != "yes" else state
    return f"{say(opening)}\n\n{' '.join(lines)}"
