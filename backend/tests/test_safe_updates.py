"""Content updates beside live customers: they wait, stop when told, keep limits, and never leave a half-indexed page."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from saarthi.api.app import create_app
from saarthi.ingest import job as job_mod
from saarthi.ingest.coverage import coverage
from saarthi.ingest.discover import SitemapEntry
from saarthi.ingest.job import CrawlJob, JobStopped
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.ingest.update import check, save_sitemap
from saarthi.ops.load import Load, measure
from saarthi.storage.db import CrawlRun, Page
from tests.fixtures.site import BASE, PAGES, page

ADMIN = {"x-admin-key": "test-admin-key"}
FD = f"{BASE}/interest-rates/fixed-deposit-interest-rates"
GOLD = f"{BASE}/personal-banking/gold-loan"
CALM = Load(10.0, 40.0, 1.0)


@pytest.fixture
async def client(indexed) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


@pytest.fixture
def calm(monkeypatch: pytest.MonkeyPatch) -> list[Load]:
    """The machine's load, set by the test: the last value stays."""
    seq = [CALM]

    async def fake(_s: float = 0.5) -> Load:
        await asyncio.sleep(0)
        return seq.pop(0) if len(seq) > 1 else seq[0]

    monkeypatch.setattr(job_mod, "measure", fake)
    return seq


async def test_waits_while_a_customer_is_being_answered(rt, calm) -> None:  # type: ignore[no-untyped-def]
    busy = [1]
    job = CrawlJob(rt.settings, customers=lambda: busy[0])
    t = asyncio.create_task(job.checkpoint())
    await asyncio.sleep(0.05)
    assert not t.done() and job.state == "waiting" and "customers" in job.note
    busy[0] = 0
    await asyncio.wait_for(t, 2)
    assert job.state == "running"


