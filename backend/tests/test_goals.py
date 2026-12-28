"""Savings goals: which questions are one, and what is answered from AU's table."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from saarthi.conversion.products import leave_out_refused
from saarthi.rag.goal_fastpath import GoalAsk, goal_asked, rd_goal_asked
from saarthi.rag.intent import plain_ask
from saarthi.rag.tool_fastpaths import savings_vs_fd_asked

CFG = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))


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

    assert goal_asked(q) is None


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("I want 2 lakh in 2 years through an RD. How much should I save every month?", (200000.0, 24.0)),
        ("RD se 3 saal mein 5 lakh chahiye, har mahine kitna jama karun?", (500000.0, 36.0)),
        ("I can save 5000 every month in RD for 3 years, how much will I get?", None),
        ("What are RD rates?", None),
        ("How much should I save per month to get ₹5 lakh in 3 years?", (500000.0, 36.0)),
        ("How much SIP per month to get ₹5 lakh in 3 years?", None),
        ("How much should I pay per month to clear a ₹5 lakh loan in 3 years?", None),
        ("If I deposit ₹5,000 per month in an RD for 24 months, how much will I get?", None),
        ("I need 3 lakh in 3 years. How much should I deposit monthly in an RD?", (300000.0, 36.0)),
    ],
)
def test_rd_goal_questions(q: str, want: tuple[float, float] | None) -> None:
    assert rd_goal_asked(q) == want


@pytest.mark.parametrize(
    "q",
    [
        "I have 5 lakh, can I open an FD of 2 lakh?",
        "I have 5 lakh and want to make an FD of 2 lakh for 1 year",
        "I have 10 lakh in savings and want to make an FD of 4 lakh for 1 year",
        "My salary is 1 lakh, how much will 3 lakh in an FD earn in 2 years?",
        "mere paas 8 lakh hai, 3 lakh ki FD 2 saal ke liye karu to kitna milega?",
    ],
)
def test_two_amounts_are_not_a_goal_unless_one_becomes_the_other(q: str) -> None:
    assert goal_asked(q) is None
    assert savings_vs_fd_asked(q) is None


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("I want an FD, no credit cards please. Which tenure is best?", "I want an FD, . Which tenure is best?"),
        ("I have no credit card, can I open an FD?", "I have no credit card, can I open an FD?"),
        ("I don't want a personal loan. Is a gold loan cheaper?", "I . Is a gold loan cheaper?"),
        ("I don't want a credit card", "I don't want a credit card"),  # nothing else is named: that is the question
        ("Is there no annual fee on the LIT credit card?", "Is there no annual fee on the LIT credit card?"),
    ],
)
def test_a_product_they_refuse_is_not_what_they_ask_about(said: str, kept: str) -> None:
    assert leave_out_refused(CFG, said) == kept


@pytest.mark.parametrize(
    "q",
    [
        "I have 5 lakh and want to make an FD of 2 lakh for 1 year",
        "I have 10 lakh in savings and want to make an FD of 4 lakh for 1 year",
        "My salary is 1 lakh, how much will 3 lakh in an FD earn in 2 years?",
    ],
)
def test_with_two_amounts_the_table_alone_does_not_answer(q: str) -> None:
    """Which amount goes into the deposit is for the model to read, not for a pattern to guess."""
    assert not plain_ask(q)
