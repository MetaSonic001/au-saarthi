"""Right answers that were taken out, sums at the wrong rate, and follow-ups that lost their subject."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi import privacy
from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext, build_tool_guard, execute_agent_tool
from saarthi.assist import gather, identity
from saarthi.domain import Chunk, Lang, Sentence
from saarthi.rag import tenure
from tests.test_assist import ask, gate

TRACTOR = (
    "Foreclosure charges | 5% of the outstanding within 12 months",
    "Foreclosure charges | 4% of the outstanding after 12 months",
    "Foreclosure statement | INR 500",
)


# ------------------------------------------------------------------ the checker keeps what is right, and only that
def test_ids_after_the_last_sentence_stand_for_the_ones_before_it() -> None:
    g = gate(*TRACTOR, question="Closing the loan early?", about="tractor loan foreclosure")
    out = g.feed("Closing it within 12 months costs 5% of the outstanding and 4% after that. The statement costs ₹500. [S1][S2][S3]\n") + g.close()
    assert "5%" in out and "4%" in out and "₹500" in out and not g.held


def test_a_wrong_figure_is_still_taken_out_when_ids_are_shared() -> None:
    g = gate(*TRACTOR, question="Closing the loan early?", about="tractor loan foreclosure")
    out = g.feed("Closing it within 12 months costs 6% of the outstanding. The statement costs ₹500. [S1][S2][S3]\n") + g.close()
    assert "6%" not in out and g.held


def test_a_statement_without_an_id_is_shown_only_with_a_source_that_states_it() -> None:
    g = gate("Locker rent for a small locker is ₹1,500 a year", question="Locker rent?", about="locker rent")
    assert "₹1,500" in g.feed("The locker rent for a small locker is ₹1,500 a year.") + g.close()
    g = gate("Locker rent for a small locker is ₹1,500 a year", question="Locker rent?", about="locker rent")
    assert "₹1,700" not in g.feed("The locker rent for a small locker is ₹1,700 a year.") + g.close()


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("You said you wanted to avoid credit cards.", True),
        ("You said you wanted to avoid personal loans.", False),
        ("You said you earn ₹2,00,000.", False),
        ("You said you wanted to avoid credit cards, and AU charges ₹999.", False),
    ],
)
def test_what_they_said_may_be_said_back_and_nothing_else(text: str, shown: bool) -> None:
    g = gate("Altura Credit Card annual fee: ₹199", said="I want to avoid credit cards. I earn ₹1,00,000 a month.")
    assert bool((g.feed(f"{text} [S1]\n") + g.close()).strip()) is shown


def test_saying_that_the_pages_are_silent_is_no_claim_about_a_product() -> None:
    cited = [("Interest on NRE fixed deposits is tax-free in India", "NRE Fixed Deposit")]
    assert not identity.problem("AU's pages do not state your tax position in another country.", "NRO savings tax", cited)
    assert identity.problem("Interest on an NRO savings account is tax-free.", "NRO savings tax", cited)


def test_income_said_as_lpa_is_said_back() -> None:
    for text, shown in (("You said you earn ₹12 LPA.", True), ("You said you earn ₹15 LPA.", False)):
        g = gate("Altura Credit Card annual fee: ₹199", said="so if i earn 12lpa, which credit card would u recommend")
        assert bool((g.feed(f"{text}\n") + g.close()).strip()) is shown


def test_silence_is_claimed_only_after_a_search() -> None:
    for searched in (False, True):
        g = gate("The bank takes due care of lockers", question="Locker theft?", about="locker theft", searched=searched)
        out = g.feed("AU's pages do not state a compensation limit.\n") + g.close()
        assert bool(out.strip()) is searched


@pytest.mark.parametrize(
    ("text", "is_a_time"), [("मेरे पिता 70 साल के हैं", False), ("main 28 saal ka hoon", False), ("FD 3 saal ki hai", True), ("home loan for 25 years", True)]
)
def test_an_age_is_no_term(text: str, is_a_time: bool) -> None:
    assert tenure.names_a_time(text) is is_a_time


async def test_a_word_for_us_inside_a_sentence_still_gets_its_reply(indexed: Any) -> None:
    ans, *_ = await ask(indexed, ["I cannot see the steps in your account, for that @ACCOUNT."], "How do I stop my EMI auto debit mandate?")
    assert "@" not in ans.text and ans.status.value == "redirected"


# ------------------------------------------------------------------ the right rate and the right amount
class Pages:
    """AU's FCNR page: the currencies stand in the heading row, the rates below it."""

    async def chunks(self, url: str) -> list[Chunk]:
        if "interest-rates/au-fcnr" not in url:
            return []
        rows = (
            "Tenure/Currency | < USD 500,000 | >= USD 500,000 | GBP | EUR",
            "1 Yr to < 2 Yrs | 4.50% | 4.60% | 5.00% | 3.00%",
            "2 Yrs to < 3 Yrs | 4.25% | 4.35% | 4.80% | 2.75%",
            "5 Yrs | 4.00% | 4.10% | 3.40% | 2.00%",
        )
        made = [Sentence(id=f"f{i}", text=t) for i, t in enumerate(rows)]
        return [Chunk(id="f", page_id=url, url=url, title="AU FCNR Deposit Interest Rates", section="", text="\n".join(rows), sentences=made)]