async def test_waits_for_a_busy_machine_and_resumes_only_when_clearly_calmer(rt, calm, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    rt.settings.crawl_max_cpu_pct, rt.settings.crawl_max_memory_pct, rt.settings.crawl_max_lag_ms = 75, 90, 250
    calm[:] = [Load(95, 40, 1), Load(70, 40, 1), Load(30, 40, 1)]
    naps: list[float] = []
    real = asyncio.sleep

    async def nap(s: float) -> None:
        naps.append(s)
        await real(0)

    monkeypatch.setattr(job_mod.asyncio, "sleep", nap)
    job = CrawlJob(rt.settings)
    await job.checkpoint()
    assert len([n for n in naps if n > 0]) == 2, "70% is under the limit of 75% but not calm enough to resume"


async def test_stop_pause_and_time_limit(rt, calm) -> None:  # type: ignore[no-untyped-def]
    job = CrawlJob(rt.settings)
    job.pause(True)
    t = asyncio.create_task(job.checkpoint())
    await asyncio.sleep(0.05)
    assert not t.done() and job.view()["state"] == "paused"
    job.stop("stopped by asha")
    with pytest.raises(JobStopped, match="asha"):
        await asyncio.wait_for(t, 2)

    late = CrawlJob(rt.settings)
    late._t0 -= rt.settings.crawl_max_minutes * 60 + 1
    with pytest.raises(JobStopped, match="time limit"):
        await late.checkpoint()


async def test_a_stopped_update_leaves_every_page_complete(indexed, calm) -> None:  # type: ignore[no-untyped-def]
    rt = indexed
    urls = [FD, f"{BASE}/interest-rates/recurring-deposits-interest-rates"]
    await save_capture(rt, FD, PAGES[FD].replace("<td>7.50%</td>", "<td>7.25%</td>"))
    await save_capture(rt, urls[1], page("Recurring Deposit Interest Rates", "<h1>RD</h1><p>The minimum monthly instalment is ₹900 from today.</p>"))
    job = CrawlJob(rt.settings)
    real = rt.vectors.upsert

    async def stop_after_first(*a, **k):  # type: ignore[no-untyped-def]
        await real(*a, **k)
        job.stop()

    rt.vectors.upsert = stop_after_first  # type: ignore[method-assign]
    before = await rt.vectors.count()
    res = await IngestPipeline(rt).run(trigger="test", urls=urls, fetch=False, job=job)
    rt.vectors.upsert = real  # type: ignore[method-assign]
    assert res["status"] == "stopped" and job.done == 1 and job.state == "stopped"
    texts = " ".join(p["text"] for p in await rt.vectors.all_payloads())
    assert "₹900" not in texts and "₹100" in texts, "the page it did not reach keeps its old content"
    assert "7.25%" in texts and await rt.vectors.count() == before
    # the rest is picked up by the next run
    await IngestPipeline(rt).run(trigger="test", urls=urls, fetch=False)
    assert "₹900" in " ".join(p["text"] for p in await rt.vectors.all_payloads())


async def test_an_update_touches_only_its_pages(indexed, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    seen: list[int] = []
    real = indexed.embedder.embed_documents
    monkeypatch.setattr(indexed.embedder, "embed_documents", lambda t: seen.append(len(t)) or real(t))
    await save_capture(indexed, FD, PAGES[FD].replace("<td>7.50%</td>", "<td>7.25%</td>"))
    res = await IngestPipeline(indexed).run(trigger="test", urls=[FD], fetch=False)
    assert sum(seen) == res["chunks_embedded"] == res["chunks_total"] < await indexed.vectors.count()
    res = await IngestPipeline(indexed).run(trigger="test", urls=[FD], fetch=False)
    assert res["unchanged"] == 1 and res["chunks_embedded"] == 0


async def test_page_limit_defers_the_rest(indexed, calm) -> None:  # type: ignore[no-untyped-def]
    indexed.settings.crawl_max_update_pages = 2
    job = CrawlJob(indexed.settings)
    res = await IngestPipeline(indexed).run(trigger="test", urls=list(PAGES)[:4], fetch=False, job=job)
    assert job.done == job.total == 2 and "2 more pages wait" in res["note"]


async def test_one_bad_page_does_not_end_the_update(indexed, calm, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import saarthi.ingest.update as up

    real = up.extract
    monkeypatch.setattr(up, "extract", lambda h, u: (_ for _ in ()).throw(ValueError("odd page")) if u == FD else real(h, u))
    res = await IngestPipeline(indexed).run(trigger="test", urls=[FD, *[u for u in PAGES if u != FD][:1]], fetch=False)
    assert res["failed"] == 1 and any("odd page" in e for e in res["errors"])
    assert "7.50%" in " ".join(p["text"] for p in await indexed.vectors.all_payloads()), "its last good copy still answers"


async def test_check_finds_new_and_changed_pages(indexed) -> None:  # type: ignore[no-untyped-def]
    later = datetime.now(UTC) + timedelta(days=1)
    save_sitemap(indexed, [SitemapEntry(FD, later, "x"), SitemapEntry(GOLD, later, "x")])
    plan = await check(indexed, live=False)
    assert [e.url for e in plan.changed] == [FD] and [e.url for e in plan.new] == [GOLD] and not plan.live
    assert plan.entries()[0].url == FD
    assert plan.gone, "indexed pages that left the site map are reported"


async def test_coverage_places_pages_under_their_product(indexed) -> None:  # type: ignore[no-untyped-def]
    save_sitemap(indexed, [SitemapEntry(FD, datetime.now(UTC) + timedelta(days=1), "x"), SitemapEntry(GOLD, None, "x")])
    tree = await coverage(indexed)
    prod = {p["id"]: p for d in tree["departments"] for p in d["products"]}
    assert prod["gold_loan"]["counts"] == {"total": 1, "ready": 0, "update": 0, "waiting": 1, "problem": 0}
    assert next(r for r in prod["fd"]["pages"] if r["url"] == FD)["state"] == "update"
    c = tree["counts"]
    assert c["total"] == c["ready"] + c["update"] + c["waiting"] + c["problem"] == sum(d["counts"]["total"] for d in tree["departments"])


async def test_admin_can_start_watch_and_stop(client: httpx.AsyncClient, indexed, calm) -> None:  # type: ignore[no-untyped-def]
    assert (await client.post("/v1/admin/crawl/stop", headers=ADMIN)).status_code == 409
    for body in ({"scope": "all"}, {"scope": "updates", "rebuild": True}):
        r = await client.post("/v1/admin/crawl", headers=ADMIN, json=body)
        assert r.status_code == 409 and "answers customers" in r.text, "a whole-site rebuild is refused on the customer server"
    indexed.asking = 1  # a customer is waiting, so the update holds before its first page
    assert (await client.post("/v1/admin/crawl", headers=ADMIN, json={"scope": "urls", "urls": [FD], "fetch": False})).json() == {"started": True}
    await asyncio.sleep(0.1)
    st = (await client.get("/v1/admin/crawl", headers=ADMIN)).json()
    assert st["job"]["active"] and st["job"]["state"] == "waiting"
    assert (await client.post("/v1/admin/crawl", headers=ADMIN, json={"scope": "updates"})).status_code == 409
    assert (await client.post("/v1/admin/crawl/stop", headers=ADMIN)).status_code == 200
    for _ in range(40):
        await asyncio.sleep(0.05)
        if not indexed.crawl_job.active:
            break
    assert indexed.crawl_job.state == "stopped"
    async with indexed.db.session() as s:
        run = (await s.execute(select(CrawlRun).order_by(CrawlRun.id.desc()).limit(1))).scalar_one()
        assert run.status == "stopped"
        assert (await s.execute(select(Page.status).where(Page.url == FD))).scalar_one() == "ok"
    indexed.asking = 0
    audit = json.dumps((await client.get("/v1/admin/audit", headers=ADMIN)).json())
    assert "crawl.stop" in audit and "crawl.trigger" in audit


async def test_updates_with_nothing_new_finish_at_once(client: httpx.AsyncClient, indexed, calm) -> None:  # type: ignore[no-untyped-def]
    async with indexed.db.session() as s:
        urls = (await s.execute(select(Page.url).where(Page.status == "ok"))).scalars().all()
    save_sitemap(indexed, [SitemapEntry(u, None, "x") for u in urls])
    await client.post("/v1/admin/crawl", headers=ADMIN, json={"scope": "updates", "fetch": False})
    await asyncio.sleep(0.3)
    job = (await client.get("/v1/admin/crawl", headers=ADMIN)).json()["job"]
    assert job["state"] == "done" and "nothing new" in job["note"]


async def test_load_is_measured_on_this_machine() -> None:
    now = await measure(0.1)
    assert now.cpu_pct is None or 0 <= now.cpu_pct <= 100
    assert now.memory_pct is None or 0 < now.memory_pct <= 100


async def test_rate_pages_are_re_read_daily_whatever_the_site_map_says(indexed, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from saarthi.ingest.discover import Discoverer

    old = datetime.now(UTC) - timedelta(days=40)

    async def discover(self, max_urls=None):  # type: ignore[no-untyped-def]
        return [SitemapEntry(FD, old, "sitemap"), SitemapEntry(GOLD, old, "sitemap")]

    monkeypatch.setattr(Discoverer, "discover", discover)
    monkeypatch.setattr(indexed.blobs, "written", lambda _folder: {})  # no newer browser capture waiting
    async with indexed.db.session() as s:
        for p in (await s.execute(select(Page).where(Page.url.in_([FD, GOLD])))).scalars():
            p.sitemap_lastmod, p.last_crawled = old, datetime.now(UTC) - timedelta(days=2)
    plan = await check(indexed)
    assert [e.url for e in plan.rates] == [FD] and not plan.changed and FD in {e.url for e in plan.entries()}
    async with indexed.db.session() as s:
        (await s.execute(select(Page).where(Page.url == FD))).scalar_one().last_crawled = datetime.now(UTC)
    assert not (await check(indexed)).rates


async def test_removing_a_page_does_not_scan_the_whole_index(indexed, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The embedded store tests every passage in Python for a filter, on the thread that answers customers."""
    from qdrant_client import models

    from saarthi.ingest.pipeline import page_id

    await indexed.vectors.warm()
    before, mine = await indexed.vectors.count(), len(await indexed.vectors.scroll_page(page_id(FD)))
    seen = []
    real = indexed.vectors.client.delete

    async def spy(col, points_selector, **kw):  # type: ignore[no-untyped-def]
        seen.append(points_selector)
        return await real(col, points_selector=points_selector, **kw)

    monkeypatch.setattr(indexed.vectors.client, "delete", spy)
    await indexed.vectors.delete_pages([page_id(FD)])
    assert mine and isinstance(seen[0], models.PointIdsList) and len(seen[0].points) == mine
    assert await indexed.vectors.count() == before - mine and not await indexed.vectors.scroll_page(page_id(FD))
    await indexed.vectors.delete_pages([page_id(FD)])  # nothing left: nothing asked of the store
    assert len(seen) == 1


async def test_coverage_says_whether_the_index_is_whole_and_which_pages_are_quoted(indexed) -> None:  # type: ignore[no-untyped-def]
    """The console can tell a complete import from a partial one, and counts a page once per answer that quotes it."""
    from saarthi.storage.db import Interaction

    async with indexed.db.session() as s:
        for i in range(2):
            s.add(Interaction(id=f"u{i}", session_hash="h", lang="en", intent="fact", status="answered", question_masked="q", citations=[FD, FD]))
        await s.commit()
    tree = await coverage(indexed)
    pages = [r for d in tree["departments"] for p in d["products"] for r in p["pages"]]
    assert tree["use"]["answers"] == 2 and next(r for r in pages if r["url"] == FD)["used"] == 2
    ix = tree["index"]
    assert ix["ok"] and ix["found"] == ix["expected"] > 0 and ix["sheets"] > 0
    async with indexed.db.session() as s:
        (await s.execute(select(Page).where(Page.url == FD))).scalar_one().chunk_count += 5
        await s.commit()
    assert not (await coverage(indexed))["index"]["ok"]
