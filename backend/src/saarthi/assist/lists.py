""" "Which credit cards does AU offer?" answered from the product list itself, so that none is missed and none is made up."""

from __future__ import annotations

import re

from saarthi.agent.ledger import EvidenceLedger
from saarthi.assist.shelf import Shelf
from saarthi.domain import Answer, AnswerStatus, Intent, Lang
from saarthi.factsheets.governance import ANNUAL_FEE, Ruling, rupees
from saarthi.factsheets.store import Sheet

_FAMILY = (
    ("credit_card", re.compile(r"\bcredit cards?\b|क्रेडिट कार्ड", re.I)),
    ("debit_card", re.compile(r"\bdebit cards?\b|डेबिट कार्ड", re.I)),
    ("savings", re.compile(r"\bsavings? accounts?\b|बचत खात|सेविंग्स? अकाउंट", re.I)),
    ("current", re.compile(r"\bcurrent accounts?\b|चालू खात|करंट अकाउंट", re.I)),
)
_LIST = re.compile(
    r"\b(?:which|what|list|show|all|types?|kinds?|how many|options?|kaun\s?-?(?:kaun)?\s?-?s[aei]|kitne|kya kya)\b|कौन[- ]?कौन|कौन[- ]?स[ेीा]|कितने|सूची", re.I
)
# What is left of a plain request for the list once the product's name is taken out: no need, no person, no product
_SMALL = frozenset(
    "which what list show me all the of types type kinds kind how many options option are is there do does did you au bank banks small finance offer offers "
    "offered offering have has provide provides available can i get currently now please tell about give full complete different various your in a an at and "
    "from its s "
    "paas pas kaun kaunse kaunsa kaunsi konse se si kitne kya kitni hai hain ke ki ka mein par deta dete deti milte milta milti bataiye batao batayein sab sabhi".split()
)
_SMALL_HI = frozenset("कौन कौनसे कौनसा कौनसी से सा सी कितने क्या है हैं के की का में पर देता देते देती मिलते मिलता बताइए बताओ सब सभी बैंक एयू कौन-कौन".split())
_SAY = {
    "count": {"en": "AU's site lists {n} {what}.", "hi": "AU की साइट पर {n} {what} हैं।", "hinglish": "AU ki site par {n} {what} hain."},
    "free": {"en": "No yearly fee", "hi": "कोई सालाना फीस नहीं", "hinglish": "Koi yearly fee nahi"},
    "fee": {"en": "With a yearly fee (GST extra)", "hi": "सालाना फीस वाले (GST अलग)", "hinglish": "Yearly fee wale (GST alag)"},
    "see": {"en": "Others: see the card's page for its fee", "hi": "बाकी: फीस कार्ड के पेज पर देखें", "hinglish": "Baaki: fee card ke page par dekhein"},
    "differ": {"en": "AU's own documents give two fees", "hi": "AU के दस्तावेज़ दो अलग फीस बताते हैं", "hinglish": "AU ke documents do alag fees batate hain"},
    "only": {"en": "Only for certain people", "hi": "सिर्फ़ कुछ लोगों के लिए", "hinglish": "Sirf kuch logon ke liye"},
    "for": {"en": "{name} (for {who})", "hi": "{name} ({who})", "hinglish": "{name} ({who})"},
    "ask": {
        "en": "What would you use it for most: groceries, fuel, travel or online shopping?",
        "hi": "आप इसे सबसे ज़्यादा किस पर इस्तेमाल करेंगे: किराना, पेट्रोल, यात्रा या ऑनलाइन शॉपिंग?",
        "hinglish": "Aap ise sabse zyada kis par use karenge: kirana, petrol, travel ya online shopping?",
    },
    "ask_other": {"en": "Which one would you like to know more about?", "hi": "आप किसके बारे में जानना चाहेंगे?", "hinglish": "Aap kiske baare mein jaanna chahenge?"},
}  # fmt: skip
_WHAT = {
    "credit_card": {"en": "credit cards", "hi": "क्रेडिट कार्ड", "hinglish": "credit cards"},
    "debit_card": {"en": "debit cards", "hi": "डेबिट कार्ड", "hinglish": "debit cards"},
    "savings": {"en": "savings accounts and programmes", "hi": "बचत खाते और प्रोग्राम", "hinglish": "savings accounts aur programmes"},
    "current": {"en": "current accounts", "hi": "चालू खाते", "hinglish": "current accounts"},
}


