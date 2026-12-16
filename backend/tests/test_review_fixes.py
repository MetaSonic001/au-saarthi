"""Troubleshooting chooser, condition searches, Hinglish gloss, and the version trail on every logged answer."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from saarthi.domain import Intent
from saarthi.lang import hinglish_to_english
from saarthi.ops.config_store import default_config
from saarthi.rag.engine import AskRequest, Engine, companions
from saarthi.rag.router import route
from saarthi.storage.db import Interaction


@pytest.fixture
def cfg() -> dict:
    return default_config()


@pytest.mark.parametrize("q", ["My debit card isn't working", "debit card not working at the shop", "mera card kaam nahi kar raha", "I need help with banking"])
def test_vague_problems_get_a_chooser(cfg: dict, q: str) -> None:
    d = route(q, cfg)
    assert d.intent == Intent.INFORMATION and d.troubleshoot


@pytest.mark.parametrize("q", ["I lost my debit card", "money deducted without my permission", "How do I block my debit card?"])
def test_urgent_card_problems_still_take_the_secure_path(cfg: dict, q: str) -> None:
    assert route(q, cfg).intent == Intent.SECURE_CHANNEL


def test_every_chooser_option_routes_somewhere_useful(cfg: dict) -> None:
    for ts in cfg["troubleshoot"]:
        for o in ts["options"]:
            for lang in ("en", "hi", "hinglish"):
                assert o["label"][lang] and o["ask"][lang]
                # a choice never loops back to a chooser of its own kind
                d = route(o["ask"][lang], cfg)
                assert not (d.troubleshoot and d.troubleshoot["id"] == ts["id"]), o["ask"][lang]


async def test_chooser_answer_states_no_facts_and_shows_channels(indexed) -> None:  # type: ignore[no-untyped-def]
    a = await Engine(indexed).ask(AskRequest(question="My debit card isn't working", session_id="ts1"))
    kinds = [c.type for c in a.cards]
    assert kinds[0] == "chooser" and "channels" in kinds
    assert len(a.cards[0].data["options"]) >= 3 and not a.citations and not a.suggestion


def test_condition_searches_join_matching_questions_only(cfg: dict) -> None:
    assert companions("What is the penalty for breaking an FD early?", "FD premature withdrawal penalty", cfg)[1:]
    assert companions("FD todne par kya hota hai", "FD break", cfg)[1:]
    assert companions("What is the FD rate for 2 years?", "FD rate 2 years", cfg) == []


def test_hinglish_gloss_reads_typos_and_drops_filler() -> None:
    assert hinglish_to_english("2 saal ke liye RD ka rate ktna hai") == "2 years for RD rate how much"
    assert "open" in hinglish_to_english("FD kholne ke liye minimum kitna paisa chahiye")
    assert "months" in hinglish_to_english("6 amhine ke liye RD ka rate kiitna hai")
    assert "unauthorised" in hinglish_to_english("galat transaction hua hai to report kaise karu")


async def test_each_logged_answer_records_what_produced_it(indexed) -> None:  # type: ignore[no-untyped-def]
    a = await Engine(indexed).ask(AskRequest(question="What is the FD interest rate?", session_id="v1"))
    await indexed.drain()
    async with indexed.db.session() as s:
        it = (await s.execute(select(Interaction).where(Interaction.id == a.interaction_id))).scalar_one()
    v = it.versions or {}
    for k in ("config", "prompt", "index", "content", "answer_model", "fast_model", "embedder"):
        assert k in v, k
    assert v["index"] and v["prompt"]
