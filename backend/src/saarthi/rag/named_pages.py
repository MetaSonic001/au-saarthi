"""AU's own page for a product the customer names ("Zenith+", "Shakti", "Altura Plus").

Search ranks passages by meaning, and near-identical cards and accounts crowd each other out: a question about one card
was answered from two others. When the question names a variant, its own page is found by name and joins the evidence.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from saarthi.domain import Chunk, source_kind
from saarthi.lang import content_terms
from saarthi.rag.loan_rates import kinds_named

_AU_RUN = re.compile(r"\bAU\s+((?:[A-Z][\w&⁺+-]*\s*){1,5})")
_STOP = frozenset(
    "a an the of for on in at to by with and or is are be do does can i my me we you your it what which how much many au bank small finance".split()
)
_TTL_S = 300.0
_OLD = re.compile(r"/campaign/|/fincare/", re.I)  # past campaigns, and price lists of accounts no longer sold since the merger
# "Difference between X and Y" names no aspect, so each page's passages on what people compare come first
_COMPARED = content_terms("annual joining fee charges rewards benefits lounge cashback minimum balance interest limit")


def stems(text: str) -> set[str]:
    text = re.sub(r"[+⁺]", " plus ", text)  # "Zenith+" is AU's "zenith-plus" page
    return {w[:6] if len(w) > 6 else w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 1}


# Words of the category, which name no variant
CATEGORY = stems("savings saving current salary account credit debit card loan fixed recurring deposit fd rd upi app netbanking website insurance home gold")


async def _titles(rt: Any) -> list[tuple[str, str]]:
    from saarthi.storage.db import Page

    at, rows = getattr(rt, "_named_pages", (0.0, []))
    if not rows or time.monotonic() - at > _TTL_S:
        async with rt.db.session() as s:
            q = select(Page.url, Page.title).where(Page.status == "ok", Page.chunk_count > 0)
            rows = [(u, t or "") for u, t in (await s.execute(q)).all() if source_kind(u) != "blog" and not _OLD.search(u)]
        rt._named_pages = (time.monotonic(), rows)
    return rows


async def find(rt: Any, words: set[str], limit: int = 2) -> list[str]:
    """Pages whose title or address carries every one of these words: product pages before PDFs, closest name first."""
    if rt is None or not words:
        return []
    hits = []
    for url, title in await _titles(rt):
        slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
        if words <= stems(f"{title} {slug}"):
            hits.append((slug.lower().endswith(".pdf"), len(stems(slug) - words), len(url), url))
    return [h[-1] for h in sorted(hits)[:limit]]


async def unknown(rt: Any, query: str, chunks: list[Chunk]) -> str:
    """The product the customer names that no AU page carries ("AU Diamond Elite Super FD"), or ""."""
    for m in _AU_RUN.finditer(query):
        first = next((w for w in m.group(1).split() if stems(w) - CATEGORY), "")
        words = stems(first)
        if not words or not stems(m.group(1)) & CATEGORY or await find(rt, words, 1):
            continue
        if rt is not None and not any(words <= stems(c.text) for c in chunks):
            return m.group(0).strip()
    return ""


async def unknown_loan(rt: Any, query: str, chunks: list[Chunk]) -> str:
    """A word before "loan" that no page title and nothing found carries ("boat loan"), or "". It may only describe the loan
    ("urgent loan"), so the model is told to judge."""
    for kind in kinds_named(query):
        words = stems(kind) - CATEGORY
        if rt is not None and words and not await find(rt, words, 1) and not any(words <= stems(c.text) for c in chunks):
            return kind
    return ""


UNKNOWN_LOAN_NOTE = """Nothing found on AU's website mentions "{name}". If "{name} loan" is a kind of loan or what the money is for, begin by saying
that AU's website does not show a {name} loan, and never give the rate, fee or terms of another loan as if they were for it; you may name
AU loans that could be asked about. If "{name}" only describes how they want a loan (urgent, cheap, small), ignore this note."""

UNKNOWN_NOTE = """No page of AU's website names a product called "{name}". Begin by saying that AU's website does not show it. Then give what AU
does publish for that kind of product. Never describe "{name}" or give it a rate."""


async def missing_product(rt: Any, reader: Any, query: str, have: list[Chunk], limit: int = 2) -> list[Chunk]:
    """The kind of product they ask about, when nothing found is from its own pages: AU's education loan has only a schedule
    of charges, which pages on sending money abroad pushed out."""
    from saarthi.agent import catalog

    asked = catalog.find(query)[:2]
    want, out = content_terms(query), []
    for p in asked:
        if rt is None or any((o := catalog.for_url(c.url)) and o.id == p.id for c in have):
            continue
        urls = [u for u, _ in await _titles(rt) if (o := catalog.for_url(u)) and o.id == p.id][:6]
        chunks = [c for u in urls for c in await reader.chunks(u)]
        out += sorted(chunks, key=lambda c: -len(want & content_terms(f"{c.title} {c.section} {c.text}")))[:limit]
    return out


async def own_passages(rt: Any, reader: Any, query: str, facets: list[str] | None = None, per_product: int = 2) -> list[Chunk]:
    """The passages of each named product's own page that fit the question best."""
    runs = [m.group(1).split() for m in _AU_RUN.finditer(query)] + [f.split() for f in facets or []]
    out: dict[str, Chunk] = {}
    seen: set[str] = set()
    want = content_terms(query)
    if len(runs) > 1:
        want, per_product = want | _COMPARED, per_product + 1
    for run in runs[:4]:
        pages: list[str] = []
        for n in range(len(run), 0, -1):  # "Altura Plus Credit Card Annual Fee" → … → "Altura Plus"
            if (words := stems(" ".join(run[:n])) - CATEGORY) and (pages := await find(rt, words, 1)):
                break
        if not pages or pages[0] in seen:
            continue
        seen.add(pages[0])
        chunks = await reader.chunks(pages[0])
        for c in sorted(chunks, key=lambda c: -len(want & content_terms(f"{c.section} {c.text}")))[:per_product]:
            out[c.id] = c
    return list(out.values())
