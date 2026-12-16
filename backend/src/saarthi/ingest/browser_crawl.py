"""`saarthi browser-crawl`: capture AU's pages and documents with a real browser (Playwright + installed Chrome).

Why: AU's CDN sometimes challenges plain HTTP clients. A browser that visits the site normally gets the same pages
a customer gets. This is the scripted version of capturing pages by hand in a browser; it does nothing a visitor
would not do, and it does not hide that it is automated.

What it does, politely:
* reads robots.txt (and obeys it) and the sitemaps listed in site.yaml (pages + blog);
* opens the home page once in a visible Chrome window (persistent profile var/browser-profile), then fetches each
  URL through that browser session (`page.request`, same cookies), one at a time, 3-5 s apart;
* on a rate limit (429) or a bot challenge it pauses 10 minutes and retries once; a second block stops the run.
  It never tries to solve or bypass a challenge. If one appears in the window you may complete it yourself;
* saves each page / PDF as a capture (same store as `import-captures`), logs every URL it opened to
  var/crawl/browser_log.jsonl and keeps progress in var/crawl/browser_progress.json, so it resumes where it stopped
  and on later runs only re-fetches pages whose sitemap lastmod changed (PDFs: conditional ETag/Last-Modified);
* PDFs are discovered from the captured pages' links and filtered by the PDF policy in site.yaml.

It needs only the database and blob store (no models, no vector store), so it can run while the API is up.
Afterwards run `saarthi crawl --no-fetch` to index what was captured.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.robotparser import RobotFileParser

import structlog

from saarthi.config import Settings
from saarthi.ingest.discover import parse_sitemap
from saarthi.ingest.extract import extract
from saarthi.ingest.pdf import PdfPolicy, pdf_links_of, select_pdfs
from saarthi.ingest.site import SiteRules

log = structlog.get_logger(__name__)

BLOCK_PAUSE_S = 600


@dataclass
class Progress:
    path: Path
    items: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Progress:
        items = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return cls(path, items)

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, indent=0), encoding="utf-8")
        tmp.replace(self.path)


class Blocked(Exception):
    pass


@dataclass
class _Resp:
    status: int
    url: str
    headers: dict[str, str]


def _challenge(status: int, headers: dict[str, str], body: bytes) -> bool:
    if headers.get("cf-mitigated") == "challenge":
        return True
    if status in (403, 429, 503):
        b = body[:4000].decode("utf-8", "ignore").lower()
        return status == 429 or any(m in b for m in ("just a moment", "cf-chl", "challenge-platform", "captcha", "attention required"))
    return False


def _parse_lastmod(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v)
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except ValueError:
        return None


class BrowserCrawler:
    def __init__(self, settings: Settings, rules: SiteRules, *, headless: bool, delay: tuple[float, float], channel: str) -> None:
        self.s, self.rules = settings, rules
        self.headless, self.delay, self.channel = headless, delay, channel
        crawl_dir = settings.data_dir / "crawl"
        crawl_dir.mkdir(parents=True, exist_ok=True)
        self.progress = Progress.load(crawl_dir / "browser_progress.json")
        self.log_path = crawl_dir / "browser_log.jsonl"
        self.profile = settings.data_dir / "browser-profile"
        self.robots = RobotFileParser()
        self.blocks = 0
        self.counts: dict[str, int] = {}

    # ------------------------------------------------------------------ plumbing
    def _log(self, **row: object) -> None:
        row["at"] = datetime.now(UTC).isoformat(timespec="seconds")
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
        st = str(row.get("status", ""))
        self.counts[st] = self.counts.get(st, 0) + 1

    _FETCH_JS = """async ([url, headers]) => {
        const r = await fetch(url, {credentials: 'include', redirect: 'follow', headers, cache: 'no-store'});
        const buf = new Uint8Array(await r.arrayBuffer());
        let bin = '';
        for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
        const h = {};
        r.headers.forEach((v, k) => { h[k] = v; });
        return {status: r.status, url: r.url, headers: h, body: btoa(bin), redirected: r.redirected};
    }"""

    async def _get(self, page, url: str, headers: dict[str, str] | None = None):  # type: ignore[no-untyped-def]
        """One request made by the page itself (Chrome's own network stack and cookies, same as a visitor's browser).
        Raises Blocked on a challenge after one long pause + retry. Cross-site redirects fail in-page (CORS): those
        are reported as off-site."""
        import base64

        for attempt in (1, 2):
            try:
                res = await page.evaluate(self._FETCH_JS, [url, headers or {}])
            except Exception as exc:
                return _Resp(0, url, {}), b"", {"x-error": str(exc)[:200]}
            body = base64.b64decode(res["body"])
            hdrs = {k.lower(): v for k, v in res["headers"].items()}
            if not _challenge(res["status"], hdrs, body):
                return _Resp(res["status"], res["url"], hdrs), body, hdrs
            self.blocks += 1
            self._log(url=url, status="blocked", http=res["status"])
            if attempt == 2 or self.blocks >= 2:
                raise Blocked(f"{res['status']} challenge at {url}")
            print(f"  blocked ({res['status']}) - pausing {BLOCK_PAUSE_S // 60} min, then one retry. Nothing is bypassed.", flush=True)
            await asyncio.sleep(BLOCK_PAUSE_S)
        raise Blocked(url)

    async def _pace(self) -> None:
        await asyncio.sleep(random.uniform(*self.delay))

    # ------------------------------------------------------------------ discovery
    async def _discover(self, page, include_blog: bool) -> dict[str, datetime | None]:  # type: ignore[no-untyped-def]
        r, body, _ = await self._get(page, self.rules.robots_url)
        self.robots.parse(body.decode("utf-8", "ignore").splitlines() if r.status == 200 else [])
        queue, seen, out = list(self.rules.sitemaps), set(), {}
        while queue:
            sm = queue.pop(0)
            if sm in seen:
                continue
            seen.add(sm)
            if not include_blog and "blog" in sm:
                continue
            r, body, _ = await self._get(page, sm)
            if r.status != 200:
                self._log(url=sm, status="sitemap_error", http=r.status)
                continue
            children, urls = parse_sitemap(body)
            queue.extend(children)
            for u, lm in urls:
                n = self.rules.normalize(u)
                ok, _ = self.rules.is_allowed(n)
                if ok and self.robots.can_fetch("*", n):
                    out[n] = lm
            await self._pace()
        return out

    # ------------------------------------------------------------------ capture
    async def _save(self, url: str, content: bytes | str, lastmod: datetime | None) -> None:
        from saarthi.ingest.pipeline import save_capture_to

        await save_capture_to(self.blobs, self.db, self.rules, url, content, lastmod)

    def _due(self, url: str, lastmod: datetime | None, refresh: bool) -> bool:
        p = self.progress.items.get(url)
        if not p or p.get("status") not in ("captured", "not_modified", "redirect_offsite", "not_found"):
            return True
        if refresh:
            return True
        old = _parse_lastmod(p.get("lastmod"))
        return bool(lastmod and (old is None or lastmod > old))

    async def _capture_page(self, page, url: str, lastmod: datetime | None) -> list[str]:  # type: ignore[no-untyped-def]
        r, body, hdrs = await self._get(page, url)
        final = self.rules.normalize(r.url)
        rec = {"lastmod": lastmod.isoformat() if lastmod else None, "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"), "http": r.status}
        if r.status == 0:
            rec["status"] = "redirect_offsite" if "Failed to fetch" in hdrs.get("x-error", "") else "error"
            rec["error"] = hdrs.get("x-error")
        elif r.status == 404 or r.status == 410:
            rec["status"] = "not_found"
        elif not self.rules.is_trusted_link(r.url):
            rec["status"] = "redirect_offsite"
            rec["final"] = r.url
        elif r.status != 200 or "html" not in hdrs.get("content-type", ""):
            rec["status"] = f"http_{r.status}"
        else:
            html = body.decode("utf-8", "ignore")
            if final != url:
                rec["final"] = final
            await self._save(url, html, lastmod)
            rec["status"] = "captured"
            self.progress.items[url] = rec
            self._log(url=url, status="captured", http=r.status, final=final if final != url else None, bytes=len(body))
            return pdf_links_of(url, extract(html, url).pdf_links)
        self.progress.items[url] = rec
        self._log(url=url, status=rec["status"], http=r.status, final=rec.get("final"))
        return []

    async def _capture_pdf(self, page, url: str) -> None:  # type: ignore[no-untyped-def]
        prev = self.progress.items.get(url, {})
        cond = {}
        if prev.get("status") == "captured":
            if prev.get("etag"):
                cond["If-None-Match"] = prev["etag"]
            if prev.get("last_modified"):
                cond["If-Modified-Since"] = prev["last_modified"]
        r, body, hdrs = await self._get(page, url, cond)
        rec = {**prev, "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"), "http": r.status, "kind": "pdf"}
        if r.status == 304:
            rec["status"] = "captured"
            self._log(url=url, status="not_modified", http=304)
        elif r.status == 200 and body[:5] == b"%PDF-":
            if len(body) > self.s.pdf_max_mb * 1e6:
                rec["status"] = "too_large"
            else:
                lm = None
                if hdrs.get("last-modified"):
                    from email.utils import parsedate_to_datetime

                    try:
                        lm = parsedate_to_datetime(hdrs["last-modified"])
                    except (TypeError, ValueError):
                        lm = None
                await self._save(url, body, lm)
                rec.update(status="captured", etag=hdrs.get("etag"), last_modified=hdrs.get("last-modified"), bytes=len(body))
            self._log(url=url, status=rec["status"], http=200, bytes=len(body))
        else:
            rec["status"] = "not_found" if r.status in (404, 410) else f"http_{r.status}"
            self._log(url=url, status=rec["status"], http=r.status)
        self.progress.items[url] = rec

    # ------------------------------------------------------------------ run
    async def run(self, *, what: set[str], limit: int | None, refresh: bool, urls: list[str] | None) -> dict:
        refresh = refresh or bool(urls)  # naming pages means "capture these now", even if they were captured before
        from playwright.async_api import async_playwright

        from saarthi.storage.blobs import LocalBlobStore, S3BlobStore
        from saarthi.storage.db import Database

        self.db = Database(self.s.database_url)
        await self.db.create_all()
        self.blobs = S3BlobStore(self.s.s3_bucket) if self.s.blob_store == "s3" and self.s.s3_bucket else LocalBlobStore(self.s.raw_dir)
        t0 = time.monotonic()
        status = "ok"
        async with async_playwright() as pw:
            ctx = await pw.chromium.launch_persistent_context(
                str(self.profile), channel=self.channel or None, headless=self.headless, viewport={"width": 1280, "height": 860}
            )
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            try:
                # One ordinary visit first, like a customer opening the site.
                home = f"https://{self.rules.canonical_host}/"
                resp = await page.goto(home, wait_until="domcontentloaded", timeout=90_000)
                self._log(url=home, status="visited", http=resp.status if resp else None)
                if resp and resp.status in (403, 429, 503):
                    print("The site is showing a check page. Saarthi will not solve it. Complete it in the window if you want, then re-run.")
                    return {"status": "blocked", "at": home}
                await self._pace()
                if urls:
                    todo = {self.rules.normalize(u): None for u in urls}
                else:
                    todo = await self._discover(page, include_blog="blogs" in what) if what & {"pages", "blogs"} else {}
                    if "pages" not in what:
                        todo = {u: lm for u, lm in todo.items() if "/blog" in u}
                    if "blogs" not in what:
                        todo = {u: lm for u, lm in todo.items() if "/blog" not in u}
                pending_pages = [(u, lm) for u, lm in todo.items() if not u.lower().endswith(".pdf") and self._due(u, lm, refresh)]
                if limit:
                    pending_pages = pending_pages[:limit]
                print(f"{len(todo)} URLs known, {len(pending_pages)} to fetch", flush=True)
                for k, (u, lm) in enumerate(pending_pages, 1):
                    await self._capture_page(page, u, lm)
                    if k % 10 == 0:
                        self.progress.save()
                        print(f"  {k}/{len(pending_pages)}  {self.counts}", flush=True)
                    await self._pace()
                self.progress.save()
                if "pdfs" in what:
                    await self._pdfs(page, limit, refresh)
            except Blocked as exc:
                status = "blocked"
                print(f"Stopped: the site is rate-limiting or challenging this browser ({exc}). Try again later; progress is saved.")
            finally:
                self.progress.save()
                await ctx.close()
                await self.db.engine.dispose()
        return {"status": status, "counts": self.counts, "minutes": round((time.monotonic() - t0) / 60, 1), "log": str(self.log_path)}

    async def _pdfs(self, page, limit: int | None, refresh: bool) -> None:  # type: ignore[no-untyped-def]
        """PDF links of every captured page (re-read from the captures, so earlier runs and imports count too)."""
        from sqlalchemy import select

        from saarthi.ingest.pipeline import _capture_key, is_pdf_url
        from saarthi.storage.db import Page

        async with self.db.session() as s:
            pages = (await s.execute(select(Page.url))).scalars().all()
        links: dict[str, set[str]] = {}
        for u in pages:
            if is_pdf_url(u):
                continue
            cap = self.blobs.get(_capture_key(u))
            if not cap:
                continue
            for link in pdf_links_of(u, extract(cap.decode("utf-8", "ignore"), u).pdf_links):
                links.setdefault(self.rules.normalize(link), set()).add(u)
        chosen, skipped = select_pdfs(links, host=self.rules.canonical_host, policy=PdfPolicy.from_config(self.rules.pdfs))
        print(f"PDFs: {len(links)} linked, {len(chosen)} selected; skipped {dict(skipped)}", flush=True)
        todo = [c.url for c in chosen]
        # Captured PDFs are re-checked with a conditional request (cheap 304) only when --refresh is given.
        if not refresh:
            todo = [u for u in todo if self.progress.items.get(u, {}).get("status") != "captured"]
        if limit:
            todo = todo[:limit]
        for k, u in enumerate(todo, 1):
            await self._capture_pdf(page, u)
            if k % 10 == 0:
                self.progress.save()
                print(f"  pdf {k}/{len(todo)}  {self.counts}", flush=True)
            await self._pace()
