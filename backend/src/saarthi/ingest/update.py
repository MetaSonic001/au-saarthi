"""Safe content updates: find the pages AU added or changed, then refresh them one at a time beside live customers.

Finding them costs a request or two (the site map's own dates). Each page is fetched, read, embedded in small batches
with rests in between, and swapped into the index on its own, so the next question already uses it and a stop at any
moment leaves a complete index. Building the whole site at once stays a job for an offline machine (`saarthi crawl`,
then a snapshot).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import delete, func, select

from saarthi.domain import Block, Chunk
from saarthi.ingest.discover import Discoverer, SitemapEntry
from saarthi.ingest.extract import extract
from saarthi.ingest.facts import extract_facts, product_of, stale_dates
from saarthi.ingest.job import CrawlJob, JobStopped
from saarthi.ingest.pdf import pdf_links_of
from saarthi.ingest.recheck import recheck_radar
from saarthi.storage.blobs import key_for
from saarthi.storage.db import CrawlRun, FactRow, IndexVersion, Page, StaleItem, utcnow

if TYPE_CHECKING:
    from saarthi.runtime import Runtime

log = structlog.get_logger(__name__)
SITEMAP_KEY = "crawl/sitemap.json"
BOILERPLATE_KEY = "crawl/boilerplate.json"
RATES_EVERY = timedelta(hours=20)  # a site map's date is a claim; for rates we look
_INDEXED = ("ok", "near_duplicate", "duplicate", "quarantined")


@dataclass
class Plan:
    """What an update would do."""

    new: list[SitemapEntry] = field(default_factory=list)  # on AU's site map, never indexed
    changed: list[SitemapEntry] = field(default_factory=list)  # AU's date is later than ours
    saved: list[SitemapEntry] = field(default_factory=list)  # captured in a browser, waiting to be indexed
    retry: list[SitemapEntry] = field(default_factory=list)  # failed last time
    rates: list[SitemapEntry] = field(default_factory=list)  # interest-rate pages, re-read daily whatever AU's dates say
    gone: list[str] = field(default_factory=list)  # indexed, no longer on the site map
    on_site: int = 0
    checked_at: datetime | None = None
    live: bool = False  # the site map was read now (False: the last one saved)
    errors: list[str] = field(default_factory=list)

    def entries(self) -> list[SitemapEntry]:
        return list({e.url: e for e in [*self.changed, *self.rates, *self.saved, *self.new, *self.retry]}.values())


def save_sitemap(rt: Runtime, entries: list[SitemapEntry], at: datetime | None = None) -> None:
    data = {"at": (at or datetime.now(UTC)).isoformat(), "urls": [[e.url, e.lastmod.isoformat() if e.lastmod else None] for e in entries]}
    rt.blobs.put(SITEMAP_KEY, json.dumps(data).encode())


async def check(rt: Runtime, *, live: bool = True) -> Plan:
    """Compare AU's site map with the index. One or two small requests; nothing is indexed."""
    from saarthi.ingest.pipeline import Crawler, _aware, _capture_key

    plan = Plan()
    entries: list[SitemapEntry] = []
    if live:
        crawler = Crawler(rt)
        try:
            disc = Discoverer(rt.rules, crawler.client, rt.settings.crawl_user_agent)
            entries = [e for e in await disc.discover(max_urls=rt.settings.crawl_max_pages) if disc.can_fetch(e.url)]
            plan.errors = disc.errors
        finally:
            await crawler.aclose()
        if entries:
            plan.live, plan.checked_at = True, datetime.now(UTC)
            save_sitemap(rt, entries)
    if not entries and (raw := await asyncio.to_thread(rt.blobs.get, SITEMAP_KEY)):
        d = json.loads(raw)
        plan.checked_at = datetime.fromisoformat(d["at"])
        entries = [SitemapEntry(u, datetime.fromisoformat(lm) if lm else None, "saved") for u, lm in d["urls"]]
    entries = [e for e in entries if rt.rules.is_allowed(e.url)[0]]
    async with rt.db.session() as s:
        have = {p.url: p for p in (await s.execute(select(Page))).scalars()}
    captured = await asyncio.to_thread(rt.blobs.written, "capture")
    fresh = {u for u, p in have.items() if p.last_crawled and (at := captured.get(_capture_key(u))) and at > _aware(p.last_crawled)}
    plan.on_site = len(entries)
    for e in entries:
        p = have.get(e.url)
        if p is None or p.status == "removed":
            plan.new.append(e)
        elif p.status == "new" or e.url in fresh:
            plan.saved.append(e)
        elif p.status in ("error", "blocked"):
            plan.retry.append(e)
        elif p.status in _INDEXED and e.lastmod and (p.sitemap_lastmod is None or _aware(e.lastmod) > _aware(p.sitemap_lastmod)):
            plan.changed.append(e)
        elif (
            live
            and p.status in _INDEXED
            and "interest_rate" in rt.rules.authority_for(e.url)[1]
            and p.last_crawled
            and datetime.now(UTC) - _aware(p.last_crawled) > RATES_EVERY
        ):
            plan.rates.append(e)
    listed = {e.url for e in entries}
    plan.saved += [SitemapEntry(u, p.sitemap_lastmod, "saved") for u, p in have.items() if (p.status == "new" or u in fresh) and u not in listed]
    if entries:
        plan.gone = sorted(u for u, p in have.items() if p.status in ("ok", "near_duplicate") and u not in listed and not u.lower().endswith(".pdf"))

    def rates_first(e: SitemapEntry) -> int:  # if the run is cut short, the figures that move most often are fresh
        return 0 if {"interest_rate", "charge"} & set(rt.rules.authority_for(e.url)[1]) else 1

    for group in (plan.new, plan.changed, plan.saved, plan.retry):
        group.sort(key=rates_first)
    return plan


