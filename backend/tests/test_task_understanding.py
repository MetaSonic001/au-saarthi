"""What a question asks for must survive its wording: the tools it gets, whose rate is used, which product is meant, what
only the customer said. Each case is a wording other than the one the fault was first seen with."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi import privacy
from saarthi.agent import router
from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext, agent_tool_schemas, build_tool_guard, execute_agent_tool
from saarthi.assist import service
from saarthi.assist.gate import name_words, named_in
from saarthi.assist.gather import _only_changed
from saarthi.assist.service import Assistant, _result_in_words
from saarthi.assist.situation import Payment, Risk, Situation, handle
from saarthi.calculators.deposits import calc_fd, fd_by_year
from saarthi.calculators.planning import gold_loan_value, plan_purchase
from saarthi.domain import Answer, AnswerStatus, Intent, Lang
from saarthi.factsheets.store import load_raw, parse
from saarthi.lang import correct_spelling, hinglish_to_english, names_in_latin
from saarthi.ops.config_store import default_config
from saarthi.rag import goal_fastpath as goals
from saarthi.rag.goal_fastpath import rd_goal_asked
from tests.test_assist import ask, gate

SHEETS = parse(load_raw(None))


# ---------------------------------------------------------------- a word beside "FD" never takes the deposit tools away
def test_every_question_gets_the_same_tools() -> None:
    """What a question is about is the model's to decide; an unchanging list is also served from the prompt cache."""
    names = [s["function"]["name"] for s in agent_tool_schemas(list(router.TOOLS))]
    assert names == list(router.TOOLS) and len(set(names)) == len(names)
    every = {s["function"]["name"] for s in agent_tool_schemas()}
    assert every - set(names) == {"calc_loan_eligibility"}  # plan_loan_budget answers the same question from what the customer said


