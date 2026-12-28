"""One question asked = one run, however often the request arrives (api/once.py)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from saarthi.api import once as once_mod
from saarthi.api.app import create_app
from saarthi.api.once import Once
from saarthi.providers.cache import MemoryCache


async def _last(events: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    async for ev in events:
        out = ev
    return out


@pytest.fixture
async def slow_app(indexed):  # type: ignore[no-untyped-def]
    """The real API, with an engine that counts its runs and takes a moment."""
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        real, runs = app.state.engine.ask, []

        async def ask(req, emit=None):  # type: ignore[no-untyped-def]
            runs.append(req.question)
            await asyncio.sleep(0.2)
            return await real(req, emit)

        app.state.engine.ask = ask
        yield c, runs


async def test_repeats_of_one_question_share_one_run(slow_app) -> None:  # type: ignore[no-untyped-def]
    c, runs = slow_app
    body = {"question": "Is PAN mandatory to book FD?", "session_id": "dup", "request_id": "r1"}
    together = await asyncio.gather(c.post("/v1/chat/stream", json=body), c.post("/v1/chat", json=body), c.post("/v1/chat", json=body))
    streamed = [json.loads(x[6:]) for x in together[0].text.splitlines() if x.startswith("data: ")]
    later = await c.post("/v1/chat", json=body)
    ids = {streamed[-1]["answer"]["interaction_id"], *(r.json()["interaction_id"] for r in (*together[1:], later))}
    assert len(ids) == 1 and len(runs) == 1
    await c.post("/v1/chat", json={**body, "request_id": "r2"})  # asked again on purpose
    await c.post("/v1/chat", json={**body, "request_id": ""})  # a client without ids
    await c.post("/v1/chat", json={**body, "question": "What is an FD?"})  # the id alone does not fetch another answer
    assert len(runs) == 4


async def test_failed_run_can_be_asked_again() -> None:
    once, calls = Once(MemoryCache(), 5), []

    async def work(emit: Any) -> dict[str, Any]:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("model down")
        return {"type": "answer", "answer": {}}

    assert (await _last(once.events("k", work, shared=True)))["type"] == "error"
    assert (await _last(once.events("k", work, shared=True)))["type"] == "answer"
    assert len(calls) == 2


async def test_reconnect_joins_and_abandoned_work_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(once_mod, "_LEFT_S", 0.1)
    once, seen = Once(MemoryCache(), 5), []

    async def work(emit: Any) -> dict[str, Any]:
        seen.append("start")
        await emit({"type": "status", "stage": "searching"})
        await asyncio.sleep(0.3)
        seen.append("end")
        return {"type": "answer", "answer": {}}

    async def drop(key: str) -> None:
        events = once.events(key, work, shared=True)
        await anext(events)
        await events.aclose()  # type: ignore[attr-defined]

    await drop("a")
    got = [ev["type"] async for ev in once.events("a", work, shared=True)]
    assert got == ["status", "answer"] and seen == ["start", "end"]
    await drop("b")
    await asyncio.sleep(0.5)
    assert seen == ["start", "end", "start"] and not once.runs  # nobody came back: stopped, and free to ask again
    assert not await once.known("b")


async def test_two_servers_share_one_run() -> None:
    cache, calls = MemoryCache(), []

    async def work(emit: Any) -> dict[str, Any]:
        calls.append(1)
        await asyncio.sleep(0.2)
        return {"type": "answer", "answer": {"n": 1}}

    a, b = await asyncio.gather(*(_last(Once(cache, 5).events("k", work, shared=True)) for _ in range(2)))
    assert a == b and len(calls) == 1
