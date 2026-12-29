"""Hybrid retrieval: dense + BM25 with RRF per query variant, cross-encoder rerank, authority, page diversity."""

from __future__ import annotations

import asyncio
import math
import re
from datetime import UTC, datetime
from itertools import zip_longest
from typing import Any

from saarthi.domain import Chunk, RetrievedChunk
from saarthi.lang import content_terms
from saarthi.runtime import Runtime

_CROSS_SELL = re.compile(r"(?:^|›)\s*(more from the world of au|you may also like|related products)\b", re.I)
_RATE_Q = re.compile(r"\b(rates?|interest|roi|yield|returns?|mclr|ebl?r|repo|base rate|benchmark|byaj|ब्याज|दर|दरें)\b", re.I)
_COMPARE_DEPOSIT_Q = re.compile(
    r"\b(savings?.*(?:fd|fixed\s+deposit)|(?:fd|fixed\s+deposit).*savings?|(?:fd|fixed\s+deposit).*(?:rd|recurring\s+deposit)|(?:rd|recurring\s+deposit).*(?:fd|fixed\s+deposit))\b",
    re.I,
)
_PDF_TOC = re.compile(r"\b(table\s+of\s+contents|contents)\b.{0,120}(?:\b\d{1,2}\s*\.\s+[A-Z]|\.{3,})", re.I | re.S)
_GENERIC_TNC_PDF = re.compile(r"general[-_ ]?(?:tc|terms)|terms[-_ ]?(?:and[-_ ]?)?conditions", re.I)
# The question is about the blog's own kind of content (tips, how-to, explainers): blogs compete on equal terms.
_BLOG_Q = re.compile(r"\b(blog|tips?|ideas?|guide|explain|why should|benefits of|difference between|vs\.?|फायदे|टिप्स)\b", re.I)
# "How do I change my address?": the steps, which AU gives in guides and support pages. Its legal terms name the same thing only as a duty.
_HOWTO_Q = re.compile(
    r"\bhow (?:do|can|could|should|to)\b|\b(?:steps?|procedure|process) (?:to|for|of)\b|\bkaise\b|कैसे"
    r"|\b(?:change|update|correct)\b.{0,25}\b(?:address|mobile|phone|number|e-?mail|nominee|name|signature|kyc|pan)\b"  # "please change my address"
    r"|\b(?:address|mobile|phone|number|e-?mail|nominee|name|signature)\b.{0,25}\b(?:change|update|correct)\b",
    re.I,
)
_LEGAL = re.compile(r"terms|condition|disclaimer|agreement|annexure|tnc|undertaking|declaration", re.I)
_CHARGE_Q = re.compile(r"\b(charge|fee|penalt|shulk|शुल्क|cost)\w*", re.I)


def _superseded(chunks: list[Chunk]) -> set[str]:
    """Documents with a newer edition among the candidates: AU keeps an old "mitc(with-schedule-of-charges).pdf" beside
    the current "SOC_CC-MITC(with-Schedule-of-Charges).pdf", with other fees in it."""
    docs = {c.url: (re.sub(r"[^a-z0-9]", "", c.url.lower().rsplit("/", 1)[-1][:-4]), c.last_modified) for c in chunks if c.url.lower().endswith(".pdf")}
    return {
        u
        for u, (name, at) in docs.items()
        if len(name) >= 12
        and at
        and any(v != u and (name in other or other in name) and len(other) >= 12 and then and then > at for v, (other, then) in docs.items())
    }


def is_pdf_toc(chunk: Chunk) -> bool:
    """True when a PDF chunk looks like a table-of-contents / 'Contents' listing rather than substantive content."""
    if not chunk.url.lower().split("?")[0].endswith(".pdf"):
        return False
    head = (chunk.section or "").split("›")[-1].strip().lower()
    if head in ("contents", "table of contents", "index"):
        return True
    sample = f"{chunk.section}\n{chunk.text[:400]}"
    if _PDF_TOC.search(sample):
        return True
    # Dense numbered section outline without prose verbs: e.g. "1. Definitions 2. Accounts 3. Savings 4. Fixed Deposits"
    if re.search(r"\bcontents\b", sample, re.I) and len(re.findall(r"\b\d{1,2}\.\s+[A-Z][a-z]+", sample)) >= 3:
        return True
    return False