async def reread_plan(rt: Runtime) -> list[SitemapEntry]:
    """Web pages whose saved copy reads differently now, after a change to the reader itself. Nothing is fetched."""
    from saarthi.ingest.pipeline import _capture_key, is_pdf_url

    async with rt.db.session() as s:
        pages = [p for p in (await s.execute(select(Page).where(Page.status.in_(_INDEXED)))).scalars() if not is_pdf_url(p.url)]

    def differs(p: Page) -> bool:
        raw = rt.blobs.get(_capture_key(p.url))
        if raw is None:
            return False
        text = "\n".join(b.text for b in extract(raw.decode("utf-8", "ignore"), p.url).blocks)
        return hashlib.sha256(text.encode()).hexdigest()[:32] != p.content_hash

    return await asyncio.to_thread(lambda: [SitemapEntry(p.url, p.sitemap_lastmod, "reread") for p in pages if differs(p)])


class Updater:
    """Refreshes a list of pages, one complete page at a time."""

    def __init__(self, rt: Runtime, job: CrawlJob) -> None:
        from saarthi.ingest.pipeline import Crawler, IngestPipeline, RunStats

        self.rt, self.job = rt, job
        self.pipe = IngestPipeline(rt)
        self.crawler = Crawler(rt)
        self.stats = RunStats()
        self.rates: list[Chunk] = []  # passages of rate pages, for the "can AU's tables still be read" check
        self._bp: set[Any] | None = None
        self._captures: dict[str, datetime] | None = None

    async def run(self, entries: list[SitemapEntry], *, trigger: str, scope: str, fetch: bool = True, use_captures: bool = True) -> dict[str, Any]:
        rt, st, job, t0 = self.rt, self.stats, self.job, time.perf_counter()
        async with rt.db.session() as s:
            run = CrawlRun(trigger=trigger[:32], scope=scope[:512])
            s.add(run)
            await s.flush()
            job.run_id = run_id = run.id
        limit = rt.settings.crawl_max_update_pages if job.guard else len(entries)
        st.discovered, job.total = len(entries), min(len(entries), limit)
        ended, note = "done", "" if len(entries) <= limit else f"{len(entries) - limit} more pages wait for the next update (limit: {limit} a run)"
        try:
            await rt.vectors.warm()  # page lookups and deletes go through the in-memory index
            disc = Discoverer(rt.rules, self.crawler.client, rt.settings.crawl_user_agent)
            if fetch:
                await disc.load_robots()
                st.errors.extend(disc.errors)
            for e in entries[:limit]:
                await job.checkpoint()
                job.current = e.url
                try:
                    await self._page(run_id, e, disc, fetch=fetch, use_captures=use_captures)
                except JobStopped:
                    raise
                except Exception as exc:  # one bad page must not end the update
                    st.failed += 1
                    st.errors.append(f"{e.url}: {exc!r}"[:300])
                    log.exception("update.page_failed", url=e.url)
                job.done += 1
                job.stats = self._counts()
                if fetch and job.done < job.total and self.crawler._block_streak >= rt.settings.crawl_block_limit:
                    raise JobStopped("AU's site is refusing this server: capture the pages in a browser, or ask AU to allow the indexer")
        except JobStopped as why:
            ended, note = "stopped", str(why)
        except Exception as exc:
            st.errors.append(repr(exc))
            ended, note = "failed", repr(exc)[:200]
            log.exception("update.failed", run_id=run_id)
        finally:
            await self.crawler.aclose()
        try:
            st.conflicts = (await recheck_radar(rt))["conflicts_live"]
            if self.rates:
                await self.pipe._rate_table_check(run_id, self.rates, st)
            if ended == "done" and job.done and not rt.llm_is_fake:  # reads again only the product pages that changed
                from saarthi.factsheets.build import build

                await build(rt, parallel=2 if job.guard else 6)  # slowly where customers are being served
            async with rt.db.session() as s:
                if row := await s.get(IndexVersion, rt.vectors.collection):
                    row.chunks = await rt.vectors.count()
                    row.pages = (await s.execute(select(func.count()).select_from(Page).where(Page.chunk_count > 0))).scalar_one()
        except Exception as exc:
            st.errors.append(repr(exc))
            log.exception("update.wrapup_failed", run_id=run_id)
        st.seconds = round(time.perf_counter() - t0, 1)
        if ended != "done":
            st.errors.insert(0, note)
        ok = "ok" if not (st.blocked or st.failed) else ("degraded" if st.fetched or st.captured_used or st.unchanged else "failed")
        status = ok if ended == "done" else ended
        await self.pipe._finish(run_id, status, st)
        job.stats = self._counts()
        job.finish(ended, note)
        log.info("update.done", run_id=run_id, status=status, note=note, pages=job.done, embedded=st.chunks_embedded, seconds=st.seconds)
        return {"run_id": run_id, "status": status, "note": note, **st.__dict__}

    def _counts(self) -> dict[str, Any]:
        return {k: v for k, v in self.stats.__dict__.items() if k != "errors" and v}

    async def _saved(self) -> dict[str, datetime]:
        if self._captures is None:
            self._captures = await asyncio.to_thread(self.rt.blobs.written, "capture")
        return self._captures

    async def _boilerplate(self) -> set[Any]:
        """Menu and footer lines seen across the site: kept from the last full build, worked out once if missing."""
        if self._bp is None:
            raw = await asyncio.to_thread(self.rt.blobs.get, BOILERPLATE_KEY)
            if raw is None:
                async with self.rt.db.session() as s:
                    q = select(Page.id).where(Page.status == "ok", Page.url.not_like("%.pdf")).order_by(Page.id).limit(600)
                    pids = list((await s.execute(q)).scalars())
                raw = await asyncio.to_thread(self._learn_boilerplate, pids)
            self._bp = set(json.loads(raw))
        return self._bp

    def _learn_boilerplate(self, pids: list[str]) -> bytes:
        from saarthi.ingest.chunker import boilerplate_keys

        pages = [[Block(**b) for b in json.loads(raw)["blocks"]] for pid in pids if (raw := self.rt.blobs.get(f"blocks/{pid}.json"))]
        data = json.dumps(sorted(boilerplate_keys(pages, self.rt.rules.boilerplate_page_share, self.rt.rules.boilerplate_min_pages))).encode()
        if len(pages) >= 300:  # a smaller sample is only good for this run
            self.rt.blobs.put(BOILERPLATE_KEY, data)
        return data

    async def _page(self, run_id: int, e: SitemapEntry, disc: Discoverer, *, fetch: bool, use_captures: bool) -> None:
        from saarthi.ingest.pipeline import FetchResult, _aware, _capture_key, _http_date, is_pdf_url, page_id

        rt, st, pipe, url, pid = self.rt, self.stats, self.pipe, e.url, page_id(e.url)
        ok, why = rt.rules.is_allowed(url)
        if ok and fetch and not disc.can_fetch(url):
            ok, why = False, "robots.txt"
        if not ok:
            st.excluded += 1
            await rt.vectors.delete_pages([pid])  # a page excluded after it was indexed must stop being used
            await self._facts(run_id, url, [], False)
            return await pipe._upsert_page(url, status="excluded", error=why, lastmod=e.lastmod, chunk_count=0)
        async with rt.db.session() as s:
            prev = (await s.execute(select(Page).where(Page.url == url))).scalar_one_or_none()
        indexed = prev is not None and prev.status in _INDEXED

        # ---- get the page ----
        res, reread = FetchResult(url, 0, error="fetch disabled"), False
        if fetch:
            res = await self.crawler.fetch(url, prev.etag if indexed and prev else None, prev.last_modified_header if indexed and prev else None)
        if res.not_modified:
            st.unchanged += 1
            same: dict[str, Any] = {"status": "ok"} if prev and prev.status == "ok" else {}
            return await pipe._upsert_page(url, lastmod=e.lastmod, **same)
        if res.html is None and use_captures and (cap := await asyncio.to_thread(rt.blobs.get, _capture_key(url))) is not None:
            st.captured_used += 1
            # A copy saved since the page was last read is the current page, not a stand-in for a failed fetch.
            saved = (await self._saved()).get(_capture_key(url))
            newer = prev is None or prev.last_crawled is None or (saved is not None and saved > _aware(prev.last_crawled))
            current = newer or not fetch
            reread = not newer  # the same copy read again keeps the date AU's page was really read on
            how: dict[str, Any] = dict(status=200) if current else dict(status=res.status, blocked=res.blocked, error=res.error, last_copy=True)
            pdf = is_pdf_url(url)
            res = FetchResult(url, html="" if pdf else cap.decode("utf-8", "ignore"), data=cap if pdf else None, final_url=url, **how)
        if res.html is None or res.last_copy:
            st.blocked += res.blocked
            st.failed += not res.blocked
            kind = "blocked" if res.blocked else "error"
            await pipe._event(run_id, url, f"{kind}_used_last_copy" if res.last_copy else kind, res.error or "")
            state: dict[str, Any] = {} if indexed else {"status": kind}
            if res.html is None:  # an indexed page stays answerable from the copy we have
                return await pipe._upsert_page(url, error=res.error, http_status=res.status, **state)
        else:
            st.fetched += 1

        # ---- read it ----
        await self.job.checkpoint()
        if res.data is not None:
            ex = await asyncio.to_thread(pipe._cached_pdf, pid, prev, res.data) or await pipe._extract_pdf(run_id, url, res.data)
        else:
            ex = await asyncio.to_thread(extract, res.html or "", url)
        gone = "unreadable PDF" if ex is None else "noindex" if ex.noindex else "empty or 404 page" if not ex.blocks or ex.title.strip() == "404" else ""
        if ex is None or gone:
            st.excluded += gone == "noindex"
            st.failed += gone != "noindex"
            await rt.vectors.delete_pages([pid])
            await self._facts(run_id, url, [], False)
            return await pipe._upsert_page(url, status="excluded" if gone == "noindex" else "error", error=gone, http_status=200, chunk_count=0)
        text = "\n".join(b.text for b in ex.blocks)
        h = hashlib.sha256(text.encode()).hexdigest()[:32]
        kind = "new" if not prev or not prev.content_hash else ("changed" if prev.content_hash != h else "unchanged")
        setattr(st, kind, getattr(st, kind) + 1)
        if kind != "unchanged":
            await pipe._event(run_id, url, kind)
        final = rt.rules.normalize(res.final_url or url)
        canonical = rt.rules.normalize(ex.canonical) if ex.canonical else None
        raw_key = await asyncio.to_thread(rt.blobs.put, key_for(url, h), res.data if res.data is not None else (res.html or "").encode("utf-8"))
        cache = {"title": ex.title, "lang": ex.lang, "blocks": [b.model_dump() for b in ex.blocks], "pdf_links": pdf_links_of(url, ex.pdf_links)}

        # ---- index it (unless the same content is indexed under another address) ----
        dup = await self._duplicate_of(url, h, canonical, final)
        chunks: list[Chunk] = []
        labels: list[str] = []
        crawled = prev.last_crawled if (res.last_copy or reread) and prev and prev.last_crawled else utcnow()
        if not dup:
            bp = await self._boilerplate()
            chunks, labels = await asyncio.to_thread(
                pipe.page_chunks, url, ex.title, ex.blocks, bp, crawled, e.lastmod or (prev.sitemap_lastmod if prev else None)
            )
        have = {c.id: c.content_hash for c in await rt.vectors.scroll_page(pid)}
        if have != {c.id: c.content_hash for c in chunks}:
            dense, sparse = await self._embed([c.embed_text() for c in chunks])
            await asyncio.shield(self._swap(pid, chunks, dense, sparse))
            st.chunks_embedded += len(chunks)
            st.chunks_deleted += len(have)
        st.chunks_total += len(chunks)
        await asyncio.to_thread(rt.blobs.put, f"blocks/{pid}.json", json.dumps(cache).encode())
        await self._facts(run_id, url, chunks, prev is not None)
        if labels:
            st.quarantined += 1
            await pipe._event(run_id, url, "quarantined", ", ".join(labels))
        st.duplicates += bool(dup)
        await pipe._upsert_page(
            url,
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
            fresh=not (res.last_copy or reread),
            chunk_count=len(chunks),
        )
        if dup:
            await pipe._upsert_page(url, status="duplicate", duplicate_of=dup)
        elif labels:
            await pipe._upsert_page(url, status="quarantined", flags=labels)
        if "interest-rates" in url:
            self.rates += chunks

    async def _swap(self, pid: str, chunks: list[Chunk], dense: list[Any], sparse: list[Any]) -> None:
        await self.rt.vectors.delete_pages([pid])
        if chunks:
            await self.rt.vectors.upsert(chunks, dense, sparse)

    async def _duplicate_of(self, url: str, h: str, canonical: str | None, final: str) -> str | None:
        async with self.rt.db.session() as s:
            for other in (canonical, final):
                if other and other != url and (await s.execute(select(Page.id).where(Page.url == other, Page.chunk_count > 0))).first():
                    return other
            same = select(Page.url).where(Page.content_hash == h, Page.url != url, Page.status == "ok", Page.chunk_count > 0).order_by(Page.url)
            return (await s.execute(same.limit(1))).scalar_one_or_none()

    async def _embed(self, texts: list[str]) -> tuple[list[Any], list[Any]]:
        """Small batches with a rest after each, so a question never waits behind a long batch."""
        rt = self.rt
        n = max(1, rt.settings.crawl_embed_batch if self.job.guard else 64)
        dense: list[Any] = []
        sparse: list[Any] = []
        for i in range(0, len(texts), n):
            await self.job.checkpoint()
            t0 = time.perf_counter()
            dense += await asyncio.to_thread(rt.embedder.embed_documents, texts[i : i + n])
            sparse += await asyncio.to_thread(rt.embedder.sparse_documents, texts[i : i + n])
            if self.job.guard:
                await asyncio.sleep(min(5.0, (time.perf_counter() - t0) * rt.settings.crawl_rest_ratio))
        return dense, sparse

    async def _facts(self, run_id: int, url: str, chunks: list[Chunk], known: bool) -> None:
        now, today = utcnow(), date.today()
        facts = await asyncio.to_thread(lambda: [f for c in chunks for f in extract_facts(c, product_of(c.url), now)])
        stale = [x for c in chunks for x in stale_dates(c, today)]
        old: dict[tuple[str, str], set[str]] = {}
        async with self.rt.db.session() as s:
            for key, val in (await s.execute(select(FactRow.key, FactRow.value).where(FactRow.url == url))).all():
                old.setdefault((url, key), set()).add(val)
            await s.execute(delete(FactRow).where(FactRow.url == url))
            await s.execute(delete(StaleItem).where(StaleItem.url == url, StaleItem.reason == "past_date"))
            for f in facts:
                row = dict(key=f.key, attribute=f.attribute, value=f.value, number=f.number, unit=f.unit, url=f.url)
                s.add(FactRow(**row, sentence_id=f.sentence_id, sentence=f.sentence[:2000]))
            for x in stale:
                s.add(StaleItem(url=x["url"], sentence_id=x["sentence_id"], sentence=x["sentence"][:2000], reason="past_date", detail=x["date"]))
        self.stats.facts += len(facts)
        self.stats.stale += len(stale)
        self.stats.fact_changes += await self.pipe._fact_diff(run_id, old, facts, {url} if known else set())
