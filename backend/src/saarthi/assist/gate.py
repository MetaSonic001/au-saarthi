"""The gate between the model and the customer: nothing is shown before it is checked.

The model's text arrives in pieces. The gate waits for a whole sentence, bullet or table, and lets it through only when

1. every figure and product claim is backed by the source it cites (rag/verify.py, rag/claims.py), and so are the words
   that widen it: "for all", "no limit", "exempt" (assist/scope.py);
2. a "lowest", "more" or "cheaper" agrees with the figures of the products it speaks of;
3. it does not contradict a sentence already shown;
4. it does not choose a figure on which AU's own documents disagree (factsheets/governance.py): that is said instead.

A sentence without a source waits for the one that completes it, so a claim and its condition are judged together. What
fails is held back, with the reason; the caller may have it written again once. When the text ends, conditions that belong
to a recommended product and were not said ("only for NRIs") are added with their source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from saarthi.agent.ledger import EvidenceLedger
from saarthi.assist import identity, scope
from saarthi.domain import Citation, source_kind
from saarthi.factsheets import governance as gov
from saarthi.factsheets.governance import ANNUAL_FEE, FOREX, LABELS, WAIVER_FIRST, WAIVER_LATER, Ruling
from saarthi.factsheets.store import Sheet
from saarthi.lang import content_terms, names_in_latin
from saarthi.rag.claims import NOT_STATED, NOT_STATED_HI, says_nothing_of_au, subjects_in
from saarthi.rag.named_pages import stems
from saarthi.rag.verify import CITE_ANY, CITE_S, CITE_T, few_citations, number_values, source_numbers, verify_answer

_ABBREV = r"(?<!\bp\.a\.)(?<!\bRs\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bapprox\.)(?<!\bNo\.)(?<!\bvs\.)(?<!\bw\.e\.f\.)"
_CITES = r"(?:[ \t]*[\[【][^\]】\n]{1,60}[\]】])*"
# A sentence ends with its mark and the ids after it, before the next word; an id may also stand before the mark
_END = re.compile(rf"(?<=[.!?।]){_ABBREV}{_CITES}[ \t]+(?=[^\s\[【])|(?<=[\]】])[ \t]+(?=[A-Z₹\u0900-\u097F])")
_FREE = re.compile(
    r"\b(?:life\s?time[- ]free|lifetime free|no (?:annual|yearly|joining)[^.]{0,20}fee|zero (?:annual|yearly) fee|free card)\b|आजीवन मुफ़?्त|लाइफ़?टाइम फ्री", re.I
)

_NOTHING = re.compile(r"\bnil\b|\bfree\b|\bno (?:joining|annual|yearly)|\bzero\b", re.I)
_ZERO = re.compile(r"(?:₹|Rs\.?)\s*0(?![\d,.]*\d)")

_POINT = {
    FOREX: re.compile(r"mark-?\s?up|forex|मार्कअप|फ़?ॉरेक्स", re.I),
    WAIVER_LATER: re.compile(r"waiv|माफ|maaf", re.I),
    ANNUAL_FEE: re.compile(r"\bfees?\b|फ़?ीस|शुल्क|\bfree\b", re.I),
    "lounge": re.compile(r"lounge|लाउंज", re.I),
}
_FIRST_YEAR = re.compile(
    r"\b(?:first|1st)\s+year|within\s+(?:the\s+)?(?:first\s+)?\d+\s+days|first\s+\d+\s+days|joining|pehle\s+(?:saal|\d+\s+din)|पहले\s+(?:साल|\d+\s+दिन)|\d+\s+(?:days|din|दिन)",
    re.I,
)
_LOWEST = re.compile(r"\b(?:lowest|least|cheapest|smallest|sabse\s+(?:kam|sasta|sasti))\b|सबसे\s+(?:कम|सस्त)", re.I)
_HIGHEST = re.compile(r"\b(?:highest|most(?!\s+(?:suitable|people|of))|largest|sabse\s+(?:zyada|jyada))\b|सबसे\s+(?:ज़?्यादा|अधिक)", re.I)
_THAN = re.compile(r"\b(?:(lower|less|cheaper|fewer|smaller)|(more|higher|greater|larger))\b(?!\s+than\s+(?:₹|rs|\d))[^.]{0,80}?\b(?:than|compared)\b", re.I)
_AMONG_FREE = re.compile(r"(?:among|of|in)\b[^.]{0,30}\b(?:free|no[- ]fee)\b|without\s+(?:a|any)\s+(?:yearly|annual)?\s*fee", re.I)

MAX_IDS = 5  # sources shown at one place

SAY = {
    "differ": {
        "en": "AU's own documents differ on {name}'s {point}: {values}. Until AU confirms which one applies, count on the higher figure.",
        "hi": "{name} के {point} पर AU के अपने दस्तावेज़ अलग-अलग बात कहते हैं: {values}। जब तक AU पक्का न करे कि कौन सा लागू है, ज़्यादा वाला आँकड़ा मानकर चलें।",
        "hinglish": "{name} ke {point} par AU ke apne documents alag-alag baat kehte hain: {values}. Jab tak AU confirm na kare ki kaunsa laagu hai, zyada wala figure maan kar chaliye.",
    },
    "higher": {
        "en": "Until AU confirms which figure applies, count on the higher one.",
        "hi": "जब तक AU पक्का न करे कि कौन सा आँकड़ा लागू है, ज़्यादा वाला मानकर चलें।",
        "hinglish": "Jab tak AU confirm na kare ki kaunsa figure laagu hai, zyada wala maan kar chaliye.",
    },
    "says": {"en": "{value} in its {doc}", "hi": "{doc} में {value}", "hinglish": "{doc} mein {value}"},
    "page": {"en": "card's own page", "hi": "कार्ड के अपने पेज", "hinglish": "card ke apne page"},
    "and": {"en": " and ", "hi": " और ", "hinglish": " aur "},
    "only_for": {"en": "{name} is only for {group}.", "hi": "{name} सिर्फ़ {group} के लिए है।", "hinglish": "{name} sirf {group} ke liye hai."},
}  # fmt: skip


_AS_WORD = re.compile(r"((\s*)(?:\[[ST]\d+\][ ,]*(?:and )?)+)(says?|states?|shows?|lists?)\s+")  # "[S5] says the mark-up varies"


def _row_in_words(text: str) -> str:
    """A row copied from a source with its bars, outside any table: "[S1] 1 Yr | USD: 4.50% | EUR: 3.00%" → words, ids last."""
    if "|" not in text or text.lstrip().startswith("|"):
        return text
    body, end = text.rstrip(), text[len(text.rstrip()) :]
    ids = "".join(dict.fromkeys(re.findall(r"\[[ST]\d+\]", body)))
    cells = [c.strip(" .") for c in CITE_ANY.sub("", body).split("|") if c.strip(" .")]
    return f"- {cells[0]}: {', '.join(cells[1:])} {ids}{end}" if len(cells) > 1 else text


def _id_last(text: str) -> str:
    """ "[S5] says the mark-up varies." → "AU's pages say the mark-up varies [S5]." """
    m = _AS_WORD.match(text)
    if not m:
        return text
    rest = text[m.end() :]
    said = rest.rstrip()
    stop = said[-1] if said and said[-1] in ".!?।" else ""
    verb = m[3] if not m[3].endswith("s") else m[3][:-1]
    return f"{m[2]}AU's pages {verb} {said.removesuffix(stop)} {''.join(re.findall(r'\[[ST]\d+\]', m[1]))}{stop}{rest[len(said) :]}"


_ACCOUNT = re.compile(r"\baccounts?\b|\bkhaa?ta\b|खात", re.I)
_SEVERAL = re.compile(r"\band\b|\baur\b|और|&|,", re.I)
_ABOUT = re.compile(r"\b(?:about|around|approximately|nearly|roughly|lagbhag|kareeb|karib)\b|~|लगभग|करीब", re.I)
_RAW = re.compile(r"\b[a-z]+(?:_[a-z]+)*=(?:\d|None|True|False)")
_INNER_WORD = re.compile(r"(?<![\w/.@-])[a-z]+(?:_[a-z]+)+(?![\w/@-]|\.\w)")  # "unexpected_code": a field name of ours, never a word for a customer
_DEPOSIT_RATE = re.compile(r"\b(?:fd|rd|fixed|recurring|term|deposits?)\b|एफ़?डी|आरडी|जमा", re.I)
_NOT_INTEREST = re.compile(r"\b(?:tds|tax\w*|penalty|inflation|loan|ltv|gst|cess|returns?|mutual|sip)\b|टैक्स|कर\b", re.I)
_AUS_OWN = re.compile(r"\bAU(?:['’]s)?\b|एयू", re.I)
_OWN_RATE = {
    "en": "AU's own rate for this is {own}, not {said}, and it gives **{v}**.",
    "hi": "इसके लिए AU की अपनी दर {own} है, {said} नहीं, और उस पर **{v}** मिलेंगे।",
    "hinglish": "Iske liye AU ka apna rate {own} hai, {said} nahi, aur us par **{v}** milenge.",
}
_ANY_BANK = re.compile(r"\b(?:your|most|many|some|several|other|the) banks?(?:'s|’s)?\b", re.I)
_AU_SERVICE_ASKED = re.compile(r"\b(?:change|update|correct)\b.{0,20}\bmy\b", re.I)
_WARNING = re.compile(r"\W*(?:never|don['’]t|do not)\s+(?:share|tell|give|enter)\b[^.]*\b(?:otp|pin|cvv|password)s?\b[^.;]*\.?$", re.I)
# "You said you wanted to avoid credit cards": checked against what they wrote, for no page of AU's can state it
_THEIR_WORDS = re.compile(
    r"\W*(?:(?:yes|haan|हाँ)\W+)?(?:(?:earlier,?\s+)?you(?:'ve|’ve| have)?\s+(?:also\s+)?(?:said|told|mentioned)\b|aapne\s+(?:\w+\s+){0,2}(?:kaha|bataya)|आपने\s+(?:\S+\s+){0,2}(?:कहा|बताया))",
    re.I,
)
_SAYING = stems(
    "you said told mentioned earlier wanted want that also aapne kaha bataya tha thi ki aap chahte yes haan earn income salary lakh year annum month rupees rs per lpa aapki aapke aapko hai hain ho aur ka ke"
)
_SAYING_HI = frozenset("आपने कहा बताया था थी कि आप आपकी आपका आपके आपको है हैं और हाँ रुपये लाख हज़ार हजार महीने साल सालाना मासिक का की के को में".split())
_HINDI = re.compile(r"[\u0900-\u0963\u0970-\u097f]+")
# "Please tell me the loan amount": a question without its mark
_ASKS_THEM = re.compile(r"\W*(?:please|kripya|कृपया)\s+(?:provide|share|tell|enter|give|specify|bata\w*|बता\S*)\b", re.I)
_ORDER = re.compile(
    r"^\W*(?:(?:reply|answer|write)\s+in\s+\w+|(?:hinglish|hindi|english)\s+mein\s+(?:jawab|likh)\w*(?:\s+(?:dena|do|dein|hai))?)\s*[.:।]\s*", re.I
)
# "AU's pages do not state a limit": true only once they were searched for it
SILENT = re.compile(
    r"\b(?:do|does)(?:n['’]?t| not)\s+(?:\w+\s+)?(?:state|say|specify|mention|confirm)\b"
    r"|\bnot\s+(?:be\s+|held\s+)?(?:responsible|liable)\b|ज़?िम्मेदार\s+नहीं|\b(?:zimm?edar|jimm?edar)\s+nah"  # nor that it bears no loss: the exception stands elsewhere
    r"|(?:\bpages?\b|\bwebsite\b|पेज|वेबसाइट|जानकारी)[^.।]*(?:\b(?:nahi|nahin)\s+(?:bata|di|likh|mil)|नहीं\s+(?:बता|दि|दी|लिख|मिल))",
    re.I,
)
UNSEARCHED = "nobody has searched AU's pages for it"
GUARDIAN = re.compile(r"\bparents?\b|\bguardians?\b|माता|पिता|अभिभावक|mata-?\s?pita", re.I)
# "After that, ₹23 each" means nothing once the sentence with the free number is left out
_LEANS_BACK = re.compile(
    r"(?:after|beyond|above|besides)\s+(?:that|this|these|those|which)\b|otherwise\b|(?:iske|uske)\s+(?:baad|alawa)\b|इसके\s+(?:बाद|अलावा)|वरना", re.I
)


@dataclass
class Held:
    text: str
    problems: list[str]


@dataclass
class Context:
    """What the claims are checked against."""

    question: str
    about: str  # the English search query
    lang: str  # en | hi | hinglish: the language of our own lines
    trusted_link: Any
    reply_in: str = ""  # another language's name
    minor: bool = False  # the customer is under 18
    savings_rows: list[str] = field(default_factory=list)  # AU's whole savings rate table
    products: list[Sheet] = field(default_factory=list)  # those in the evidence
    asked: list[Sheet] = field(default_factory=list)  # those the customer named
    rulings: list[Ruling] = field(default_factory=list)
    figures: dict[tuple[str, str], float] = field(default_factory=dict)
    own: set[float] = field(default_factory=set)  # the customer's own amounts in this chat
    choosing: bool = False
    said: str = ""  # all that the customer wrote in this chat
    searched: bool = True  # False: AU's pages can still be searched for what an answer finds missing


def states(source: str, rupees: set[float], others: set[float]) -> bool:
    """Whether a source states all these figures in their own unit: "₹750 Crores" does not state ₹750."""
    _, inr, plain = number_values(source)
    bare = {v for v in plain if v not in _scaled(source)}
    return rupees <= inr | bare and others <= source_numbers(source)


def _scaled(text: str) -> set[float]:
    """Numbers that stand only before "lakh", "crore" or "%"."""
    counted = {float(m[1].replace(",", "")) for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(?:lakhs?|lacs?|crores?|cr\b|%|लाख|करोड़)", text, re.I)}
    alone = {
        float(m[1].replace(",", ""))
        for m in re.finditer(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)(?![\d.,]*\d)(?!\s*(?:lakhs?|lacs?|crores?|cr\b|%|लाख|करोड़))", text, re.I)
    }
    return counted - alone


_GENERIC = frozenset({"savings", "current", "salary", "fixed deposit", "recurring deposit", "deposit", "demat"})


def own_names(sheet: Sheet) -> list[str]:
    """How a product is named in a sentence: "Vetta" for the Vetta Credit Card, both names of "ABC Nxt & ABC Flex"."""
    drop = {"au", "the", "credit", "debit", "card", "cards", "account", "metal"}
    parts = re.split(r"&|\band\b", re.sub(r"[+⁺]", " plus ", sheet.name.lower()))
    if " ".join(w for w in re.findall(r"[^\W_]+", sheet.name.lower()) if w not in drop) in _GENERIC:
        return [" ".join(re.findall(r"[^\W_]+", sheet.name.lower()))]  # "savings" alone means any savings account
    return [n for p in parts if (n := " ".join(w for w in re.findall(r"[^\W_]+", p) if w not in drop))]


def name_words(sheets: list[Sheet]) -> frozenset[str]:
    """The words product names are made of: "altura", "plus", "zenith"."""
    return frozenset(w for s in sheets for n in own_names(s) for w in n.split() if len(w) > 2)


def named_in(sheets: list[Sheet], text: str) -> list[Sheet]:
    """The products a sentence names, in the order it names them; "Altura Plus" is not also "Altura"."""
    text = names_in_latin(CITE_ANY.sub(" ", text), name_words(sheets))
    flat = f" {' '.join(re.findall(r'[^\W_]+', re.sub(r'[+⁺]', ' plus ', text.lower())))} "
    at: dict[str, tuple[int, Sheet]] = {}
    for name, s in sorted(((n, sheet) for sheet in sheets for n in own_names(sheet)), key=lambda x: -len(x[0])):
        if (i := flat.find(f" {name} ")) >= 0:
            at[s.id] = min(at.get(s.id, (i, s)), (i, s), key=lambda x: x[0])
            flat = flat.replace(f" {name} ", " " + "·" * len(name) + " ")
    return [s for _, s in sorted(at.values(), key=lambda x: x[0])]


def normalize(text: str) -> str:
    """ "[S1, T2]", "【S1】" and "[S5–S7]" as "[S1][T2]" …"""

    def spread(m: re.Match[str]) -> str:
        a, b = int(m[2]), int(m[3])
        return "".join(f"[{m[1]}{i}]" for i in range(a, min(b, a + 2) + 1))

    text = re.sub(r"[【〔]\s*([ST]\d+(?:\s*[,;–-]\s*[ST]?\d+)*)\s*[】〕]", r"[\1]", text)
    text = re.sub(r"\[\s*([ST])(\d+)\s*[-–]\s*\1?(\d+)\s*\]", spread, text)
    return re.sub(
        r"\[\s*([ST]\d+(?:\s*[-–,;/& ]\s*[ST]\d+)+|\s*[ST]\d+\s*)\s*\]", lambda m: "".join(f"[{x}]" for x in dict.fromkeys(re.findall(r"[ST]\d+", m[1]))), text
    )


def tidy(text: str) -> str:
    """Only paragraphs, "- " bullets, tables and **bold** reach the customer."""
    out = []
    for raw in text.split("\n"):
        ln = re.sub(r"^\s*#{1,6}\s*(.+?)\s*$", r"**\1**", raw)
        ln = re.sub(r"^\s*(?:[*•·–]|\d{1,2}[.)])\s+", "- ", ln)
        ln = re.sub(r"\bthe tool[’']s ", "the ", ln)
        ln = re.sub(r"₹(\d{1,3}(?:,\d{2,3})+\.\d{1,2})(?!\d)", lambda m: gov.rupees(float(m[1].replace(",", "")) + 1e-6), ln)  # ₹10,65,028.16 → ₹10,65,028
        ln = re.sub(r"\bthe evidence\b", "AU's published information", ln.replace("`", ""), flags=re.I)
        if ln.count("**") % 2:
            ln = ln.replace("**", "")
        out.append(ln)
    return "\n".join(out)


class Gate:
    def __init__(self, ledger: EvidenceLedger, ctx: Context) -> None:
        self.ledger, self.ctx = ledger, ctx
        self.shown: list[str] = []  # as checked, with [S#] and [T#]
        self.held: list[Held] = []
        self.held_first = False  # the opening sentence was among them
        self._just_held = False
        self._buffer = ""
        self._waiting = ""  # an introduction or a sentence without a source, until the one that completes it
        self._said: dict[tuple[str, str, str], set[float]] = {}  # (product, point, condition) → the figures shown for it
        self._told: set[tuple[str, str]] = set()  # disagreements already explained
        self._both_given = False  # the model gave both figures itself, without saying what to do about it
        self._order: dict[str, int] = {}

    # ------------------------------------------------------------------ text in, checked text out
    def feed(self, piece: str) -> str:
        """Add what the model wrote; returns what may be shown now, ready for the customer."""
        self._buffer += piece
        out = []
        while unit := self._next():
            out.append(self._judge(unit))
        return "".join(out)

    def close(self) -> str:
        """The text is complete: judge what is left."""
        out = [self.feed("\n")] if self._buffer.strip() else []
        if self._buffer.strip():  # a table that ended with the text
            unit, self._buffer = self._buffer, ""
            out.append(self._judge(unit))
        if self._waiting.strip():
            out.append(self._last_words())
        self._waiting = self._buffer = ""
        return "".join(out)

    def drop(self) -> None:
        """Forget what was not judged yet."""
        self._buffer = self._waiting = ""

    def _next(self) -> str:
        """The next whole sentence, line or table of the buffer, or ""."""
        buf = self._buffer
        lead = len(buf) - len(buf.lstrip("\n"))
        body = buf[lead:]
        if body.startswith("|"):
            m = re.search(r"\n(?!\|)", body)  # the first line that is not a row ends the table
            if not m or m.end() >= len(body):
                return ""
            end = lead + m.end()
        else:
            line = body.find("\n")
            stop = _END.search(body)
            if stop and (line < 0 or stop.end() <= line):
                end = lead + stop.end()
            elif line >= 0:
                end = lead + line + 1
            else:
                return ""
        unit, self._buffer = buf[:end], buf[end:]
        return unit

    # ------------------------------------------------------------------ one claim
    def _judge(self, unit: str) -> str:
        if unit.lstrip().startswith("@"):
            return ""  # one of the words meant for us, written again further down
        whole = self._waiting + unit
        self._waiting = ""
        if not self.shown:
            whole = _ORDER.sub("", whole)  # an instruction of ours said back
        if not whole.strip():
            self._space(whole)
            return whole if self.shown else ""
        text = self._cited(_id_last(_row_in_words(normalize(whole))))
        plain = CITE_ANY.sub("", text).strip()
        if self._repeats_them(plain):
            return self._show(CITE_ANY.sub("", text))
        if CITE_ANY.search(text) and not re.search(r"\w", plain):
            return ""  # ids with no words
        if not CITE_ANY.search(text) and not self._needs_no_source(plain):
            self._waiting = whole
            return ""
        if not CITE_ANY.search(text) and re.search(r"[:：]\s*(?:\*\*)?\s*$", plain):
            self._waiting = whole  # an introduction is shown with the first thing it introduces
            return ""
        return self._decide(text)

    def _decide(self, text: str) -> str:
        if not self.ctx.searched and SILENT.search(CITE_ANY.sub("", text)):
            self.held.append(Held(CITE_ANY.sub("", text).strip(), [UNSEARCHED]))
            return ""
        if self._chooses(text):
            text = self._both_figures(text)
            if not text:
                return ""
        text = self._own_rate_first(text)
        problems = self.problems(text)
        if _RAW.search(CITE_ANY.sub("", text)):  # a calculator's own output line is for the model, never for the customer
            problems = [*problems, "it copies a calculator's output: say the result in a plain sentence"]
        elif inner := _INNER_WORD.search(CITE_ANY.sub("", text)):
            problems = [*problems, f"'{inner[0]}' is an internal name: say it in everyday words"]
        elif problems and (better := self._better_source(text)):
            text, problems = better, []
        if not problems and self._just_held and _LEANS_BACK.match(text.strip()):
            problems = ["it goes on from a sentence that was left out: say in full what it is about"]
        self._just_held = bool(problems)
        if problems:
            self.held_first |= not self.shown
            self.held.append(Held(CITE_ANY.sub("", text).strip(), problems))
            return ""
        return self._show(text)

    def show_fixed(self, text: str) -> str:
        """Words of ours, chosen by code, with the sources they were filled from."""
        self.shown.append(text)
        return self.render(text)

    def _show(self, text: str) -> str:
        self._remember(text)
        self.shown.append(text)
        return self.render(text)

    def _space(self, text: str) -> None:
        if self.shown:
            self.shown.append(text)

    def _repeats_them(self, plain: str) -> bool:
        """It only says back what the customer wrote: every word and figure of it is theirs."""
        if not _THEIR_WORDS.match(plain) or len(re.findall(r"[.!?।](?:\s|$)", plain)) > 1:
            return False
        theirs = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", self.ctx.said)}  # "12lpa"
        figures = set().union(*number_values(plain)) - set().union(*number_values(self.ctx.said)) - self.ctx.own - theirs
        words = {w for w in stems(plain) - _SAYING if not w[0].isdigit()}  # the figures were compared above
        hindi = set(_HINDI.findall(plain)) - _SAYING_HI
        return not figures and words <= stems(self.ctx.said) and hindi <= set(_HINDI.findall(self.ctx.said))

    def _last_words(self) -> str:
        """What still waits for a source at the end: a closing question may be shown, a statement only when a source is found
        that states it."""
        text = self._waiting
        if text.strip().endswith((":", "：")):
            return ""
        parts = re.split(r"(?<=[.!?।])\s+", text)
        out = []
        for p in parts:
            if p.strip().endswith("?") and not self.problems(p, cite=False):
                out.append(self._show(p if p.endswith(("\n", " ")) else p + " "))
            elif p.strip() and (sourced := self._better_source(p)):
                out.append(self._show(f"{sourced.rstrip()} "))
            elif p.strip():
                self.held.append(Held(p.strip(), ["it names no source: add the id of the sentence that states it, or leave it out"]))
        return "".join(out)

    def _needs_no_source(self, plain: str) -> bool:
        """A heading, a question, or saying that AU's pages do not state something. None of them may bring a figure of its own."""
        new = set().union(*number_values(plain)) - set().union(*number_values(self.ctx.question)) - self.ctx.own
        if {v for v in new if v > 10 or v != int(v)}:
            return False
        if _WARNING.match(plain) or (self.ctx.minor and GUARDIAN.search(plain) and len(plain) < 160):
            return True  # common sense and the law, not a claim about AU
        head = re.fullmatch(r"(?:[-*#\s]*)\*{0,2}[^.|]{1,80}[:：]?\*{0,2}[:：]?", plain) and (plain.endswith((":", "：", "**", ":**")))
        if _ASKS_THEM.match(plain) and len(plain) < 140:
            return True
        return bool(head or plain.endswith("?") or says_nothing_of_au(plain) or NOT_STATED.search(plain) or NOT_STATED_HI.search(plain))

    def _about(self) -> str:
        """What the question is about. When it names no product ("₹12 lakh for 2 years, and TDS"), that is what the answer
        so far took it to be: a source on that product is then no source on something else."""
        asked = f"{self.ctx.question} {self.ctx.about}"
        return self.ctx.about if subjects_in(asked) else " ".join([self.ctx.about, *sorted(subjects_in(CITE_ANY.sub(" ", "".join(self.shown))))])

    def problems(self, text: str, cite: bool = True) -> list[str]:
        ctx = self.ctx
        shares = {a * p / 100 for a in ctx.own if a >= 1000 for p in number_values(text)[0] if 0 < p <= 100}
        sources = self.ledger.sources_text_map()
        for sid, v in self.ledger.sid_map.items():
            if v.get("effective"):  # the date stands above the table, not in its row
                sources[sid] = f"{sources[sid]} | Effective from {v['effective']}"
        free = any(_NOTHING.search(sources.get(s, "")) for s in CITE_S.findall(text))
        res = verify_answer(
            _ZERO.sub("free", text) if free else text,  # AU writes "NIL" or "lifetime free" where an answer says ₹0
            extra_texts=[],
            sources=sources,
            neighbours=self.ledger.neighbours,
            question=ctx.question,
            trusted_link=ctx.trusted_link,
            context=self.ledger.context_map(),
            lang=ctx.reply_in or ctx.lang,
            about=self._about(),
            tool_numbers=self._worked_out(text),
            trusted_numbers=ctx.own | shares,
            require_citation=cite and bool(CITE_ANY.search(text)),
        )
        letters = [c for c in CITE_ANY.sub("", text) if c.isalpha()]
        wrong_script = ctx.lang == "hi" and not ctx.reply_in and len(letters) > 40 and not any("\u0900" <= c <= "\u097f" for c in letters) and "|" not in text
        language = ["it must be written in Hindi (Devanagari)"] if wrong_script else []
        backing = " ".join(sources.get(s, "") for s in CITE_S.findall(text))
        odd = sorted(v for v in number_values(CITE_ANY.sub(" ", text))[1] - ctx.own if v in _scaled(backing) and v not in number_values(backing)[1])
        unit = [f"₹{v:g} is not what the source says: there the number counts lakhs, crores or per cent" for v in odd if not CITE_T.search(text)]
        cited = [(sources.get(s, ""), self._place(s)) for s in dict.fromkeys(CITE_S.findall(text))]
        wrong = identity.problem(CITE_ANY.sub("", text), f"{ctx.question} {ctx.about}", cited)
        return [
            *res.problems,
            *([wrong] if wrong else []),
            *unit,
            *language,
            *self._wider(text, sources),
            *self._comparison(text),
            *self._contradiction(text),
            *self._not_aus_rate(text),
            *self._banks_in_general(text),
        ]

    def _own_rate_first(self, text: str) -> str:
        """ "At 9% it would be ₹5,46,542": AU's own rate and result are put before it, unless they were already given."""
        said = number_values(CITE_ANY.sub(" ", " ".join([*self.shown, text])))[0]
        for t in CITE_T.findall(text):
            data = self.ledger.tools[t].data
            if "customer_rate" not in data or data["au_rate"] in said or self.ctx.reply_in or _AUS_OWN.search(CITE_ANY.sub(" ", text)):
                continue
            got = self.ledger.tools[data["au_tid"]].calc_result
            if got and got.summary.get("maturity"):
                own = _OWN_RATE[self.ctx.lang].format(
                    own=f"{data['au_rate']:g}%", said=f"{data['customer_rate']:g}%", v=gov.rupees(round(got.summary["maturity"]))
                )
                return f"{own} [{data['au_tid']}] {text}"
        return text

    def _not_aus_rate(self, text: str) -> list[str]:
        """A rate is AU's own only when AU's rate table has it: not when the customer named it, nor when an article of AU's
        used it in a worked example."""
        out = []
        for t in CITE_T.findall(text):
            data = self.ledger.tools[t].data if t in self.ledger.tools else {}
            if "customer_rate" in data and data["au_rate"] not in number_values(CITE_ANY.sub(" ", " ".join([*self.shown, text])))[0]:
                out.append(
                    f"{data['customer_rate']:g}% is the customer's figure, not AU's: say first that AU's rate is {data['au_rate']:g}% and what that gives [{data['au_tid']}]"
                )
        plain = CITE_ANY.sub(" ", text)
        ids = [s for s in CITE_S.findall(text) if s in self.ledger.sid_map]
        if CITE_T.search(text) or not ids or not _DEPOSIT_RATE.search(plain) or _NOT_INTEREST.search(plain):
            return out
        rates = number_values(plain)[0] - number_values(self.ctx.question)[0]
        if rates and not any(
            rates & number_values(str(self.ledger.sid_map[s]["text"]))[0] for s in ids if source_kind(self.ledger.sid_map[s]["chunk"].url) != "blog"
        ):
            backed = any(rates & number_values(str(self.ledger.sid_map[s]["text"]))[0] for s in ids)
            if backed:
                out.append("this rate is an example in an article, not AU's rate: take the rate from AU's rate table or a calculation, or leave it out")
        return out

    def _banks_in_general(self, text: str) -> list[str]:
        """An article's "most banks accept ..." or "your bank's app" is no statement about AU."""
        plain = CITE_ANY.sub(" ", text)
        ids = [s for s in CITE_S.findall(text) if s in self.ledger.sid_map]
        if CITE_T.search(text) or not ids or not (re.search(r"\bAU\b", plain) or _AU_SERVICE_ASKED.search(self.ctx.question)):
            return []
        said = [(str(self.ledger.sid_map[s]["text"]), source_kind(self.ledger.sid_map[s]["chunk"].url)) for s in ids]
        if all(kind == "blog" and _ANY_BANK.search(t) and not re.search(r"\bAU\b", t) for t, kind in said):
            return ["the source speaks of banks in general, not of AU: use what the EVIDENCE says AU does, or leave it out"]
        return []

    def _worked_out(self, text: str) -> dict[str, set[float]]:
        """The figures each calculation gives, and how much more one gives than another of the same kind."""
        numbers = self.ledger.tool_numbers_map()
        kept = {t: (ev.tool, ev.calc_result.summary) for t, ev in self.ledger.tools.items() if t in numbers and ev.calc_result}
        for t in {t for t in CITE_T.findall(text) if t in kept}:
            tool, mine = kept[t]
            if _ABOUT.search(text):  # "about ₹8.3 lakh" for ₹8,29,612
                numbers[t] = numbers[t] | {float(round(v, -p)) for v in mine.values() if isinstance(v, (int, float)) and v >= 100_000 for p in (3, 4)}
            for other, theirs in kept.values():  # the other one may be in the sentence before
                for k in ("maturity", "total_interest", "emi"):
                    x, y = mine.get(k), theirs.get(k)
                    if other == tool and isinstance(x, (int, float)) and isinstance(y, (int, float)) and x != y:
                        gap = abs(x - y)
                        numbers[t] = numbers[t] | {gap, float(round(gap)), float(abs(round(x) - round(y)))}
        return numbers

    def _place(self, sid: str) -> str:
        v = self.ledger.sid_map.get(sid)
        return identity.place_of(v["sentence"], v["chunk"]) if v else ""

    def _wider(self, text: str, sources: dict[str, str]) -> list[str]:
        """Each sentence, bullet and table cell against its own sources: right figures do not carry wider words with them."""
        out = []
        for line in text.split("\n"):
            for part in line.split("|") if line.lstrip().startswith("|") else re.split(rf"(?<=[.!?।]){_ABBREV}\s+(?=[^\s\[])|(?<=\])\s+(?=[A-Z₹])", line):
                ids = CITE_S.findall(part)
                if ids and not CITE_T.search(part):
                    near = [t for i in ids for t in (sources.get(i, ""), *self.ledger.neighbours.get(i, []))]
                    out += scope.problems(CITE_ANY.sub("", part), " ".join(near))
                    if wrong := scope.not_the_top(CITE_ANY.sub("", part), [sources.get(i, "") for i in ids], self._table_of(ids, part)):
                        out.append(wrong)
        return out

    def _table_of(self, ids: list[str], claim: str) -> list[str]:
        """Every row found so far under the same heading of the same page as the cited ones."""
        if self.ctx.savings_rows and scope.SAVINGS.search(claim):
            return self.ctx.savings_rows
        known = [v["chunk"] for v in self.ledger.sid_map.values()]
        where = {(c.url, c.section) for i in ids if i in self.ledger.sid_map for c in [self.ledger.sid_map[i]["chunk"]]}
        return [s.text for c in {id(c): c for c in known}.values() if (c.url, c.section) in where for s in c.sentences]

    # ------------------------------------------------------------------ sources
    def _cited(self, text: str) -> str:
        """Ids the model left out or put too broadly, where the record settles them: a lookup's id becomes the sentence it
        found, and a figure without an id gets the calculation or the page that states it."""
        tools = self.ledger.tools
        numbers = self.ledger.tool_numbers_map()
        text = CITE_T.sub(lambda m: m[0] if m[1] in numbers else "", text)
        text = CITE_S.sub(lambda m: m[0] if m[1] in self.ledger.sid_map else "", text)
        lines = []
        for line in text.split("\n"):
            plain = CITE_ANY.sub(" ", line)
            words, nums = stems(plain), set().union(*number_values(plain))
            for tid in dict.fromkeys(CITE_T.findall(line)):
                if tools[tid].calc_result is None and tools[tid].source_ids:
                    fit = partial(self._fit, nums, words)
                    best = [s for s in sorted(tools[tid].source_ids, key=fit, reverse=True)[:2] if fit(s)]
                    line = line.replace(f"[{tid}]", "".join(f"[{s}]" for s in best) or f"[{tid}]")
            asked = set().union(*number_values(self.ctx.question)) | self.ctx.own
            have = asked | source_numbers(" ".join(str(self.ledger.sid_map[s]["text"]) for s in CITE_S.findall(line)))
            for t in CITE_T.findall(line):
                have |= numbers.get(t, set())
            add = []
            for v in sorted(v for v in nums - have if v > 10 or v != int(v)):
                near = lambda n, v=v: abs(n - v) <= (0.005 * v if v >= 1e5 and v % 1e3 == 0 else 0.011)  # noqa: E731  (34,47,832 said as ₹34.5 lakh)
                if tid := next((t for t in reversed(self.ledger.tool_order) if t in numbers and tools[t].calc_result and any(near(n) for n in numbers[t])), ""):
                    add.append(tid)
                elif sid := self._stating(v, v in number_values(plain)[1], words, CITE_S.findall(line)):
                    add.append(sid)
            if ids := "".join(f"[{i}]" for i in dict.fromkeys(add) if f"[{i}]" not in line):
                bare = line.rstrip()
                line = f"{bare[:-1].rstrip()} {ids} |" if bare.startswith("|") and bare.endswith("|") else bare + ids + line[len(bare) :]
            lines.append(line)
        return few_citations("\n".join(lines), self.ledger.sources_text_map())

    def _better_source(self, text: str) -> str:
        """The same text with the source that does support it: the model often writes the right fact and cites the line next to
        it. Only sources that state every figure of the text are tried, and each must pass every check."""
        if (shared := self._shared(text)) != text and not self.problems(shared):
            return shared
        plain = CITE_ANY.sub(" ", text)
        pct, inr, others = (part - self.ctx.own for part in number_values(plain))
        figures = {v for v in pct | inr | others if v > 10 or v != int(v)}
        if "|" not in text and not figures and (rule := identity.asked_rule(f"{plain} {self.ctx.question}")):
            return self._own_product(text, *rule)
        if "|" in text or not figures:
            return ""
        fit = partial(self._fit, figures, stems(plain))
        for tid, nums in self.ledger.tool_numbers_map().items():  # worked out by a tool, but only its page was cited
            if f"[{tid}]" not in text and figures <= {float(n) for n in nums} | self.ctx.own:
                tried = f"{text.rstrip()} [{tid}]{text[len(text.rstrip()) :]}"
                if not self.problems(tried):
                    return tried
        fits = [sid for sid, v in self.ledger.sid_map.items() if f"[{sid}]" not in text and states(str(v["text"]), figures & inr, figures - inr)]
        bare = text.rstrip()
        for sid in sorted(fits, key=fit, reverse=True)[:3]:
            tried = f"{bare} [{sid}]{text[len(bare) :]}"
            if not self.problems(tried):
                return tried
        # "5% in the first year and 4% after it" stands in two rows of one page
        pages: dict[str, list[str]] = {}
        for sid, v in self.ledger.sid_map.items():
            if any(states(str(v["text"]), {f} & inr, {f} - inr) for f in figures):
                pages.setdefault(v["chunk"].url, []).append(sid)
        for sids in pages.values() if len(figures) > 1 else ():
            chosen: list[str] = []
            for f in sorted(figures):
                rows = [s for s in sids if states(str(self.ledger.sid_map[s]["text"]), {f} & inr, {f} - inr)]
                chosen += [max(rows, key=fit)] if rows else []
            tried = f"{CITE_S.sub('', bare).rstrip()} {''.join(f'[{s}]' for s in dict.fromkeys(chosen))}{text[len(bare) :]}"
            if len(chosen) == len(figures) and not self.problems(tried):
                return tried
        return ""

    @staticmethod
    def _shared(text: str) -> str:
        """ "It is 5% in the first year. A statement costs ₹500. [S1][S2]": ids at the end of a few sentences stand for each of them."""
        if "|" in text:
            return text
        parts = re.split(rf"((?<=[.!?।]){_ABBREV}\s+(?=[^\s\[【]))", text)
        ids = "".join(dict.fromkeys(f"[{i}]" for i in re.findall(r"\[([ST]\d+)\]", parts[-1])))
        if len(parts) < 3 or not ids:
            return text
        return "".join(p if i % 2 or CITE_ANY.search(p) or p.rstrip().endswith("?") else f"{p} {ids}" for i, p in enumerate(parts))

    def _own_product(self, text: str, who: set[str], kind: str) -> str:
        """The same claim on a sentence about that very product, when the evidence has one: the model cited a neighbour of it."""
        bare = CITE_ANY.sub("", text).rstrip()
        words = stems(bare)
        about = [s for s, v in self.ledger.sid_map.items() if all(identity.is_about(str(v["text"]), self._place(s), w, kind) for w in who)]
        for sid in sorted(about, key=partial(self._fit, set(), words), reverse=True)[:4]:
            tried = f"{bare} [{sid}]{text[len(text.rstrip()) :] or ' '}"
            if identity.asked_rule(f"{self.ledger.sid_map[sid]['text']} {' '.join(who)}") and not self.problems(tried):
                return tried
        return ""

    def _fit(self, nums: set[float], words: set[str], sid: str) -> int:
        """How well one source sentence backs a line: its figures count most, then its words."""
        source = str(self.ledger.sid_map[sid]["text"])
        return 3 * len(nums & source_numbers(source)) + len(words & stems(source))

    def _stating(self, figure: float, money: bool, words: set[str], cited: list[str]) -> str:
        """The sentence in the evidence that states this figure about the same thing: a page already cited needs one word in
        common, any other page three."""
        pages = {self.ledger.sid_map[s]["chunk"].url for s in cited}
        best, score = "", (False, 0)
        for sid, v in self.ledger.sid_map.items():
            if states(str(v["text"]), {figure} if money else set(), set() if money else {figure}):
                same, n = v["chunk"].url in pages, len(words & stems(str(v["text"])))
                if (same, n) > score and n >= (1 if same else 3):
                    best, score = sid, (same, n)
        return best

    # ------------------------------------------------------------------ AU's documents disagree
    def _points(self, text: str) -> set[str]:
        out = {p for p, pat in _POINT.items() if pat.search(text)}
        if WAIVER_LATER in out:
            out.discard(ANNUAL_FEE)
            if _FIRST_YEAR.search(text):
                out.add(WAIVER_FIRST)
        return out

    def _subject(self, text: str) -> list[Sheet]:
        return named_in(self.ctx.products, text) or (self.ctx.asked if len(self.ctx.asked) == 1 else [])

    def _one_sided(self, text: str) -> list[Ruling]:
        """The open disagreements this text takes a side on: it gives one of the figures and not the others."""
        points, ids = self._points(text), {s.id for s in self._subject(text)}
        pct, inr, plain = number_values(CITE_ANY.sub(" ", text))
        said = pct | inr | plain
        return [
            r for r in self.ctx.rulings if r.unresolved and r.product.id in ids and r.attribute in points and said & set(r.values) and not set(r.values) <= said
        ]

    def _chooses(self, text: str) -> bool:
        if "|" in text:
            points = self._points(text)
            return any(r.unresolved and r.attribute in points and set(r.values) & self._row_figures(text, r) for r in self.ctx.rulings)
        return bool(self._one_sided(text))

    def _row_figures(self, table: str, r: Ruling) -> set[float]:
        """The figures a table gives for this product and point, read by row and by column."""
        rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in table.split("\n") if ln.strip().startswith("|")]
        out: set[float] = set()
        for row in rows[1:]:
            for j, cell in enumerate(row[1:], 1):
                place = f"{row[0]} {rows[0][j] if j < len(rows[0]) else ''}"
                if r.product in named_in(self.ctx.products, place) and r.attribute in self._points(f"{place} {cell}"):
                    out |= set().union(*number_values(CITE_ANY.sub(" ", cell)))
        return out if not set(r.values) <= out else set()

    def _both_figures(self, text: str) -> str:
        """The same text with the disagreement in it. A sentence is replaced; a table keeps its other cells."""
        if "|" not in text:
            open_ = self._one_sided(text)
            lines = [self._differ(r) for r in open_ if (r.product.id, r.attribute) not in self._told]
            for r in open_:
                self._told.add((r.product.id, r.attribute))
            bullet = "- " if text.lstrip().startswith("- ") else ""
            end = "\n" if text.endswith("\n") else " "
            return "".join(f"{bullet}{ln}{end}" for ln in lines)
        points = self._points(text)
        notes = []
        for r in self.ctx.rulings:
            if not r.unresolved or r.attribute not in points or not set(r.values) & self._row_figures(text, r):
                continue
            both = "/".join(r.shown(v) for v in r.values)
            sids = "".join(f"[{self.ledger.add_source(s.sentence, s.chunk)}]" for s in r.sources())
            table = text.split("\n")
            head = [c.strip() for c in table[0].strip().strip("|").split("|")] if table else []
            for i, ln in enumerate(table):
                cells = ln.split("|")
                for j in range(2, len(cells) - 1):
                    place = f"{cells[1]} {head[j - 1] if j - 1 < len(head) else ''}"
                    if r.product in named_in(self.ctx.products, place) and r.attribute in self._points(f"{place} {cells[j]}"):
                        for v in r.values:
                            if v in set().union(*number_values(cells[j])):
                                cells[j] = re.sub(rf"(?:₹|Rs\.?|INR)?\s*{_spelled(v)}", f" {both}", cells[j], count=1, flags=re.I)
                                cells[j] = f"{CITE_ANY.sub('', cells[j]).rstrip()} {sids} "
                                break
                table[i] = "|".join(cells)
            text = "\n".join(table)
            if (r.product.id, r.attribute) not in self._told:
                self._told.add((r.product.id, r.attribute))
                notes.append(self._differ(r))
        return f"{text.rstrip()}\n\n{' '.join(notes)}\n" if notes else text

    def _differ(self, r: Ruling) -> str:
        """Both figures, each with the document that states it."""
        lang = self.ctx.lang
        parts = [
            SAY["says"][lang].format(value=r.shown(s.value), doc=s.series if s.rank == gov.DISCLOSURE else SAY["page"][lang])
            + f" [{self.ledger.add_source(s.sentence, s.chunk)}]"
            for s in r.sources()
        ]
        name = re.sub(r"\s*(?:Metal\s+)?Credit Card$", "", r.product.name)
        return SAY["differ"][lang].format(name=name, point=LABELS[r.attribute][lang], values=SAY["and"][lang].join(parts))

    # ------------------------------------------------------------------ claims that depend on other claims
    def _value(self, sheet: Sheet, point: str) -> float | None:
        return self.ctx.figures.get((sheet.id, point))

    def _comparison(self, text: str) -> list[str]:
        """ "Lowest", "most" and "more than" are worked out from the figures, never taken from the model."""
        if "|" in text or not self.ctx.figures:
            return []
        plain = CITE_ANY.sub(" ", text)
        out = []
        for sent in re.split(r"(?<=[.!?।;])\s+", plain):
            low, high, than = _LOWEST.search(sent), _HIGHEST.search(sent), _THAN.search(sent)
            if not (low or high or than):
                continue
            kinds = [k for k in ("domestic", "international", "railway") if re.search(rf"\b{k}\b", sent, re.I)]
            clause = sent if than else sent[max(0, (low or high).start() - 60) : (low or high).end() + 60]  # type: ignore[union-attr]
            points = [p for p in (FOREX, ANNUAL_FEE) if _POINT[p].search(clause)][:1]
            if not points and _POINT["lounge"].search(clause):
                points = [f"lounge_{k}" for k in kinds] or ["lounge"]
            names = named_in(self.ctx.products, sent) or self.ctx.asked[:1]
            if not points or not names or WAIVER_LATER in self._points(sent):
                continue
            for point in points:
                mine = self._value(names[0], point)
                if than and len(names) > 1:
                    other = self._value(names[1], point)
                    if mine is None or other is None:
                        out.append(
                            f"the figures do not settle whether {names[0].name} has more or less than {names[1].name}: give each figure instead of comparing"
                        )
                    elif (mine < other) != bool(than[1]) or mine == other:
                        out.append(f"the comparison is wrong: {names[0].name} has {mine:g} and {names[1].name} has {other:g}")
                elif low or high:
                    pool = [s for s in self.ctx.products if not _AMONG_FREE.search(sent) or self._value(s, ANNUAL_FEE) == 0]
                    known = {s.name: v for s in pool if (v := self._value(s, point)) is not None}
                    if mine is None or len(known) < 2:
                        out.append(f"the figures do not settle which has the {'lowest' if low else 'highest'}: give each figure instead of ranking")
                    elif mine != (min if low else max)(known.values()):
                        best = (min if low else max)(known, key=lambda n: known[n])
                        out.append(f"the ranking is wrong: {best} has {known[best]:g} and {names[0].name} has {mine:g}")
        return out

    def _facts_in(self, text: str) -> list[tuple[tuple[str, str, str], set[float]]]:
        """What a sentence states about one product's fee, waiver or markup, by the condition it gives."""
        if "|" in text:
            return []
        out = []
        for sent in re.split(r"(?<=[.!?।;])\s+", CITE_ANY.sub(" ", text)):
            who = self._subject(sent)
            if len(who) != 1:
                continue
            pct, inr, _ = number_values(sent)
            points = self._points(sent)
            if points == {FOREX} and pct:
                out.append(((who[0].id, FOREX, ""), pct))
            elif WAIVER_LATER in points and inr:
                out.append(((who[0].id, WAIVER_LATER, "first year" if _FIRST_YEAR.search(sent) else ""), inr))
            elif points == {ANNUAL_FEE}:
                when = "first year" if _FIRST_YEAR.search(sent) else ""
                if _FREE.search(sent) and not inr:
                    out.append(((who[0].id, ANNUAL_FEE, when), {0.0}))
                elif inr and re.search(r"\b(?:annual|yearly|membership|renewal)\b|सालाना", sent, re.I):
                    out.append(((who[0].id, ANNUAL_FEE, when), inr))
        return out

    def _contradiction(self, text: str) -> list[str]:
        out = []
        for key, values in self._facts_in(text):
            before = self._said.get(key)
            if before and not before & values:
                out.append(f"it contradicts an earlier sentence, which gave {sorted(before)} for the same point")
        return out

    def _remember(self, text: str) -> None:
        for key, values in self._facts_in(text):
            self._said.setdefault(key, set()).update(values)
        for r in self.ctx.rulings:  # both figures given: it needs no second explanation
            if r.unresolved and r.product.id in {s.id for s in self._subject(text)} and set(r.values) <= set().union(*number_values(CITE_ANY.sub(" ", text))):
                self._both_given |= (r.product.id, r.attribute) not in self._told
                self._told.add((r.product.id, r.attribute))

    def uncovered(self) -> set[str]:
        """The kinds of product they asked about ("fixed deposit") that nothing shown speaks of."""
        asked, said = f"{self.ctx.question} {self.ctx.about}", CITE_ANY.sub(" ", "".join(self.shown))
        left = subjects_in(asked) - subjects_in(said)
        if re.search(r"\bdeposits?\b|\bFCNR\b|जमा", said, re.I):
            left.discard("fixed deposit")  # "an FCNR (B) deposit" is one
        if _ACCOUNT.search(asked) and not _ACCOUNT.search(said) and not any("account" in s for s in subjects_in(asked)):
            left.add("savings account")  # "which account and FD should I open?" names no kind of account
        return left

    def forgotten(self) -> list[Held]:
        """One of several things they asked about that the answer says nothing of, left out by the model itself."""
        asked = f"{self.ctx.question} {self.ctx.about}"
        parts = subjects_in(asked) | ({"account"} if _ACCOUNT.search(asked) else set())
        if len(parts) < 2 or not self.shown or not _SEVERAL.search(self.ctx.question):
            return []
        dropped = [s for s in sorted(self.uncovered()) if not any(s in subjects_in(h.text) for h in self.held)]
        return [
            Held(f"(nothing about the {s.replace('savings account', 'account')})", ["they asked about it too: answer it from the evidence"]) for s in dropped
        ]

    def owed(self) -> str:
        """Conditions a claim leaves out, called once after the last text: what to count on when AU's documents
        disagree, and that a suggested product is only for some people."""
        said = CITE_ANY.sub(" ", "".join(self.shown))
        out = [self._show(f"\n\n{SAY['higher'][self.ctx.lang]}")] if self._both_given else []
        if not self.ctx.choosing:
            return "".join(out)
        for s in named_in(self.ctx.products, said):
            if not s.only_for or s in self.ctx.asked:
                continue
            group = content_terms(s.only_for)
            if (
                group & content_terms(said)
                or re.search(re.escape(s.only_for.rstrip("s")), said, re.I)
                or (self.ctx.lang == "hi" and re.search("एनआरआई|NRI|चार्टर्ड|सेक्रेटरी", said))
            ):
                continue
            source = next((sid for sid, v in self.ledger.sid_map.items() if v["chunk"].url == s.url and group & content_terms(str(v["text"]))), "")
            line = SAY["only_for"][self.ctx.lang].format(name=s.name, group=s.only_for) + (f"[{source}]" if source else "")
            out.append(self._show(f"\n{line}"))
        return "".join(out)

    # ------------------------------------------------------------------ for the customer
    def render(self, text: str) -> str:
        """[S#] and [T#] as the numbers of the source list, in the order they first appear."""

        def numbers(m: re.Match[str]) -> str:
            ids = [i for x in CITE_ANY.findall(m[0]) for i in ([x] if x.startswith("S") else self._backing(x))]
            shown = [f"[{self._order.setdefault(i, len(self._order) + 1)}]" for i in list(dict.fromkeys(ids))[:MAX_IDS]]
            return "".join(shown) + (" " if m[0].endswith(" ") else "")

        text = re.sub(r"\s*\(?\bids?:\s*[ST]\d+\b\)?", "", text)  # an id written out as words
        text = re.sub(r"(?:\[[ST]\d+\][ \t]*)+", numbers, text)
        return re.sub(r"[ \t]+([.,;:।])", r"\1", tidy(text))

    def _backing(self, tid: str) -> list[str]:
        ev = self.ledger.tools.get(tid)
        return [] if ev is None else ev.source_ids if ev.calc_result is not None else ev.source_ids[:2]

    def citations(self) -> list[Citation]:
        return self.ledger.build_citations(sorted(self._order, key=lambda i: self._order[i]))[0]


def _spelled(v: float) -> str:
    """A pattern for a rupee amount as people write it: 1,50,000 · 150,000 · 1.5 lakh."""
    n = r",?".join(str(int(v)))
    lakh = rf"|{re.escape(f'{v / 1e5:g}')}\s*(?:lakhs?|lacs?|लाख)" if v >= 1e5 else ""
    return rf"(?:{n}{lakh})(?!\d)"
