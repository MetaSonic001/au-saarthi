"""A question is answered from AU's own page on it, and a request this chat cannot carry out gets the way to do it."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi.agent import catalog
from saarthi.assist.gather import Query, _way_to_change, change_asked
from saarthi.domain import AnswerStatus, Lang
from saarthi.lang import hinglish_to_english
from saarthi.rag.retriever import _HOWTO_Q
from saarthi.rag.verify import product_mismatch
from tests.test_assist import ask, gate


@pytest.mark.parametrize(
    "question",
    [
        "How do I change my address?",
        "please update my email id",
        "steps to add a nominee",
        "मेरा पता बदल दीजिए",
        "mera address badalna hai",
        "मेरा मोबाइल नंबर बदलना है",
    ],
)
def test_a_change_they_want_is_read_as_asking_how(question: str) -> None:
    assert _HOWTO_Q.search(hinglish_to_english(question) if not question.isascii() or "mera" in question else question)


@pytest.mark.parametrize("question", ["What is the FD rate for 1 year?", "Altura card annual fee", "when does the address proof expire?"])
def test_other_questions_keep_their_ranking(question: str) -> None:
    assert not _HOWTO_Q.search(question)


def test_the_new_value_is_left_out_of_the_search() -> None:
    assert _way_to_change("Please change my address to Andheri, Mumbai") == "How to update your address with AU Small Finance Bank"
    assert _way_to_change("my mobile number change") == "How to update your mobile number with AU Small Finance Bank"
    assert _way_to_change("What is the FD rate?") == ""


def test_not_knowing_is_no_address() -> None:
    assert "address" not in hinglish_to_english("मुझे पता नहीं कौन सा कार्ड लूँ")
    assert "address" not in hinglish_to_english("pata nahi kaunsa card lu")


@pytest.mark.parametrize(
    ("question", "product"),
    [
        ("can AU give a loan for his studies", "education_loan"),
        ("loan for my daughter's college", "education_loan"),
        ("I run a kirana shop and need a loan", "business_loan"),
        ("need a loan for my shop", "business_loan"),
    ],
)
def test_the_kind_of_loan_is_known_however_it_is_said(question: str, product: str) -> None:
    assert product in [p.id for p in catalog.find(question)]


def test_a_verb_is_no_kind_of_loan() -> None:
    assert product_mismatch("can AU give loan for my needs", "AU Remit sends money abroad") is None
    assert product_mismatch("can AU give a home loan", "AU Remit sends money abroad") == "home loan"


@pytest.mark.parametrize(
    ("question", "asked"),
    [
        ("Please change my address to Andheri, Mumbai", True),
        ("update my email id", True),
        ("Can I change my address online?", False),
        ("what are the charges to change my address", False),
        ("I want an FD", False),
    ],
)
def test_only_a_request_is_told_that_the_chat_cannot(question: str, asked: bool) -> None:
    assert bool(change_asked(Query(question, question, Lang.EN, ""))) is asked


async def test_a_change_gets_both_the_refusal_and_the_way(indexed: Any) -> None:
    ans, *_ = await ask(indexed, ["@NOT_FOUND"] * 3, "please change my address")
    assert ans.status == AnswerStatus.REDIRECTED and ans.cards
    alone, *_ = await ask(indexed, ["Just send your new address to 98xxxx."] * 3, "please change my address", session_id="t2")
    assert alone.status == AnswerStatus.REDIRECTED and alone.cards and "98xxxx" not in alone.text and "This is how you can do it" not in alone.text


@pytest.mark.parametrize(
    ("source", "answer", "right"),
    [
        ("Submit a request through your bank's app with an Aadhaar card.", "AU accepts a request through its app with an Aadhaar card [S1].", False),
        ("AU customers can update it through Video Banking.", "You can update it through AU's Video Banking [S1].", True),
    ],
)
def test_what_banks_do_in_general_is_not_said_of_au(source: str, answer: str, right: bool) -> None:
    g = gate(source, question="how is an address changed?", about="address")
    for v in g.ledger.sid_map.values():
        v["chunk"].url = "https://www.au.bank.in/blogs/guide-to-update-bank-account-address"
    said = g.feed(answer + "\n") + g.close()
    assert bool(said.strip()) is right


def test_an_id_written_as_words_is_not_shown() -> None:
    g = gate("AU customers can update it through Video Banking.")
    assert g.render("Use Video Banking [S1]. id: S1") == "Use Video Banking [1]."
