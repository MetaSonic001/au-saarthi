"""Nightly update: rate changes are tracked old → new, cached answers are retired, and the radar flags issues."""

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select

from saarthi.api.app import create_app
from saarthi.assist.service import Assistant
from saarthi.assistant import AskRequest
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.storage.db import CrawlEvent
from tests.fixtures.site import BASE, PAGES

ADMIN = {"x-admin-key": "test-admin-key"}
FD = f"{BASE}/interest-rates/fixed-deposit-interest-rates"


@pytest.fixture
async def client(indexed) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def test_rate_change_is_logged_old_to_new_and_cache_retired(indexed) -> None:  # type: ignore[no-untyped-def]
    eng = Assistant(indexed)
    q = "What is the senior citizen FD rate for 18 months 1 day to 24 months?"
    a1 = await eng.ask(AskRequest(question=q, session_id=""))
    assert "7.50%" in a1.text
    rev1 = eng.content_rev

    # The bank edits the page: 7.50% → 7.25%.
    await save_capture(indexed, FD, PAGES[FD].replace("<td>7.50%</td>", "<td>7.25%</td>"))
    res = await IngestPipeline(indexed).run(trigger="test", urls=[FD], fetch=False)
    assert res["changed"] == 1 and res["fact_changes"] >= 1
    async with indexed.db.session() as s:
        ev = (await s.execute(select(CrawlEvent).where(CrawlEvent.kind == "fact_changed"))).scalars().all()
    assert any("7.50%" in e.detail and "7.25%" in e.detail and e.url == FD for e in ev)

    # The next question sees the change at once (no stale cached answer).
    await eng.sync(force=True)
    assert eng.content_rev != rev1
    a2 = await eng.ask(AskRequest(question=q, session_id=""))
    assert "7.25%" in a2.text and "7.50%" not in a2.text


async def test_changes_and_radar_endpoints(client: httpx.AsyncClient, indexed) -> None:  # type: ignore[no-untyped-def]
    await save_capture(indexed, FD, PAGES[FD].replace("<td>7.90%</td>", "<td>8.00%</td>"))
    await IngestPipeline(indexed).run(trigger="test", urls=[FD], fetch=False)
    runs = (await client.get("/v1/admin/changes", headers=ADMIN)).json()
    last = runs[0]
    assert last["events"]["changed"][0]["url"] == FD
    assert any("8.00%" in e["detail"] for e in last["events"]["fact_changed"])
    first = runs[-1]
    assert first["events"]["new"], "the first crawl reports every page as new"

    r = (await client.get("/v1/admin/radar", headers=ADMIN)).json()
    cov = r["coverage"]
    assert cov["indexed"] >= 5 and 0 < cov["coverage_pct"] <= 100
    for k in ("removed", "thin", "pending", "duplicate_titles", "content_gaps", "conflicts", "stale", "near_duplicates"):
        assert k in r
    assert (await client.get("/v1/admin/changes")).status_code == 401


async def test_browser_capture_is_indexed_within_seconds(client: httpx.AsyncClient, indexed) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from tests.fixtures.site import page

    url = f"{BASE}/personal-banking/loans/gold-loan"
    html = page("Gold Loan", "<h1>AU Gold Loan</h1><p>Get a gold loan of up to 75% of the value of your gold ornaments.</p>")
    r = await client.post("/v1/admin/capture?index=true", json=[{"url": url, "html": html}], headers=ADMIN)
    assert r.json()["indexing"] is True
    # Pages outside the bank's site are refused.
    bad = await client.post("/v1/admin/capture?index=true", json=[{"url": "https://evil.example/x", "html": html}], headers=ADMIN)
    assert bad.json()["saved"] == 0
    for _ in range(40):
        await asyncio.sleep(0.25)
        if not indexed.crawl_lock.locked() and any(p["url"] == url for p in await indexed.vectors.all_payloads()):
            break
    a = (await client.post("/v1/chat", json={"question": "How much gold loan can I get on my gold?", "session_id": "g1"})).json()
    assert a["status"] == "answered" and any(c["url"] == url for c in a["citations"])
    assert "75%" in a["text"]
