"""Wave 2A tests: U1 savings overview, U2 savings vs FD compare, U6 retrieval ranking, verifier provenance,
audit 01 engine bug fixes, journey full rate tables, and POST /v1/events widget actions.

Fixture sentences mirror the exact text extracted from backend/var/saarthi.db.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from saarthi.api.app import create_app
from saarthi.calculators.compare import compare_savings_vs_fd
from saarthi.calculators.deposits import calc_savings_interest
from saarthi.calculators.loans import calc_emi
from saarthi.domain import Chunk, Lang, RetrievedChunk, Sentence
from saarthi.ops.config_store import default_config
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag import savings_overview as so
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.retriever import Retriever, is_pdf_toc
from saarthi.rag.verify import calc_result_numbers, verify_answer

SAVINGS_URL = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"
FD_URL = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
RD_URL = "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates"
PDF_TNC_URL = "https://www.au.bank.in/pdf/rd-interest-rates/general-terms-conditions.pdf"

_METHODOLOGY = (
    "Interest will be calculated on an incremental slab basis for balances of less than ₹100 Crores. "
    "The applicable interest rate will be applied to the balance falling within each slab. "
    "For e.g. : A/c Balance of ₹30 Crores Less than ₹3 Lakhs (2.50%),next ₹2 Lakhs (2.75%), "
    "next ₹5 Lakhs (3.50%), next ₹24.90 Crores (6.50%),next ₹5 Crores (6.75%)"
)


def _savings_chunks() -> list[Chunk]:
    texts = [
        "AU Savings Account helps you grow your money effortlessly with one of the highest interest rates in the industry—up to 7% p.a. What’s more?",
        "Savings Account Interest Rates w.e.f. 16th December, 2026",
        f"Balance Slab: Less than INR 1 Lakh | Rate of Interest applicable (per annum): 2.50% | Interest Calculation Methodology: {_METHODOLOGY}",
        f"Balance Slab: INR 1 Lakh to less than INR 3 Lakhs | Rate of Interest applicable (per annum): 2.50% | Interest Calculation Methodology: {_METHODOLOGY}",
        f"Balance Slab: INR 3 Lakhs to less than INR 5 Lakhs | Rate of Interest applicable (per annum): 2.75% | Interest Calculation Methodology: {_METHODOLOGY}",
        f"Balance Slab: INR 5 Lakhs to less than INR 10 Lakhs | Rate of Interest applicable (per annum): 3.50% | Interest Calculation Methodology: {_METHODOLOGY}",
        f"Balance Slab: INR 10 Lakhs to less than INR 25 Crores | Rate of Interest applicable (per annum): 6.50% | Interest Calculation Methodology: {_METHODOLOGY}",
        f"Balance Slab: INR 25 Crores to less than INR 100 Crores | Rate of Interest applicable (per annum): 6.75% | Interest Calculation Methodology: {_METHODOLOGY}",
        "Balance Slab: INR 100 Crores to less than INR 750 Crores | Rate of Interest applicable (per annum): 7.00%* | Interest Calculation Methodology: - For balances below ₹1 Lakh, an interest rate of 2.50% p.a. will be applicable. - For balances of ₹1 Lakh to less than ₹750 Crores, flat rate of 7.00% will be applied to the entire balance.",
        "Balance Slab: INR 750 Crores & above | Rate of Interest applicable (per annum): 4.00%^ | Interest Calculation Methodology: - For balances below ₹1 Lakh, an interest rate of 2.50% p.a. will be applicable. - For balances from ₹1 Lakh to less than ₹750 Crores, flat rate of 7.00% will be applied to the entire balance. - For balances from ₹750 Crores and above, flat rate of 4.00% will be applied.",
        "Interest is calculated daily on the end-of-day balance and credited monthly to your AU Savings Account.",
    ]
    sents = [Sentence(id=f"sav0:{i}", text=t) for i, t in enumerate(texts)]
    return [
        Chunk(
            id="sav0",
            page_id="psav",
            url=SAVINGS_URL,
            title="Get High Savings Account Interest Rates In 2026",
            section="Savings Account Interest Rates",
            text=" ".join(texts),
            sentences=sents,
            position=0,
        )
    ]


def _fd_chunks() -> list[Chunk]:
    reg_texts = [
        "Applicable Interest Rates on Fixed Deposits less than INR 3 Crores w.e.f. 16th December, 2026",
        "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 3.50%",
        "Tenures: 1 Month 16 Days to 3 Months | Interest Rates (per annum): 4.75%",
        "Tenures: 3 Months 1 Day to 6 Months | Interest Rates (per annum): 5.25% | Annualized Yield: 5.35%",
        "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35% | Annualized Yield: 6.50%",
        "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.25% | Annualized Yield: 7.45%",
        "Tenures: 15 Months 1 Day to 18 Months | Interest Rates (per annum): 7.25% | Annualized Yield: 7.45%",
        "Tenures: 18 months 1 days to 24 months | Interest Rates (per annum): 7.25% | Annualized Yield: 7.45%",
        "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.60% | Annualized Yield: 7.82%",
        "Tenures: 30 Months 1 Day to 36 Months | Interest Rates (per annum): 7.25% | Annualized Yield: 7.45%",
        "Tenures: 36 Months 1 Day to 45 Months | Interest Rates (per annum): 7.00% | Annualized Yield: 7.19%",
        "Tenures: 45 Months 1 Day to less than 60 Months | Interest Rates (per annum): 6.75% | Annualized Yield: 6.92%",
        "Tenures: 60 Months to 120 Months | Interest Rates (per annum): 6.75% | Annualized Yield: 6.92%",
        "Tax saver Fixed deposits can only be booked for a tenure of 60 months and interest rates as mentioned above.",
    ]
    sen_texts = [
        "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (Per annum): 4.00%",
        "Tenures: 1 Month 16 Days to 3 Months | Interest Rates (Per annum): 5.25%",
        "Tenures: 3 Months 1 Day to 6 Months | Interest Rates (Per annum): 5.75% | Annualized Yield: 5.88%",
        "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (Per annum): 6.85% | Annualized Yield: 7.03%",
        "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (Per annum): 7.75% | Annualized Yield: 7.98%",
        "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (Per annum): 8.10% | Annualized Yield: 8.35%",
        "Tenures: 60 Months to 120 Months | Interest Rates (Per annum): 7.25% | Annualized Yield: 7.45%",
    ]
    return [
        Chunk(
            id="fd0",
            page_id="pfd",
            url=FD_URL,
            title="Fixed Deposit Interest Rates",
            section="Fixed Deposit Interest Rates › Regular",
            text=" ".join(reg_texts),
            sentences=[Sentence(id=f"fd0:{i}", text=t) for i, t in enumerate(reg_texts)],
            position=0,
        ),
        Chunk(
            id="fd1",
            page_id="pfd",
            url=FD_URL,
            title="Fixed Deposit Interest Rates",
            section="Fixed Deposit Interest Rates › Senior Citizen",
            text=" ".join(sen_texts),
            sentences=[Sentence(id=f"fd1:{i}", text=t) for i, t in enumerate(sen_texts)],
            position=1,
        ),
    ]


def _rd_chunks() -> list[Chunk]:
    texts = [
        "Recurring Deposit Interest Rates w.e.f. 16th December, 2026",
        "Tenures: 6 Months to 12 Months | ROI p.a.: 6.35% | Senior Citizen ROI p.a.: 6.85%",
        "Tenures: 12 Months 1 Day to 24 Months | ROI p.a.: 7.25% | Senior Citizen ROI p.a.: 7.75%",
    ]
    return [
        Chunk(
            id="rd0",
            page_id="prd",
            url=RD_URL,
            title="Recurring Deposit Interest Rates",
            section="Recurring Deposit Interest Rates",
            text=" ".join(texts),
            sentences=[Sentence(id=f"rd0:{i}", text=t) for i, t in enumerate(texts)],
            position=0,
        )
    ]


class _FixtureReader:
    async def chunks(self, url: str) -> list[Chunk]:
        if "savings-account-interest-rates" in url:
            return _savings_chunks()
        if "fixed-deposit-interest-rates" in url:
            return _fd_chunks()
        if "recurring-deposits-interest-rates" in url:
            return _rd_chunks()
        return []


# ------------------------------------------------------------------ U1 Savings overview


def test_u1_savings_rate_detection_multilingual() -> None:
    for q in [
        "what are savings account rates",
        "savings interest rate",
        "AU savings rate",
        "बचत खाता ब्याज दर",
        "savings ka rate kya hai",
    ]:
        assert so.savings_rate_asked(q), f"Expected U1 match for: {q}"

    assert so.savings_calc_asked("interest on 8 lakh in savings") == 800_000.0
    assert so.savings_rate_asked("interest on 8 lakh in savings") is False
    # Must NOT match savings vs FD comparison
    assert so.savings_rate_asked("I have ₹11 lakh, savings or FD for one year?") is False
    assert so.savings_calc_asked("I have ₹11 lakh, savings or FD for one year?") is None


def test_u1_savings_overview_headline_slabs_and_calc_card() -> None:
    cfg = default_config()
    ans = asyncio.run(so.build_savings_overview(_FixtureReader(), cfg, "what are savings account rates", Lang.EN))  # type: ignore[arg-type]
    assert ans is not None
    assert ans.verified is True, f"Verification failed for U1 answer: {ans.text}"
    first_para = ans.text.split("\n\n")[0]
    assert "up to 7%" not in first_para.lower()
    assert "2.50%–3.50%" in first_para
    assert "6.50%" in first_para
    assert "incremental" in first_para.lower()
    assert "calculated daily" in ans.text.lower() and "credited monthly" in ans.text.lower()

    # Full 8-row slab table card
    table_card = next(c for c in ans.cards if c.type == "table")
    assert len(table_card.data["rows"]) == 8
    assert table_card.data["rows"][0][1] == "2.50%"
    assert table_card.data["rows"][6][1] == "7.00%*"
    assert table_card.data["rows"][7][1] == "4.00%^"
    assert table_card.data["source"]["effective"] == "16 Dec 2026"
    notes_joined = " ".join(table_card.data["notes"])
    assert "100 Cr" in notes_joined and "750 Cr" in notes_joined

    # Interactive calc_result card aligned with widget CalcResultCard
    calc_card = next(c for c in ans.cards if c.type == "calc_result")
    assert calc_card.data["calculator"] == "savings_interest"
    assert calc_card.data["interactive"]["kind"] == "savings"
    assert len(calc_card.data["interactive"]["slabs"]) == 8
    assert calc_card.data["summary"]["annual_interest"] == 37_000.0
    assert calc_card.data["summary"]["effective_rate"] == pytest.approx(3.3636, abs=0.01)

    # Hindi variant works too
    ans_hi = asyncio.run(so.build_savings_overview(_FixtureReader(), cfg, "बचत खाता ब्याज दर", Lang.HI))  # type: ignore[arg-type]
    assert ans_hi is not None and ans_hi.verified and "2.50%–3.50%" in ans_hi.text

    # Specific balance calculation ("interest on 8 lakh in savings")
    ans_8l = asyncio.run(so.build_savings_overview(_FixtureReader(), cfg, "interest on 8 lakh in savings", Lang.EN, balance=800_000.0))  # type: ignore[arg-type]
    assert ans_8l is not None and ans_8l.verified
    c8 = next(c for c in ans_8l.cards if c.type == "calc_result")
    assert c8.data["summary"]["annual_interest"] == 23_500.0


# ------------------------------------------------------------------ U2 Savings vs FD compare


def test_u2_savings_vs_fd_figures_and_cards() -> None:
    q = "I have ₹11 lakh. Should I keep it in savings or put it in an FD for one year?"
    ask = tf.savings_vs_fd_asked(q)
    assert ask == (1_100_000.0, 12.0)

    cfg = default_config()
    ans = asyncio.run(tf.build_savings_vs_fd(_FixtureReader(), cfg, ask, q, q, Lang.EN))  # type: ignore[arg-type]
    assert ans is not None
    assert ans.verified is True, f"Verification failed for U2 answer: {ans.text}"

    calc_card = next(c for c in ans.cards if c.type == "calc_result")
    sm = calc_card.data["summary"]
    assert sm["savings_interest"] == pytest.approx(37_000.0, rel=0.01)
    assert sm["fd_rate_pct"] == 6.35
    assert sm["fd_interest"] == pytest.approx(71_531.0, rel=0.01)

    alt0 = calc_card.data["alternatives"][0]
    assert alt0["extra_days"] == 1
    assert alt0["rate_pct"] == 7.25
    assert alt0["interest"] == pytest.approx(82_179.0, rel=0.01)

    # Prose contains all three key figures, trade-offs, and neutral framing
    assert "₹37,000" in ans.text
    assert "₹71,531" in ans.text
    assert "₹82,179" in ans.text
    assert "1 extra day" in ans.text
    low = ans.text.lower()
    assert "tds" in low and "premature" in low and "liquidity" in low and "dicgc" in low and "not financial advice" in low

    # Comparison table card with highlighted 12m1d row
    tbl = next(c for c in ans.cards if c.type == "table")
    assert len(tbl.data["rows"]) == 3
    assert tbl.data["highlight_row"] == 2
    assert tbl.data["source"]["effective"] == "16 Dec 2026"

    # Official actions: Open an FD + FD calculator
    action_ids = {a.id for a in ans.actions}
    assert "open_fd" in action_ids and "fd_calculator" in action_ids

    # Senior variant boosts FD rate by 0.50%
    qs = "I am a senior citizen with ₹11 lakh, savings or FD for 1 year?"
    ans_sen = asyncio.run(tf.build_savings_vs_fd(_FixtureReader(), cfg, (1_100_000.0, 12.0), qs, qs, Lang.EN))  # type: ignore[arg-type]
    assert ans_sen is not None and ans_sen.verified
    c_sen = next(c for c in ans_sen.cards if c.type == "calc_result")
    assert c_sen.data["summary"]["fd_rate_pct"] == 6.85


# ------------------------------------------------------------------ FD vs RD & EMI fast paths


def test_fd_vs_rd_and_emi_fastpaths() -> None:
    cfg = default_config()
    q_cmp = "Compare FD vs RD for ₹1,20,000 for 2 years"
    fvr = tf.fd_vs_rd_asked(q_cmp)
    assert fvr == (120_000.0, 24)
    ans_fvr = asyncio.run(tf.build_fd_vs_rd(_FixtureReader(), cfg, fvr, q_cmp, q_cmp, Lang.EN))  # type: ignore[arg-type]
    assert ans_fvr is not None and ans_fvr.verified
    assert any(c.type == "table" for c in ans_fvr.cards)
    assert any(c.type == "calc_result" for c in ans_fvr.cards)

    # Monthly outlay multiplication
    assert tf.fd_vs_rd_asked("FD vs RD for ₹10,000 per month for 2 years") == (240_000.0, 24)

    q_emi = "EMI for 10 lakh car loan at 9.5% for 5 years"
    emi_ask = tf.emi_asked(q_emi)
    assert emi_ask == (1_000_000.0, 9.5, 60)
    ans_emi = asyncio.run(tf.build_emi(cfg, emi_ask, q_emi, Lang.EN))
    assert ans_emi.verified
    c_emi = next(c for c in ans_emi.cards if c.type == "calc_result")
    expected = calc_emi(principal=1_000_000, annual_rate_pct=9.5, months=60)
    assert c_emi.data["summary"]["emi"] == expected.summary["emi"]
    assert c_emi.data["interactive"]["kind"] == "emi"
    assert any(a.id == "emi_car" for a in ans_emi.actions)


# ------------------------------------------------------------------ Verifier trusted_numbers hook


def test_verify_trusted_numbers_narrow_allowance() -> None:
    sav_res = calc_savings_interest(balance=1_100_000)
    fd_res = compare_savings_vs_fd(balance=1_100_000, months=12, fd_rate_rows=rtab.discover(_fd_chunks())[0])
    trusted = calc_result_numbers(sav_res) | calc_result_numbers(fd_res)

    src = {"S1": "Balance Slab: Less than INR 1 Lakh | Rate of Interest applicable (per annum): 2.50%"}
    ok = verify_answer(
        "Savings slab rate: ~₹37,000 and 12m FD ~₹71,531 (6.35%). [S1]",
        extra_texts=[],
        sources=src,
        neighbours={},
        question="₹11 lakh savings vs FD",
        trusted_link=lambda _u: True,
        trusted_numbers=trusted,
    )
    assert ok.ok, ok.problems

    # Hallucinated figure MUST still fail!
    bad = verify_answer(
        "Savings earns ~₹37,000 and FD earns ~₹99,999 (14.5%). [S1]",
        extra_texts=[],
        sources=src,
        neighbours={},
        question="₹11 lakh savings vs FD",
        trusted_link=lambda _u: True,
        trusted_numbers=trusted,
    )
    assert not bad.ok
    assert any("99,999" in n for n in bad.unsupported_numbers)
    assert any("14.5%" in n for n in bad.unsupported_numbers)


# ------------------------------------------------------------------ U6 Retrieval ranking


def test_u6_pdf_toc_detection_and_ranking() -> None:
    toc_chunk = Chunk(
        id="toc1",
        page_id="ptoc",
        url=PDF_TNC_URL,
        title="Au Small Finance Bank Limited: General Terms & Conditions",
        section="Contents",
        text="Contents 1. Definitions 2. Accounts 3. Savings Account 4. Fixed Deposits 5. Recurring Deposits",
        sentences=[Sentence(id="toc1:0", text="Contents 1. Definitions 2. Accounts 3. Savings Account 4. Fixed Deposits")],
        position=0,
    )
    rate_chunk = _fd_chunks()[0]
    assert is_pdf_toc(toc_chunk) is True
    assert is_pdf_toc(rate_chunk) is False

    # rank_pages excludes PDF TOC chunks completely
    class _FakeRT:
        class settings:
            min_fast_score = 0.0
            min_rerank_score = 0.0
            reranker = "lexical"
            embedder = "hashing"

    ret = Retriever(_FakeRT())  # type: ignore[arg-type]
    ranked = [
        RetrievedChunk(chunk=toc_chunk, score=5.0, rerank_score=5.0),
        RetrievedChunk(chunk=rate_chunk, score=3.0, rerank_score=3.0),
    ]
    pages = ret.rank_pages(ranked, set(), "savings vs FD for 1 year")
    assert [p["url"] for p in pages] == [FD_URL]


# ------------------------------------------------------------------ Audit 01 bug fixes in rate_overview.py


def test_audit01_rate_overview_fixes() -> None:
    # B-04: FD + RD together must NOT silently compute FD only
    assert ro.calc_asked("How much will I get comparing FD and RD for ₹10,000 for 2 years?") is None
    # Never default unrelated questions to FD
    assert ro.calc_asked("How much will I get on ₹50,000 for 2 years?") is None
    assert ro.calc_asked("How much interest will I earn on ₹8 lakh in savings for 1 year?") is None
    # NRE / NRO excluded (was \bnri?\b)
    assert ro.calc_asked("How much will I get on ₹5 lakh NRE FD for 2 years?") is None
    assert ro.calc_asked("How much will I get on ₹5 lakh NRO FD for 2 years?") is None
    assert ro.compare_asked("Best FD tenure for ₹5 lakh NRE deposit?") is None
    assert ro.compare_asked("Best FD tenure for ₹5 lakh NRO deposit?") is None
    # B-05: Tax-saver FD with amount skips calc_asked and is handled by fixed_tenure_variant at 60 months
    assert ro.calc_asked("How much will ₹1.5 lakh tax saver FD for 3 years earn?") is None
    cfg = default_config()
    ts_ans = asyncio.run(
        ro.fixed_tenure_variant(_FixtureReader(), cfg, "How much will ₹1.5 lakh tax saver FD for 3 years earn?", "", Lang.EN, None)  # type: ignore[arg-type]
    )
    assert ts_ans is not None and "60 months" in ts_ans.text and "6.75%" in ts_ans.text
    assert any(c.type == "calc_result" for c in ts_ans.cards)
    assert any(c.type == "fd_calculator" for c in ts_ans.cards)


# ------------------------------------------------------------------ API events & journey full rate tables


@pytest.fixture
async def app_client(indexed: Any) -> AsyncIterator[tuple[Any, httpx.AsyncClient]]:
    _, cfg = await indexed.config.active()
    import copy

    cfg = copy.deepcopy(cfg)
    cfg["rate_tables"] = {"fd": {"url": FD_URL}, "rd": {"url": RD_URL}, "savings": {"url": SAVINGS_URL}}
    await indexed.config.publish(cfg, "test", "w2a fixture rate tables")
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield app, c


async def test_events_accept_new_widget_event_names(app_client: tuple[Any, httpx.AsyncClient]) -> None:
    _app, client = app_client
    for ev_type in ("copy", "share", "calc_change", "calc_recompute", "source_expand", "citation_open", "highlight"):
        r = await client.post("/v1/events", json={"type": ev_type, "interaction_id": "abc123", "session_id": "s1"})
        assert r.status_code == 200, f"{ev_type} returned {r.status_code}: {r.text}"
        assert r.json() == {"ok": True}


async def test_journey_calculator_receives_full_rate_tables(app_client: tuple[Any, httpx.AsyncClient]) -> None:
    app, client = app_client
    await app.state.engine.sync(force=True)
    app.state.engine.pages._cache[FD_URL] = (9e12, _fd_chunks())
    r = await client.post("/v1/journey", json={"id": "grow_money", "answers": {"mode": "lump_sum", "horizon": "1_3y", "age": "below_60"}, "session_id": "jt1"})
    assert r.status_code == 200
    data = r.json()
    calc = next((c for c in data["cards"] if c["type"] == "fd_calculator"), None)
    assert calc is not None
    assert len(calc["data"].get("table") or []) >= 10
    assert len(calc["data"].get("table_senior") or []) >= 5
    assert calc["data"]["category"] == "regular"


async def test_chat_endpoint_u1_and_u2_end_to_end(app_client: tuple[Any, httpx.AsyncClient]) -> None:
    app, client = app_client
    await app.state.engine.sync(force=True)
    app.state.engine.pages._cache[SAVINGS_URL] = (9e12, _savings_chunks())
    app.state.engine.pages._cache[FD_URL] = (9e12, _fd_chunks())
    r1 = await client.post("/v1/chat", json={"question": "What are savings account rates?", "session_id": "e2e1"})
    assert r1.status_code == 200
    a1 = r1.json()
    assert a1["verified"] is True
    assert "up to 7%" not in a1["text"].split("\n\n")[0].lower()
    assert any(c["type"] == "table" and len(c["data"]["rows"]) == 8 for c in a1["cards"])
    assert any(c["type"] == "calc_result" for c in a1["cards"])

    r2 = await client.post(
        "/v1/chat",
        json={"question": "I have ₹11 lakh. Should I keep it in savings or put it in an FD for one year?", "session_id": "e2e2"},
    )
    assert r2.status_code == 200
    a2 = r2.json()
    assert a2["verified"] is True
    assert "₹37,000" in a2["text"] and "₹71,531" in a2["text"] and "₹82,179" in a2["text"]
    assert any(c["type"] == "table" for c in a2["cards"])
    assert any(c["type"] == "calc_result" for c in a2["cards"])
