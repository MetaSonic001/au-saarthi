"""Named products, products that are not AU's own, and the agent's shape of answer: failures found by asking about every product."""

from __future__ import annotations

import re
import time
from types import SimpleNamespace

import pytest

from saarthi.agent.bank_tools import stems
from saarthi.domain import Chunk, Lang
from saarthi.ingest.coverage import page_state
from saarthi.rag import named_pages, third_party
from saarthi.rag.claims import check_claims
from saarthi.rag.retriever import _COMPANY_CARD, _COMPANY_Q
from saarthi.rag.verify import product_mismatch


def _claims(answer: str, source: str, context: str, question: str) -> list[str]:
    return check_claims(answer, card=None, sources={"S1": source}, context={"S1": context}, neighbours={}, question=question)


def test_plus_in_a_card_name_matches_its_page():
    ctx = "Apply for Zenith⁺ Plus Metal Credit Card Fees https://www.au.bank.in/premium-banking/credit-cards/zenith-plus-credit-card"
    q = "What is the annual fee of the AU Zenith+ credit card?"
    assert not _claims("The AU Zenith+ credit card's annual fee is ₹4,999. [S1]", "Annual fee: ₹4,999 + applicable taxes", ctx, q)
    # the plain Zenith card's page is still not a source for Zenith+
    other = "AU Zenith Credit Card Fees https://www.au.bank.in/personal-banking/credit-cards/zenith-credit-card"
    assert _claims("The AU Zenith+ credit card's annual fee is ₹7,999. [S1]", "Annual fee: ₹7,999 + applicable taxes", other, q)


def test_saying_a_detail_is_missing_is_no_claim_about_that_product():
    q = "Compare AU Lite and AU Shakti accounts"
    ctx = "Open AU Shakti Savings Account https://www.au.bank.in/personal-banking/savings-account/au-shakti"
    src = "Get monthly interest credit on your savings"
    assert not _claims("AU Shakti credits interest monthly, while I couldn't verify AU Lite's features. [S1]", src, ctx, q)
    assert _claims("AU Shakti credits interest monthly and AU Lite pays interest monthly too. [S1]", src, ctx, q)


def test_plus_is_a_word_of_the_product_name():
    assert stems("Zenith+") == stems("zenith plus")
    assert not stems("Zenith+") <= stems("zenith-credit-card")


def test_a_vehicle_table_does_not_answer_a_boat_loan():
    assert product_mismatch("boat loan interest rate", "Schedule of charges for Wheels Product (Vehicle Loans)") == "boat loan"


def test_company_card_terms_are_kept_apart_from_personal_cards():
    assert _COMPANY_CARD.search("https://www.au.bank.in/pdf/commercial-credit-cards/commercial-document_tnc.pdf")
    assert not _COMPANY_CARD.search("https://www.au.bank.in/pdf/credit-card/Schedule-of-Charges-CC.pdf")
    assert _COMPANY_Q.search("corporate credit card interest rate") and not _COMPANY_Q.search("credit card interest on minimum due")


class _Reader:
    async def chunks(self, url: str) -> list[Chunk]:
        texts = {"Fees": "Joining/Annual Membership Fee: Rs. 4,999", "Dining": "Taj membership", "Golf": "Golf rounds"}
        return [Chunk(id=f"{url}#{k}", page_id=url, url=url, title="t", section=k, text=v, sentences=[]) for k, v in texts.items()]


async def test_a_named_card_is_answered_from_its_own_page():
    base = "https://www.au.bank.in/personal-banking/credit-cards/"
    rows = [(base + s, "") for s in ("zenith-credit-card", "zenith-plus-credit-card", "altura-credit-card", "altura-plus-credit-card")]
    rt = SimpleNamespace(_named_pages=(time.monotonic(), rows))
    got = await named_pages.own_passages(rt, _Reader(), "AU Zenith+ Credit Card annual fee", per_product=1)
    assert [c.id for c in got] == [base + "zenith-plus-credit-card#Fees"]
    both = await named_pages.own_passages(rt, _Reader(), "difference between AU Altura and AU Zenith credit cards", per_product=1)
    assert list(dict.fromkeys(c.url for c in both)) == [base + "altura-credit-card", base + "zenith-credit-card"]
    assert not await named_pages.own_passages(rt, _Reader(), "FD rate for 2 years")


