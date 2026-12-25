"""Language detection, Hinglish normalisation and sentence splitting (English + Hindi)."""

from __future__ import annotations

import re
from functools import lru_cache

import yaml
from rapidfuzz import fuzz, process

from saarthi.config import DATA_DIR
from saarthi.domain import Lang

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD = re.compile(r"[A-Za-z]+")


@lru_cache
def _lexicon() -> dict[str, str]:
    data = yaml.safe_load((DATA_DIR / "hinglish_lexicon.yaml").read_text(encoding="utf-8"))
    return {str(k).lower(): str(v) for k, v in data["words"].items()}


@lru_cache
def _hinglish_markers() -> frozenset[str]:
    data = yaml.safe_load((DATA_DIR / "hinglish_lexicon.yaml").read_text(encoding="utf-8"))
    return frozenset(str(w).lower() for w in data["markers"])


@lru_cache
def _banking_vocab() -> tuple[str, ...]:
    data = yaml.safe_load((DATA_DIR / "hinglish_lexicon.yaml").read_text(encoding="utf-8"))
    return tuple(str(w).lower() for w in data["banking_vocab"])


# ---------- Hindi copied from a PDF ----------
# PDF text often breaks after a vowel sign: "20 ला ख चा हि ए" for "20 लाख चाहिए". Nothing downstream can read an
# amount or a tenure from that, so the words are put back together first. Text without such breaks is never touched.
_DEVA_RUN = re.compile(r"[\u0900-\u0963\u0970-\u097F]+(?: +[\u0900-\u0963\u0970-\u097F]+)+")
_DEPENDENT = re.compile(r"[\u0900-\u0903\u093A-\u094F\u0955-\u0957\u0962\u0963]")  # signs that cannot start a word
_ONE_LETTER_WORDS = frozenset("न व".split())
_COMMON_HINDI = frozenset(
    """मुझे मुझको मेरा मेरी मेरे मैं हम हमें आप आपका आपकी अपना अपनी अपने यह वह इस उस ये वे है हैं हूँ हूं था थी थे हो होगा होगी होंगे
    का की के को से में पर तक और या अगर तो भी ही नहीं मत बाद पहले आज कल अब अभी हर रोज़ कितना कितनी कितने क्या क्यों कैसे कब कहाँ कौन कौनसा
    कौनसी चाहिए चाहता चाहती सकता सकती सकते करूँ करूं करना करने कर करें किया जमा निवेश डालूँ डालूं रखूँ रखूं रखना मिलेगा मिलेगी मिलेंगे
    मिल मिलता मिलती बताओ बताइए बताएं लेना लेने लूँ देना देने दे लाख करोड़ हज़ार हजार सौ रुपये रुपए रुपया पैसा पैसे साल सालों महीने महीना
    महीनों दिन दिनों घर गाड़ी दुकान व्यापार खेती ट्रैक्टर शादी पढ़ाई बेटी बेटा पत्नी पति पिता माता माँ लिए वाला वाली वाले सैलरी वेतन आय उम्र
    बैंक खाता खाते खोलना लोन किस्त ब्याज दर कार्ड क्रेडिट डेबिट बीमा शुल्क सीमा भेजना भेजूँ विदेश भारत एफडी आरडी ईएमआई""".split()
)


def join_broken_hindi(text: str) -> str:
    """Rejoin Devanagari words split by stray spaces; returns the text unchanged unless it is clearly broken."""

    def fragment(w: str) -> bool:
        return bool(_DEPENDENT.match(w)) or (len(w) == 1 and w not in _ONE_LETTER_WORDS)

    if sum(fragment(w) for w in text.split() if _DEVANAGARI.match(w)) < 2:
        return text
    known = _COMMON_HINDI | {w for w in _lexicon() if _DEVANAGARI.match(w)}

    def join(m: re.Match[str]) -> str:
        out: list[str] = []
        parts, i = m.group(0).split(), 0
        while i < len(parts):
            n = next((n for n in range(min(6, len(parts) - i), 1, -1) if "".join(parts[i : i + n]) in known), 1)
            word = "".join(parts[i : i + n])
            if n == 1 and out and fragment(word):
                out[-1] += word  # not a known word, but this piece cannot stand alone
            else:
                out.append(word)
            i += n
        return " ".join(out)

    return _DEVA_RUN.sub(join, text)


def detect_lang(text: str) -> Lang:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return Lang.EN
    deva = sum(1 for c in letters if _DEVANAGARI.match(c))
    if deva / len(letters) > 0.3:
        return Lang.HI
    words = [w.lower() for w in _LATIN_WORD.findall(text)]
    if not words:
        return Lang.EN
    markers = _hinglish_markers()
    hits = sum(1 for w in words if w in markers)
    if hits >= 2 or (hits >= 1 and len(words) <= 4) or hits / len(words) >= 0.2:
        return Lang.HINGLISH
    return Lang.EN


