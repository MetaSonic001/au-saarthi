"""Fixes from the demo review: offers, routes, rate categories, conflicts, citation leaks, key rotation, chips."""

from __future__ import annotations

import pytest

from saarthi.domain import Intent, Lang
from saarthi.ingest.facts import Fact, find_conflicts, pages_agree
from saarthi.ops.config_store import default_config
from saarthi.providers.llm import KeyPool, api_keys
from saarthi.rag.engine import AskRequest, Engine, _renumber_card
from saarthi.rag.retriever import internal_list
from saarthi.rag.router import route
from saarthi.rag.tenure import asked_category, row_category
from saarthi.rag.verify import verify_answer


@pytest.fixture
def cfg() -> dict:
    return default_config()


@pytest.fixture
async def engine(indexed) -> Engine:  # type: ignore[no-untyped-def]
    e = Engine(indexed)
    await e.refresh_conflicts()
    return e


# ---------------------------------------------------------------- key rotation
def test_key_pool_rotates_and_rests_per_model() -> None:
    pool = KeyPool(["a", "b", "c"])
    assert [pool.pick("m")[0] for _ in range(3)] == [0, 1, 2]
    for i in range(3):
        pool.rest(i, 30, "m")
    i, wait = pool.pick("m")
    assert wait > 20 and not pool.any_free("m")
    # The provider limits each model separately: the fallback model can still use the same keys.
    assert pool.pick("fallback")[1] == 0.0 and pool.any_free("fallback")


def test_api_keys_merges_and_dedupes() -> None:
    from pydantic import SecretStr

    from saarthi.config import Settings

    s = Settings(_env_file=None, llm_api_key=SecretStr("k1"), llm_api_keys=SecretStr("k2, k1 ,k3"))
    assert api_keys(s) == ["k1", "k2", "k3"]


# ---------------------------------------------------------------- regular vs senior
def test_customer_category_detection() -> None:
    assert asked_category("What about regular customers?") == "regular"
    assert asked_category("senior citizen FD rate for 2 years") == "senior"
    assert asked_category("FD rate for 2 years") is None
    # The question's own word wins over a rewrite that carried "senior" over from the last turn.
    assert asked_category("and for regular customers?", "senior citizen FD rate regular customers 2 years") == "regular"
    assert row_category("Senior Citizen Rates Tenure: 2 years | Rate: 7.75%") == "senior"
    assert row_category("Tenure: 2 years | Rate: 7.25%") == "regular"


def test_verifier_rejects_senior_row_for_a_regular_customer() -> None:
    sources = {"S1": "Tenure: 18 months 1 day to 24 months | Rate: 7.25%", "S2": "Tenure: 18 months 1 day to 24 months | Rate: 7.75%"}
    ctx = {"S1": "FD rates General", "S2": "FD rates Senior Citizen"}
    common = dict(extra_texts=[], sources=sources, neighbours={}, question="regular customer FD rate 2 years", trusted_link=lambda u: True, context=ctx)
    bad = verify_answer("Regular customers get 7.75% [S2].", category="regular", **common)  # type: ignore[arg-type]
    assert not bad.ok and any("regular" in p for p in bad.problems)
    good = verify_answer("Regular customers get 7.25% [S1].", category="regular", **common)  # type: ignore[arg-type]
    assert good.ok, good.problems


# ---------------------------------------------------------------- conflicts
def _fact(url: str, value: str, num: float) -> Fact:
    from datetime import datetime

    return Fact("rd|interest_rate|7 months to 12 months|senior|pct", "interest_rate", value, num, "%", ["senior"], url, url[-3:], value, datetime.now())


def test_regular_and_senior_on_both_pages_is_not_a_conflict() -> None:
    facts = [
        _fact("https://a/rd", "6.35%", 6.35),
        _fact("https://a/rd", "6.85%", 6.85),
        _fact("https://b/rd.pdf", "6.35%", 6.35),
        _fact("https://b/rd.pdf", "6.85%", 6.85),
    ]
    assert find_conflicts(facts) == []
    # A real disagreement is still caught.
    facts.append(_fact("https://c/rd", "6.10%", 6.10))
    assert len(find_conflicts(facts)) == 1
    stored = [{"value": "6.35%", "url": "a"}, {"value": "6.85%", "url": "a"}, {"value": "6.35%", "url": "b"}, {"value": "6.85%", "url": "b"}]
    assert pages_agree(stored) and not pages_agree([*stored, {"value": "6.10%", "url": "c"}])


# ---------------------------------------------------------------- routes
@pytest.mark.parametrize(
    "q",
    ["My OTP is not coming, why is my FD not opening?", "FD not opening in the app", "otp nahi aa raha", "I can't log in to net banking"],
)
def test_app_problems_go_to_help_channels(cfg: dict, q: str) -> None:
    d = route(q, cfg)
    assert d.intent == Intent.SECURE_CHANNEL and d.secure_intent and d.secure_intent["id"] == "app_issue"


def test_otp_definition_is_still_an_information_question(cfg: dict) -> None:
    assert route("What is an OTP?", cfg).intent == Intent.INFORMATION


@pytest.mark.parametrize("q", ["Where is the schedule of charges?", "schedule of charges", "charges kahan milenge", "शुल्क सूची कहाँ मिलेगी?"])
def test_schedule_of_charges_is_a_topic_route(cfg: dict, q: str) -> None:
    d = route(q, cfg)
    assert d.topic and d.topic["id"] == "schedule_of_charges" and d.topic["search"]
    assert "message" not in d.topic  # routes steer the search; they never carry a written answer


def test_specific_charge_question_is_answered_from_pages(cfg: dict) -> None:
    assert route("What are the charges for cheque book on savings account?", cfg).topic is None


