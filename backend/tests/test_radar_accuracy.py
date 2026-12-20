"""The admin radar only raises flags that are true: each rule below comes from a false alarm seen on AU's real data."""

from datetime import UTC, date, datetime

import httpx
import pytest

from saarthi.api.admin import is_content_gap
from saarthi.api.app import create_app
from saarthi.ingest.facts import Fact, expired_dates, find_conflicts
from saarthi.ops import spend

NOW = datetime(2026, 12, 20, tzinfo=UTC)
TODAY = date(2026, 12, 20)
RD_PAGE = "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates"
RD_PDF = "https://www.au.bank.in/notice-board-language/recurring-deposit-rates/English.pdf"


def fact(key: str, value: str, url: str, sid: str = "s1", unit: str = "%", attr: str = "interest_rate") -> Fact:
    return Fact(key, attr, value, float(value.strip("%").replace(",", "")), unit, [], url, sid, f"row {value}", NOW)


def test_a_real_conflict_is_kept() -> None:
    k = "rd|interest_rate|13 months to 15 months|nri|senior|pct"
    facts = [fact(k, "7.25%", RD_PAGE, "a"), fact(k, "7.75%", RD_PAGE, "a"), fact(k, "7.10%", RD_PDF, "b"), fact(k, "7.60%", RD_PDF, "b")]
    assert len(find_conflicts(facts)) == 1


def test_same_row_on_both_pages_is_not_a_conflict() -> None:
    # Regular and senior rates of one row are two values of the same key; equal sets on both pages agree.
    k = "rd|interest_rate|4 months to 6 months|nri|senior|pct"
    facts = [fact(k, "5.25%", RD_PAGE, "a"), fact(k, "5.75%", RD_PAGE, "a"), fact(k, "5.25%", RD_PDF, "b"), fact(k, "5.75%", RD_PDF, "b")]
    assert find_conflicts(facts) == []


def test_blog_examples_are_never_compared() -> None:
    k = "fd|interest_rate|1 year to 2 years|pct"
    facts = [fact(k, "6%", "https://www.au.bank.in/blogs/working-of-compounding-fixed-deposit"), fact(k, "7.25%", RD_PAGE.replace("recurring", "fixed"))]
    assert find_conflicts(facts) == []


def test_figures_without_a_tenure_band_are_not_compared() -> None:
    # "1%" premature closure vs "1.5%" pre-payment charge: different things that only share a product word.
    k = "gold_loan|charge||pct"
    a = Fact(k, "charge", "1.5%", 1.5, "%", [], "https://www.au.bank.in/x/SOC_Gold-Loan.pdf", "a", "Pre-payment charges: up to 90 days 1.5% of balance", NOW)
    b = Fact(k, "charge", "1%", 1.0, "%", [], "https://www.au.bank.in/y/English.pdf", "b", "Premature closure charge of 1% on the amount", NOW)
    facts = [a, b]
    assert find_conflicts(facts) == []


def test_same_statement_with_a_different_figure_is_a_conflict() -> None:
    k = "fd|interest_rate||senior|pct"
    a = Fact(k, "interest_rate", "0.50%", 0.5, "%", [], RD_PAGE, "a", "Senior citizens get an additional 0.50% p.a.", NOW)
    b = Fact(k, "interest_rate", "0.75%", 0.75, "%", [], RD_PDF, "b", "Senior citizens get an additional 0.75% p.a.", NOW)
    assert len(find_conflicts([a, b])) == 1


def test_rupee_amounts_are_not_compared() -> None:
    k = "savings+nri|min_balance|nri|inr"
    facts = [
        fact(k, "500000", "https://www.au.bank.in/a.pdf", unit="INR", attr="min_balance"),
        fact(k, "100000", "https://www.au.bank.in/b.pdf", unit="INR", attr="min_balance"),
    ]
    assert find_conflicts(facts) == []


PAGE = "https://www.au.bank.in/campaign/tnc/july/fd-campaign"


