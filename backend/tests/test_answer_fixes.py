"""Answer fixes found by asking the live assistant the same things in three languages: whole-year tenures, Hindi dates,
bulk deposits, wrong claims, products a customer wants to avoid, and what a model call really costs."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from saarthi.agent import catalog
from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext, _check_rate_gate, _run_lookup_rate
from saarthi.config import Settings
from saarthi.conversion import products as prod
from saarthi.ops.config_store import default_config
from saarthi.ops.metrics import cost_usd
from saarthi.rag import rate_tables as rtab
from saarthi.rag.hindi_units import hindi_units
from saarthi.rag.retriever import Retriever
from saarthi.rag.tool_fastpaths import parse_tenure_months

CFG = default_config()


def test_hindi_answers_have_hindi_dates_and_crore() -> None:
    """Dates and "crore" inside a Hindi answer are written in Hindi."""
    assert hindi_units("16 December 2026 से लागू, 7.5% p.a.") == "16 दिसंबर 2026 से लागू, 7.5% सालाना"
    assert hindi_units("December 16, 2026") == "16 दिसंबर 2026"
    assert hindi_units("1 Jul’26 से 30 Sep’26 तक ₹3 crore") == "1 जुलाई 2026 से 30 सितंबर 2026 तक ₹3 करोड़"


def test_tenure_written_in_hindi_words() -> None:
    """ "पाँच साल" and "do saal" are read as 60 and 24 months."""
    assert parse_tenure_months("पाँच साल के लिए FD") == 60.0
    assert parse_tenure_months("do saal ke liye RD") == 24.0


def test_search_counts_hindi_words() -> None:
    """The quick relevance score counts Hindi content words, not only English ones, and skips Hindi filler words."""
    terms = Retriever._lexical_terms("पर्सनल लोन की ब्याज दर क्या है?")
    assert {"पर्सनल", "लोन", "ब्याज"} <= terms and not {"की", "क्या", "है"} & terms


def test_model_calls_are_priced_with_cached_tokens() -> None:
    """Both models in use have a price of their own, and cached prompt tokens are charged at the lower cached price."""
    prices = Settings().llm_prices
    for model in ("gpt-6-luna", "gpt-5.4-mini"):
        full = cost_usd(prices, model, 1_000_000, 0)
        assert full == pytest.approx(prices[model][0]) and cost_usd(prices, model, 1_000_000, 0, 1_000_000) == pytest.approx(full / 10)
    # a model whose cached price is not known is never assumed to be cheaper
    assert cost_usd({"m": (1.0, 2.0)}, "m", 1_000_000, 0, 1_000_000) == pytest.approx(1.0)


def test_borrowing_rates_do_not_hold_back_loan_and_card_pages() -> None:
    """Loan and card pages are recognised by AU's product list, so a 22% borrowing rate there is not taken for a planted FD rate."""
    for path, area in (("/personal-banking/loan-on-credit-card", "loans"), ("/personal-banking/credit-cards/vetta-credit-card", "cards")):
        page = catalog.for_url(f"https://www.au.bank.in{path}")
        assert page is not None and page.area == area
    edu = catalog.for_url("https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/Schedule-of-Charges-education-loan-24.pdf")
    assert edu is not None and edu.id == "education_loan"


def test_education_loan_leads_to_the_loans_page() -> None:
    """AU has no education-loan page or form: the button opens AU's loans page, and no other loan is pushed."""
    pid, _ = prod.detect_product(CFG, "क्या AU एजुकेशन लोन देता है?")
    assert pid == "education_loan"
    assert [(b.id, b.role) for b in prod.next_steps(CFG, pid, "en", suppressed=set())] == [("loans", "learn")]


# ---------------------------------------------------------------- products the customer does not want


# ---------------------------------------------------------------- the rate tool
def _ctx(question: str, reader: Any = None, cfg: dict[str, Any] | None = None) -> ToolContext:
    return ToolContext(reader=reader or SimpleNamespace(), retriever=SimpleNamespace(), cfg=cfg or {}, ledger=EvidenceLedger(), question=question)  # type: ignore[arg-type]


async def test_whole_years_stay_whole_years(monkeypatch: pytest.MonkeyPatch) -> None:
    """3 years passed by the model as 1,096 days is looked up as 36 months; days the customer named stay days."""
    seen: list[tuple[str, float]] = []
    table = SimpleNamespace(at_days=lambda d: seen.append(("days", d)), at=lambda x: seen.append(("months", x)))

    async def tables(*_a: Any, **_k: Any) -> list[Any]:
        return [table]

    monkeypatch.setattr(rtab, "tables_for", tables)
    monkeypatch.setattr(rtab, "pick", lambda *_a, **_k: table)
    await _run_lookup_rate({"product": "fd", "tenure_days": 1096}, _ctx("3 साल की FD पर क्या मिलेगा?"))
    await _run_lookup_rate({"product": "fd", "tenure_days": 1096}, _ctx("FD rate for 1096 days?"))
    assert seen == [("months", 36.0), ("days", 1096)]


async def test_agent_can_look_up_bulk_deposit_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    """From ₹3 crore the rate tool reads AU's bulk table (it used to give up), and never the retail one."""
    from saarthi.rag import rate_overview as ro

    slab = (30_000_000.0, 50_000_000.0)
    rows = [
        {"tenure": t, "band": b, "rates": {slab: r}, "sentence_id": "x"} for t, b, r in (("12 to 15 Months", (12, 15), 7.4), ("24 to 30 Months", (24, 30), 7.6))
    ]
    bulk = ro.BulkRates(SimpleNamespace(effective="1 Dec 2026", url="https://www.au.bank.in/x"), slab, "3 Cr to 5 Cr", rows, {})  # type: ignore[arg-type]

    async def bulk_rates(_reader: Any, _cfg: Any, amount: float) -> Any:
        return bulk if amount == 5e7 else None

    monkeypatch.setattr(ro, "bulk_rates", bulk_rates)
    best = await _run_lookup_rate({"product": "fd", "amount": 5e7}, _ctx("5 crore FD"))
    year = await _run_lookup_rate({"product": "fd", "amount": 5e7, "tenure_months": 12}, _ctx("5 crore FD for a year"))
    none = await _run_lookup_rate({"product": "fd", "amount": 9e7}, _ctx("9 crore FD"))
    assert (best.data["rate_pct"], year.data["rate_pct"], none.error) == (7.6, 7.4, "rate_not_found")


def test_maturity_uses_the_rate_of_its_own_tenure() -> None:
    """A maturity for 36 months cannot be worked out with another tenure's rate, unless the customer named that rate."""
    ctx = _ctx("5 lakh for 3 years, I am 65")
    rows = [{"tenure": "30 to 36 Months", "rate": 7.75, "months": [30.03, 36]}, {"tenure": "36 to 45 Months", "rate": 7.5, "months": [36.03, 45]}]
    ctx.ledger.add_tool("lookup_rate", {}, "7.75%", data={"product": "fd", "category": "senior", "variant": "retail", "rate_pct": 7.75, "table_rows": rows})
    args = {"principal": 500000, "months": 36, "category": "senior"}
    wrong = _check_rate_gate("calc_fd", {**args, "rate_pct": 7.5}, ctx)
    assert wrong and "7.75%" in wrong[2]
    assert _check_rate_gate("calc_fd", {**args, "rate_pct": 7.75}, ctx) is None
    ctx.question = "5 lakh for 3 years at 7.5%"
    assert _check_rate_gate("calc_fd", {**args, "rate_pct": 7.5}, ctx) is None