def correct_spelling(text: str) -> str:
    """Fix common misspellings of banking words (fixd → fixed, intrest → interest) with fuzzy matching."""
    vocab = _banking_vocab()
    out = []
    for token in re.findall(r"\w+|\W+", text):
        low = token.lower()
        if len(low) >= 4 and low.isalpha() and low not in vocab and low not in _lexicon():
            match = process.extractOne(low, vocab, scorer=fuzz.ratio, score_cutoff=80)
            if match:
                out.append(match[0])
                continue
        out.append(token)
    return "".join(out)


def hinglish_to_english(text: str) -> str:
    """Rule-based gloss of Hinglish words into English search terms (used offline and as a second query)."""
    lex = _lexicon()
    # Devanagari words as whole runs (vowel signs are not \w, so \w+ would cut words apart)
    words = re.findall(r"[\u0900-\u097F]+|\w+|[^\w\u0900-\u097F]+", text)
    out = []
    vocab = set(_banking_vocab())
    markers = _hinglish_markers()
    for w in words:
        low = w.lower()
        repl = lex.get(low)
        if repl is None and _DEVANAGARI.match(w):
            repl = " "  # unknown Hindi word (के, लिए, है): drop it from the English search query
        elif repl is None and low.isalpha() and len(low) >= 4 and low not in vocab:
            # a misspelt Hinglish word ("ktna", "amhine") is read as the nearest word the lexicon knows
            match = process.extractOne(low, list(lex), scorer=fuzz.ratio, score_cutoff=80)
            if match and match[0].isascii():
                repl = lex[match[0]]
        if repl is None and low in markers:
            repl = ""  # a Hinglish function word with no search meaning ("hai", "karo")
        out.append(repl if repl is not None else w)
    gloss = re.sub(r"\s+", " ", "".join(out)).strip()
    return correct_spelling(gloss)


# ---------- sentence splitting ----------

_ABBREV = [
    "p.a.",
    "p.m.",
    "a.m.",
    "rs.",
    "no.",
    "nos.",
    "e.g.",
    "i.e.",
    "etc.",
    "approx.",
    "min.",
    "max.",
    "yrs.",
    "mr.",
    "mrs.",
    "ms.",
    "dr.",
    "sr.",
    "jr.",
    "vs.",
    "inc.",
    "ltd.",
    "pvt.",
    "govt.",
    "a/c.",
    "w.e.f.",
    "t&c.",
]
_SPLIT = re.compile(r"(?<=[.!?।])\s+(?=[\"'(\[]?[A-Z0-9\u0900-\u097F₹*•\u0000])")


def split_sentences(text: str) -> list[str]:
    protected = text
    for i, ab in enumerate(_ABBREV):
        protected = re.sub(re.escape(ab), f"\u0000{i}\u0000", protected, flags=re.I)
    protected = re.sub(r"(\d)\.(\d)", "\\1\u0001\\2", protected)
    parts = _SPLIT.split(protected)
    out = []
    for p in parts:
        p = p.replace("\u0001", ".")
        p = re.sub(r"\u0000(\d+)\u0000", lambda m: _ABBREV[int(m.group(1))], p, flags=0)
        p = p.strip()
        if p:
            out.append(p)
    # Restore original casing of abbreviations: we replaced case-insensitively, so map back from source text.
    return [_restore_case(text, s) for s in out]


def _restore_case(source: str, sentence: str) -> str:
    idx = source.lower().find(sentence.lower())
    return source[idx : idx + len(sentence)] if idx >= 0 else sentence


# ---------- content terms (lexical coverage) ----------
_STOP = frozenset(
    "a an the is are was were be to of in on for and or with what which who how much many do does i my me can could "
    "you your it this that there any about tell please give get from at by as kya hai ka ki ke ko se me mein aur "
    "kitna kitni kitne kaise kab pe par sakte sakta sakti hota hoti ho raha karna karo chahiye mujhe mera meri hum ye "
    "wo bhi nahi agar toh tho".split()
)


def content_terms(text: str) -> set[str]:
    """Lower-cased, lightly stemmed content words (stop words and Hinglish fillers removed)."""
    return {stem(w) for w in re.findall(r"[a-z0-9.%]+", text.lower()) if w not in _STOP and len(w) > 1}


def stem(w: str) -> str:
    """Light, consistent stemming: "balance" / "balances", "charge" / "charged" / "charges", "rate" / "rates" each meet
    in one form (the old suffix strip turned "balances" into "balanc" but left "balance" alone, so they never met)."""
    if not w.isalpha() or len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("sses", "xes", "ches", "shes", "zes")):
        w = w[:-2]
    elif w.endswith("ing") and len(w) > 5:
        w = w[:-3]
    elif w.endswith("ed") and len(w) > 4:
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    return w[:-1] if w.endswith("e") and len(w) > 3 else w
