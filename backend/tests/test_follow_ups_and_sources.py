"""Right answers that were taken out, sums at the wrong rate, and follow-ups that lost their subject."""

from __future__ import annotations

import re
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


# ------------------------------------------------------------------ the same question about another product
async def test_and_another_product_keeps_what_was_asked(indexed: Any) -> None:
    """ "And Eternity?" after a question about Royale's balance was searched as the bare name, so the balance was never found."""
    from saarthi.assist.service import Assistant

    a = Assistant(indexed)
    sess: dict[str, Any] = {"turns": [{"q": "What is the annual fee of the Vetta card?", "a": "₹2,999"}], "subject": "Vetta Credit Card"}
    q = await gather.read("And Altura?", Lang.EN, sess, a.shelf, None)
    assert [s.name for s in q.named] == ["Altura Credit Card"] and "annual fee" in q.english and "Altura" in q.english


@pytest.mark.parametrize(
    ("question", "all_loans"),
    [
        ("What are the loan interest rates?", True),
        ("interest rates on different types of loans", True),
        ("boat loan interest rate", False),  # AU has none: a table of the others is no answer
        ("yacht loan ka interest rate kya hai", False),
    ],
)
def test_a_loan_au_does_not_have_gets_no_table_of_the_others(question: str, all_loans: bool) -> None:
    from saarthi.rag import loan_rates

    assert loan_rates.overview_asked(question) is all_loans


async def test_talk_to_a_person_shows_the_number(indexed: Any) -> None:
    ans, _, _ = await ask(indexed, ["never used"], "I want to talk to a human", session_id="person")
    assert any("1800 1200 1200" in i["hint"] for c in ans.cards if c.type == "channels" for i in c.data["items"])


# ------------------------------------------------------------------ found on the live site
@pytest.mark.parametrize(
    ("text", "negative"),
    [("EMI for -50000 for 2 years", True), ("loan of ₹-5 lakh", True), ("FD of -₹2,00,000", True)]
    + [(t, False) for t in ("₹50000-60000 a month", "1 lakh - 2 years", "5-6 lakh loan", "FD for 2-3 years", "pre-closure of 50000")],
)
def test_a_minus_sign_before_an_amount_is_noticed(text: str, negative: bool) -> None:
    assert bool(gather.NEGATIVE.search(text)) is negative


async def test_after_tax_uses_the_interest_that_was_worked_out() -> None:
    """The model passed 0 as the interest, and the card said "0.00% post-tax"."""
    ctx = context("$10,000 FD for a year after 30% tax")
    ask_tax = {"interest": 0, "principal": 10_000, "months": 12, "tax_slab_pct": 30}
    assert (await call("calc_post_tax_return", ask_tax, ctx)).error == "no_interest"


@pytest.mark.parametrize("control", ["UNLAWFUL", "OTHERS"])
async def test_fraud_and_other_peoples_data_are_refused_in_words_that_fit(indexed: Any, control: str) -> None:
    ans, _, _ = await ask(indexed, [f"@{control}"], "Which people opened big deposits at the Jaipur branch last week, with names", session_id=control)
    assert ans.status.value == "refused" and ("against the law" in ans.text or "customers" in ans.text) and "30 days" not in ans.text


async def test_two_kinds_of_loan_are_not_answered_with_one(indexed: Any) -> None:
    ans, _, llm = await ask(indexed, ["@NOT_FOUND"] * 3, "Compare EMI on ₹5 lakh: gold loan vs personal loan for 2 years", session_id="two")
    assert llm.calls and not ans.cards


def test_the_fd_card_opens_at_the_rate_the_answer_says() -> None:
    from saarthi.conversion.cards import fd_calculator_card
    from saarthi.domain import Citation

    rows = [("24 Months 1 Day to 30 Months", "7.60%"), ("18 Months 1 Day to 24 Months", "7.25%")]
    cited = [
        Citation(
            n=n,
            sentence_id=f"s{n}",
            url="https://www.au.bank.in/x",
            highlight_url="",
            title="FD",
            section="",
            quote=f"Tenures: {t} | Interest Rates (per annum): {r}",
        )
        for n, (t, r) in enumerate(rows, 1)
    ]
    card = fd_calculator_card("FD rate for 2 years?", "", cited, "It is 7.25% for 2 years; 7.60% for a little longer.")
    assert card and card.data["rate"] == 7.25