# Letters to customers about one past event, still online with the tax limits of that year (₹40,000 and ₹50,000)
_PAST_LETTER = re.compile(r"/tnc/tds-recovery", re.I)
_INTERNAL = re.compile(r"\.(xlsx?|csv)(\?|$)|recovery[-_ ]?agent|list[-_ ]of[-_ ](recovery|agents|dsa|vendors|empanel)|empanel", re.I)


_YEAR = re.compile(r"(?<!\d)(20[0-4]\d)(?!\d)")


def dated(chunk: Chunk, this_year: int) -> bool:
    """A passage whose newest year (in its text, headings or URL) is three or more years back: an old campaign,
    offer or notice. It still answers when nothing newer does, but current pages rank above it."""
    years = [int(y) for y in _YEAR.findall(f"{chunk.url} {chunk.title} {chunk.section} {chunk.text}")]
    return bool(years) and max(years) <= this_year - 3


def internal_list(url: str, title: str = "") -> bool:
    """Spreadsheets and internal lists (recovery agents, empanelled vendors) are never shown as an answer's page."""
    return bool(_INTERNAL.search(url) or _INTERNAL.search(title or ""))


_COMPANY_CARD = re.compile(r"/(?:commercial|corporate)-credit-cards?(?:/|$)", re.I)
_COMPANY_Q = re.compile(r"\b(corporate|commercial|company|business|purchase)\b", re.I)
# Card interest is charged by the month: the schedule of charges states it ("3.75% per month"), a policy only its ceiling
_CARD_RATE_Q = re.compile(r"(?=.*\bcredit cards?\b)(?=.*\b(?:interest|apr|finance charges?|revolv\w*|minimum (?:amount )?due)\b)", re.I | re.S)
_MONTHLY_RATE = re.compile(r"\d(?:\.\d+)?\s?%\s?(?:per month|p\.?\s?m\b)", re.I)
_NOT_TERMS = re.compile(
    r"nsfireport|/disclosures?/|/investors?/|annual-report|yearly-compliance|/reports/|reports?-presentation|investor-presentation"
    r"|transcript|/press|/media/|payment-of-bonus",
    re.I,
)
_INVESTOR_Q = re.compile(r"investor|sharehold|annual report|\bagm\b|dividend|financial results|quarterly results|disclosure|ipo\b", re.I)


_FACET_GENERIC = {"account", "accounts", "deposit", "deposits", "bank", "the", "scheme", "plan", "and", "for"}
_FACET_ABBR = {"fd": "fixed", "fds": "fixed", "rd": "recurring", "rds": "recurring", "sa": "savings"}


def _is_own_page(facet: str, chunk: Chunk) -> bool:
    """The page is about this product: a distinctive word of the product's name is in its URL path or title."""
    words = {_FACET_ABBR.get(w, w) for w in re.findall(r"[a-z0-9]+", facet.lower())} - _FACET_GENERIC
    words = {w for w in words if len(w) >= 3}
    hay = f"{chunk.url.lower().split('?')[0].split('://', 1)[-1].split('/', 1)[-1]} {(chunk.title or '').lower()}"
    return bool(words) and any(re.search(rf"\b{re.escape(w)}", hay) for w in words)


