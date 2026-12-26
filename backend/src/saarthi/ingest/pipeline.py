"""Crawl → extract → dedupe → scan → chunk → facts → index. Nightly (scheduled) and on demand (admin).

Incremental by design: pages are fetched conditionally (ETag / Last-Modified), unchanged pages are not
re-processed, and only chunks whose ids changed are re-embedded. A full rebuild (`rebuild=True`) writes a
new index version and switches to it only when the build succeeds, so a failed crawl never empties the index.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy import delete, select

from saarthi.domain import Block, Chunk
from saarthi.ingest.chunker import boilerplate_keys, chunk_page
from saarthi.ingest.dedupe import resolve_duplicates
from saarthi.ingest.discover import Discoverer, SitemapEntry, is_challenge
from saarthi.ingest.extract import extract
from saarthi.ingest.facts import extract_facts, find_conflicts, product_of, stale_dates
from saarthi.ingest.job import CrawlJob
from saarthi.ingest.pdf import PdfPolicy, extract_pdf, pdf_links_of, select_pdfs
from saarthi.ingest.recheck import recheck_radar
from saarthi.runtime import Runtime
from saarthi.security.injection import implausible_deposit_rate, scan_document_text
from saarthi.storage.blobs import key_for
from saarthi.storage.db import ConflictRow, CrawlEvent, CrawlRun, FactRow, IndexVersion, Page, StaleItem, utcnow
from saarthi.storage.vectors import PREFIX

log = structlog.get_logger(__name__)


def page_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:20]


@dataclass
class FetchResult:
    url: str
    status: int
    html: str | None = None  # "" for PDFs (their bytes are in `data`)
    data: bytes | None = None
    final_url: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    blocked: bool = False
    error: str | None = None
    # The live fetch failed (blocked / error) and the last saved copy of the page was used instead: the page is
    # indexed, but it is not fresh, and the run says so.
    last_copy: bool = False


@dataclass
class RunStats:
    discovered: int = 0
    excluded: int = 0
    fetched: int = 0
    unchanged: int = 0
    changed: int = 0
    new: int = 0
    failed: int = 0
    blocked: int = 0
    captured_used: int = 0
    duplicates: int = 0
    near_duplicates: int = 0
    quarantined: int = 0
    removed: int = 0
    chunks_total: int = 0
    chunks_embedded: int = 0
    chunks_deleted: int = 0
    facts: int = 0
    conflicts: int = 0
    stale: int = 0
    fact_changes: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)


class Crawler:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        s = rt.settings
        self.client = httpx.AsyncClient(
            headers={
                "User-Agent": s.crawl_user_agent + (f" contact: {s.crawl_contact}" if s.crawl_contact else ""),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf;q=0.8",
                "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
            },
            timeout=httpx.Timeout(s.crawl_timeout_s, connect=10),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=s.crawl_concurrency * 2),
        )
        self._sem = asyncio.Semaphore(s.crawl_concurrency)
        self._block_streak = 0  # consecutive blocked responses; at crawl_block_limit the run stops fetching

    async def fetch(self, url: str, etag: str | None, last_modified: str | None) -> FetchResult:
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        if self._block_streak >= self.rt.settings.crawl_block_limit:
            return FetchResult(url, 0, blocked=True, error="not fetched: the site kept blocking this run (saved copy used if any)")
        async with self._sem:
            for attempt in range(3):
                try:
                    r = await self.client.get(url, headers=headers)
                except httpx.HTTPError as exc:
                    if attempt == 2:
                        return FetchResult(url, 0, error=repr(exc))
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                if r.status_code in (429, 502, 503, 504) and not is_challenge(r) and attempt < 2:
                    await asyncio.sleep(min(60.0, _retry_after(r.headers.get("retry-after"), 5.0 * (attempt + 1))))
                    continue
                break
            await asyncio.sleep(self.rt.settings.crawl_delay_s)
        if r.status_code == 304:
            return FetchResult(url, 304, not_modified=True, final_url=str(r.url))
        if is_challenge(r) or r.status_code in (403, 429):
            self._block_streak += 1
            why = "bot challenge" if is_challenge(r) else f"HTTP {r.status_code}"
            return FetchResult(url, r.status_code, blocked=True, error=f"{why} (allow-list the indexer at the CDN/WAF)")
        self._block_streak = 0
        ctype = r.headers.get("content-type", "")
        if r.status_code == 200 and is_pdf_url(url) and ("pdf" in ctype or r.content[:5] == b"%PDF-"):
            if len(r.content) > self.rt.settings.pdf_max_mb * 1e6:
                return FetchResult(url, 200, error=f"PDF larger than {self.rt.settings.pdf_max_mb:g} MB")
            return FetchResult(
                url, 200, html="", data=r.content, final_url=str(r.url), etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified")
            )
        if r.status_code != 200 or "html" not in ctype:
            return FetchResult(url, r.status_code, error=f"HTTP {r.status_code} {ctype}")
        return FetchResult(url, 200, html=r.text, final_url=str(r.url), etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified"))

    async def aclose(self) -> None:
        await self.client.aclose()


def _retry_after(value: str | None, default: float) -> float:
    """Retry-After in seconds (a number or an HTTP date); the default when absent or unreadable."""
    if not value:
        return default
    try:
        return max(0.0, float(value))
    except ValueError:
        d = _http_date(value)
        return max(0.0, (d - datetime.now(UTC)).total_seconds()) if d else default


def is_pdf_url(url: str) -> bool:
    return url.lower().split("?", 1)[0].endswith(".pdf")


def _capture_key(url: str) -> str:
    return f"capture/{hashlib.sha1(url.encode()).hexdigest()}.{'pdf' if is_pdf_url(url) else 'html'}"


def _http_date(value: str | None) -> datetime | None:
    if not value:
        return None
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None


def _blocks_key(pid: str) -> str:
    return f"blocks/{pid}.json"


async def save_capture(rt: Runtime, url: str, html: str | bytes, lastmod: datetime | None = None) -> str:
    """Store a page (HTML) or document (PDF bytes) captured by an ordinary browser (used when the CDN blocks
    automated fetches, and by `saarthi browser-crawl`)."""
    return await save_capture_to(rt.blobs, rt.db, rt.rules, url, html, lastmod)


async def save_capture_to(blobs, db, rules, url: str, content: str | bytes, lastmod: datetime | None = None) -> str:  # type: ignore[no-untyped-def]
    """Same as save_capture, without a full runtime (no models / vector store), so a capture job can run beside the API."""
    norm = rules.normalize(url)
    ok, why = rules.is_allowed(norm)
    if not ok:
        raise ValueError(f"not an authorised URL ({why})")
    data = content.encode("utf-8") if isinstance(content, str) else content
    if is_pdf_url(norm) and data[:5] != b"%PDF-":
        raise ValueError("not a PDF")
    blobs.put(_capture_key(norm), data)
    # Register the URL so a no-fetch / CDN-blocked crawl knows to (re)index it.
    async with db.session() as s:
        row = (await s.execute(select(Page).where(Page.url == norm))).scalar_one_or_none()
        if row is None:
            s.add(Page(id=page_id(norm), url=norm, status="new", sitemap_lastmod=lastmod))
        elif lastmod and (row.sitemap_lastmod is None or _aware(lastmod) > _aware(row.sitemap_lastmod)):
            row.sitemap_lastmod = lastmod
    return norm


class IngestPipeline:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt

    async def _pdf_entries(self, known: set[str], need_capture: bool = False) -> list[SitemapEntry]:
        """PDFs are not in the sitemap: take the PDF links of every indexed page (saved with its blocks), apply the PDF
        policy in site.yaml, and crawl the selected documents like pages. New links are picked up on the next run."""
        rt = self.rt
        links: dict[str, set[str]] = {}
        async with rt.db.session() as s:
            pages = (await s.execute(select(Page.url).where(Page.status.in_(("ok", "near_duplicate"))))).scalars().all()
        for url in pages:
            if is_pdf_url(url):
                continue
            cached = rt.blobs.get(_blocks_key(page_id(url)))
            found = json.loads(cached).get("pdf_links") if cached else None
            if found is None:  # indexed before PDF support: read the links from the stored page
                cap = rt.blobs.get(_capture_key(url))
                found = pdf_links_of(url, extract(cap.decode("utf-8", "ignore"), url).pdf_links) if cap else []
            for link in found:
                links.setdefault(rt.rules.normalize(link), set()).add(url)
        chosen, skipped = select_pdfs(links, host=rt.rules.canonical_host, policy=PdfPolicy.from_config(rt.rules.pdfs))
        log.info("pdf.selection", linked=len(links), selected=len(chosen), skipped=dict(skipped))
        # Without fetching, only documents already captured can be indexed; the rest wait for a fetching run.
        return [SitemapEntry(c.url, None, "pdf") for c in chosen if c.url not in known and (not need_capture or rt.blobs.get(_capture_key(c.url)) is not None)]

    async def _extract_pdf(self, run_id: int, url: str, data: bytes):  # type: ignore[no-untyped-def]
        """Read a PDF into blocks; OCR pages whose text layer fails the quality check (bounded per run)."""
        rt = self.rt
        if not hasattr(self, "_ocr"):
            from saarthi.ingest.ocr import build_ocr

            self._ocr = build_ocr(rt.settings) if rt.settings.ocr_backend != "none" else None
            self._ocr_pages = 0
            self._vocab = await self._site_vocab()
        ocr = self._ocr if self._ocr_pages < rt.settings.ocr_max_pages_per_run else None
        try:
            ex, st = await asyncio.to_thread(extract_pdf, data, url, ocr=ocr, vocab=self._vocab, max_pages=rt.settings.pdf_max_pages)
        except Exception as exc:
            await self._event(run_id, url, "error", f"PDF unreadable: {exc!r}"[:300])
            return None
        self._ocr_pages += st.ocr_pages
        if st.bad_pages:
            detail = ", ".join(f"p{p}:{r}" for p, r in st.bad_pages[:12])
            kind = "pdf_ocr" if st.ocr_pages else "pdf_needs_ocr"
            await self._event(run_id, url, kind, f"{len(st.bad_pages)} page(s) without a usable text layer ({detail}); OCR {st.ocr_pages}")
        if st.pages > rt.settings.pdf_max_pages:
            await self._event(run_id, url, "pdf_truncated", f"{st.pages} pages; first {rt.settings.pdf_max_pages} indexed")
        return ex

    def _cached_pdf(self, pid: str, prev, data: bytes):  # type: ignore[no-untyped-def]
        """The same PDF bytes as last time: reuse its extracted blocks (reading and OCR are the slow part)."""
        from saarthi.ingest.extract import ExtractedPage

        rt = self.rt
        if not prev or prev.status not in ("ok", "duplicate", "near_duplicate", "quarantined") or not prev.raw_key:
            return None
        if rt.blobs.get(prev.raw_key) != data:
            return None
        cached = rt.blobs.get(_blocks_key(pid))
        if not cached:
            return None
        c = json.loads(cached)
        if not c.get("blocks"):
            return None
        blocks = [Block(**b) for b in c["blocks"]]
        lang = c.get("lang") or (
            "hi" if sum(len(re.findall(r"[\u0900-\u097f]", b.text)) for b in blocks) > 0.3 * max(1, sum(len(b.text) for b in blocks)) else "en"
        )
        return ExtractedPage(title=c.get("title", ""), canonical=None, lang=lang, noindex=False, blocks=blocks)

    async def _site_vocab(self) -> set[str]:
        """Words seen on the site's own pages: used to spot garbled PDF text (overlapping layers, broken fonts)."""
        import re as _re
        from collections import Counter as _Counter

        rt = self.rt
        counts: _Counter[str] = _Counter()
        async with rt.db.session() as s:
            urls = (await s.execute(select(Page.url).where(Page.status == "ok").limit(400))).scalars().all()
        for u in urls:
            if is_pdf_url(u):
                continue
            cached = rt.blobs.get(_blocks_key(page_id(u)))
            if cached:
                for b in json.loads(cached).get("blocks", []):
                    counts.update(w.lower() for w in _re.findall(r"[A-Za-z]{4,}", b["text"]))
        return {w for w, c in counts.items() if c >= 2} if len(counts) > 500 else set()

    async def _event(self, run_id: int, url: str, kind: str, detail: str = "") -> None:
        async with self.rt.db.session() as s:
            s.add(CrawlEvent(run_id=run_id, url=url, kind=kind, detail=detail[:2000]))

    async def run(
        self,
        *,
        trigger: str = "manual",
        urls: list[str] | None = None,
        prefix: str | None = None,
        use_captures: bool = True,
        fetch: bool = True,
        rebuild: bool = False,
        max_pages: int | None = None,
        job: CrawlJob | None = None,
    ) -> dict[str, Any]:
        """The given pages or section are refreshed one at a time (update.py). Without a scope, or with `rebuild`, the
        whole site is processed at once, which needs an offline machine (minutes on a GPU, hours on a small CPU)."""
        if self.rt.crawl_lock.locked():
            raise RuntimeError("a crawl is already running")
        async with self.rt.crawl_lock:
            if (urls or prefix) and not rebuild and await self.rt.vectors.count():  # a first build looks at its pages together
                return await self._update(trigger=trigger, urls=urls, prefix=prefix, use_captures=use_captures, fetch=fetch, max_pages=max_pages, job=job)
            return await self._run(trigger=trigger, urls=urls, prefix=prefix, use_captures=use_captures, fetch=fetch, rebuild=rebuild, max_pages=max_pages)

    async def _update(self, *, trigger, urls, prefix, use_captures, fetch, max_pages, job) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        from saarthi.ingest.update import Updater

        rt = self.rt
        if urls:
            entries = [SitemapEntry(rt.rules.normalize(u), None, "manual") for u in dict.fromkeys(urls)]
            scope = f"{len(entries)} url(s)"
        else:
            async with rt.db.session() as s:
                rows = (await s.execute(select(Page.url, Page.sitemap_lastmod))).all()
            entries = [SitemapEntry(u, lm, "known") for u, lm in rows if u.split(rt.rules.canonical_host, 1)[-1].startswith(prefix)]
            scope = prefix
        job = job or CrawlJob(rt.settings, started_by=trigger, guard=False)
        return await Updater(rt, job).run(entries[:max_pages], trigger=trigger, scope=scope, fetch=fetch, use_captures=use_captures)

    async def update(self, entries: list[SitemapEntry], *, trigger: str, scope: str, fetch: bool = True, job: CrawlJob | None = None) -> dict[str, Any]:
        """Refresh these pages one at a time, keeping AU's own change dates (what `check` found)."""
        from saarthi.ingest.update import Updater

        if self.rt.crawl_lock.locked():
            raise RuntimeError("a crawl is already running")
        async with self.rt.crawl_lock:
            return await Updater(self.rt, job or CrawlJob(self.rt.settings, started_by=trigger)).run(entries, trigger=trigger, scope=scope, fetch=fetch)

    def page_chunks(self, url: str, title: str, blocks: list[Block], boilerplate: set[Any], crawled: Any, modified: Any) -> tuple[list[Chunk], list[str]]:
        """A page's passages, without those holding planted instructions, credential requests or implausible deposit
        rates (outside AU's rate pages). The labels say what was held back; the page is then flagged for review."""
        rules = self.rt.rules
        chunks = chunk_page(
            page_id=page_id(url),
            url=url,
            title=title,
            blocks=blocks,
            boilerplate=boilerplate,
            page_type=rules.page_type(url),
            authority=rules.authority_for(url)[0],
        )
        low_url = url.lower()
        rate_page = "interest-rates" in low_url
        lending_or_card_page = bool(
            re.search(
                r"credit[-_]?cards?|cc[-_]?mitc|mitc|smartloan|xpress[-_]?loan|personal[-_]?loan|home[-_]?loan|"
                r"vehicle[-_]?loan|gold[-_]?loan|business[-_]?loan|micro[-_]?loan|loan[-_]?against|/loans?/|/interest-rate/",
                low_url,
            )
        )
        keep: list[Chunk] = []
        labels: set[str] = set()
        for c in chunks:
            c.crawled_at, c.last_modified = crawled, modified
            scan = scan_document_text(c.text)
            odd_rate = not rate_page and not lending_or_card_page and implausible_deposit_rate(c.text) is not None
            if scan.is_attack or odd_rate:
                labels |= {*scan.labels, *(["implausible_deposit_rate"] if odd_rate else [])}
            else:
                keep.append(c)
        return keep, sorted(labels)

    async def _run(self, *, trigger, urls, prefix, use_captures, fetch, rebuild, max_pages) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        rt, rules, t0 = self.rt, self.rt.rules, time.perf_counter()
        stats = RunStats()
        scope = "all" if not (urls or prefix) else (prefix or f"{len(urls or [])} url(s)")
        async with rt.db.session() as s:
            run = CrawlRun(trigger=trigger, scope=scope)
            s.add(run)
            await s.flush()
            run_id = run.id
        crawler = Crawler(rt)
        full_scope = not (urls or prefix)
        try:
            # ---------- 1. discover ----------
            entries: list[SitemapEntry]
            disc = Discoverer(rules, crawler.client, rt.settings.crawl_user_agent)
            if urls:
                entries = [SitemapEntry(rules.normalize(u), None, "manual") for u in urls]
                await disc.load_robots()
            else:
                entries = await disc.discover(max_urls=max_pages or rt.settings.crawl_max_pages) if fetch else []
                if entries and not (prefix or max_pages):
                    from saarthi.ingest.update import save_sitemap

                    save_sitemap(rt, entries)
                if not entries:
                    # Sitemap unreachable (e.g. CDN challenge): fall back to every known page + captures.
                    async with rt.db.session() as s:
                        known = (await s.execute(select(Page.url, Page.sitemap_lastmod))).all()
                    entries = [SitemapEntry(u, lm, "known") for u, lm in known]
                if prefix:
                    entries = [e for e in entries if e.url.split(rules.canonical_host, 1)[-1].startswith(prefix)]
            if full_scope and rt.settings.pdf_enabled:
                entries.extend(await self._pdf_entries({e.url for e in entries}, need_capture=not fetch))
            stats.errors.extend(disc.errors)
            if max_pages:
                entries = entries[:max_pages]
            stats.discovered = len(entries)

            async with rt.db.session() as s:
                existing = {p.url: p for p in (await s.execute(select(Page))).scalars().all()}

            # ---------- 2. filter + fetch ----------
            todo: list[SitemapEntry] = []
            for e in entries:
                ok, why = rules.is_allowed(e.url)
                if ok and not disc.can_fetch(e.url):
                    ok, why = False, "robots.txt"
                if not ok:
                    stats.excluded += 1
                    await self._upsert_page(e.url, status="excluded", error=why, lastmod=e.lastmod)
                    continue
                todo.append(e)
            # Rate and charges pages first: if the site starts blocking part-way, the pages whose numbers change
            # most often are already fresh.
            todo.sort(key=lambda e: 0 if {"interest_rate", "charge"} & set(rules.authority_for(e.url)[1]) else 1)

            async def handle(e: SitemapEntry) -> tuple[SitemapEntry, FetchResult]:
                prev = existing.get(e.url)
                res = FetchResult(e.url, 0, error="fetch disabled")
                if fetch:
                    unchanged_by_lastmod = bool(
                        prev
                        and prev.status == "ok"
                        and e.lastmod
                        and prev.sitemap_lastmod
                        and _aware(e.lastmod) <= _aware(prev.sitemap_lastmod)
                        and not rebuild
                    )
                    if unchanged_by_lastmod:
                        return e, FetchResult(e.url, 304, not_modified=True)
                    res = await crawler.fetch(
                        e.url, None if rebuild else (prev.etag if prev else None), None if rebuild else (prev.last_modified_header if prev else None)
                    )
                if (res.blocked or res.html is None) and not res.not_modified and use_captures:
                    cap = rt.blobs.get(_capture_key(e.url))
                    if cap is not None:
                        stats.captured_used += 1
                        # With fetch=False the saved copies are the intended source (e.g. fresh browser captures);
                        # after a failed live fetch they are a stand-in, recorded as such.
                        stand_in = dict(status=res.status, blocked=res.blocked, error=res.error, last_copy=True) if fetch else dict(status=200)
                        if is_pdf_url(e.url):
                            res = FetchResult(e.url, html="", data=cap, final_url=e.url, **stand_in)  # type: ignore[arg-type]
                        else:
                            res = FetchResult(e.url, html=cap.decode("utf-8", "ignore"), final_url=e.url, **stand_in)  # type: ignore[arg-type]
                return e, res

            results = await asyncio.gather(*(handle(e) for e in todo))

            # ---------- 3. extract changed pages ----------
            page_blocks: dict[str, list[Block]] = {}
            page_titles: dict[str, str] = {}
            page_hashes: dict[str, tuple[str, str]] = {}
            for e, res in results:
                pid = page_id(e.url)
                prev = existing.get(e.url)
                if res.not_modified or (res.html is None and prev and prev.status in ("ok", "duplicate", "near_duplicate")):
                    if res.not_modified:
                        stats.unchanged += 1
                    else:
                        if res.blocked:
                            stats.blocked += 1
                        else:
                            stats.failed += 1
                        await self._event(run_id, e.url, "blocked" if res.blocked else "error", res.error or "")
                        await self._upsert_page(e.url, error=res.error, http_status=res.status)
                    cached = rt.blobs.get(_blocks_key(pid))
                    if cached:
                        data = json.loads(cached)
                        page_blocks[e.url] = [Block(**b) for b in data["blocks"]]
                        page_titles[e.url] = data["title"]
                        page_hashes[e.url] = (prev.content_hash or "", " ".join(b.text for b in page_blocks[e.url])) if prev else ("", "")
                    continue
                if res.html is None:
                    if res.blocked:
                        stats.blocked += 1
                    else:
                        stats.failed += 1
                    await self._event(run_id, e.url, "blocked" if res.blocked else "error", res.error or "")
                    await self._upsert_page(e.url, status="blocked" if res.blocked else "error", error=res.error, http_status=res.status, lastmod=e.lastmod)
                    continue
                if res.last_copy:
                    # Indexed from the last saved copy: counted and logged as blocked / failed, and the page keeps its
                    # old last-crawled time, so the admin sees how stale it is.
                    if res.blocked:
                        stats.blocked += 1
                    else:
                        stats.failed += 1
                    await self._event(run_id, e.url, "blocked_used_last_copy" if res.blocked else "error_used_last_copy", res.error or "")
                else:
                    stats.fetched += 1
                final = rules.normalize(res.final_url or e.url)
                if res.data is not None and is_pdf_url(e.url):
                    ex = self._cached_pdf(pid, prev, res.data) or await self._extract_pdf(run_id, e.url, res.data)
                    if ex is None:
                        stats.failed += 1
                        await self._upsert_page(e.url, status="error", error="unreadable PDF", http_status=200)
                        continue
                else:
                    ex = extract(res.html, e.url)
                if ex.noindex:
                    stats.excluded += 1
                    await self._upsert_page(e.url, status="excluded", error="noindex", http_status=200)
                    continue
                if not ex.blocks or (ex.title.strip() == "404"):
                    stats.failed += 1
                    await self._upsert_page(e.url, status="error", error="empty or 404 page", http_status=200)
                    continue
                text = "\n".join(b.text for b in ex.blocks)
                h = hashlib.sha256(text.encode()).hexdigest()[:32]
                kind = "new" if not prev or not prev.content_hash else ("changed" if prev.content_hash != h else "unchanged")
                stats.new += kind == "new"
                stats.changed += kind == "changed"
                stats.unchanged += kind == "unchanged"
                if kind != "unchanged":
                    await self._event(run_id, e.url, kind)
                raw_key = rt.blobs.put(key_for(e.url, h), res.data if res.data is not None else res.html.encode("utf-8"))
                cache = {"title": ex.title, "lang": ex.lang, "blocks": [b.model_dump() for b in ex.blocks], "pdf_links": pdf_links_of(e.url, ex.pdf_links)}
                rt.blobs.put(_blocks_key(pid), json.dumps(cache).encode())
                canonical = rules.normalize(ex.canonical) if ex.canonical else None
                await self._upsert_page(
                    e.url,
                    status="ok",
                    http_status=res.status if res.last_copy else 200,
                    title=ex.title,
                    content_hash=h,
                    etag=res.etag,
                    last_modified_header=res.last_modified,
                    lastmod=e.lastmod or (_http_date(res.last_modified) if res.data is not None else None),
                    final_url=final,
                    canonical_url=canonical,
                    raw_key=raw_key,
                    changed=kind != "unchanged",
                    error=res.error if res.last_copy else None,
                    fresh=not res.last_copy,
                )
                page_blocks[e.url] = ex.blocks
                page_titles[e.url] = ex.title
                page_hashes[e.url] = (h, text)

            # Pages that exist in the DB but not in this crawl's scope are carried over from their blocks cache.
            if full_scope or not rebuild:
                for url, p in existing.items():
                    if url in page_blocks or p.status not in ("ok", "duplicate", "near_duplicate", "quarantined"):
                        continue
                    in_scope = full_scope and any(e.url == url for e in entries)
                    if full_scope and not in_scope and fetch and entries and any(en.source != "known" for en in entries):
                        # Gone from the sitemap: tombstone after two consecutive misses.
                        await self._upsert_page(url, missing=True)
                        if p.missing_count + 1 >= 2:
                            stats.removed += 1
                            await self._upsert_page(url, status="removed")
                            await self._event(run_id, url, "removed")
                            continue
                    cached = rt.blobs.get(_blocks_key(page_id(url)))
                    if cached:
                        data = json.loads(cached)
                        page_blocks[url] = [Block(**b) for b in data["blocks"]]
                        page_titles[url] = data["title"]
                        page_hashes[url] = (p.content_hash or "", "\n".join(b["text"] for b in data["blocks"]))

            # Reading is done: free the OCR models (they share the GPU with the embedder).
            if getattr(self, "_ocr", None) is not None:
                self._ocr = None
                import gc

                gc.collect()
            # ---------- 4. dedupe ----------
            decisions = resolve_duplicates(page_hashes)
            async with rt.db.session() as s:
                pages_now = {p.url: p for p in (await s.execute(select(Page).where(Page.url.in_(list(page_blocks))))).scalars().all()}
            dup_urls: set[str] = set()
            for url in list(page_blocks):
                p = pages_now.get(url)
                canon = p.canonical_url if p else None
                if canon and canon != url and canon in page_blocks:
                    dup_urls.add(url)
                    await self._upsert_page(url, status="duplicate", duplicate_of=canon)
                    continue
                if p and p.final_url and p.final_url != url and p.final_url in page_blocks:
                    dup_urls.add(url)
                    await self._upsert_page(url, status="duplicate", duplicate_of=p.final_url)
                    continue
                d = decisions.get(url)
                if d and d.duplicate_of and d.reason == "exact_content":
                    dup_urls.add(url)
                    await self._upsert_page(url, status="duplicate", duplicate_of=d.duplicate_of)
                elif d and d.duplicate_of:
                    stats.near_duplicates += 1
                    await self._upsert_page(url, status="ok", near_duplicate_of=d.duplicate_of)
            # Re-issued PDFs under different URLs ("MITC v2.19 May26" and "MITC v2.23 Dec26"): only the newest
            # version is indexed; older ones are marked as superseded so they can't answer with outdated terms.
            from saarthi.ingest.pdf import title_version

            families: dict[str, list[tuple[tuple[int, ...], date, str]]] = {}
            for url in page_blocks:
                if url in dup_urls or not is_pdf_url(url):
                    continue
                tv = title_version(page_titles.get(url, ""))
                if tv:
                    # Explicit version numbers identify one document across folders; a title with only a date
                    # ("Revision of usage terms Jan 25") is shared by several products, so the folder must match too.
                    key = tv[0] if tv[1] else f"{tv[0]}|{url.rsplit('/', 1)[0]}"
                    families.setdefault(key, []).append((tv[1], tv[2] or date.min, url))
            for members in families.values():
                if len(members) < 2:
                    continue
                members.sort(reverse=True)
                newest = members[0][2]
                for _v, _d, url in members[1:]:
                    dup_urls.add(url)
                    await self._upsert_page(url, status="duplicate", duplicate_of=newest)
                    await self._event(run_id, url, "superseded", f"older version of {newest}")
            stats.duplicates = len(dup_urls)

            # ---------- 5. boilerplate, injection scan, chunk ----------
            bp = boilerplate_keys(page_blocks.values(), rules.boilerplate_page_share, rules.boilerplate_min_pages)
            if full_scope and len(page_blocks) >= 300:
                rt.blobs.put("crawl/boilerplate.json", json.dumps(sorted(bp)).encode())  # reused by page-by-page updates
            all_chunks: list[Chunk] = []
            quarantined: list[str] = []
            for url, blocks in page_blocks.items():
                if url in dup_urls:
                    continue
                p = pages_now.get(url)
                chunks, labels = await asyncio.to_thread(
                    self.page_chunks, url, page_titles.get(url, ""), blocks, bp, p.last_crawled if p else utcnow(), p.sitemap_lastmod if p else None
                )
                if labels:
                    quarantined.append(url)
                    await self._upsert_page(url, status="quarantined", flags=labels)
                    await self._event(run_id, url, "quarantined", ", ".join(labels))
                all_chunks.extend(chunks)
                await self._upsert_page(url, chunk_count=len(chunks))
            stats.quarantined = len(quarantined)
            stats.chunks_total = len(all_chunks)

            # ---------- 6. index (incremental or new version) ----------
            target = rt.vectors.collection
            if rebuild:
                versions = await rt.vectors.list_versions()
                nxt = (int(versions[-1][len(PREFIX) :]) + 1) if versions else 1
                target = f"{PREFIX}{nxt}"
                await rt.vectors.ensure_collection(target, rt.embedder.dim)
            existing_ids: dict[str, str] = {}
            existing_hash: dict[str, str] = {}
            if not rebuild:
                for pl in await rt.vectors.all_payloads(target, fields=["id", "page_id", "content_hash"]):
                    existing_ids[pl["id"]] = pl.get("page_id", "")
                    existing_hash[pl["id"]] = pl.get("content_hash", "")
            in_scope_pages = {page_id(u) for u in page_blocks} if not full_scope else None
            new_ids = {c.id for c in all_chunks}
            to_add = [c for c in all_chunks if c.id not in existing_ids]
            stale_pages: set[str] = set()
            for cid, pid in existing_ids.items():
                if cid not in new_ids and (in_scope_pages is None or pid in in_scope_pages):
                    stale_pages.add(pid)
            # Chunk ids are stable across edits (so highlight links keep working); an edit inside a chunk
            # (e.g. one rate in a table) shows up as a different content hash for the same id.
            for c in all_chunks:
                if c.id in existing_hash and existing_hash[c.id] != c.content_hash:
                    stale_pages.add(c.page_id)
            if stale_pages:
                # Simplest correct way: drop every chunk of a changed/removed page, then re-add that page's chunks.
                await rt.vectors.delete_pages(sorted(stale_pages), target)
                stats.chunks_deleted = sum(1 for pid in existing_ids.values() if pid in stale_pages)
                to_add = [c for c in all_chunks if c.id not in existing_ids or c.page_id in stale_pages]
            for i in range(0, len(to_add), 64):
                batch = to_add[i : i + 64]
                texts = [c.embed_text() for c in batch]
                dense = await asyncio.to_thread(rt.embedder.embed_documents, texts)
                sparse = await asyncio.to_thread(rt.embedder.sparse_documents, texts)
                await rt.vectors.upsert(batch, dense, sparse, target)
            stats.chunks_embedded = len(to_add)

            # ---------- 7. facts, conflicts, stale ----------
            now = utcnow()
            facts = [f for c in all_chunks for f in extract_facts(c, product_of(c.url), now)]
            conflicts = find_conflicts(facts)
            today = date.today()
            stale = [s for c in all_chunks for s in stale_dates(c, today)]
            async with rt.db.session() as s:
                # Snapshot the facts we are about to replace, so the admin sees *what* changed (e.g. a rate).
                old_q = (
                    select(FactRow.url, FactRow.key, FactRow.value)
                    if full_scope
                    else select(FactRow.url, FactRow.key, FactRow.value).where(FactRow.url.in_(list(page_blocks)))
                )
                old_facts: dict[tuple[str, str], set[str]] = {}
                for url_, key_, val_ in (await s.execute(old_q)).all():
                    old_facts.setdefault((url_, key_), set()).add(val_)
                if full_scope:
                    await s.execute(delete(FactRow))
                    await s.execute(delete(StaleItem).where(StaleItem.reason == "past_date"))
                else:
                    await s.execute(delete(FactRow).where(FactRow.url.in_(list(page_blocks))))
                    await s.execute(delete(StaleItem).where(StaleItem.url.in_(list(page_blocks)), StaleItem.reason == "past_date"))
                s.add_all(
                    FactRow(
                        key=f.key,
                        attribute=f.attribute,
                        value=f.value,
                        number=f.number,
                        unit=f.unit,
                        url=f.url,
                        sentence_id=f.sentence_id,
                        sentence=f.sentence[:2000],
                    )
                    for f in facts
                )
                if full_scope:  # a conflict that no longer shows up in the whole corpus has been fixed on the site
                    live = {c.id for c in conflicts}
                    for row in (await s.execute(select(ConflictRow).where(ConflictRow.status == "open"))).scalars():
                        if row.id not in live:
                            row.status = "resolved"
                for c in conflicts:
                    row = await s.get(ConflictRow, c.id)
                    if row:
                        row.values, row.last_seen = c.values, now
                        if row.status == "resolved":
                            row.status = "open"
                    else:
                        s.add(ConflictRow(id=c.id, key=c.key, values=c.values, severity=c.severity))
                for st in stale:
                    s.add(StaleItem(url=st["url"], sentence_id=st["sentence_id"], sentence=st["sentence"][:2000], reason="past_date", detail=st["date"]))
            # A partial crawl only saw some pages: re-check every stored flag against all facts and today's date.
            rc = await recheck_radar(rt)
            stats.facts, stats.conflicts, stats.stale = len(facts), rc["conflicts_live"], len(stale)
            stats.fact_changes = await self._fact_diff(run_id, old_facts, facts, {u for u, p in existing.items()})
            await self._rate_table_check(run_id, all_chunks, stats)

            if rebuild:
                if stats.chunks_total == 0:
                    raise RuntimeError("rebuild produced an empty index; keeping the previous version")
                await rt.activate_index(target)
            async with rt.db.session() as s:
                row = await s.get(IndexVersion, rt.vectors.collection)
                if row:
                    row.chunks = await rt.vectors.count()
                    row.pages = len({c.page_id for c in all_chunks})

            stats.seconds = round(time.perf_counter() - t0, 1)
            status = "ok" if not (stats.blocked or stats.failed) else ("degraded" if stats.fetched or stats.captured_used or stats.unchanged else "failed")
            await self._finish(run_id, status, stats)
            log.info("crawl.done", run_id=run_id, status=status, **{k: v for k, v in stats.__dict__.items() if k != "errors"})
            return {"run_id": run_id, "status": status, **stats.__dict__}
        except Exception as exc:
            stats.errors.append(repr(exc))
            stats.seconds = round(time.perf_counter() - t0, 1)
            await self._finish(run_id, "failed", stats)
            log.exception("crawl.failed", run_id=run_id)
            raise
        finally:
            await crawler.aclose()

    async def _rate_table_check(self, run_id: int, chunks: list[Chunk], stats: RunStats) -> None:
        """After every crawl: can each configured rate page's tables still be read, and did AU's "w.e.f." date move?

        Unreadable tables are logged (answers fall back to the model, the admin sees why). A new effective date is
        logged as "rates_effective_changed" (old → new); the answer cache keys on the content revision, so cached
        answers with the old rates are not served after the re-index."""
        from saarthi.rag import rate_tables as rtab

        try:
            _, cfg = await self.rt.config.active()
        except Exception as exc:
            log.warning("crawl.rate_check_skipped", error=repr(exc))
            return
        by_url: dict[str, list[Chunk]] = {}
        for c in chunks:
            by_url.setdefault(c.url, []).append(c)
        for product, hint in (cfg.get("rate_tables") or {}).items():
            url = (hint or {}).get("url")
            if not url or url not in by_url:
                continue
            if (hint or {}).get("bulk"):  # amount-slab columns (≥ ₹3 Crore), not a retail tenure table
                if not rtab.discover_bulk_fd(sorted(by_url[url], key=lambda c: c.position)):
                    stats.errors.append(f"rate table unreadable: {url}")
                    await self._event(run_id, url, "rate_table_unreadable", "no amount-slab (bulk) rate table was found on the page")
                continue
            tables = rtab.discover(sorted(by_url[url], key=lambda c: c.position))
            regular = rtab.pick(tables, product.split("_")[0], "regular")
            if not regular:
                stats.errors.append(f"rate table unreadable: {url}")
                await self._event(run_id, url, "rate_table_unreadable", "no regular-rate table with tenure rows was found on the page")
                continue
            key = f"ratecheck/{hashlib.sha1(url.encode()).hexdigest()}.json"
            old = self.rt.blobs.get(key)
            before = json.loads(old)["effective"] if old else None
            if regular.effective and before and regular.effective != before:
                await self._event(run_id, url, "rates_effective_changed", f"{before} → {regular.effective}")
                log.info("crawl.rates_effective_changed", url=url, before=before, after=regular.effective)
            self.rt.blobs.put(key, json.dumps({"effective": regular.effective, "tables": len(tables), "rows": len(regular.rows)}).encode())

    async def _fact_diff(self, run_id: int, old: dict[tuple[str, str], set[str]], facts: list[Any], known_urls: set[str]) -> int:
        """Record rate / fee / limit changes between the previous and this crawl as crawl events.

        Only pages seen before are compared (a brand-new page is reported as "new", not as 40 added facts).
        Pages that were not re-processed this run keep their facts and are not compared.
        """
        new: dict[tuple[str, str], set[str]] = {}
        for f in facts:
            new.setdefault((f.url, f.key), set()).add(f.value)
        touched = {u for u, _ in new} | {u for u, _ in old}
        events: list[tuple[str, str, str]] = []
        for url in sorted(touched & known_urls):
            o = {k: v for (u, k), v in old.items() if u == url}
            n = {k: v for (u, k), v in new.items() if u == url}
            if not o or not n:
                continue  # page not re-processed this run, or removed (reported separately)
            for k in sorted(o.keys() | n.keys()):
                if k in o and k in n and o[k] != n[k]:
                    events.append((url, "fact_changed", f"{k}: {' / '.join(sorted(o[k]))} → {' / '.join(sorted(n[k]))}"))
                elif k in n and k not in o:
                    events.append((url, "fact_added", f"{k}: {' / '.join(sorted(n[k]))}"))
                elif k in o and k not in n:
                    events.append((url, "fact_removed", f"{k}: {' / '.join(sorted(o[k]))}"))
        for url, kind, detail in events[:2000]:
            await self._event(run_id, url, kind, detail[:1000])
        return len(events)

    async def _finish(self, run_id: int, status: str, stats: RunStats) -> None:
        async with self.rt.db.session() as s:
            run = await s.get(CrawlRun, run_id)
            if run:
                run.status = status
                run.finished_at = utcnow()
                run.stats = {k: v for k, v in stats.__dict__.items() if k != "errors"}
                run.errors = stats.errors[:200]

    async def _upsert_page(
        self, url: str, *, missing: bool = False, changed: bool = False, lastmod: datetime | None = None, fresh: bool = True, **fields: Any
    ) -> None:
        async with self.rt.db.session() as s:
            p = (await s.execute(select(Page).where(Page.url == url))).scalar_one_or_none()
            if p is None:
                p = Page(id=page_id(url), url=url, page_type=self.rt.rules.page_type(url))
                s.add(p)
            for k, v in fields.items():
                setattr(p, k, v)
            if lastmod:
                p.sitemap_lastmod = lastmod
            if missing:
                p.missing_count = (p.missing_count or 0) + 1
            elif fields.get("status") == "ok":
                p.missing_count = 0
                if fresh:
                    p.last_crawled = utcnow()
            if changed:
                p.last_changed = utcnow()


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)
