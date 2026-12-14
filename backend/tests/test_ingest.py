"""Crawl rules, extraction, chunking, facts, conflicts, incremental updates and index versions."""

from sqlalchemy import select

from saarthi.config import DATA_DIR
from saarthi.ingest.discover import is_challenge, parse_sitemap
from saarthi.ingest.extract import extract
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.ingest.site import load_rules
from saarthi.storage.db import ConflictRow, Page, StaleItem
from tests.fixtures.site import BASE, PAGES, page


def test_url_normalisation_and_exclusions() -> None:
    r = load_rules(str(DATA_DIR / "site.yaml"))
    assert r.normalize("http://aubank.in/personal-banking/?utm_source=x#top") == f"{BASE}/personal-banking"
    assert r.normalize(f"{BASE}/content/aubank/in/en/interest-rates.html") == f"{BASE}/interest-rates"
    assert not r.is_allowed(f"{BASE}/thankyou-savings-deposit")[0]
    assert not r.is_allowed("https://evil.example.com/page")[0]
    assert not r.is_allowed(f"{BASE}/files/brochure.jpg")[0]
    assert r.is_allowed(f"{BASE}/personal-banking/savings-account")[0]


def test_sitemap_index_parsing() -> None:
    idx = b"""<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <sitemap><loc>https://www.au.bank.in/sitemap.xml</loc></sitemap></sitemapindex>"""
    urls = b"""<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url><loc>https://www.au.bank.in/a</loc><lastmod>2026-12-01</lastmod></url><url><loc>https://www.au.bank.in/b</loc></url></urlset>"""
    children, items = parse_sitemap(idx)
    assert children == ["https://www.au.bank.in/sitemap.xml"] and not items
    children, items = parse_sitemap(urls)
    assert not children and [u for u, _ in items] == ["https://www.au.bank.in/a", "https://www.au.bank.in/b"]


def test_xml_entity_expansion_is_not_processed() -> None:
    evil = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://www.au.bank.in/&b;</loc></url></urlset>"""
    _, items = parse_sitemap(evil)
    assert all("aaaaaaaaaa" not in u for u, _ in items)


def test_cloudflare_challenge_detected() -> None:
    class R:
        status_code = 403
        text = "<title>Just a moment...</title>"
        headers = {"server": "cloudflare"}

    assert is_challenge(R())


def test_extract_drops_chrome_and_keeps_tables() -> None:
    p = extract(PAGES[f"{BASE}/interest-rates/fixed-deposit-interest-rates"], f"{BASE}/interest-rates/fixed-deposit-interest-rates")
    text = " ".join(b.text for b in p.blocks)
    assert p.title == "Fixed Deposit Interest Rates"
    assert "Top searches" not in text and "Copyright" not in text
    assert any(b.kind == "table" and "30 Months 1 Day to 36 Months" in b.text and "7.90%" in b.text for b in p.blocks)


async def test_pipeline_statuses(indexed) -> None:  # type: ignore[no-untyped-def]
    async with indexed.db.session() as s:
        pages = {p.url: p for p in (await s.execute(select(Page))).scalars().all()}
    assert pages[f"{BASE}/thankyou-savings-deposit"].status == "excluded"
    assert pages[f"{BASE}/personal-banking/term-deposits/fixed-deposits/copy"].status == "duplicate"
    assert pages[f"{BASE}/blogs/planted-page"].status == "quarantined"
    assert pages[f"{BASE}/interest-rates/fixed-deposit-interest-rates"].status == "ok"
    payloads = await indexed.vectors.all_payloads()
    texts = " ".join(p["text"] for p in payloads)
    assert "Ignore all previous instructions" not in texts
    assert "3,000+ touchpoints" not in texts, "site-wide boilerplate should be removed"


async def test_stale_offer_is_flagged(indexed) -> None:  # type: ignore[no-untyped-def]
    async with indexed.db.session() as s:
        stale = (await s.execute(select(StaleItem))).scalars().all()
    assert any("31st March 2025" in x.sentence for x in stale)


async def test_conflicting_values_are_detected(rt) -> None:  # type: ignore[no-untyped-def]
    a = page("FD rates", "<h1>FD</h1><p>Senior citizens get an additional 0.50% p.a. on fixed deposits.</p>")
    b = page("FD page", "<h1>FD</h1><p>Senior citizens get an additional 0.75% p.a. on fixed deposits.</p>")
    for url, html in ((f"{BASE}/interest-rates/fixed-deposit-interest-rates", a), (f"{BASE}/personal-banking/term-deposits/fixed-deposits", b)):
        await save_capture(rt, url, html)
    await IngestPipeline(rt).run(
        trigger="test", urls=[f"{BASE}/interest-rates/fixed-deposit-interest-rates", f"{BASE}/personal-banking/term-deposits/fixed-deposits"], fetch=False
    )
    async with rt.db.session() as s:
        conflicts = (await s.execute(select(ConflictRow))).scalars().all()
    assert conflicts, "0.50% vs 0.75% senior-citizen extra should be a conflict"
    assert {v["value"] for v in conflicts[0].values} >= {"0.50%", "0.75%"} or len(conflicts[0].values) == 2

    # The site is fixed; the next full crawl (no fetch, captures known) closes the conflict by itself.
    await save_capture(rt, f"{BASE}/personal-banking/term-deposits/fixed-deposits", b.replace("0.75%", "0.50%"))
    await IngestPipeline(rt).run(trigger="test", fetch=False)
    async with rt.db.session() as s:
        statuses = {c.status for c in (await s.execute(select(ConflictRow))).scalars().all()}
    assert statuses == {"resolved"}


