"""Spend guards for the pilot: daily model budget, per-address question limits, CloudFront-only origin, spend report."""

import httpx
import pytest
from pydantic import SecretStr

from saarthi.api.app import create_app
from saarthi.ops import spend
from saarthi.ops.metrics import cost_usd

ADMIN = {"x-admin-key": "test-admin-key"}
PRICES = {"openai/gpt-oss-120b": (0.10, 0.50), "openai/gpt-oss-20b": (0.075, 0.30), "gpt-luna": (0.10, 0.80), "gpt-luna-mini": (0.02, 0.10)}


def test_prices_match_every_spelling_of_a_model() -> None:
    groq = cost_usd(PRICES, "openai/gpt-oss-120b", 1_000_000, 0)
    assert groq == pytest.approx(0.10)
    assert cost_usd(PRICES, "openai.gpt-oss-120b-1:0", 1_000_000, 0) == pytest.approx(groq)  # Bedrock id
    assert cost_usd(PRICES, "gpt-luna-mini", 0, 1_000_000) == pytest.approx(0.10)  # not priced as gpt-luna
    # An unknown model is priced at the dearest known rate, never at zero (the cap must not read 0 by mistake).
    assert cost_usd(PRICES, "some-new-model", 0, 1_000_000) == pytest.approx(0.80)
    assert cost_usd(PRICES, "anything", 0, 0) == 0.0


@pytest.fixture
async def make_client(indexed):  # type: ignore[no-untyped-def]
    clients = []

    async def make(**settings):  # type: ignore[no-untyped-def]
        for k, v in settings.items():
            setattr(indexed.settings, k, v)
        app = create_app(indexed.settings, runtime=indexed)
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        clients.append((ctx, c))
        return c

    yield make
    for ctx, c in clients:
        await c.aclose()
        await ctx.__aexit__(None, None, None)


async def test_daily_budget_switches_to_search_only(make_client, indexed) -> None:  # type: ignore[no-untyped-def]
    c = await make_client(llm_daily_budget_usd=0.5)
    indexed.llm.tool_script = ["@NOT_FOUND", "@NOT_FOUND"]  # the pretend model is called, so the question has a cost
    assert (await c.post("/v1/chat", json={"question": "What documents are needed for KYC?", "session_id": "b1"})).status_code == 200
    assert await spend.today(indexed) > 0  # the answer's model cost was counted
    await spend.add(indexed, 1.0)  # the day's budget is now used up
    body = (await c.post("/v1/chat", json={"question": "What is the FD penalty?", "session_id": "b2"})).json()
    assert body["status"] == "search_only" and body["search_results"] and not body["citations"]
    r = (await c.get("/v1/admin/spend", headers=ADMIN)).json()
    assert r["capped"] is True and r["today_usd"] >= 1.0 and r["daily_cap_usd"] == 0.5
    assert r["series"][-1]["day"] == spend.day() and r["series"][-1]["questions"] >= 2
    assert r["aws"] == {"enabled": False}


async def test_spend_total_survives_a_cache_reset(make_client, indexed) -> None:  # type: ignore[no-untyped-def]
    c = await make_client()
    await c.post("/v1/chat", json={"question": "What documents are needed for KYC?", "session_id": "r1"})
    await indexed.drain()
    before = await spend.today(indexed)
    await indexed.cache.delete("spend:day:" + spend.day())  # e.g. the cache restarted
    assert await spend.today(indexed) == pytest.approx(before)  # rebuilt from the interaction log


async def test_per_address_limits_ignore_new_session_ids(make_client) -> None:  # type: ignore[no-untyped-def]
    c = await make_client(rate_limit_ip_per_minute=3, rate_limit_ip_per_day=0)
    ip = {"x-forwarded-for": "198.51.100.7"}
    codes = [(await c.post("/v1/chat", json={"question": "FD penalty?", "session_id": f"new{i}"}, headers=ip)).status_code for i in range(4)]
    assert codes == [200, 200, 200, 429]
    # Another address is not affected.
    assert (await c.post("/v1/chat", json={"question": "FD penalty?"}, headers={"x-forwarded-for": "198.51.100.8"})).status_code == 200


async def test_per_address_daily_limit(make_client) -> None:  # type: ignore[no-untyped-def]
    c = await make_client(rate_limit_ip_per_day=2)
    ip = {"x-forwarded-for": "198.51.100.9"}
    codes = [(await c.post("/v1/chat", json={"question": "FD penalty?"}, headers=ip)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_origin_lock(make_client) -> None:  # type: ignore[no-untyped-def]
    c = await make_client(origin_secret=SecretStr("cf-secret-123"))
    via_internet = {"x-forwarded-for": "203.0.113.20"}
    # Someone who found the server's address and skips CloudFront is refused, whatever the path.
    assert (await c.get("/readyz", headers=via_internet)).status_code == 403
    assert (await c.post("/v1/chat", json={"question": "FD penalty?"}, headers={**via_internet, "x-origin-verify": "wrong"})).status_code == 403
    # CloudFront adds the secret header.
    assert (await c.get("/readyz", headers={**via_internet, "x-origin-verify": "cf-secret-123"})).status_code == 200
    # A check run on the box itself (no proxy hop) still works.
    assert (await c.get("/readyz")).status_code == 200
