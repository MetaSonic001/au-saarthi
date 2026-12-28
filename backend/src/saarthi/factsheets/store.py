"""Fact sheets: each AU product's fees, limits, benefits and who it is for, every value tied to the sentence that states it.

Search finds passages that resemble a question; it cannot say which of 25 cards has no forex fee. A sheet can, because
the same facts are read for every product of a family. Sheets are made from AU's pages by the model (build.py) and are
never trusted blindly: before a value is used, its sentence must still be on the indexed page, word for word. A page
that changed simply loses the facts it no longer states until its sheet is made again.

The map: department → family ("credit_card") → product → facts. Families and departments come from product_tree.yaml.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from saarthi.domain import Chunk, Sentence

log = structlog.get_logger(__name__)

if TYPE_CHECKING:
    from saarthi.runtime import Runtime

BLOB_KEY = "factsheets/sheets.json"
SHIPPED = Path(__file__).resolve().parent.parent / "data" / "fact_sheets.json"
_TTL_S = 300.0

# What is worth knowing about a product, by family. The model may only fill these, so products stay comparable.
ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "card": ("joining_fee", "annual_fee", "fee_waiver", "forex_markup", "rewards", "lounge", "fuel", "milestone", "insurance", "offers", "eligibility", "secured_by"),
    "account": ("minimum_balance", "eligibility", "debit_card", "free_transactions", "charges", "lounge", "insurance", "benefits"),
    "deposit": ("minimum_amount", "tenure", "eligibility", "payout", "withdrawal", "tax", "benefits"),
    "loan": ("purpose", "amount", "tenure", "eligibility", "documents", "processing_fee", "prepayment", "late_payment", "share_of_value", "benefits"),
    "protect": ("purpose", "cover", "eligibility", "premium", "benefits", "provider"),
    "invest": ("purpose", "minimum_amount", "eligibility", "charges", "tax", "benefits"),
    "service": ("purpose", "charges", "limits", "eligibility", "benefits"),
}  # fmt: skip
SUITS = (
    "travel", "international", "shopping", "groceries", "fuel", "dining", "movies", "upi", "cashback", "premium", "business", "first_card", "low_fee",
    "student", "salaried", "self_employed", "professional", "senior", "women", "children", "farmer", "nri", "low_balance", "high_balance", "home", "vehicle",
    "education", "emergency", "health", "family", "retirement", "tax_saving", "regular_income", "long_term", "short_term", "online",
)  # fmt: skip


@dataclass(frozen=True)
class Fact:
    attribute: str
    value: str  # a few words, figures exactly as the page has them
    url: str
    sentence_id: str
    quote: str


@dataclass
class Sheet:
    id: str
    name: str
    family: str  # product id in product_tree.yaml ("credit_card")
    kind: str  # key of ATTRIBUTES
    url: str
    suits: tuple[str, ...] = ()
    only_for: str = ""  # the closed group it is for ("chartered accountants"); "" = anyone who meets the usual rules
    facts: list[Fact] = field(default_factory=list)
    pages: dict[str, str] = field(default_factory=dict)  # page → content hash it was read from


def load_raw(rt: Runtime | None) -> dict[str, Any]:
    """The newest sheets: the ones made on this server, else those shipped with the code."""
    own = None
    if rt is not None and (raw := rt.blobs.get(BLOB_KEY)):
        own = json.loads(raw)
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8")) if SHIPPED.exists() else {"made_at": "", "sheets": []}
    return own if own and own.get("made_at", "") >= shipped.get("made_at", "") else shipped


def parse(raw: dict[str, Any]) -> list[Sheet]:
    out = []
    for s in raw.get("sheets", []):
        facts = [Fact(**f) for f in s.get("facts", [])]
        known = {k: v for k, v in s.items() if k in Sheet.__dataclass_fields__}  # sheets saved by another version may hold other fields
        known["name"] = re.sub(r"[+⁺]\s*Plus\b", "⁺", known["name"])  # one page of AU's writes "Zenith⁺ Plus"
        out.append(Sheet(**{**known, "suits": tuple(s.get("suits", ())), "facts": facts}))
    return out


async def all_sheets(rt: Any) -> list[Sheet]:
    at, sheets = getattr(rt, "_sheets", (0.0, []))
    if not sheets or time.monotonic() - at > _TTL_S:
        sheets = parse(await asyncio.to_thread(load_raw, rt if hasattr(rt, "blobs") else None))
        if rt is not None:
            rt._sheets = (time.monotonic(), sheets)
    return sheets


def _words(name: str) -> frozenset[str]:
    flat = unicodedata.normalize("NFKC", name).lower().replace("+", " plus ")
    return frozenset(re.findall(r"[^\W_]+", flat)) - {"au", "the", "bank"}


def named(sheets: list[Sheet], name: str) -> Sheet | None:
    """The product a name or id means: "zenith-plus-credit-card", "Zenith⁺" and "AU Zenith+ Card" are one card, and
    "Zenith" is another. None when it could be more than one."""
    want = _words(name)
    if not want:
        return None
    for loose in (frozenset[str](), frozenset({"credit", "debit", "card", "cards", "account", "savings", "loan"})):
        # a loose name is matched by what is left of it, but never against a word it does have ("Royale debit card")
        hits = {s.id: s for s in sheets for w in (_words(s.id), _words(s.name)) if w - loose and w - loose == want - loose and (not loose or want & loose <= w)}
        if len(hits) == 1:
            return next(iter(hits.values()))
        if exact := next((s for s in hits.values() if _words(s.id) == want), None):
            return exact
    return None


_KIND_WORDS = {"card": ("card", "cards", "कार्ड"), "account": ("account", "accounts", "khata", "खाता")}
_LOOSE = frozenset({"credit", "debit", "card", "cards", "account", "savings", "current", "metal"})


def mentioned(sheets: list[Sheet], text: str, limit: int = 3) -> list[Sheet]:
    """The cards and accounts a text names, longest name first: "Altura Plus" is not also "Altura"."""
    flat = unicodedata.normalize("NFKC", text).lower().replace("+", " plus ")
    left = f" {' '.join(re.findall(r'[^\W_]+', flat))} "
    names = []
    for s in sheets:
        own = " ".join(
            w for w in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s.name).lower().replace("+", " plus ")) if w not in _LOOSE | {"au", "the"}
        )
        if own and s.id != s.family and any(f" {w} " in left for w in _KIND_WORDS.get(s.kind, ())):
            names.append((own, s))
    out: list[Sheet] = []
    for own, s in sorted(names, key=lambda x: -len(x[0])):
        if f" {own} " in left:
            out.append(s)
            left = left.replace(f" {own} ", "  ")
    return out[:limit]


# What a question about one point is about. Anything else ("benefits", "compare them") gets every fact.
_POINTS = {
    "forex_markup": r"forex|mark-?\s?up|foreign|international|abroad|overseas",
    "lounge": r"lounge|airport",
    "annual_fee|joining_fee|fee_waiver|charges|minimum_balance": r"\bfees?\b|charges?\b|waive|waiver|\bfree\b|cost|minimum balance",
    "eligibility|secured_by": r"eligib|\bage\b|income|salary|who can|qualify",
    "rewards|milestone": r"reward|points?\b|cashback|milestone",
}
_ALL = re.compile(r"benefit|feature|offer|compar|differen|better|\bbest\b|which|should i|tell me|about|details?|\bvs\b|worth", re.I)


def _points(text: str) -> set[str]:
    return {a for names, words in _POINTS.items() if re.search(words, text, re.I) for a in names.split("|")}


async def across(reader: Any, sheets: list[Sheet], family: str, text: str) -> tuple[Sheet, list[tuple[Fact, Sentence, Chunk]]] | None:
    """One point over a whole family ("minimum age for AU credit cards"), as lines of value and the products that state
    it, lowest figure first. A rule is seen to hold for all only when all state it, and an exception cannot be missed."""
    keys = _points(text)
    mine = [s for s in sheets if s.family == family and s.id != family]
    if not keys or len(mine) < 3:
        return None
    lines: dict[tuple[Any, ...], tuple[Fact, Sentence, Chunk, list[str]]] = {}
    silent = {a: [s.name for s in mine if not any(f.attribute == a for f in s.facts)] for a in keys if any(f.attribute == a for s in mine for f in s.facts)}
    for s, live in zip(mine, await asyncio.gather(*(live_facts(reader, s) for s in mine)), strict=True):
        for f, sentence, chunk in live:
            if f.attribute not in keys:
                continue
            flat = re.sub(r"\b(?:zero|nil|no|free)\b", "0", f.value.lower())
            nums = tuple(float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", flat))
            who = tuple(w for w in ("self", "salaried", "add-on", "income") if w in flat)
            same = (f.attribute, nums, who if nums else flat.strip(". "))
            lines.setdefault(same, (f, sentence, chunk, []))[3].append(s.name)
    rows = sorted(lines.items(), key=lambda x: (x[0][0], x[0][1] or (float("inf"),)))
    facts = [
        (Fact(f.attribute, f"{f.value} Stated for: {', '.join(dict.fromkeys(names))}.", f.url, f.sentence_id, f.quote), s, c) for _, (f, s, c, names) in rows
    ]
    note = " ".join(f"No {a.replace('_', ' ')} is stated for: {', '.join(names)}." for a, names in silent.items() if names)
    return (Sheet(family, f"All {len(mine)} products of this kind compared. {note}", family, mine[0].kind, facts[0][2].url), facts) if facts else None


def about(facts: list[tuple[Fact, Sentence, Chunk]], text: str) -> list[tuple[Fact, Sentence, Chunk]]:
    """The facts a question asks for; all of them when it asks about the product as a whole."""
    keys = _points(text)
    hit = [f for f in facts if f[0].attribute in keys]
    return facts if not hit or _ALL.search(text) else hit


def names_by_family(sheets: list[Sheet]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in sheets:
        out.setdefault(s.family, []).append(s.name)
    return out


async def live_facts(reader: Any, sheet: Sheet) -> list[tuple[Fact, Sentence, Chunk]]:
    """The facts whose sentence is still on the indexed page, with that sentence."""
    where: dict[tuple[str, str], tuple[Sentence, Chunk]] = {}
    for url in {f.url for f in sheet.facts}:
        try:
            for c in await reader.chunks(url):
                for s in c.sentences:
                    where.setdefault((url, " ".join(s.text.split())), (s, c))
        except Exception as exc:  # one unreadable page leaves out its own facts only
            log.warning("factsheets.page_unreadable", url=url, error=repr(exc)[:120])
    return [(f, *hit) for f in sheet.facts if (hit := where.get((f.url, " ".join(f.quote.split()))))]
