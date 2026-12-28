"""Ranked page list, "wrong page" feedback, admin-approved pins and the offline judge."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select

from saarthi.api.app import create_app
from saarthi.assist.service import Assistant
from saarthi.assistant import AskRequest
from saarthi.evals.judge import overall, run_nightly
from saarthi.providers.llm import FakeLLM
from saarthi.rag.pins import PinStore
from saarthi.storage.db import AuditLog, Interaction, PageFeedback, RankingPin

ADMIN = {"x-admin-key": "test-admin-key"}
Q = "What is the minimum balance for the senior citizen savings account?"


@pytest.fixture
async def client(indexed) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def test_answer_lists_ranked_pages_with_cited_first(indexed) -> None:  # type: ignore[no-untyped-def]
    a = await Assistant(indexed).ask(AskRequest(question=Q, session_id="p1"))
    assert a.pages, "answer should list the pages about the question"
    assert a.pages[0].cited and a.pages[0].url == a.citations[0].url
    assert [p.rank for p in a.pages] == list(range(1, len(a.pages) + 1))
    assert len({p.url for p in a.pages}) == len(a.pages)
    assert all("#saarthi=" in p.highlight_url for p in a.pages if p.sentence_id)
    assert "search_query" not in a.model_dump(mode="json")  # internal field never sent to the browser


async def test_wrong_page_flow_to_admin_pin(client: httpx.AsyncClient, indexed) -> None:  # type: ignore[no-untyped-def]
    a = (await client.post("/v1/chat", json={"question": Q, "session_id": "p2"})).json()
    iid, pages = a["interaction_id"], a["pages"]
    assert len(pages) >= 2
    other = pages[1]["url"]

    # Only pages we showed can be picked: no arbitrary URLs from the browser.
    bad = await client.post("/v1/feedback/page", json={"interaction_id": iid, "chosen_url": "https://evil.example/x"})
    assert bad.status_code == 422
    r = await client.post("/v1/feedback/page", json={"interaction_id": iid, "chosen_url": other})
    assert r.json() == {"ok": True, "queued": True}
    # Picking again updates the same suggestion instead of piling up duplicates.
    await client.post("/v1/feedback/page", json={"interaction_id": iid, "chosen_url": other})

    fixes = (await client.get("/v1/admin/fixes", headers=ADMIN)).json()
    assert len(fixes["suggestions"]) == 1
    g = fixes["suggestions"][0]
    assert g["chosen_url"] == other and g["shown_url"] == pages[0]["url"] and g["sources"] == ["user"]
    assert (await client.get("/v1/admin/fixes")).status_code == 401

    # Nothing changes ranking until an admin approves.
    assert indexed.pins.boosts(g["search_query"]) == {}
    d = await client.post(f"/v1/admin/fixes/{g['ids'][0]}", json={"decision": "approve", "note": "user is right"}, headers=ADMIN)
    pin_id = d.json()["pin_id"]
    assert pin_id
    assert other in indexed.pins.boosts(g["search_query"])

    async with indexed.db.session() as s:
        assert (await s.execute(select(PageFeedback.status))).scalars().all() == ["approved"]
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
    assert "fix.approve" in actions

    # The pinned page is boosted for the same question (pins are part of the answer-cache key).
    a2 = (await client.post("/v1/chat", json={"question": Q, "session_id": "p3"})).json()
    ranked_urls = [p["url"] for p in a2["pages"]]
    assert other in ranked_urls
    assert any(p["pinned"] for p in a2["pages"] if p["url"] == other)

    # Reversible.
    await client.post(f"/v1/admin/pins/{pin_id}/disable", headers=ADMIN)
    assert indexed.pins.boosts(g["search_query"]) == {}


async def test_pin_matching_needs_most_terms() -> None:
    store = PinStore()
    from saarthi.rag.pins import Pin

    store.pins = [Pin(1, frozenset({"senior", "citizen", "fd", "rate"}), "https://www.au.bank.in/x", 1.5)]
    assert store.boosts("senior citizen FD rate for 2 years")
    assert store.boosts("FD rate") == {}  # 2 of 4 terms is not enough


async def test_approve_rejects_short_or_unknown_pages(client: httpx.AsyncClient, indexed) -> None:  # type: ignore[no-untyped-def]
    async with indexed.db.session() as s:
        fb = PageFeedback(interaction_id="x", search_query="savings account rate", shown_url="a", chosen_url="https://www.au.bank.in/not-indexed")
        s.add(fb)
        await s.flush()
        fid = fb.id
    r = await client.post(f"/v1/admin/fixes/{fid}", json={"decision": "approve"}, headers=ADMIN)
    assert r.status_code == 422


def test_judge_score_weights_groundedness() -> None:
    assert overall({"grounded": 1, "page_relevant": 1, "complete": 1}) == 1.0
    assert overall({"grounded": 0, "page_relevant": 1, "complete": 1}) == 0.5
    assert overall({"grounded": "bad"}) == 0.0


async def test_nightly_judge_flags_low_scores(indexed) -> None:  # type: ignore[no-untyped-def]
    a = await Assistant(indexed).ask(AskRequest(question=Q, session_id="j1"))
    assert a.status == "answered"
    seen: list[str] = []

    def responder(messages, model, json_mode):  # type: ignore[no-untyped-def]
        seen.append(messages[-1]["content"])
        return json.dumps({"grounded": 1, "page_relevant": 0.2, "complete": 0.5, "better_page": 2, "reason": "rate page fits better"})

    indexed.llm = FakeLLM(responder)
    out = await run_nightly(indexed, sample=10, seed=1)
    assert out["judged"] == 1 and out["flagged"] == 1
    assert "<data>" in seen[0] and "CITED QUOTES" in seen[0]
    async with indexed.db.session() as s:
        fb = (await s.execute(select(PageFeedback))).scalar_one()
        it = (await s.execute(select(Interaction).where(Interaction.id == a.interaction_id))).scalar_one()
        pins = (await s.execute(select(RankingPin))).scalars().all()
    assert fb.source == "judge" and fb.chosen_url == a.pages[1].url and fb.status == "open"
    assert it.judged is not None
    assert pins == []  # the judge only suggests; it never pins
    # Already-judged answers are not judged again.
    assert (await run_nightly(indexed, sample=10))["judged"] == 0