@pytest.mark.parametrize(
    "text,url,expected",
    [
        ("Offer is valid till 31st July 2025.", PAGE, [date(2025, 7, 31)]),
        ("Offer shall be valid from 8th July 2026 to 31st July 2026.", PAGE, [date(2026, 7, 31)]),  # end date only
        ("This offer will be valid only till 31st December 2026", PAGE, []),  # not ended yet
        ("Charges effective from 5th April, 2026 and applicable until further modified", PAGE, []),  # a start date
        ("Example: if you opened your account on 10th December 2025, you are eligible till 28th February 2026.", PAGE, []),
        ("Effective 1st October 2024, you will get complimentary lounge benefit only if you spend ₹5,000", PAGE, []),
        ("Offer is valid till 31st July 2022.", "https://www.au.bank.in/content-fragmnets/disclosure/2022-2023/agm.pdf", []),
        ("The scheme was valid till 31st March 2021.", "https://www.au.bank.in/content-fragmnets/pdf/reports-presentation/q4.pdf", []),
    ],
)
def test_only_passed_end_dates_count_as_stale(text: str, url: str, expected: list[date]) -> None:
    assert expired_dates(text, url, TODAY) == expected


def test_content_gaps_only_hold_real_banking_questions() -> None:
    t1, t2 = datetime(2026, 12, 18, tzinfo=UTC), datetime(2026, 12, 19, tzinfo=UTC)
    assert is_content_gap("What is the NPS tier 2 return this year?", t1, None)
    assert not is_content_gap("My OTP is [OTP hidden] please verify my account", t1, None)  # refused secret
    assert not is_content_gap("how to make biryani", t1, None)  # off-topic
    assert not is_content_gap("Should I put all my savings in an FD or in stocks?", t1, None)  # advice
    assert not is_content_gap("Which mutual fund should I buy?", t1, None)  # advice
    assert not is_content_gap("What is the FD interest rate for 2 years?", t1, t2)  # answered since
    assert is_content_gap("बचत खाते पर ब्याज दर क्या है?", t1, None)


async def test_recheck_clears_flags_stored_under_old_rules(rt) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from saarthi.ingest.recheck import recheck_radar
    from saarthi.storage.db import ConflictRow, StaleItem

    async with rt.db.session() as s:
        s.add(ConflictRow(id="old1", key="fd|interest_rate||quarterly|pct", values=[], severity="high"))
        s.add(
            StaleItem(
                url=PAGE, sentence="Charges effective from 5th April, 2026 and applicable until further modified", reason="past_date", detail="2026-04-05"
            )
        )
        s.add(StaleItem(url=PAGE, sentence="Offer shall be valid from 8th July 2026 to 31st July 2026.", reason="past_date", detail="2026-07-08"))
        s.add(StaleItem(url=PAGE, sentence="Offer shall be valid from 8th July 2026 to 31st July 2026.", reason="past_date", detail="2026-07-31"))
    out = await recheck_radar(rt, TODAY)
    assert out["conflicts_cleared"] == 1 and out["stale_cleared"] == 2
    async with rt.db.session() as s:
        open_stale = (await s.execute(select(StaleItem).where(StaleItem.status == "open"))).scalars().all()
    assert [x.detail for x in open_stale] == ["2026-07-31"]


async def test_aws_cost_is_looked_up_once_and_shared(rt, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls = []

    def fake(tag_key: str, tag_value: str) -> dict:
        calls.append(1)
        return {"enabled": True, "month": "2026-12", "month_to_date_usd": 4.2, "services": [], "filter": "whole account", "note": ""}

    monkeypatch.setattr(spend, "_aws_cost_sync", fake)
    rt.settings.aws_cost_explorer = True
    for _ in range(5):  # five admins open the Spend tab
        assert (await spend.aws_cost(rt))["month_to_date_usd"] == 4.2
    assert len(calls) == 1  # one paid lookup, cached for 6 hours for everyone


async def test_content_gaps_ignore_test_runs_and_older_builds(client) -> None:  # type: ignore[no-untyped-def]
    q = {"question": "What is the NPS tier 2 return this year?"}
    await client.post("/v1/chat", json={**q, "session_id": "t1"}, headers={"x-saarthi-test": "1"})  # a benchmark run
    gaps = (await client.get("/v1/admin/radar", headers={"x-admin-key": "test-admin-key"})).json()["content_gaps"]
    assert gaps == []
    await client.post("/v1/chat", json={**q, "session_id": "c1"})  # a customer
    gaps = (await client.get("/v1/admin/radar", headers={"x-admin-key": "test-admin-key"})).json()["content_gaps"]
    assert [g["question"] for g in gaps] == [q["question"]]


@pytest.fixture
async def client(indexed):  # type: ignore[no-untyped-def]
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c