def asked(question: str) -> str:
    """The family whose whole list is wanted, or "". A need ("for travel") makes it a choice, which is another answer."""
    family = [(fid, pat) for fid, pat in _FAMILY if pat.search(question)]
    if len(family) != 1 or not _LIST.search(question):
        return ""
    rest = family[0][1].sub(" ", question)
    latin = {w for w in re.findall(r"[a-z]+", rest.lower()) if w not in _SMALL}
    hindi = {w for w in re.findall(r"[\u0900-\u0963\u0966-\u097F]+", rest) if w not in _SMALL_HI}
    return "" if latin or hindi or re.search(r"\d", rest) else family[0][0]


def _both(r: Ruling, ledger: EvidenceLedger) -> str:
    return "/".join(f"{r.shown(s.value)} [{ledger.add_source(s.sentence, s.chunk)}]" for s in r.sources())


def _short(sheet: Sheet) -> str:
    return re.sub(r"\s+(?:Metal\s+)?(?:Credit|Debit) Cards?$", "", sheet.name)


async def build(shelf: Shelf, family: str, lang: Lang) -> Answer | None:
    sheets = list({s.name: s for s in await shelf.family(family) if s.family == family}.values())
    if len(sheets) < 3:
        return None
    L, ledger, lines = lang.value, EvidenceLedger(), []
    if family == "credit_card":
        figures = await shelf.figures(sheets)
        fee = {s.id: figures.get((s.id, ANNUAL_FEE)) for s in sheets}
        source: dict[str, str] = {}
        for s in sheets:
            if hit := next(((sentence, chunk) for f, sentence, chunk in await shelf.facts(s) if f.attribute == "annual_fee"), None):
                source[s.id] = f" [{ledger.add_source(*hit)}]"
        differ = {r.product.id: r for r in shelf.rulings(set(fee)) if r.attribute == ANNUAL_FEE and r.unresolved}
        open_ = [s for s in sheets if not s.only_for]
        paid = sorted((s for s in open_ if fee[s.id]), key=lambda s: fee[s.id] or 0)
        groups = [
            ("free", [f"{_short(s)}{source.get(s.id, '')}" for s in open_ if fee[s.id] == 0]),
            ("fee", [f"{_short(s)} {rupees(fee[s.id] or 0)}{source.get(s.id, '')}" for s in paid]),
            ("differ", [f"{_short(s)} {_both(differ[s.id], ledger)}" for s in open_ if s.id in differ]),
            ("see", [_short(s) for s in open_ if fee[s.id] is None and s.id not in differ]),
            ("only", [_SAY["for"][L].format(name=_short(s), who=s.only_for) for s in sheets if s.only_for]),
        ]
        lines = [f"- **{_SAY[key][L]}:** {', '.join(names)}" for key, names in groups if names]
    else:
        lines = [f"- {_short(s)}" for s in sorted(sheets, key=lambda s: s.name)]
    head = _SAY["count"][L].format(n=len(sheets), what=_WHAT[family][L])
    text = f"{head}\n\n" + "\n".join(lines) + f"\n\n{_SAY['ask' if family == 'credit_card' else 'ask_other'][L]}"
    citations, order = ledger.build_citations(list(dict.fromkeys(re.findall(r"\[(S\d+)\]", text))))
    text = re.sub(r"\[(S\d+)\]", lambda m: f"[{order[m[1]]}]", text)
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=citations, verified=True)
