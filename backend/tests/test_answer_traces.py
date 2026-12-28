"""Speed and accuracy of each answer: what is recorded, who can read it, and the checks that need no rewrite."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from saarthi.api.app import create_app
from saarthi.factsheets import store
from saarthi.ops import calls
from saarthi.rag.claims import subject
from saarthi.rag.verify import few_citations, source_numbers, verify_answer
from saarthi.storage.db import RequestTrace

ADMIN = {"x-admin-key": "test-admin-key"}


@pytest.fixture
async def client(indexed):  # type: ignore[no-untyped-def]
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _ask(c: httpx.AsyncClient, **more: Any) -> str:
    r = await c.post("/v1/chat", json={"question": "Is PAN mandatory to book FD? My number is 9876543210", "session_id": "s", **more})
    return r.json()["interaction_id"]


async def test_customers_keep_times_only_and_a_test_session_keeps_the_details(client, indexed) -> None:  # type: ignore[no-untyped-def]
    """A customer's question keeps times and counts, never prompts; a session started in the console keeps both."""
    code = (await client.post("/v1/admin/traces/sessions", headers=ADMIN)).json()["code"]
    plain, made_up, tested = await _ask(client), await _ask(client, test_session="notacode"), await _ask(client, test_session=code)
    for tid in (plain, made_up):
        d = (await client.get(f"/v1/admin/traces/{tid}", headers=ADMIN)).json()
        assert d["detail"] is None and d["test"] == "" and d["total_ms"] > 0 and d["steps"]
    d = (await client.get(f"/v1/admin/traces/{tested}", headers=ADMIN)).json()
    assert {s["stage"] for s in d["detail"]} >= {"route", "retrieve"} and "9876543210" not in str(d)
    customers = (await client.get("/v1/admin/traces", headers=ADMIN)).json()
    tests = (await client.get(f"/v1/admin/traces?test={code}", headers=ADMIN)).json()
    assert {r["id"] for r in customers["items"]} == {plain, made_up} and [r["id"] for r in tests["items"]] == [tested]
    # an ended session records no more, and details are not served past their days
    await client.post(f"/v1/admin/traces/sessions/{code}/end", headers=ADMIN)
    late = await _ask(client, test_session=code)
    assert (await client.get(f"/v1/admin/traces/{late}", headers=ADMIN)).json()["detail"] is None
    async with indexed.db.session() as s:
        await s.execute(update(RequestTrace).where(RequestTrace.id == tested).values(at=datetime.now(UTC) - timedelta(days=4)))
        await s.commit()
    assert (await client.get(f"/v1/admin/traces/{tested}", headers=ADMIN)).json()["detail"] is None


async def test_traces_need_an_administrator(client) -> None:  # type: ignore[no-untyped-def]
    """Neither the list, one answer nor starting a session is open to the public."""
    got = [await client.get("/v1/admin/traces"), await client.get("/v1/admin/traces/x"), await client.post("/v1/admin/traces/sessions")]
    assert {r.status_code for r in got} <= {401, 403}


def test_the_budget_stops_calls_not_the_answer() -> None:
    """After the last allowed model call no other is started; outside a question there is no limit."""
    assert calls.allows(5, 60)
    with calls.budget(2, 20):
        assert calls.allows(2, 5) and not calls.allows(3, 5) and not calls.allows(1, 60)


def test_too_many_citations_are_trimmed_not_rewritten() -> None:
    """The sources that carry the sentence stay, the figure's own source first."""
    sources = {f"S{i}": f"Something else {i}" for i in range(1, 11)} | {"S9": "Forex markup is 3.49%"}
    out = few_citations("The forex markup is 3.49%." + "".join(f"[S{i}]" for i in range(1, 11)) + " Points last two years.[S1]", sources)
    assert "[S9]" in out and "[S2]" not in out and out.endswith("Points last two years.[S1]")
    # ids after the full stop belong to the sentence before: two short lists are not one long one
    two = "No joining fee is charged.[S1][S2][S3][S4][S5] The markup is 3.49%.[S9][S6][S7][S8]"
    assert not any(
        "cites" in p and "few" in p
        for p in verify_answer(two, extra_texts=[], sources=sources, neighbours={}, question="fee", trusted_link=lambda u: True).problems
    )


def test_zero_markup_and_a_cards_markup_are_read_right() -> None:
    """ "Zero forex mark-up" states 0%, and a card's forex markup is not about the forex card."""
    assert 0.0 in source_numbers("Zero forex mark-up charges on spends outside India")
    assert subject("Travel+ Pack Features: Zero Forex Markup | 0% on eligible transactions") != "forex card"
    assert subject("Forex card: load up to USD 250,000") == "forex card"


def test_named_products_are_found_by_their_full_name() -> None:
    """ "Altura Plus" is not also "Altura", and a question about one point gets the facts on that point."""
    sheets = store.parse(store.load_raw(None))
    named = [s.name for s in store.mentioned(sheets, "Compare AU Vetta and Altura Plus credit cards")]
    assert sorted(named) == ["Altura Plus Credit Card", "Vetta Credit Card"]
    assert store.mentioned(sheets, "what is a credit card") == []
    vetta = next(s for s in sheets if s.name == "Vetta Credit Card")
    facts = [(f, None, None) for f in vetta.facts]
    assert {f.attribute for f, *_ in store.about(facts, "forex markup on Vetta")} == {"forex_markup"}  # type: ignore[arg-type]
    assert len(store.about(facts, "benefits of Vetta")) == len(facts)  # type: ignore[arg-type]