class Retriever:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        s = rt.settings
        self.mode = (
            "fast"
            if s.reranker == "fast" and s.embedder != "hashing"
            else ("cross_encoder" if s.reranker in ("cross_encoder", "fastembed") and s.embedder != "hashing" else "lexical")
        )
        self.gate = s.min_fast_score if self.mode == "fast" else s.min_rerank_score
        self._bm25: Any = None

    def _sparse_query(self, q: str) -> Any:
        mirror = getattr(self.rt.vectors, "_mirror", None)
        if self.rt.settings.embedder == "hashing" and getattr(mirror, "uses_bm25", False):
            if self._bm25 is None:
                try:
                    from fastembed import SparseTextEmbedding

                    self._bm25 = SparseTextEmbedding("Qdrant/bm25")
                except Exception:
                    self._bm25 = False
            if self._bm25:
                from saarthi.providers.embeddings import SparseVec

                v = next(iter(self._bm25.embed([q])))
                return SparseVec(v.indices.tolist(), v.values.tolist())
        return self.rt.embedder.sparse_query(q)

    async def search(
        self,
        queries: list[str],
        rerank_query: str,
        *,
        k: int | None = None,
        pages_out: list[dict[str, Any]] | None = None,
        facets: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        """Hybrid search over every query variant, reranked against rerank_query.

        facets (the products a comparison names, rag/compare.py): each page is scored against the product it is
        about rather than the combined question, and the context takes the best pages of each product in turn.
        """
        s = self.rt.settings
        k = k or s.context_k
        facets = [f for f in (facets or []) if f.strip()]
        queries = [q for q in dict.fromkeys(q.strip() for q in [*queries, *facets]) if q]
        emb = self.rt.embedder

        qvecs: dict[str, list[float]] = {}

        async def one(q: str) -> tuple[list[tuple[Chunk, float, list[float] | None]], list[tuple[Chunk, float, list[float] | None]]]:
            dense = await self.rt.compute.run(emb.embed_query, q)
            qvecs[q] = dense
            sparse = await asyncio.to_thread(self._sparse_query, q)
            # ~1,900 blog posts outnumber the product pages: a second pass without blogs keeps product pages,
            # rate tables and documents among the candidates the reranker sees.
            allr, noblog = await asyncio.gather(
                self.rt.vectors.hybrid(dense, sparse, s.retrieve_k, with_vectors=self.mode == "fast"),
                self.rt.vectors.hybrid(dense, sparse, s.retrieve_k // 2, exclude_types=["blog"], with_vectors=self.mode == "fast"),
            )
            return allr, noblog

        pairs = await asyncio.gather(*(one(q) for q in queries))
        per_query = [r for pair in pairs for r in pair]
        doc_vecs: dict[str, list[float]] = {c.id: v for res in per_query for c, _, v in res if v is not None}
        # Fuse across query variants with RRF again (rank-based, robust to score scales).
        fused: dict[str, tuple[Chunk, float]] = {}
        for results in per_query:
            for rank, (chunk, _score, _vec) in enumerate(results):
                prev = fused.get(chunk.id)
                add = 1.0 / (60 + rank)
                fused[chunk.id] = (chunk, (prev[1] if prev else 0.0) + add)
        candidates = sorted(fused.values(), key=lambda x: -x[1])[: s.rerank_k]
        if len(facets) >= 2:
            # Each product / condition search keeps its own best hits: fused rank alone lets the main question's
            # several searches crowd out the one search for a condition ("no interest within 7 days").
            have = {c.id for c, _ in candidates}
            for f in facets:
                i = queries.index(f)
                for res in pairs[i]:
                    for chunk, _s, _v in res[:4]:
                        if chunk.id not in have:
                            have.add(chunk.id)
                            candidates.append(fused[chunk.id])
        if not candidates:
            return []

        # Each candidate is scored against every scoring query (the question, or each compared product) and
        # keeps its best score; best_facet says which product a page is about.
        scorers = facets if len(facets) >= 2 else [rerank_query]
        # Companion mode: the first "facet" is the question itself (engine.companions), not a product to compare.
        companion = len(facets) >= 2 and facets[0].strip().lower() == (rerank_query or "").strip().lower()
        per_scorer: list[list[float]] = []
        for sq in scorers:
            if self.mode == "fast":
                qv = qvecs.get(sq) or qvecs.get(rerank_query) or next(iter(qvecs.values()))
                per_scorer.append([self._fast_score(qv, doc_vecs.get(c.id), sq, c) for c, _ in candidates])
            else:
                docs = [c.embed_text()[:1500] for c, _ in candidates]
                per_scorer.append(list(await self.rt.compute.run(self.rt.reranker.rerank, sq, docs)))
        scores = [max(col) for col in zip(*per_scorer, strict=True)]
        best_facet = [max(range(len(col)), key=col.__getitem__) for col in zip(*per_scorer, strict=True)]
        wants_rate = bool(_RATE_Q.search(rerank_query) or _COMPARE_DEPOSIT_Q.search(rerank_query))
        wants_charge = bool(_CHARGE_Q.search(rerank_query))
        wants_blog = bool(_BLOG_Q.search(rerank_query))
        wants_steps = bool(_HOWTO_Q.search(rerank_query)) and not (wants_rate or wants_charge)
        wants_investor = bool(_INVESTOR_Q.search(rerank_query))
        pinned = self.rt.pins.boosts(rerank_query)
        this_year = datetime.now(UTC).year
        old_editions = _superseded([c for c, _ in candidates])
        neighbours = await self._neighbour_labels([c for c, _ in candidates])
        ranked: list[RetrievedChunk] = []
        facet_of: dict[str, int] = {}
        score_for: dict[str, list[float]] = {}  # per search: how well the chunk answers that one, boosts included
        for ci, ((chunk, _fscore), rscore, fi) in enumerate(zip(candidates, scores, best_facet, strict=True)):
            facet_of[chunk.id] = fi
            boost = 0.0
            _, topics = self.rt.rules.authority_for(chunk.url)
            if wants_rate and "interest_rate" in topics:
                boost += 1.0
            if wants_rate and "/interest-rates/" in chunk.url.lower():
                boost += 1.2
            if wants_charge and "charge" in topics:
                boost += 1.0
            boost += 0.5 * chunk.authority if chunk.authority < 0 and not wants_steps else 0.0
            if wants_steps and _LEGAL.search(f"{chunk.url} {chunk.title}"):
                boost -= 1.0
            if wants_steps and re.match(r"how (?:to|do|can)\b.*\bAU\b", (chunk.section or "").split("›")[-1].strip(), re.I):
                boost += 0.5  # AU's own way of doing it, before what "most banks" do
            if is_pdf_toc(chunk):
                boost -= 1.2  # PDF Contents / table-of-contents pages never answer substantive customer questions
            if wants_rate and chunk.url.lower().split("?")[0].endswith(".pdf") and _GENERIC_TNC_PDF.search(f"{chunk.url} {chunk.title}"):
                boost -= 0.7  # Generic T&C PDFs rank below live /interest-rates/* pages for rate/compare queries
            if (wants_rate or wants_charge) and "/notice-board-language/" in chunk.url and chunk.url.endswith(".pdf"):
                boost -= 0.6  # dated notices (e.g. a month's MCLR) are snapshots; the live rates page is current
            if chunk.page_type == "blog":
                if wants_rate or wants_charge:
                    boost -= 1.0  # numbers: blogs are explanatory and age; product pages / documents win
                elif not (wants_blog or wants_steps):
                    boost -= 0.4  # facts about a product: its own page is the authority
            if _CROSS_SELL.search(chunk.section or ""):
                boost -= 0.6  # "More from the world of AU" boxes name other products; that product's own page is the answer
            if _COMPANY_CARD.search(chunk.url) and not _COMPANY_Q.search(rerank_query):
                boost -= 3.0  # a company's card has its own interest rate and fees: never the terms of a person's card
            if _CARD_RATE_Q.match(rerank_query) and "credit card" in chunk.text.lower() and _MONTHLY_RATE.search(chunk.text):
                boost += 2.0
            if not wants_investor and _NOT_TERMS.search(chunk.url):
                # Investor material (AGM transcripts, annual reports, disclosures, press) records what was said to
                # shareholders, not the terms a customer gets: "our rate should be 0.5% more than other banks" in an AGM
                # transcript is not an offer. It answers only questions about the bank itself.
                boost -= 3.0
            if _PAST_LETTER.search(chunk.url):
                boost -= 3.0
            if "/fincare/" in chunk.url.lower():
                boost -= 1.0  # price lists of accounts no longer sold since the merger: today's accounts answer first
            if chunk.url in old_editions or chunk.id in neighbours:
                boost -= 2.0
            if dated(chunk, this_year):
                boost -= 0.5  # an old campaign / notice (newest year it mentions is 3+ years back): current pages win
            if len(scorers) > 1 and not companion and chunk.page_type != "blog" and _is_own_page(scorers[fi], chunk):
                boost += 0.8  # comparison: each product's own page describes it (not a page that only mentions it)
            if chunk.url in pinned:
                boost += pinned[chunk.url][0]
            ranked.append(RetrievedChunk(chunk=chunk, score=rscore + boost, rerank_score=rscore))
            # a companion looks for one fact wherever it is written: the question's page boosts must not decide for it
            score_for[chunk.id] = [per_scorer[0][ci] + boost, *(col[ci] + min(boost, 0.0) for col in per_scorer[1:])]
        ranked.sort(key=lambda r: -r.score)
        if pages_out is not None:
            pages_out.extend(self.rank_pages(ranked, set(pinned), rerank_query))

        if len(scorers) > 1:
            if companion:
                # The question plus companion searches (a condition, a rate table): the question keeps most of the
                # context, and a companion's best chunk comes in after every two of the question's. Each search is ranked
                # by itself and the companions take turns, so none is crowded out by another.
                by = [sorted(ranked, key=lambda r, i=i: -score_for[r.chunk.id][i]) for i in range(len(scorers))]  # type: ignore[misc]
                main, extra = by[0], [r for group in zip(*by[1:], strict=True) for r in group]
                mixed = [r for i in range(0, len(main), 2) for r in [*main[i : i + 2], *extra[i // 2 : i // 2 + 1]]]
                ranked = list({r.chunk.id: r for r in mixed}.values())
            else:
                queues = [[r for r in ranked if facet_of[r.chunk.id] == i] for i in range(len(scorers))]
                # Comparison: take the best chunk of each product in turn, so no product is crowded out of the context.
                ranked = [r for group in zip_longest(*queues) for r in group if r is not None]
        out: list[RetrievedChunk] = []
        per_page: dict[str, int] = {}
        for r in ranked:
            n = per_page.get(r.chunk.page_id, 0)
            if n >= s.max_chunks_per_page:
                continue
            per_page[r.chunk.page_id] = n + 1
            out.append(r)
            if len(out) >= k:
                break
        return out

    async def _neighbour_labels(self, chunks: list[Chunk]) -> set[str]:
        """Passages of a category page filed under one product that has its own page. The category page runs every
        product's short labels together, so "Low Forex Mark-Up" stood under a card that charges 3.49%."""
        from saarthi.agent import catalog
        from saarthi.factsheets import store

        listing = {p.page for p in catalog.products() if p.page}
        mine = [c for c in chunks if c.url in listing and "›" in (c.section or "")]
        if not mine:
            return set()
        sheets = [s for s in await store.all_sheets(self.rt) if s.id != s.family]
        return {c.id for c in mine if (s := store.named(sheets, c.section.split("›")[-1])) and s.url != c.url}

    def floor(self) -> float:
        """Lowest score a page may have to be shown as related (well below the answer gate, not every shared word)."""
        return self.gate - (1.2 if self.mode == "fast" else 3.0)

    def rank_pages(self, ranked: list[RetrievedChunk], pinned: set[str], query: str = "", limit: int = 8) -> list[dict[str, Any]]:
        """Every candidate page that is plausibly about the question, best first (one entry per page).

        Pages well below the answer gate are dropped so the list stays about the topic, not every page that
        shares a word.
        """
        floor = self.floor()
        best: dict[str, RetrievedChunk] = {}
        for r in ranked:
            if r.chunk.url not in best and r.score >= floor and not internal_list(r.chunk.url, r.chunk.title) and not is_pdf_toc(r.chunk):
                best[r.chunk.url] = r
        out = []
        for i, r in enumerate(list(best.values())[:limit], start=1):
            c = r.chunk
            q = content_terms(query)
            # The sentence that best matches the question is the snippet and the highlight target.
            sent = max(c.sentences, key=lambda x: len(q & content_terms(x.text)), default=None)
            snippet = (sent.text if sent else c.text)[:240]
            out.append(
                {
                    "rank": i,
                    "url": c.url,
                    "title": c.title or c.url,
                    "section": c.section,
                    "snippet": snippet,
                    "sentence_id": sent.id if sent else "",
                    "anchor": (sent.anchor or sent.text) if sent else snippet,
                    "pdf_page": sent.page if sent else 0,
                    "score": round(r.score, 3),
                    "pinned": c.url in pinned,
                }
            )
        return out

    _HI_STOP = frozenset("है हैं था थी थे का की के को से में पर और या लिए नहीं क्या कैसे कब कहाँ कितना कितनी कितने यह वह इस उस आप हम मैं मेरा मेरी मेरे".split())

    @classmethod
    def _lexical_terms(cls, text: str) -> set[str]:
        """Latin stemmed content terms + Devanagari content tokens (stopwords removed)."""
        return content_terms(text) | {w for w in re.findall(r"[\u0900-\u097f]{2,}", text or "") if w not in cls._HI_STOP}

    @classmethod
    def _fast_score(cls, qv: list[float], dv: list[float] | None, query: str, chunk: Chunk) -> float:
        """Calibrated cheap relevance: e5 cosine (stored vectors, no re-embedding) + share of query terms covered."""
        cos = 0.0
        if dv:
            dot = sum(a * b for a, b in zip(qv, dv, strict=False))
            na = math.sqrt(sum(a * a for a in qv)) or 1.0
            nb = math.sqrt(sum(b * b for b in dv)) or 1.0
            cos = dot / (na * nb)
        q = cls._lexical_terms(query)
        cov = len(q & cls._lexical_terms(f"{chunk.title} {chunk.section} {chunk.text}")) / (len(q) or 1)
        return 8.0 * (cos - 0.78) + 2.5 * cov - 1.0