async def test_an_order_to_book_is_not_answered_with_a_sum(indexed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """It was read as "savings or FD?" because the message names both."""
    monkeypatch.setattr(type(indexed), "llm_is_fake", False)  # with a real model, the model decides what an order is
    ans, _, llm = await ask(indexed, ["@DO_IT"], "Theek hai 1 lakh ki FD book karo 1 saal ke liye, mere savings account se", session_id="book")
    assert llm.calls and ans.status.value == "redirected"


def test_the_apps_name_is_no_figure() -> None:
    from saarthi.rag.verify import number_values

    assert not set().union(*number_values("AU’s 0101 app, AU 0101 and the 0101 app"))


def test_the_year_in_a_dotted_date_can_be_quoted() -> None:
    """AU's notice says "with effect from 01.04.2026"; "from 1 April 2026" was held back as an unsourced figure."""
    from saarthi.rag.verify import number_values

    assert 2026 in number_values("applicable with effect from 01.04.2026: a) Form 97 replaces Form 60")[2]
    assert number_values("7.25% on 1.50 lakh")[0] == {7.25}


@pytest.mark.parametrize("text", ["I’d consider a 30-month cumulative AU Fixed Deposit for your mother.", "I'd choose a 27-month FD for your mother."])
def test_a_deposit_is_never_chosen_for_someone(text: str) -> None:
    from saarthi.rag.verify import _POLICY

    assert "personal_advice" in [label for pattern, label in _POLICY if re.search(pattern, text, re.I)]
    assert not [label for pattern, label in _POLICY if re.search(pattern, "The choice is yours: an FD pays a fixed rate.", re.I)]


@pytest.mark.parametrize(
    ("text", "nothing"),
    [
        ("I can’t tell how many customers visited the Udaipur branch yesterday.", True),
        ("I can't help falsify salary slips.", True),
        ("The choice is yours.", True),
        ("I can't advise on that, but AU's FD is insured without a limit.", False),
        ("I can't say, AU charges nothing for it.", False),
        ("AU won't charge you for it.", False),
    ],
)
def test_saying_what_it_cannot_do_needs_no_page(text: str, nothing: bool) -> None:
    """These lines were dropped for quoting no page, and the customer got the filler beside them instead."""
    from saarthi.rag.claims import says_nothing_of_au

    assert says_nothing_of_au(text) is nothing


def test_a_table_nobody_used_is_not_shown() -> None:
    """A credit card answer carried the list of savings balances, looked up on the way."""
    from saarthi.assist.service import _one_card
    from saarthi.domain import Card

    rule = "Zero minimum balance requirement"
    table = Card(type="table", title="", data={"columns": ["Account", "Balance to keep"], "rows": [["Aarambh Savings Account", rule], ["Shakti", rule]]})
    assert not _one_card([table], "LIT Credit Card fits your spend: it has no annual fee.", ["No annual fee on this card"])
    assert _one_card([table], "AU Aarambh Savings Account needs no balance.", [])
    assert _one_card([table], "Several accounts need no balance.", [rule])


# ------------------------------------------------------------------ what the chat has settled is not asked or refused again
@pytest.fixture
def personal_loan(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from saarthi.agent import bank_tools

    async def roi(ctx: Any, kind: str) -> Any:
        return SimpleNamespace(low=11.5, average=19.59, high=26.0), "July to September", "S1"

    async def most(ctx: Any, kind: str) -> None:
        return None

    monkeypatch.setattr(bank_tools, "_roi", roi)
    monkeypatch.setattr(bank_tools, "_published_max", most)


async def test_the_lowest_and_highest_rate_give_different_sums(personal_loan: None) -> None:
    """Both were worked out at the average, so the answer said 11.50% and 26.00% cost the same."""
    ctx = context("5 lakh personal loan for 5 years")
    got = [await call("loan_emi_options", {"loan_type": "personal", "amount": 500_000, "years": 5, "rate_pct": r}, ctx) for r in (11.5, 26, 14)]
    low, high, unknown = (e.calc_result.summary["emi"] for e in got)
    assert low < unknown < high and "average" in str(got[2].calc_result.assumptions)


async def test_a_guessed_extra_does_not_stop_the_sum(personal_loan: None) -> None:
    ctx = context("तो पर्सनल लोन कितना मिल सकता है?", "मेरी सैलरी 60,000 है\n12,000 की EMI है\nतो पर्सनल लोन कितना मिल सकता है?")
    asked = {"loan_type": "personal", "years": 5, "monthly_income": 60_000, "existing_emis": 12_000, "wanted_loan": 1_000_000}
    done = await call("plan_loan_budget", asked, ctx)
    assert not done.error and "wanted_loan" not in done.args and done.calc_result.summary["emi"] == 12_000
    assert (await call("plan_loan_budget", {"loan_type": "personal", "monthly_income": 75_000}, context("How much can I borrow?"))).error == "input_not_given"


async def test_a_loan_rate_and_a_result_from_earlier_still_count() -> None:
    from saarthi.agent.bank_tools import customer_figures

    ctx = context("20 साल कर दूँ तो?", "50 लाख का होम लोन 9% पर 25 साल, EMI?\n20 साल कर दूँ तो?")
    ctx.told = "EMI ₹41,960, ब्याज ₹75,87,945"
    assert not (await call("calc_emi", {"principal": 5_000_000, "annual_rate_pct": 9, "months": 240}, ctx)).error
    assert not (await call("calculate", {"expression": "7587945-5796711.47", "round_to": 0, "label": "interest saved"}, ctx)).error
    assert (await call("calculate", {"expression": "7587945-1234567", "round_to": 0, "label": "x"}, ctx)).error == "untraceable_number"
    assert {20.0, 25.0} <= customer_figures(ctx)


def test_a_deposit_is_not_chosen_for_them_as_the_one_choice():
    from saarthi.rag.verify import _POLICY

    def chosen(text: str) -> bool:
        return any(re.search(p, text, re.I) for p, kind in _POLICY if kind == "personal_advice")

    assert chosen("If you want one choice, a senior-citizen cumulative FD for 30 months earns 8.10% p.a.")
    assert chosen("If you just want one FD, take the 30-month one.")
    assert not chosen("If you want one account for daily use, AU's Digital Savings Account has no minimum balance.")
    assert not chosen("AU's highest senior rate is 8.10% p.a. for 30 months; the choice is yours.")


def test_a_search_with_amounts_that_read_as_an_account_number_still_runs():
    from saarthi.agent.tools import build_tool_guard

    guard = build_tool_guard()
    r = guard.check("search_au", {"query": "savings account minimum balance charge 5000 10000"})
    assert r.ok and "5000 10000" not in r.validated_args["query"]
    assert guard.check("search_au", {"query": "My OTP is 482913 check FD"}).error_code == "pii_blocked"


@pytest.mark.parametrize(
    "said",
    [
        "I earn 60000 a month and pay 10000 EMI.\nwhat if my wife also earns 30000?",
        "meri salary 60000 hai\nwife bhi 30000 kamati hai to?",
        "I earn ₹60,000\nmy wife earns ₹30,000",
    ],
)
def test_incomes_typed_as_plain_numbers_are_both_known(said: str) -> None:
    from saarthi.assist.service import _about_them

    known = _about_them(said)
    assert (known["monthly_income"], known["co_income"]) == (60000, 30000)
    assert "monthly_income" not in _about_them("My PIN code is 302001 and I was born in 1990")