async def test_the_fd_calculator_is_there_without_the_word_fd(indexed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    offered: list[list[str]] = []

    def schemas(names: list[str]) -> Any:
        offered.append(names)
        return agent_tool_schemas(names)

    monkeypatch.setattr(service, "agent_tool_schemas", schemas)
    await ask(indexed, ["Which one do you mean?"], "First-year interest on ₹12 lakh for 2 years, and TDS")
    assert offered and all("calc_fd" in names for names in offered)


async def test_a_question_with_an_amount_goes_to_the_model_and_a_bare_one_gets_choices(indexed: Any) -> None:
    ans, *_ = await ask(indexed, ["जमा पर या लोन पर?"], "5 लाख पर 3 साल का ब्याज कितना?")
    assert ans.text == "जमा पर या लोन पर?"
    bare, *_ = await ask(indexed, [], "interest rate?", session_id="t2")
    assert any(c.type == "chooser" for c in bare.cards)


def test_what_the_answer_took_the_question_to_be_is_no_other_subject() -> None:
    rule = "For fixed deposits, TDS applies when interest exceeds ₹50,000 in a financial year, ₹1,00,000 for senior citizens"
    g = gate(rule, question="First-year interest on ₹12 lakh for 2 years, and TDS", about="interest and TDS")
    out = (
        g.feed("A fixed deposit has TDS when interest exceeds ₹50,000 in a financial year [S1]. For senior citizens the limit is ₹1,00,000 [S1].\n") + g.close()
    )
    assert "50,000" in out and "1,00,000" in out


# ---------------------------------------------------------------- real words stay as they are
@pytest.mark.parametrize(
    "text",
    [
        "my wife earns 30,000",
        "why did my payment fail",
        "breaking the deposit",
        "change my address",
        "lock my card",
        "the lowest fee",
        "mature the deposit",
        "read the terms",
        "home loan repayment",
        "I have a kirana shop",
    ],
)
def test_a_real_word_is_never_corrected_into_another(text: str) -> None:
    assert correct_spelling(text) == text
    assert "years" not in hinglish_to_english(text) and "prepayment" not in hinglish_to_english(text)


@pytest.mark.parametrize(
    ("typed", "meant"),
    [("fixd deposit intrest", "fixed deposit interest"), ("savngs acount", "savings account"), ("eligibilty", "eligibility"), ("aadhar", "aadhaar")],
)
def test_a_misspelt_banking_word_is_still_corrected(typed: str, meant: str) -> None:
    assert correct_spelling(typed) == meant


# ---------------------------------------------------------------- a product name is the same product in Hindi letters
@pytest.mark.parametrize(
    ("hindi", "product"),
    [
        ("अल्टुरा कार्ड की फीस", "Altura Credit Card"),
        ("ऑल्टुरा कार्ड", "Altura Credit Card"),
        ("आल्टूरा प्लस कार्ड", "Altura Plus Credit Card"),
        ("ज़ेनिथ कार्ड", "AU Zenith Credit Card"),
        ("जेनिथ प्लस", "Zenith⁺ Metal Credit Card"),
        ("वेट्टा कार्ड", "Vetta Credit Card"),
        ("लिट कार्ड", "LIT Credit Card"),
        ("इक्सिगो कार्ड", "ixigo AU Credit Card"),
        ("तेजस कार्ड", "Tejas Credit Card"),
        ("एक्साइट अल्ट्रा", "XCITE Ultra Credit Card"),
    ],
)
def test_product_names_in_hindi_letters(hindi: str, product: str) -> None:
    assert [s.name for s in named_in(SHEETS, hindi)] == [product]


@pytest.mark.parametrize("text", ["मैं यह कर सकती हूँ", "मुझे जानना है", "मेरा विचार है", "रमेश का खाता", "अगले महीने", "वित्त मंत्रालय", "लोटा"])
def test_ordinary_hindi_words_are_no_product(text: str) -> None:
    assert names_in_latin(text, name_words(SHEETS)) == text


# ---------------------------------------------------------------- only the sum changed
@pytest.mark.parametrize(
    ("question", "lang"),
    [
        ("and what if I put 20 lakh?", Lang.EN),
        ("what if I invest 20 lakh instead?", Lang.EN),
        ("make it 5 lakh for 3 years", Lang.EN),
        ("aur 25 lakh daalun to?", Lang.HINGLISH),
        ("अगर 20 लाख डालूँ तो?", Lang.HI),
    ],
)
def test_a_changed_sum_is_the_same_question(question: str, lang: Lang) -> None:
    assert _only_changed(question, lang)


@pytest.mark.parametrize(
    "question", ["what about a 20 lakh home loan?", "what if I keep 20 lakh in savings?", "is 20 lakh insured?", "what if I withdraw 20 lakh?"]
)
def test_another_product_or_question_is_not(question: str) -> None:
    assert not _only_changed(question, Lang.EN)


# ---------------------------------------------------------------- whose rate it is
async def _tool(indexed: Any, name: str, args: dict[str, Any], question: str) -> tuple[Any, EvidenceLedger]:
    engine, ledger = Assistant(indexed), EvidenceLedger()
    ctx = ToolContext(reader=engine.pages, retriever=engine.retriever, cfg=default_config(), ledger=ledger, question=question, customer_text=question)
    return await execute_agent_tool(name, args, ctx, build_tool_guard()), ledger


async def test_a_rate_the_customer_names_is_worked_out_beside_aus_own(indexed: Any) -> None:
    ev, ledger = await _tool(
        indexed, "calc_fd", {"principal": 500_000, "months": 12, "rate_pct": 12}, "AU's FD rate is 12%. What does ₹5 lakh become in 1 year?"
    )
    own = ledger.tools[ev.data["au_tid"]]
    assert ev.data["customer_rate"] == 12 and ev.data["au_rate"] != 12 and "NOT AU'S RATE" in ev.summary
    assert own.calc_result.summary["maturity"] < ev.calc_result.summary["maturity"]


async def test_a_monthly_payout_needs_no_rate_from_the_model(indexed: Any) -> None:
    ev, _ = await _tool(indexed, "calc_fd_payout", {"principal": 2_000_000, "months": 24}, "monthly income on ₹20 lakh")
    assert not ev.error and ev.calc_result.summary["periodic_payout"] > 0


async def test_a_payout_at_a_claimed_rate_is_refused(indexed: Any) -> None:
    args = {"principal": 1_000_000, "months": 24, "quarterly_rate_pct": 12}
    ev, _ = await _tool(indexed, "calc_fd_payout", args, "AU pays 12%, what monthly income on ₹10 lakh?")
    assert ev.error == "rate_not_grounded"


async def test_early_closure_without_the_booked_time_is_an_estimate(indexed: Any) -> None:
    ev, _ = await _tool(indexed, "calc_premature_withdrawal", {"principal": 300_000, "elapsed_months": 8}, "close my ₹3 lakh FD after 8 months")
    assert not ev.error and "estimate" in ev.summary and 300_000 < ev.calc_result.summary["payout"] < ev.calc_result.summary["payout_without_penalty"]


def _claim(url: str, claim: str) -> str:
    g = gate("₹5 lakh FD at 7.75% for 2 years ≈ ₹5,83,900 at maturity.", question="interest on a 2-year FD")
    for v in g.ledger.sid_map.values():
        v["chunk"].url = url
    return " ".join(g.problems(claim))


def test_an_example_in_an_article_is_not_aus_rate() -> None:
    assert "example in an article" in _claim("https://www.au.bank.in/blogs/fd-and-rd", "The rate for a 2-year FD is 7.75% a year. [S1]")
    assert "example in an article" not in _claim("https://www.au.bank.in/interest-rates/fd", "The rate for a 2-year FD is 7.75% a year. [S1]")


def test_a_field_name_of_ours_never_reaches_the_customer() -> None:
    g = gate("The OTP was wrong.", question="why did it fail")
    assert g.feed("Mark it as unexpected_code because the OTP was wrong. [S1]\n") == "" and "internal name" in g.held[0].problems[-1]


# ---------------------------------------------------------------- sums
def test_first_year_interest_is_the_first_years_not_an_average() -> None:
    res = calc_fd(1_200_000, 7.25, 24)
    assert res.summary["fy_interest_estimate"] == fd_by_year(1_200_000, 7.25, 2)[0]["interest"] == pytest.approx(89_394.02)
    assert res.tax_and_safety["estimated_tds"] == pytest.approx(8_939.40)


@pytest.mark.parametrize(
    ("question", "goal"),
    [
        ("हर महीने 5000 रुपये जमा करना है, 5 साल में कितना होगा?", None),
        ("मैं हर महीने ₹5,000 जमा करूँ तो 5 साल में कितना मिलेगा?", None),
        ("har mahine 3000 rupaye jama karu to 3 saal mein kitna", None),
        ("5 साल में 5 लाख चाहिए, हर महीने कितना जमा करूँ?", (500_000, 60)),
        ("5 lakh chahiye 5 saal mein, har mahine kitna jama karu?", (500_000, 60)),
        ("I want ₹5 lakh in 5 years, how much should I save every month?", (500_000, 60)),
    ],
)
def test_what_is_paid_in_every_month_is_no_goal(question: str, goal: tuple[float, float] | None) -> None:
    assert rd_goal_asked(question) == goal


def test_a_case_in_two_pieces_is_read_whole() -> None:
    s = Situation.read('@CASE {"payment":"failed","debited":"yes"} ({"also_asks":"yes"})')
    assert s and (s.payment, s.debited, s.also_asks) == ("failed", "yes", "yes")
    assert Situation.read("@CASE nothing") is None


def test_how_much_income_is_missing_is_worked_out_by_code() -> None:
    res = plan_purchase("home", 4_000_000, 12.83, own_funds=800_000, years=20, monthly_income=90_000)
    assert res.summary["income_short_by"] == pytest.approx(res.summary["income_needed"] - 90_000)
    assert "income_short_by" not in plan_purchase("home", 4_000_000, 12.83, own_funds=800_000, years=20, monthly_income=200_000).summary


def test_gold_is_worked_out_both_ways() -> None:
    need = gold_loan_value(None, 10_000, 75, wanted_loan=200_000)
    assert need.summary["grams"] == 26.7 and need.summary["loan"] >= 200_000
    assert gold_loan_value(40, 10_000, 75).summary["loan"] == 300_000
    assert "26.7 grams" in _result_in_words(need, Lang.EN)


# ---------------------------------------------------------------- only what the customer said
@pytest.mark.parametrize("lang", ["en", "hi", "hinglish"])
def test_a_secret_typed_beside_a_failed_payment_is_no_scam(lang: str) -> None:
    s = Situation(payment="failed", asked_for_details="yes", unexpected_code="yes").with_own_secret()
    done = handle(s, lang, {}, lambda _: "")
    assert done and done.labels == [Payment.FAILED] and not done.secure


def test_someone_who_asked_for_it_still_is() -> None:
    assert Risk.SCAM in Situation(payment="failed", asked_for_details="yes", contact="call").with_own_secret().risks
    assert Risk.SCAM in Situation(asked_for_details="yes").with_own_secret().risks
    assert Risk.UNAUTHORISED in Situation(payment="failed", authorised="no").with_own_secret().risks


def test_money_is_said_to_have_left_only_when_they_said_so() -> None:
    unsaid, said = (handle(Situation(payment="failed", debited=d), "en", {}, lambda _: "") for d in ("unknown", "yes"))
    assert unsaid and "Your money was taken" not in unsaid.text and "If no money left" in unsaid.text
    assert said and "Your money was taken" in said.text


@pytest.mark.parametrize(
    ("question", "debited"),
    [
        ("मेरा पेमेंट फेल हो गया, [OTP hidden] डाला था, क्यों?", "unknown"),
        ("my payment was declined, why?", "unknown"),
        ("payment fail ho gaya, paise kat gaye", "yes"),
        ("पेमेंट फेल हुआ और पैसे कट गए", "yes"),
        ("UPI failed but ₹500 deducted", "yes"),
    ],
)
def test_the_model_cannot_add_that_money_left(question: str, debited: str) -> None:
    assert Situation(payment="failed", debited="yes").as_said(question).debited == debited
    assert (Situation(payment="failed", debited="no").as_said(question).debited == "unknown") is (debited == "unknown")


async def test_what_to_save_a_month_is_not_answered_with_a_lump_sum(indexed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []

    async def rd(_reader: Any, _cfg: Any, ask_: Any, lang: Lang, **_: Any) -> Answer:
        asked.append(ask_)
        return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text="RD", verified=True)

    monkeypatch.setattr(goals, "build_rd_goal", rd)
    ans, *_ = await ask(indexed, [], "5 साल में 5 लाख चाहिए, हर महीने कितना जमा करूँ?")
    assert ans.text == "RD" and asked == [(500_000, 60)]


@pytest.mark.parametrize(
    ("typed", "hidden"),
    [("my card 4111 1111 1111 1111 expiry 08/29 cvv 123", "08/29"), ("card 4111111111111111, 8/2029", "8/2029"), ("CVV 456 valid till 11-30", "11-30")],
)
def test_the_expiry_date_is_hidden_with_the_card(typed: str, hidden: str) -> None:
    assert hidden not in privacy.mask(typed).text


@pytest.mark.parametrize("typed", ["FD opened on 12/04/2026", "rate from 08/26", "is 5/20 a good ratio", "my card expires 08/29, how do I renew it"])
def test_other_dates_stay(typed: str) -> None:
    assert privacy.mask(typed).text == typed
