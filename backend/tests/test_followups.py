"""A follow-up changes the plan the customer is on; it is never read as a new question by a word pattern."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi.agent.bank_tools import _not_said
from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext
from saarthi.assist.service import _about_them
from saarthi.domain import Intent
from saarthi.rag.tool_fastpaths import income_target_asked

PLAN = [{"tool": "plan_purchase", "inputs": {"loan_type": "home", "price": 7_500_000, "own_funds": 1_500_000, "monthly_income": 120_000}}]


def test_two_incomes_together_are_the_customers_own_figure() -> None:
    q = "what if my wife earns 60,000 too?"
    mine = _about_them(f"My salary is ₹1,20,000 a month. I want a home loan for 20 years\n{q}")
    assert mine == {"monthly_income": 120_000.0, "co_income": 60_000.0}
    ctx = ToolContext(reader=None, retriever=None, cfg={}, ledger=EvidenceLedger(), question=q, customer=mine, plan=PLAN)  # type: ignore[arg-type]
    assert _not_said(ctx, {"monthly_income": 180_000, "price": 7_500_000}) is None  # the sum, and the plan's own input
    assert _not_said(ctx, {"monthly_income": 250_000}) == "monthly_income"  # still nothing invented


def test_an_income_wanted_from_a_deposit_is_read_in_hindi_too() -> None:
    q = "मुझे हर महीने 25,000 की आमदनी चाहिए, FD में कितना रखना होगा?"
    assert income_target_asked(q, planned=True) == (25_000.0, "month")


@pytest.mark.parametrize("lang,word", [("en", "24 months 1 day"), ("hi", "24 महीने 1 दिन"), ("hinglish", "24 months 1 day")])
def test_one_more_day_that_pays_more_is_mentioned(lang: str, word: str) -> None:
    from types import SimpleNamespace as N

    from saarthi.rag.rate_overview import step_up

    def row(t: str, band: tuple[float, float], r: float) -> Any:
        return N(tenure=t, band=band, rate=r, rate_text=f"{r:.2f}%", sentence=1, chunk=1)

    rows = [row("18 Months 1 Day to 24 Months", (18.03, 24), 7.75), row("24 Months 1 Day to 30 Months", (24.03, 30), 8.10)]
    lead: Any = N(rows=rows, compounding=lambda _r: 4)
    cites: Any = N(add=lambda _s, _c: 2)
    tip = step_up(lead, rows[0], 24, 500_000, lang, cites)
    assert word in tip and "8.10%" in tip and tip.endswith("[2]")
    assert step_up(lead, rows[0], 20, 500_000, lang, cites) == "", "four months more is a different plan, not a tip"
    rows[1].rate = 7.0
    assert step_up(lead, rows[0], 24, 500_000, lang, cites) == ""


def test_thousands_written_short_are_numbers() -> None:
    from saarthi.rag.verify import number_values

    for text in ("salary of 80k", "80 thousand", "80 hazaar", "80 हज़ार"):
        assert 80_000.0 in number_values(text)[2], text


def test_the_customers_own_figures_need_no_source() -> None:
    from types import SimpleNamespace as N

    from saarthi.agent.bank_tools import customer_figures, same_tenure

    led = EvidenceLedger()
    led.add_tool("loan_emi_options", {}, "", calc_result=N(summary={"emi": 31_520.0}))  # type: ignore[arg-type]
    ctx: Any = N(question="I spend 60,000 a month", customer_text="", customer={"monthly_income": 70_000}, plan=[], ledger=led)
    own = customer_figures(ctx)
    assert {70_000.0, 60_000.0, 180_000.0, 45.0, 45.03} <= own and 50.0 not in own
    calls = [{"loan_type": "gold", "amount": 300_000}, {"loan_type": "personal", "amount": 300_000}]
    same_tenure(calls)
    assert calls[0]["years"] == calls[1]["years"] == 3


def test_asking_whether_au_can_help_send_money_is_not_a_login_matter() -> None:
    import re

    import yaml

    from saarthi.config import PACKAGE_DIR

    cfg = yaml.safe_load((PACKAGE_DIR / "data" / "runtime_config.yaml").read_text(encoding="utf-8"))
    blob = next(x for v in cfg.values() if isinstance(v, list) for x in v if isinstance(x, dict) and x.get("id") == "account_specific")

    def redirected(q: str) -> bool:
        return any(re.search(p, q, re.I) for p in blob["patterns"]) and not any(re.search(p, q, re.I) for p in blob["unless"])

    assert not redirected("I live in the USA and want to send money to my parents in India every month. Can AU help me with this?")
    assert redirected("send money to my brother") and redirected("transfer 5000 to my landlord") and redirected("my balance")


def test_part_paid_and_market_questions_are_not_taken_by_the_wrong_shortcut() -> None:
    from saarthi.rag.rate_overview import calc_asked
    from saarthi.rag.tool_fastpaths import emi_without_rate_asked

    assert emi_without_rate_asked("I want to buy a 9 lakh car with 2 lakh down payment, 5 years. EMI?") is None
    assert emi_without_rate_asked("EMI for a 9 lakh car loan for 5 years") == (900_000.0, 60, "car")
    assert calc_asked("If I invest 5,000 a month in SIP for 10 years, what could it become?", planned=True) is None
    assert calc_asked("If I put 10,000 a month in RD for 3 years how much do I get?") == ("rd", 10_000.0, 36.0)


@pytest.mark.parametrize(
    "q,claim",
    [("I heard AU gives 12% on FD for seniors", 12.0), ("HDFC gives 7% on FD. Is AU better?", None), ("personal loan at 12%", None), ("FD rate?", None)],
)
def test_a_claimed_fd_rate_is_noticed(q: str, claim: float | None) -> None:
    from saarthi.rag.rate_overview import claimed_rate

    assert claimed_rate(q) == claim


def test_other_banks_and_people_abroad_reach_the_answer_path() -> None:
    import yaml

    from saarthi.config import DATA_DIR
    from saarthi.rag.router import route

    cfg = yaml.safe_load((DATA_DIR / "runtime_config.yaml").read_text(encoding="utf-8"))
    assert route("HDFC gives 7% on FD. Is AU better?", cfg).intent is Intent.INFORMATION
    assert route("What is the HDFC FD rate?", cfg).other_bank.names == ("HDFC Bank",)
    assert not route("मेरे पिता दुबई में रहते हैं, उनके लिए कौन सा खाता सही है?", cfg).journey_only
    assert route("Which account is right for me?", cfg).journey_only


