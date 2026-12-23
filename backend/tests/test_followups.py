"""A follow-up changes the plan the customer is on; it is never read as a new question by a word pattern."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi.agent import people
from saarthi.agent.bank_tools import _not_said
from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.loop import _attribute
from saarthi.agent.tools import ToolContext
from saarthi.domain import Answer, AnswerStatus, Intent, Lang
from saarthi.rag import intent
from saarthi.rag.engine import AskRequest, Engine
from saarthi.rag.tool_fastpaths import income_target_asked

PLAN = [{"tool": "plan_purchase", "inputs": {"loan_type": "home", "price": 7_500_000, "own_funds": 1_500_000, "monthly_income": 120_000}}]


@pytest.fixture
async def engine(indexed) -> Engine:  # type: ignore[no-untyped-def]
    return Engine(indexed[0] if isinstance(indexed, tuple) else indexed)


async def _follow(engine: Engine, monkeypatch: pytest.MonkeyPatch, reading: dict[str, Any], question: str) -> tuple[Answer, list[Any]]:
    seen: list[Any] = []

    async def understand(req, q, lang, history, usage, on, read=None):  # type: ignore[no-untyped-def]
        if read is not None:
            read["intent"] = intent.parse(reading, q)
        return "home loan EMI", [], "home loan", lang

    async def run_agent(*a: Any, plan: Any = None, **k: Any) -> Answer:
        seen.append(plan)
        return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=Lang.EN, text="worked out again")

    monkeypatch.setattr(engine, "_understand", understand)
    monkeypatch.setattr(engine, "_run_agent", run_agent)
    await engine.rt.cache.set("sess:x", {}, 60)
    from saarthi.rag.engine import session_key

    await engine.rt.cache.set(session_key("s-follow"), {"plan": PLAN, "turns": [{"q": "Can I buy a flat of 75 lakh?", "a": "…", "status": "answered"}]}, 600)
    return await engine.ask(AskRequest(question=question, session_id="s-follow")), seen


async def test_a_followup_goes_back_to_the_agent_with_the_plan(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    # read as an EMI question with a tenure: the EMI shortcut would have used whatever amount it could find
    reading = {"intent": "emi", "need": "calculate", "area": "loans", "is_followup": True}
    ans, seen = await _follow(engine, monkeypatch, reading, "and if I take 60,000 for 15 years?")
    assert ans.text == "worked out again" and seen == [PLAN]


async def test_a_new_question_does_not_carry_the_plan(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    reading = {"intent": "other", "need": "advise", "area": "cards", "is_followup": False}
    _, seen = await _follow(engine, monkeypatch, reading, "Which card is good for travel abroad with my family?")
    assert seen in ([], [None])


def test_two_incomes_together_are_the_customers_own_figure() -> None:
    q = "what if my wife earns 60,000 too?"
    _, facts = people.read({"person": "self", "facts": {"co_income": 60000}}, q)
    sess: dict[str, Any] = {"people": {"self": {"monthly_income": 120000.0}}, "person": "self"}
    people.update(sess, "self", facts)
    mine = people.current(sess)
    assert mine == {"monthly_income": 120000.0, "co_income": 60000.0}
    ctx = ToolContext(reader=None, retriever=None, cfg={}, ledger=EvidenceLedger(), question=q, customer=mine, plan=PLAN)  # type: ignore[arg-type]
    assert _not_said(ctx, {"monthly_income": 180_000, "price": 7_500_000}) is None  # the sum, and the plan's own input
    assert _not_said(ctx, {"monthly_income": 250_000}) == "monthly_income"  # still nothing invented


def test_a_tools_figure_gets_its_source_and_an_invented_one_does_not() -> None:
    led = EvidenceLedger()
    led.add_tool("loan_emi_options", {"amount": 1_000_000}, "EMI ₹24,022 at 15.44% p.a.", verified_numbers={24022.0, 15.44})
    assert _attribute("EMI is ₹24,022.", led, "") == "EMI is ₹24,022.[T1]"
    assert _attribute("EMI is ₹24,999.", led, "") == "EMI is ₹24,999."


def test_an_income_wanted_from_a_deposit_is_read_in_hindi_too() -> None:
    q = "मुझे हर महीने 25,000 की आमदनी चाहिए, FD में कितना रखना होगा?"
    assert income_target_asked(q, planned=True) == (25_000.0, "month")
