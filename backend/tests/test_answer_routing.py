"""Routing and grounding rules found in the judging-day review: each guards a whole class of questions, not one."""

import pytest

from saarthi.agent.state import _EXCLUDE_CALC_CLARIFY
from saarthi.conversion.cards import fd_calculator_card
from saarthi.domain import Citation
from saarthi.rag import rate_overview as ro
from saarthi.rag import savings_overview as so
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.claims import check_claims
from saarthi.rag.verify import product_mismatch


def _cite(n: int, quote: str) -> Citation:
    return Citation(n=n, sentence_id=f"s{n}", url="https://www.au.bank.in/x", title="x", section="", quote=quote, highlight_url="")


@pytest.mark.parametrize(
    "quote",
    [
        "FD rates up to 7.40%* interest p.a.",  # a banner, not a tenure's rate
        "TDS Liability as per the Norms of Income tax Act,1961 will levy on FD Interest, on which 10% of the Total Interest Earned will be deducted",
        "AU Savings Account helps you grow your money with interest rates up to 7% p.a.",
    ],
)
def test_calculator_card_never_seeded_from_a_non_rate_sentence(quote: str) -> None:
    assert fd_calculator_card("What is the FD interest?", "fixed deposit interest rate", [_cite(1, quote)]) is None


def test_calculator_card_seeded_from_a_tenure_row() -> None:
    row = "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.60% | Annualized Yield: 7.82%"
    card = fd_calculator_card("What is the FD interest?", "fixed deposit interest rate", [_cite(3, row)])
    assert card and card.data["rate"] == 7.6 and card.data["tenure"] == "24 Months 1 Day to 30 Months"


@pytest.mark.parametrize(
    "q",
    [
        "How frequently does AU credit savings account interest? Is it monthly or quarterly?",
        "Can I get 8% interest on my savings?",
        "Another bank offers 8%. Can AU match that FD rate?",
    ],
)
def test_specific_rate_questions_are_answered_not_given_the_rate_list(q: str) -> None:
    assert ro.product_asked(q) is None and not so.savings_rate_asked(q)


@pytest.mark.parametrize(
    "q,stance",
    [
        ("What will be the exact FD rate six months from now?", "future"),
        ("I saw a different FD rate on another AU webpage. Which one is correct?", "conflict"),
        ("Can you guarantee that I'll receive ₹6 lakh at maturity if I put ₹5 lakh in an FD?", "guarantee"),
    ],
)
def test_stance_questions_get_the_stance_and_todays_table(q: str, stance: str) -> None:
    assert ro.product_asked(q) == "fd" and ro.stance(q) == stance and ro.calc_asked(q) is None


def test_broad_rate_questions_still_get_the_overview() -> None:
    assert ro.product_asked("What are the current FD interest rates for different tenures?") == "fd"
    assert so.savings_rate_asked("What is the interest rate on an AU savings account?")


def test_fd_or_rd_question_is_not_turned_into_savings_vs_fd() -> None:
    q = "I have ₹2 lakh. Should I put it in an FD or RD if I want to save for 2 years?"
    assert tf.savings_vs_fd_asked(q, "FD vs RD vs savings account 24 months") is None
    assert tf.fd_vs_rd_asked(q, "") is not None


@pytest.mark.parametrize("q", ["My father is 65. Does he qualify for senior citizen rates?", "Can you guarantee ₹6 lakh at maturity?"])
def test_yes_no_questions_do_not_start_an_input_collection(q: str) -> None:
    assert _EXCLUDE_CALC_CLARIFY.search(q)


def test_general_loan_words_are_not_a_loan_type() -> None:
    assert product_mismatch("What interest rates does AU charge on different types of loans?", "home loan") is None
    assert product_mismatch("I need a loan against my gold jewellery", "gold loan") is None
    assert product_mismatch("What is the boat loan rate?", "home loan") == "boat loan"


def test_bank_name_is_not_a_claim_word() -> None:
    sources = {"S1": "Tenor: 1 Month | MCLR (%): 10.60", "S2": "Tenor: 1 Year | MCLR (%): 11.90"}
    answer = "AU Small Finance Bank’s current MCLR rates are **1 Month – 10.60%** and **1 Year – 11.90%**.[S1][S2]"
    q = "What are AU Bank's current MCLR rates for 1 month and 1 year?"
    assert check_claims(answer, card=None, sources=sources, context={"S1": "MCLR", "S2": "MCLR"}, neighbours={}, question=q) == []


@pytest.mark.parametrize(
    "q,principal,target,months",
    [
        ("Can you guarantee that I'll receive ₹6 lakh at maturity if I put ₹5 lakh in an FD?", 500000, 600000, None),
        ("How long will it take to double ₹2 lakh in an FD?", 200000, 400000, None),
        ("Will ₹5 lakh in an FD for 2 years become ₹6 lakh?", 500000, 600000, 24),
        ("I need ₹10 lakh in 3 years. How much should I put in an FD now?", None, 1000000, 36),
        ("agar main 3 lakh FD mein daalu to kab 4 lakh ban jayega?", 300000, 400000, None),
    ],
)
def test_goal_questions_are_recognised_in_any_wording(q: str, principal: float | None, target: float, months: float | None) -> None:
    from saarthi.rag.goal_fastpath import GoalAsk, goal_asked

    assert goal_asked(q) == GoalAsk(principal, target, months)


@pytest.mark.parametrize(
    "q",
    [
        "What is the FD rate for 2 years?",
        "I have ₹15 lakh and want monthly income",
        "I have ₹11 lakh, savings or FD for 1 year?",
        "What will I get on ₹5 lakh FD for 2 years?",
        "I can save 5000 every month, will I reach 2 lakh?",
        "₹2 lakh FD or RD for 2 years?",
        "EMI on 50 lakh loan for 20 years",
    ],
)
def test_other_questions_are_not_goal_questions(q: str) -> None:
    from saarthi.rag.goal_fastpath import goal_asked

    assert goal_asked(q) is None


@pytest.mark.parametrize(
    "q,cat",
    [
        ("I am 66. Can my ₹4 lakh FD grow to ₹5 lakh?", "senior"),
        ("I'm 45 and have 5 lakh", "regular"),
        ("meri umar 65 saal hai", "senior"),
        ("मेरी उम्र 61 है", "senior"),
        ("I am 5 lakh short", None),
        ("I have 66 lakh", None),
    ],
)
def test_stated_age_sets_the_customer_category(q: str, cat: str | None) -> None:
    from saarthi.agent.state import extract_category

    assert extract_category(q) == cat