@pytest.mark.parametrize("q", ["16 saal ka hoon FD kholni hai", "Can my 12 year old son open an FD?", "FD for a minor"])
def test_minor_deposit_route(cfg: dict, q: str) -> None:
    d = route(q, cfg)
    assert d.topic and d.topic["id"] == "minor_deposit" and d.minor


async def test_topic_routes_through_the_engine(engine: Engine) -> None:
    a = await engine.ask(AskRequest(question="Where is the schedule of charges?", session_id="fx1"))
    assert a.actions and a.actions[0].id == "schedule_of_charges"
    m = await engine.ask(AskRequest(question="16 saal ka hoon FD kholni hai", session_id="fx2"))
    # a minor: whatever the pages say, nothing is sold; only the official channels are offered
    assert all(b.kind == "channel" for b in m.actions) and not m.suggestion and not m.journeys
    o = await engine.ask(AskRequest(question="My OTP is not coming, why is my FD not opening?", session_id="fx3"))
    assert o.status.value == "redirected" and all(b.kind == "channel" for b in o.actions)


# ---------------------------------------------------------------- display
def test_citation_ids_never_leak_into_card_cells() -> None:
    card = {
        "type": "comparison",
        "columns": ["", "Regular [S4]"],
        "rows": [{"label": "Rate", "cells": [{"text": "7.25% [S4]", "cite": ""}, {"text": "7.75% 【S138】", "cite": "S138"}]}],
    }
    data = _renumber_card(card, {"S4": 1, "S138": 2})
    assert data["columns"][1] == "Regular"
    cells = data["rows"][0]["cells"]
    assert cells[0] == {"text": "7.25%", "cite": 1} and cells[1] == {"text": "7.75%", "cite": 2}


def test_spreadsheets_and_internal_lists_are_not_shown() -> None:
    assert internal_list("https://www.au.bank.in/-/media/List-of-recovery-agents.xlsx")
    assert internal_list("https://www.au.bank.in/x", "List of Recovery Agents")
    assert not internal_list("https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates")


async def test_default_chips_follow_the_reply_language(engine: Engine, cfg: dict) -> None:
    hi = engine._default_prompts(cfg, None, Lang.HI)
    assert hi and all(any("ऀ" <= ch <= "ॿ" for ch in p) for p in hi)
    hl = engine._default_prompts(cfg, None, Lang.HINGLISH)
    assert hl and hl != engine._default_prompts(cfg, None, Lang.EN)


async def test_related_idea_is_shown_once_per_chat(engine: Engine) -> None:
    seen = []
    for q in ["What is a recurring deposit?", "How does a recurring deposit work?", "Tell me about recurring deposits"]:
        a = await engine.ask(AskRequest(question=q, session_id="once1"))
        offers = int(bool(a.suggestion)) + len(a.journeys) + int(any(b.kind != "channel" for b in a.actions))
        assert offers <= 1 or (a.suggestion is None and not a.journeys)
        if a.suggestion and a.suggestion.action:
            seen.append(a.suggestion.action.id)
    assert len(seen) == len(set(seen))


def test_combined_regular_and_senior_row_fits_either_customer() -> None:
    rd = "For Resident Individuals: 7 Months to 12 Months | ROI p.a.: 6.35% | Senior Citizen ROI p.a.*: 6.85%"
    assert row_category(f"Recurring Deposits {rd}", rd) is None
    sources = {"S1": "Tenure: 7 months to 12 months | ROI p.a.: 6.35% | Senior Citizen ROI p.a.: 6.85%"}
    v = verify_answer(
        "Regular customers get 6.35% [S1].",
        extra_texts=[],
        sources=sources,
        neighbours={},
        question="regular RD rate 12 months",
        trusted_link=lambda u: True,
        category="regular",
    )
    assert v.ok, v.problems


def test_special_slab_tables_only_when_asked() -> None:
    from saarthi.rag.tenure import special_slab

    head = "1.b) Non-callable rates for Domestic/NRE/NRO Retail Fixed Deposits of INR >= 1 Crore 1 Thousand to < 3 Crores"
    assert special_slab(head, "regular FD rate 2 years")
    assert not special_slab(head, "non-callable FD rate above 1 crore")
    assert not special_slab("1.a) Retail Fixed Deposit Interest Rates (for amounts less than INR 3 Crore)", "FD rate 2 years")
    assert not special_slab("Applicable Interest Rates on Fixed Deposits less than INR 3 Crores w.e.f. 16th December, 2026", "FD rate 2 years")
    assert special_slab("Fixed Deposit Interest Rate for amount greater than or equal to ₹3 Crores", "FD rate 2 years")
    assert special_slab("Domestic & NRE**/NRO Non-Financial FD Rate for amount INR 3 Crore and Above with Premature Withdrawal", "FD rate 2 years")


def test_answer_style_words_are_not_searched() -> None:
    from saarthi.rag.engine import _STYLE

    assert _STYLE.sub(" ", "What is MCLR in simple words?").strip(" ?") == "What is MCLR"
    assert _STYLE.sub(" ", "MCLR kya hai aasan bhasha mein").strip() == "MCLR kya hai"
    assert _STYLE.sub(" ", "simple interest on FD") == "simple interest on FD"


def test_normal_fd_is_a_product_not_the_regular_customer_rate() -> None:
    from saarthi.rag.tenure import asked_category

    assert asked_category("green FD aur normal FD mein kya farak hai") is None
    assert asked_category("regular savings account minimum balance") is None
    assert asked_category("aur regular customer ke liye?") == "regular"
    assert asked_category("general public FD rate") == "regular"