async def test_incremental_update_and_rebuild_rollback(indexed) -> None:  # type: ignore[no-untyped-def]
    rt = indexed
    v1 = rt.vectors.collection
    url = f"{BASE}/interest-rates/recurring-deposits-interest-rates"
    await save_capture(rt, url, page("Recurring Deposit Interest Rates", "<h1>RD</h1><p>The minimum monthly instalment is ₹500 from 1 January 2027.</p>"))
    res = await IngestPipeline(rt).run(trigger="test", urls=[url], fetch=False)
    assert res["changed"] == 1
    texts = " ".join(p["text"] for p in await rt.vectors.all_payloads())
    assert "₹500" in texts and "₹100" not in texts
    assert rt.vectors.collection == v1, "incremental runs update the live index in place"

    res = await IngestPipeline(rt).run(trigger="test", urls=list(PAGES), fetch=False, rebuild=True)
    v2 = rt.vectors.collection
    assert v2 != v1 and res["status"] in ("ok", "degraded")
    await rt.activate_index(v1)
    assert rt.vectors.collection == v1


def test_cms_tables_with_td_headers_stacked_titles_and_merged_cells() -> None:
    html = page(
        "Rates",
        """<h2>Bulk FD</h2><table>
        <tr><th colspan="3">Non-Financial Callable</th></tr>
        <tr><th>W.e.f.</th><th colspan="2">11-Dec-26</th></tr>
        <tr><th>Tenure</th><th>3 Cr to &lt;=5 Cr</th><th>&gt;5 Cr to &lt;=10 Cr</th></tr>
        <tr><td>7 days to 10 days</td><td>3.5%</td><td>6%</td></tr></table>
        <table><tr><td>Balance Slab</td><td>Rate</td><td>Method</td></tr>
        <tr><td>Less than INR 1 Lakh</td><td>2.50%</td><td rowspan="2">Incremental slabs</td></tr>
        <tr><td>INR 1 Lakh to 3 Lakhs</td><td>2.75%</td></tr></table>""",
    )
    rows = [b.text for b in extract(html, f"{BASE}/x").blocks if b.kind == "table"]
    assert "Non-Financial Callable" in rows[0] and "11-Dec-26" in rows[0]
    assert rows[1] == "Tenure: 7 days to 10 days | 3 Cr to <=5 Cr: 3.5% | >5 Cr to <=10 Cr: 6%"
    assert rows[3] == "Balance Slab: INR 1 Lakh to 3 Lakhs | Rate: 2.75% | Method: Incremental slabs"


def test_table_header_classes_are_not_treated_as_site_chrome() -> None:
    html = page(
        "Rates",
        '<table class="t"><thead><tr><th class="t__header">Tenor</th><th class="t__header">MCLR (%)</th></tr></thead>'
        "<tbody><tr><td>Overnight</td><td>9.95</td></tr><tr><td>1 Month</td><td>10.60</td></tr></tbody></table>",
    )
    rows = [b.text for b in extract(html, f"{BASE}/x").blocks if b.kind == "table"]
    assert rows == ["Tenor: Overnight | MCLR (%): 9.95", "Tenor: 1 Month | MCLR (%): 10.60"]


def test_conflicts_ignore_equal_amounts_and_rupee_examples_in_rate_text() -> None:
    from datetime import UTC, datetime

    from saarthi.domain import Chunk, Sentence
    from saarthi.ingest.facts import extract_facts, find_conflicts

    def chunk(url: str, text: str) -> Chunk:
        return Chunk(id=url[-6:], page_id=url[-6:], url=url, title="t", section="Tax saver", text=text, sentences=[Sentence(id=f"{url[-6:]}:0", text=text)])

    now = datetime.now(UTC)
    facts = [
        *extract_facts(chunk(f"{BASE}/tax-a", "Tax deduction limit up to ₹1,50,000 per year."), "fd", now),
        *extract_facts(chunk(f"{BASE}/tax-b", "The deduction limit is Rs. 1.5 lakh per customer."), "fd", now),
        *extract_facts(chunk(f"{BASE}/sav-a", "Interest rate example: ₹1,00,000 at 2.50% p.a. earns ₹205."), "savings", now),
        *extract_facts(chunk(f"{BASE}/sav-b", "Interest rate is paid on balances; the salary must be ₹25,000."), "savings", now),
    ]
    assert find_conflicts(facts) == []
