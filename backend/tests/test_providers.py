"""The LLM provider follows the key given; each provider gets a request body it accepts."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from saarthi.config import Settings
from saarthi.providers.llm import KeyPool, LLMResult, OpenAICompatLLM, RateLimited, reasoning_effort
from saarthi.runtime import build_llm

AWS = ("AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI", "AWS_WEB_IDENTITY_TOKEN_FILE")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in AWS:
        monkeypatch.delenv(k, raising=False)


def _s(**kw) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(_env_file=None, **kw)


def test_groq_key_selects_groq_and_never_sends_minimal() -> None:
    s = _s(groq_api_key=SecretStr("gsk_test"))
    assert (s.llm_vendor, s.llm_base_url, s.llm_model_answer) == ("groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b")
    assert s.llm_api_key and s.llm_api_key.get_secret_value() == "gsk_test"
    # "minimal" would be rejected by Groq's gpt-oss: it is always mapped to "low".
    assert reasoning_effort("minimal", "openai/gpt-oss-120b", "groq") == "low"
    assert reasoning_effort("low", "llama-3.1-8b-instant", "groq") is None


def test_generic_key_reads_the_provider_from_the_url_or_the_key() -> None:
    assert _s(llm_api_key=SecretStr("gsk_abc")).llm_vendor == "groq"
    assert _s(llm_api_key=SecretStr("sk-abc")).llm_vendor == "openai"
    # any other endpoint is a custom OpenAI-compatible server: its URL and model ids are the user's own
    c = _s(llm_api_key=SecretStr("k"), llm_base_url="https://vllm.internal/v1", llm_model_answer="my-model")
    assert (c.llm_vendor, c.llm_base_url, c.llm_model_answer) == ("custom", "https://vllm.internal/v1", "my-model")


def test_openai_key() -> None:
    o = _s(openai_api_key=SecretStr("sk-o"))
    assert o.llm_vendor == "openai" and o.llm_base_url == "https://api.openai.com/v1"


def test_explicit_settings_win_over_the_preset() -> None:
    s = _s(groq_api_key=SecretStr("gsk_t"), llm_model_answer="llama-3.3-70b-versatile", llm_reasoning_effort="high")
    assert s.llm_model_answer == "llama-3.3-70b-versatile" and s.llm_reasoning_effort == "high"
    assert s.llm_model_fast == "openai/gpt-oss-20b"


def test_aws_credentials_select_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_PROFILE", "demo")
    with pytest.raises(ValueError, match="Bedrock needs model ids"):
        _s()
    s = _s(llm_model_answer="m-a", llm_model_fast="m-c")
    assert s.llm_vendor == "bedrock" and s.llm_provider == "bedrock"
    assert reasoning_effort("low", "m-a", "bedrock") is None


def test_no_key_runs_offline() -> None:
    s = _s()
    assert s.llm_vendor == "none"
    assert build_llm(s).name == "fake"


@pytest.mark.parametrize(
    ("kw", "expect_effort"),
    [({"groq_api_key": SecretStr("gsk_t")}, "low"), ({"openai_api_key": SecretStr("sk-o")}, "low")],
)
async def test_request_body_per_provider(kw, expect_effort) -> None:  # type: ignore[no-untyped-def]
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append({"url": str(req.url), "body": json.loads(req.content), "auth": req.headers["authorization"]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    s = _s(**kw)
    llm = OpenAICompatLLM(s)
    await llm.aclose()
    llm._client = httpx.AsyncClient(base_url=s.llm_base_url, transport=httpx.MockTransport(handler))
    try:
        await llm.chat([{"role": "user", "content": "hi"}], model=s.llm_model_answer)
    finally:
        await llm.aclose()
    assert seen[0]["url"].startswith(s.llm_base_url)
    assert seen[0]["body"].get("reasoning_effort") == expect_effort
    assert seen[0]["auth"] == f"Bearer {s.llm_api_key.get_secret_value()}"  # type: ignore[union-attr]


async def test_tools_run_without_reasoning_when_the_provider_refuses_both() -> None:
    """OpenAI's chat endpoint refuses tools together with reasoning_effort. The agent must still run, and remember."""
    bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        if bodies[-1].get("tools") and bodies[-1].get("reasoning_effort") != "none":
            return httpx.Response(400, json={"error": {"message": "Function tools with reasoning_effort are not supported for this model."}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    s = _s(openai_api_key=SecretStr("sk-o"))
    llm = OpenAICompatLLM(s)
    await llm.aclose()
    llm._client = httpx.AsyncClient(base_url=s.llm_base_url, transport=httpx.MockTransport(handler))
    tool = [{"type": "function", "function": {"name": "x", "parameters": {"type": "object", "properties": {}}}}]
    try:
        for _ in range(2):
            await llm.chat([{"role": "user", "content": "hi"}], model="gpt-6-sol", tools=tool)
    finally:
        await llm.aclose()
    assert [b.get("reasoning_effort") for b in bodies] == ["low", "none", "none"]


def _scripted(monkeypatch, *replies, keys=("sk-a",)):  # type: ignore[no-untyped-def]
    """An OpenAI client whose requests get these replies in turn; the last one repeats."""
    s, sent = _s(openai_api_key=SecretStr("sk-a")), []

    def handler(req: httpx.Request) -> httpx.Response:
        r = replies[min(len(sent), len(replies) - 1)]
        sent.append(req.headers["authorization"][-4:])
        if isinstance(r, Exception):
            raise r
        code, headers = r
        return httpx.Response(code, headers=headers, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    llm = OpenAICompatLLM(s)
    llm.pool = KeyPool(list(keys))
    llm._client = httpx.AsyncClient(base_url=s.llm_base_url, transport=httpx.MockTransport(handler))
    return llm, sent


OK, BUSY, STALL = (200, {}), (503, {}), httpx.ReadTimeout("slow")
ASK = ([{"role": "user", "content": "q"}],)


async def test_a_lost_request_is_sent_once_more(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for first in (STALL, BUSY):
        llm, sent = _scripted(monkeypatch, first, OK)
        assert (await llm.chat(*ASK, model="gpt-6-luna")).text == "ok" and len(sent) == 2
        llm, sent = _scripted(monkeypatch, first)
        with pytest.raises(httpx.HTTPError):
            await llm.chat(*ASK, model="gpt-6-luna")
        assert len(sent) == 2  # never a third


async def test_rate_limit_waits_as_told_or_uses_another_key(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    llm, sent = _scripted(monkeypatch, (429, {"retry-after": "30"}))
    with pytest.raises(RateLimited):
        await llm.chat(*ASK, model="m", max_wait=2)
    assert len(sent) == 1  # 30 seconds is longer than a customer waits: no second request
    llm, sent = _scripted(monkeypatch, (429, {"retry-after": "30"}), OK, keys=("sk-a", "sk-b"))
    assert (await llm.chat(*ASK, model="m", max_wait=2)).text == "ok" and len(set(sent)) == 2


async def test_one_question_has_one_budget() -> None:
    from saarthi.ops import calls

    class Slow:
        async def chat(self, messages, **kw):  # type: ignore[no-untyped-def]
            await asyncio.sleep(messages[0]["s"])
            return LLMResult(text="ok", model="m")

    async def ask(purpose: str, seconds: float) -> None:
        async for _ in calls.stream(Slow(), purpose, [{"s": seconds}], timeout=9, model="m"):
            pass

    with calls.budget(2, 9.0) as b:
        await ask("answer", 0)
        assert calls.allows(1) and not calls.allows(2)
        await ask("rewrite", 0)
        with pytest.raises(calls.OutOfBudget):
            await ask("once more", 0)
    assert [(c["purpose"], c.get("error")) for c in b.calls] == [("answer", None), ("rewrite", None)]
    with calls.budget(9, calls._MIN_S + 0.2) as b, pytest.raises(TimeoutError):
        await ask("answer", 9)  # stopped when the question's time is up, whatever the request itself allows
    assert b.calls[0]["error"] == "TimeoutError"
    with calls.budget(9, calls._MIN_S / 2):
        assert not calls.allows()  # too little time left to be worth a call
