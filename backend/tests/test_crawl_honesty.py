"""A blocked crawl is reported as blocked, never as fresh; the rate tables are checked after every crawl."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from saarthi.ingest import pipeline as pl
from saarthi.ingest.pipeline import FetchResult, IngestPipeline, save_capture
from saarthi.runtime import Runtime
from saarthi.storage.db import CrawlEvent, Page

FD = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"


def _fd_page(date: str, rate: str = "7.10%") -> str:
    return f"""<html><head><title>FD rates</title></head><body><main><h1>Fixed Deposit Interest Rates</h1>
<p>Applicable Interest Rates on Fixed Deposits w.e.f. {date}</p>
<h2>1.a) Domestic Retail Fixed Deposit Interest Rates</h2>
<table><tr><th>Tenures</th><th>Interest Rates (per annum)</th></tr>
<tr><td>6 Months 1 Day to 12 Months</td><td>6.35%</td></tr>
<tr><td>12 Months 1 Day to 15 Months</td><td>{rate}</td></tr>
<tr><td>60 Months to 120 Months</td><td>6.80%</td></tr></table></main></body></html>"""


async def _events(rt: Runtime) -> list[tuple[str, str, str]]:
    async with rt.db.session() as s:
        return [(e.kind, e.url, e.detail) for e in (await s.execute(select(CrawlEvent))).scalars()]


async def _page(rt: Runtime, url: str) -> Page:
    async with rt.db.session() as s:
        return (await s.execute(select(Page).where(Page.url == url))).scalar_one()


async def test_blocked_fetch_uses_last_copy_but_says_so(rt: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    await save_capture(rt, FD, _fd_page("1st December, 2026"))
    first = await IngestPipeline(rt).run(trigger="test", urls=[FD], fetch=False)
    assert first["status"] == "ok"
    crawled = (await _page(rt, FD)).last_crawled

    async def blocked(self, url, etag, last_modified):  # type: ignore[no-untyped-def]
        return FetchResult(url, 403, blocked=True, error="HTTP 403 (allow-list the indexer at the CDN/WAF)")

    monkeypatch.setattr(pl.Crawler, "fetch", blocked)
    res = await IngestPipeline(rt).run(trigger="test", urls=[FD], fetch=True)
    # the page is still answerable from its last copy, but the run is degraded and the page is not "fresh"
    assert res["status"] == "degraded" and res["blocked"] == 1 and res["fetched"] == 0
    assert ("blocked_used_last_copy", FD, "HTTP 403 (allow-list the indexer at the CDN/WAF)") in await _events(rt)
    p = await _page(rt, FD)
    assert p.last_crawled == crawled and p.http_status == 403


async def test_repeated_blocks_stop_the_run_fetching(rt: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pl, "_retry_after", lambda value, default: 0.0)
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(429, text="slow down")

    c = pl.Crawler(rt)
    await c.client.aclose()
    c.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    rt.settings.crawl_block_limit = 2
    try:
        out = [await c.fetch(f"https://www.au.bank.in/p{i}", None, None) for i in range(5)]
    finally:
        await c.aclose()
    assert all(r.blocked for r in out)
    # each blocked page was retried (Retry-After honoured) but after two blocked pages nothing more is requested
    assert len(set(calls)) == 2


def test_retry_after_reads_seconds_and_dates() -> None:
    from saarthi.ingest.pipeline import _retry_after

    assert _retry_after("7", 1.0) == 7.0 and _retry_after(None, 3.0) == 3.0 and _retry_after("soon", 2.0) == 2.0


async def test_new_effective_date_is_logged_and_unreadable_tables_are_flagged(rt: Runtime) -> None:
    await save_capture(rt, FD, _fd_page("1st December, 2026"))
    await IngestPipeline(rt).run(trigger="test", urls=[FD], fetch=False)
    await save_capture(rt, FD, _fd_page("16th December, 2026", rate="7.25%"))
    await IngestPipeline(rt).run(trigger="test", urls=[FD], fetch=False)
    changed = [e for e in await _events(rt) if e[0] == "rates_effective_changed"]
    assert changed == [("rates_effective_changed", FD, "1 December 2026 → 16 December 2026")]

    await save_capture(rt, FD, "<html><head><title>FD rates</title></head><body><main><h1>FD rates</h1><p>Rates are being updated.</p></main></body></html>")
    res = await IngestPipeline(rt).run(trigger="test", urls=[FD], fetch=False)
    assert any(e[0] == "rate_table_unreadable" for e in await _events(rt))
    assert any("rate table unreadable" in x for x in res["errors"])
