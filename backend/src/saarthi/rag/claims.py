"""Claim-to-quote check for words, not only numbers.

The number check (verify.py) can't see a claim like "AU Royale: zero annual charges [S3]" whose S3 is the sentence
"Demat account: zero annual maintenance charges", or "AU Digital offers a free locker [S2]" citing a page about
another account. Three deterministic checks, each made narrow so a correct answer is not rejected:

1. Product: a claim that names an AU product ("AU Royale", a comparison column) must cite a source that mentions that
   product (its sentence, heading, title or URL).
2. Subject: when the cited sentence is about a different thing (it opens with "Demat account", "Locker", "Debit
   card", ...) that neither the claim, its row, its column nor the question mentions, the claim borrowed someone
   else's fact.
3. Wording: a claim with enough content words must share at least one with its cited text (Hindi / Hinglish:
   its Latin-script terms).
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from saarthi.lang import content_terms

CITE = re.compile(r"\[(S\d+)\]")
_CELL_IDS = re.compile(r"S\d+")
_URL = re.compile(r"https?://\S+")
_AU_NAME = re.compile(r"\bAU\s+((?:[A-Z0-9][\w&+-]*\s*){1,4})")
_PLUS_NAME = re.compile(r"\b([A-Z]\w+)(?:\s?\+(?!\d)|\s+[Pp]lus\b(?!\s+(?:applicable|tax|GST|gst|an?|the|\d)))")
_GENERIC = {
    "savings", "saving", "account", "accounts", "bank", "small", "finance", "fixed", "recurring", "deposit", "deposits",
    "fd", "fds", "rd", "credit", "debit", "card", "cards", "current", "salary", "home", "loan", "loans", "the", "and",
    "monthly", "quarterly", "cumulative", "payout", "regular", "senior", "citizen", "program", "programme", "scheme", "plan", "bank's", "smart", "app", "for", "of",
}  # fmt: skip
# What a sentence can be about. Checked at the start of the cited sentence, where its subject sits.
_SUBJECTS: list[tuple[str, re.Pattern[str]]] = [
    (label, re.compile(pat, re.I))
    for label, pat in [
        ("demat account", r"\bdemat\b"),
        ("locker", r"\blockers?\b|लॉकर"),
        ("debit card", r"\bdebit cards?\b(?! (?:atm |details|number|pin))|\batm cards?\b|डेबिट कार्ड|एटीएम कार्ड"),
        ("credit card", r"\bcredit cards?\b|क्रेडिट कार्ड"),
        ("forex card", r"\bforex\b(?!\s+(?:mark-?\s?up|transactions?|spends?|fees?|charges?|conversion))"),  # a card's markup is not the forex card
        ("insurance", r"\binsurance\b|बीमा"),
        ("mutual fund", r"\bmutual funds?\b|म्यूचुअल फंड"),
        ("recurring deposit", r"\brecurring deposits?\b|\brds?\b|आरडी|आवर्ती"),
        ("fixed deposit", r"\bfixed deposits?\b|\bfds?\b|\bterm deposits?\b|एफ़?डी|सावधि"),
        ("current account", r"\bcurrent accounts?\b"),
        ("savings account", r"\bsavings? (?:bank )?accounts?\b|बचत खात|सेविंग्स"),
        ("loan", r"\bloans?\b|\bborrow\w*|\bemis?\b|लोन|ऋण|ईएमआई"),
    ]
]
_ANY_ACCOUNT = re.compile(r"\b(?:nri|nre|nro|bank|this|the|an?|your) (?:bank )?accounts?\b|खात", re.I)
_BANK = content_terms("au small finance bank bank's banks au's")
_FILLER = {
    "here",
    "there",
    "they",
    "them",
    "these",
    "those",
    "this",
    "that",
    "how",
    "both",
    "below",
    "above",
    "following",
    "table",
    "summary",
    "key",
    "main",
    "difference",
    "differ",
    "compar",
    "comparison",
    "detail",
    "feature",
    "option",
    "au",
    "offer",
    "offers",
    "provide",
    "provid",
    "available",
    "also",
    "get",
    "yes",
    "no",
    "can",
    "will",
    "with",
    "you",
    "your",
    "customer",
}


# "AU's pages do not give AU Lite's fee": saying a product's detail is missing claims nothing about that product
NOT_STATED = re.compile(
    r"(?:^|(?<=[;,:.])|\b(?:while|but|whereas|and|however)\b)[^;:.]*\b(?:(?:could|can)(?:n['’]?t|not| not)|(?:do|does|did|is|are)(?:n['’]?t| not))\s+"
    r"(?:\w+\s+)?(?:verify|confirm|find|state|stated|give|given|list|listed|specify|specified|mention|mentioned|publish|published|show|shown|available|clear|established|provided|disclosed|covered|known)\b[^;:.]*",
    re.I,
)


# What the assistant itself will not or cannot do, or leaves to the customer: no claim about AU, so no page has to say it
OWN_LIMIT = re.compile(
    r"\bi\s+(?:can(?:['’]?t|not| not)|won['’]t|don['’]t|am not able to)\s+(?:\w+ly\s+)?(?:tell|say|see|know|judge|advise|recommend|compare|help|plan|choose|pick|share|give|speak)\b"
    r"(?:(?!\b(?:but|because|since|as|and)\b)[^;:.,])*|\b(?:the |this |that )?(?:choice|decision) (?:is|stays|remains) yours\b",
    re.I,
)


def says_nothing_of_au(text: str) -> bool:
    """Only what the assistant cannot do: "I can't tell how many people visited the branch yesterday." """
    return bool(OWN_LIMIT.search(text)) and not re.search(r"\w", OWN_LIMIT.sub(" ", text))


NOT_STATED_HI = re.compile(r"\b(?:nahi|nahin)\s+(?:bata\w*|di\w*|likh\w*|mil\w*)\b|नहीं\s+(?:बता|दि|दी|लिख|मिल)", re.I)


def _plus(text: str) -> str:
    """ "Zenith+", "Zenith⁺" and "zenith-plus" are one name."""
    return re.sub(r"[+⁺]", " plus ", text)


# where a thing is done, not what is sold: "5 free transactions at AU ATMs" names no product
_PLACES = frozenset("atm atms branch branches netbanking internet mobile video app apps website site page pages office offices helpline".split())


def product_names(text: str) -> set[str]:
    """Distinctive AU product words named in text: "AU Royale Savings Account" → {"royale"}."""
    text = text.replace("⁺", "+")
    out = {f"{w.lower()}+" for w in _PLUS_NAME.findall(text)}  # "Zenith+" and "Altura Plus" are cards of their own
    for m in _AU_NAME.finditer(text):
        for w in m.group(1).split():
            w = w.lower().strip(".,:;()")
            if w and w not in _GENERIC and w not in _PLACES:
                if f"{w}+" not in out:
                    out.add(w)
                break
    return out


def _names_it(name: str, hay: str) -> bool:
    """Whether a source mentions this product: a page about Zenith+ says nothing about Zenith, nor the other way round."""
    n = re.sub(r"\s+", " ", _plus(name)).strip()
    if re.search(r"\d", n) and n.replace(" ", "") in hay.replace(" ", ""):
        return True  # AU writes "Zero2One" and "Zero2 One"
    return n in hay if n.endswith(" plus") else bool(re.search(rf"{re.escape(n)}(?![\s-]*plus\b)", hay))


def _column_names(col: str) -> set[str]:
    """A comparison column: "AU Royale Savings Account" or just "Royale" / "Digital Savings"."""
    names = product_names(col if col.strip().lower().startswith("au ") else f"AU {col}")
    return {n for n in names if n not in {"feature", "features", "particulars", "detail", "details"}}


def subject(sentence: str) -> str | None:
    """What a sentence is about, read from its first words ("Demat account: zero AMC" → "demat account")."""
    words = re.sub(r"^[\W\d]+", "", sentence).split()
    head, whole = " ".join(words[:5]), " ".join(words[:8])  # read a little past it: "Zero Forex | Markup" is no forex card
    hits = [(m.start(), label) for label, pat in _SUBJECTS if (m := pat.search(whole)) and m.start() < len(head)]
    return min(hits)[1] if hits else None


def subjects_in(text: str) -> set[str]:
    return {label for label, pat in _SUBJECTS if pat.search(text)}


_DISCLAIMER = re.compile(
    r"\b(illustration|comparison|estimate|indicative|general\s+information)\b.{0,60}\b"
    r"(not\s+(?:financial|tax|investment|personal)?\s*(?:or\s+tax\s+)?advice|actual\s+figures)\b"
    r"|केवल\s+(?:एक\s+)?(?:तुलना|उदाहरण|अनुमान)",
    re.I,
)


def _claims(answer: str, card: dict[str, Any] | None) -> list[tuple[str, list[str], str]]:
    """(claim text, cited ids, extra context: the card row label + column) for each cited sentence and card cell."""
    out: list[tuple[str, list[str], str]] = []
    # "p.a." / "Rs." / "e.g." end with a dot but don't end a sentence, and keep trailing [S#]/[T#] citations attached.
    for sent in re.split(
        r"(?<!\bp\.a\.)(?<!\bRs\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bapprox\.)(?<!\bNo\.)(?<=[.!?।])\s+(?!\[[ST]\d+\])|(?<=\d\])\s+(?=[A-Z₹\u0900-\u097F])|\n+",
        answer,
    ):
        ids = CITE.findall(sent)
        if ids:
            out.append((CITE.sub("", sent).strip(), ids, ""))
    if isinstance(card, dict) and card.get("type") == "comparison":
        cols = [str(c) for c in card.get("columns") or []]
        for row in card.get("rows") or []:
            cells = row.get("cells") or []
            offset = len(cols) - len(cells) if len(cols) > len(cells) else 0
            for j, cell in enumerate(cells):
                ids = _CELL_IDS.findall(str(cell.get("cite") or ""))
                if ids:
                    col = cols[j + offset] if j + offset < len(cols) else ""
                    out.append((str(cell.get("text") or ""), ids, f"{row.get('label', '')} | {col}"))
    return out


_BY_A_TOOL = re.compile(r"\[T\d+\]")
_CREDIT_LINE = re.compile(r"\bover\s?draft|\bcash[- ]credit|\bworking[- ]capital|ओवरड्राफ्ट", re.I)
_YR = re.compile(r"\byrs?\b", re.I)  # AU's tables write "1 Yr to < 2 Yrs"


@lru_cache
def _au_words() -> frozenset[str]:
    """The English words AU uses for its products, from the fact sheets shipped with the app."""
    from saarthi.factsheets.store import load_raw, parse

    return frozenset(content_terms(" ".join(f"{s.name} {f.attribute.replace('_', ' ')} {f.value} {f.quote}" for s in parse(load_raw(None)) for f in s.facts)))


def check_claims(
    answer: str,
    *,
    card: dict[str, Any] | None,
    sources: dict[str, str],
    context: dict[str, str],
    neighbours: dict[str, list[str]],
    question: str,
    lang: str = "en",
    about: str = "",
) -> list[str]:
    """`about` is the English search query: what the question is about, whatever language it was asked in."""
    problems: list[str] = []
    claims = _claims(answer, card)
    for claim, ids, extra in claims:
        if not claim or _DISCLAIMER.search(claim) or (claim.rstrip().endswith("?") and not re.search(r"\d", claim)):  # a question claims nothing
            continue
        ids = [i for i in ids if i in sources]
        if not ids:
            continue
        quote = " ".join(sources[i] for i in ids)
        place = " ".join(context.get(i, "") for i in ids)
        hay = re.sub(r"\s+", " ", _plus(f"{quote} {place} {place.replace('-', ' ').replace('/', ' ')}")).lower()
        short = claim[:70]

        # 1. product named in the claim (or its comparison column) → the cited source mentions it
        col = extra.split("|", 1)[1] if "|" in extra else ""
        names = product_names(re.sub(r"\b0101\b", "", NOT_STATED.sub(" ", claim)))  # the app is not a product claim
        names |= _column_names(col) if col.strip() else set()
        missing = sorted(n for n in names if not _names_it(n, hay))
        if missing and not extra and len(names) > 1:
            # the line that sums up a comparison: each product's own source may be cited in the rows below it
            cited = {i for _, more, _ in claims for i in more if i in sources}
            whole = _plus(" ".join(f"{sources[i]} {context.get(i, '')}" for i in cited)).replace("-", " ").lower()
            missing = [n for n in missing if not _names_it(n, re.sub(r"\s+", " ", whole))]
        if missing:
            problems.append(
                f"'{short}' is about {', '.join(missing)} but {ids} never mentions it: cite that product's own source, or say what the source says without that name (\"it depends on the account: ...\")"
            )
            continue

        # 2. the cited sentence is about something else
        allowed = subjects_in(f"{claim} {extra} {question} {about}")
        if _ANY_ACCOUNT.search(claim):  # "an NRE account", "this account": a savings-account page is about it
            allowed |= {"savings account", "current account"}
        if _CREDIT_LINE.search(claim):  # AU describes these on its loan pages
            allowed |= {"loan"}
        subj = [s for i in ids if (s := subject(sources[i]))]
        if names:  # it names a product, found in the source above: what that product's page is about is fine too
            allowed |= subjects_in(place)
        named = set().union(*(subjects_in(sources[i]) for i in ids))  # one sentence of AU's may set two accounts side by side
        readable = lang in ("en", "hi", "hinglish") or bool(subjects_in(claim))  # "loan" in Kannada letters is a word this check cannot see
        if readable and subj and all(s not in allowed for s in subj) and not (len(named) > 1 and subjects_in(claim) & named):
            problems.append(f"'{short}' cites {ids}, which is about the {subj[0]}, not what the claim says: cite a source about it or leave it out")
            continue

        # 3. wording: a claim shares at least one content word with what it cites.
        # English claims are checked on every content word; Hindi and Hinglish claims on their Latin-script terms
        # (KYC, PAN, Aadhaar, product and feature names), which AU's English pages use too, and only when there are enough of them to judge.
        # The bank's own name ("AU Small Finance Bank's") says nothing about what a source supports.
        terms = (
            content_terms(OWN_LIMIT.sub(" ", NOT_STATED.sub(" ", claim.replace("’", "'")))) - _FILLER - _BANK - names - content_terms(question)
        )  # words that only echo the question are no claim
        terms = {t for t in terms if not re.fullmatch(r"[\d.,%]+", t)}
        if lang != "en":
            terms = {t for t in terms if len(t) >= 3}
        if lang == "hinglish":  # "bachat" and "padhai" are Hindi in Roman letters, never on AU's pages: judge the English words only
            terms &= _au_words()
        need = {"en": 2, "hi": 2}.get(lang, 3)
        near = " ".join(t for i in ids for t in neighbours.get(i, []))
        if NOT_STATED_HI.search(claim) and not re.search(r"\d", claim):
            continue  # "AU ki website par yeh nahi bataya gaya": says something is missing, claims nothing about the source
        if _BY_A_TOOL.search(claim):
            continue  # worked out: its figures are checked against the calculation, and a rate row has none of its words
        if len(terms) >= need and not terms & content_terms(_YR.sub(" year years ", f"{quote} {near} {_URL.sub(' ', place)}".replace("<", " less than "))):
            problems.append(f"'{short}' is not what {ids} says: quote what the source says or leave the claim out")
    return problems