def context(question: str, said: str = "") -> ToolContext:
    return ToolContext(reader=Pages(), retriever=None, cfg={}, ledger=EvidenceLedger(), question=question, customer_text=said or question)  # type: ignore[arg-type]


async def call(name: str, args: dict[str, Any], ctx: ToolContext) -> Any:
    return await execute_agent_tool(name, args, ctx, build_tool_guard())


@pytest.mark.parametrize(
    ("question", "amount", "rate"),
    [
        ("10,000 dollar 1 saal rakhu to?", 10_000, 4.5),
        ("£10,000 for 1 year", 10_000, 5.0),
        ("€10,000 for a year", 10_000, 3.0),
        ("USD 600,000 for a year", 600_000, 4.6),
    ],
)
async def test_foreign_money_gets_its_own_rate(question: str, amount: float, rate: float) -> None:
    done = await call("calc_fd", {"principal": amount, "months": 12, "rate_pct": 6.35}, context(question))  # never the rupee rate
    assert done.error is None and done.data["rate_pct"] == rate and done.card is None
    assert done.data["summary"]["maturity"] == pytest.approx(amount * (1 + rate / 100))


async def test_no_amount_for_a_time_or_currency_without_a_rate() -> None:
    for question, months in (("$10,000 for 6 months", 6), ("¥10,000 for 1 year", 12)):
        assert (await call("calc_fd", {"principal": 10_000, "months": months}, context(question))).error == "rate_not_found"


async def test_the_rate_itself_is_looked_up_in_that_currency() -> None:
    done = await call("lookup_rate", {"product": "fd", "tenure_months": 24}, context("And in pounds for 2 years?"))
    assert done.data["rate_pct"] == 4.8 and done.data["currency"] == "GBP"


async def test_a_zero_amount_is_asked_for() -> None:
    done = await call("loan_emi_options", {"loan_type": "personal", "amount": 0}, context("EMI for ₹0 loan"))
    assert done.error and "asks for the real amount" in done.summary


def test_what_is_left_after_a_later_down_payment_is_theirs() -> None:
    from saarthi.agent.bank_tools import _not_said

    ctx = context("2 lakh down payment kar du to?", said="8 lakh ki car loan ki EMI 5 saal ke liye?\n2 lakh down payment kar du to?")
    assert _not_said(ctx, {"amount": 600_000.0}) is None and _not_said(ctx, {"amount": 750_000.0}) == "amount"


# ------------------------------------------------------------------ a follow-up keeps its subject
async def test_an_nre_deposit_is_not_remembered_as_the_savings_account(indexed: Any) -> None:
    from saarthi.assist.service import Assistant

    sess: dict[str, Any] = {}
    await gather.read("NRE FD कम से कम कितने समय की होती है?", Lang.HI, sess, Assistant(indexed).shelf, None)
    assert sess["subject"] == "NRE fixed deposit"


async def test_the_sources_of_the_last_answer_are_there_for_the_next_question(indexed: Any) -> None:
    from saarthi.assist.service import Assistant

    kept = {
        "sentence_id": "x1",
        "url": "https://www.au.bank.in/zero2one",
        "title": "AU Zero2One - Startups",
        "section": "",
        "quote": "No balance is needed for the first 3 years",
    }
    a = Assistant(indexed)
    _, cfg = await indexed.config.active()
    for question, there in (
        ("What happens after 3 years?", True),
        ("What is the interest rate on an AU fixed deposit for a senior citizen who wants money every month from it?", False),
    ):
        q = await gather.read(question, Lang.EN, {"turns": [{"q": "An account for my startup?"}], "cited": [kept]}, a.shelf, None)
        ev = await gather.evidence(q, a.shelf, a.retriever, a.pages, cfg, 4)
        assert ("No balance is needed for the first 3 years" in ev.text) is there


# ------------------------------------------------------------------ the card's expiry date
@pytest.mark.parametrize(
    "text", ["card 4111 1111 1111 1111 expires December 2027", "cvv 123 valid till 12 27", "card 4111 1111 1111 1111 exp 12/27", "cvv 123 exp 1227"]
)
def test_the_expiry_beside_a_card_is_hidden(text: str) -> None:
    out = privacy.mask(text).text
    assert "[EXPIRY hidden]" in out and "27" not in out and privacy.mask(out).text == out


def test_other_dates_stay() -> None:
    assert privacy.mask("My FD is valid till December 2027").text == "My FD is valid till December 2027"
