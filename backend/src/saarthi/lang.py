"""Language detection, Hinglish normalisation and sentence splitting (English + Hindi)."""

from __future__ import annotations

import re
import unicodedata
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
    words = {str(k).lower(): str(v) for k, v in data["words"].items()}
    return {**{_plain_hindi(k): v for k, v in words.items()}, **words}


@lru_cache
def _hinglish_markers() -> frozenset[str]:
    data = yaml.safe_load((DATA_DIR / "hinglish_lexicon.yaml").read_text(encoding="utf-8"))
    return frozenset(str(w).lower() for w in data["markers"])


@lru_cache
def _banking_vocab() -> tuple[str, ...]:
    data = yaml.safe_load((DATA_DIR / "hinglish_lexicon.yaml").read_text(encoding="utf-8"))
    return tuple(str(w).lower() for w in data["banking_vocab"])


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


@lru_cache
def _known_words() -> frozenset[str]:
    """Words AU itself writes (scripts/known_words.py). A word that exists is never "corrected" into one that looks like it:
    "earns" is not "years", "payment" is not "prepayment", "change" is not "charge"."""
    return frozenset((DATA_DIR / "known_words.txt").read_text(encoding="utf-8").split())


def correct_spelling(text: str) -> str:
    """Fix misspellings of banking words (fixd → fixed, intrest → interest) with fuzzy matching. Real words stay."""
    vocab = _banking_vocab()
    out = []
    for token in re.findall(r"\w+|\W+", text):
        low = token.lower()
        if len(low) >= 4 and low.isalpha() and low not in vocab and low not in _known_words() and low not in _lexicon():
            match = process.extractOne(low, vocab, scorer=fuzz.ratio, score_cutoff=80)
            if match:
                out.append(match[0])
                continue
        out.append(token)
    return "".join(out)


def _plain_hindi(word: str) -> str:
    """Without the dot under a letter, which many people leave out: ज़्यादा and ज्यादा are one word."""
    return unicodedata.normalize("NFD", word).replace("\u093c", "")


# पता is an address, but "पता नहीं" and "pata karna hai" are about knowing
_TO_KNOW = re.compile(r"(?:पता|\bpata)\s+(?:नहीं|है|कर|चल|लग|nahi|nahin|hai|kar|chal|lag)\S*", re.I)


def hinglish_to_english(text: str) -> str:
    """Rule-based gloss of Hinglish words into English search terms (used offline and as a second query)."""
    lex = _lexicon()
    text = _TO_KNOW.sub(" ", text)
    # Devanagari words as whole runs (vowel signs are not \w, so \w+ would cut words apart)
    words = re.findall(r"[\u0900-\u0963\u0966-\u097F]+|\w+|[^\w\u0900-\u0963\u0966-\u097F]+", text)
    out = []
    vocab = set(_banking_vocab())
    markers = _hinglish_markers()
    for w in words:
        low = w.lower()
        repl = lex.get(low) or lex.get(_plain_hindi(low))
        if repl is None and _DEVANAGARI.match(w):
            repl = " "  # unknown Hindi word (के, लिए, है): drop it from the English search query
        elif repl is None and low.isalpha() and len(low) >= 4 and low not in vocab and low not in _known_words():
            # a misspelt Hinglish word ("ktna", "amhine") is read as the nearest word the lexicon knows
            match = process.extractOne(low, list(lex), scorer=fuzz.ratio, score_cutoff=80)
            if match and match[0].isascii():
                repl = lex[match[0]]
        if repl is None and low in markers:
            repl = ""  # a Hinglish function word with no search meaning ("hai", "karo")
        out.append(repl if repl is not None else w)
    gloss = re.sub(r"\s+", " ", "".join(out)).strip()
    return correct_spelling(gloss)


# ---------- product names in Hindi letters ----------
_CONSONANTS = dict(zip("कखगघचछजझटठडढणतथदधनपफबभमयरलवशषसहळ", "k k g g C C j j t t d d n t t d d n p f b b m y r l v S S s h l".split(), strict=True))
_VOWELS = dict(zip("अआइईउऊऋएऐऑओऔऍ", "a a i i u u r e e o o o e".split(), strict=True)) | dict(zip("ािीुूृेैॉोौॅ", "a i i u u r e e o o o e".split(), strict=True))
_HINDI_WORD = re.compile(r"[\u0900-\u0963\u0970-\u097F]+")
_AS_HEARD = (
    (r"ph", "f"),
    (r"ch", "C"),
    (r"sh", "S"),
    (r"ck|q|c(?![eiy])", "k"),
    (r"c(?=[eiy])", "s"),
    (r"x", "ks"),
    (r"([bdgjkpt])h", r"\1"),
    (r"w", "v"),
    (r"z", "j"),
    (r"y\b", "i"),
    (r"(.)\1", r"\1"),
)


def _heard(word: str) -> str:
    """Roughly how a word sounds, the same for "Altura" and "अल्टुरा"."""
    out = ""
    for i, ch in enumerate(w := _plain_hindi(word)):
        if ch in _CONSONANTS:
            bare = i + 1 < len(w) and w[i + 1] not in _VOWELS and w[i + 1] != "्" and ch != "ं"  # a consonant without a sign carries "a"
            out += _CONSONANTS[ch] + ("a" if bare else "")
        elif ch in _VOWELS:
            out += _VOWELS[ch]
        elif ch in "ंँ":
            out += "n"
        elif ch.isascii():
            out += ch.lower()
    for pat, to in _AS_HEARD:
        out = re.sub(pat, to, out)
    return out


@lru_cache(maxsize=64)
def _names_heard(names: frozenset[str]) -> dict[str, str]:
    also = {_heard(n).replace("u", "a"): n for n in sorted(names)}  # "ultra", "plus": an English "u" is often written as "a"
    return {**also, **{_heard(n): n for n in sorted(names)}}


def names_in_latin(text: str, names: frozenset[str]) -> str:
    """Product names written in Hindi letters, in the letters AU uses: "अल्टुरा कार्ड की फीस" → "altura कार्ड की फीस".
    By sound, so every product is covered without a list of spellings. A Hindi word the lexicon knows is never a name, unless
    it goes on from one ("अल्टुरा प्लस")."""
    if not _DEVANAGARI.search(text):
        return text
    heard, lex = _names_heard(names), _lexicon()
    after = -1  # where the last name ended

    def latin(m: re.Match[str]) -> str:
        nonlocal after
        word, name = m[0], ""
        means = lex.get(word) or lex.get(_plain_hindi(word))
        if means is not None:
            name = means if means in names and not text[after : m.start()].strip() and after >= 0 else ""
        elif len(sound := _heard(word)) >= 3:
            bones = re.sub(r"[aeiou]", "", sound)
            same = [h for h in heard if len(h) > 4 and re.sub(r"[aeiou]", "", h) == bones] if len(sound) > 4 else []
            best = process.extractOne(sound, same, scorer=fuzz.ratio, score_cutoff=70)
            name = heard.get(sound) or (heard[best[0]] if best else "")
        if name:
            after = m.end()
        return name or word

    return _HINDI_WORD.sub(latin, text)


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