@pytest.mark.parametrize(
    ("status", "error", "chunks", "state"),
    [
        ("ok", None, 4, "ready"),
        ("quarantined", None, 37, "ready"),  # one passage withheld, the other 37 in use
        ("quarantined", None, 0, "problem"),
        ("error", "fetch disabled", 0, "waiting"),
        ("error", "empty or 404 page", 0, "problem"),
        ("ok", None, 0, "problem"),
    ],
)
def test_the_console_says_what_is_true_of_a_page(status, error, chunks, state):
    got, why = page_state("https://www.au.bank.in/x.pdf", status, error, chunks, False)
    assert got == state
    assert why or (status == "ok" and chunks)


def test_scripts_are_checked_on_each_load(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from saarthi.api.app import FreshStatic

    (tmp_path / "admin.js").write_text("1")
    app = FastAPI()
    app.mount("/static", FreshStatic(directory=tmp_path))
    with TestClient(app) as c:
        first = c.get("/static/admin.js")
        assert first.headers["cache-control"] == "no-cache"
        assert c.get("/static/admin.js", headers={"if-none-match": first.headers["etag"]}).status_code == 304


@pytest.mark.parametrize(
    ("about", "said"),
    [
        ("health insurance plans offered by AU", "partner insurance companies"),
        ("start SIP mutual fund investment", "not bank deposits"),
        ("open demat account", "not bank deposits"),
        ("is my fixed deposit covered by DICGC insurance", ""),
        ("credit card insurance benefit", ""),
        ("home loan interest rate", ""),
    ],
)
def test_products_that_are_not_aus_own_are_named_as_such(about, said):
    line = third_party.notice(about, Lang.EN)
    assert (said in line) if said else line == ""
    assert bool(third_party.notice(about, Lang.HI)) == bool(said)


def test_a_question_back_needs_no_source_only_when_a_tool_found_the_detail_missing():
    from saarthi.agent.ledger import EvidenceLedger
    from saarthi.agent.loop import _asks_for_detail

    ask = "AU doesn't publish an education-loan rate. What rate were you quoted for ₹12 lakh?"
    ledger = EvidenceLedger()
    assert not _asks_for_detail(ask, ledger)
    ledger.add_tool("loan_emi_options", {}, "no rate", error="rate_not_published")
    assert _asks_for_detail(ask, ledger)
    assert not _asks_for_detail("AU's education loan is available for study abroad.", ledger)
    assert not _asks_for_detail("Your rate is 11%. Shall I go on?", ledger)


def test_a_json_object_after_the_prose_never_reaches_the_customer():
    from saarthi.agent.loop import _JSON_OBJ_TAIL

    text = 'Tell me your EMIs to narrow the estimate. {"followups":["What would the EMI be?","What rate applies?"]}'
    m = _JSON_OBJ_TAIL.search(text)
    assert m and text[: m.start()] == "Tell me your EMIs to narrow the estimate."
    assert not _JSON_OBJ_TAIL.search("AU pays 7.25% p.a. [S1]")


def test_a_comparisons_opening_line_may_rest_on_the_rows_below_it():
    from saarthi.rag.claims import check_claims

    sources = {"S1": "Smart Saver: average monthly balance ₹1,000.", "S2": "No minimum balance.", "S3": "Balance ₹10,000."}
    context = {"S1": "AU Smart Saver", "S2": "AU Shakti Savings Account", "S3": "AU Lite Account"}
    kw = {"card": None, "sources": sources, "context": context, "neighbours": {}, "question": "compare AU Lite and AU Shakti"}
    opening = "AU Shakti needs no minimum balance, and AU Lite does. [S1]\n"
    assert check_claims(opening, **kw)  # nothing in the answer comes from either product's page
    assert not [p for p in check_claims(opening + "- AU Shakti: no minimum balance. [S2]\n- AU Lite: ₹10,000. [S3]", **kw) if "never mentions" in p]


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("Pick a **29-month cumulative FD** for your ₹5 lakh", True),
        ("I’d choose a **27-month cumulative FD** for your mother", True),
        ("Choose the FD amount and tenure in the app", False),
        ("The highest rate is 7.60% for 24 months 1 day to 30 months", False),
    ],
)
def test_the_choice_stays_the_customers(text, refused):
    from saarthi.rag.verify import _POLICY

    assert any(label == "personal_advice" and re.search(p, text.lower(), re.I) for p, label in _POLICY) is refused
