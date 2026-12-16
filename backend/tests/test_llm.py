"""OpenAICompatLLM request formatting and reasoning_effort forwarding."""

from __future__ import annotations

import json

import httpx
from pydantic import SecretStr

from saarthi.config import Settings
from saarthi.providers.llm import OpenAICompatLLM


async def test_openai_compat_forwards_reasoning_effort_and_groq_defaults() -> None:
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append({"url": str(req.url), "body": json.loads(req.content.decode())})
        return httpx.Response(
            200,
            json={
                "id": "cmp_1",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    s = Settings(
        _env_file=None,
        llm_api_key=SecretStr("gsk_test-key"),
    )
    assert s.llm_base_url == "https://api.groq.com/openai/v1"
    assert s.llm_model_answer == "openai/gpt-oss-120b"
    assert s.llm_reasoning_effort == "low"

    llm = OpenAICompatLLM(s)
    await llm.aclose()
    llm._client = httpx.AsyncClient(base_url=s.llm_base_url, transport=httpx.MockTransport(handler))
    try:
        res = await llm.chat([{"role": "user", "content": "hi"}], model=s.llm_model_answer, json_mode=True, max_tokens=220)
        assert res.json() == {"ok": True}
        assert seen[0]["url"] == "https://api.groq.com/openai/v1/chat/completions"
        assert seen[0]["body"]["model"] == "openai/gpt-oss-120b"
        assert seen[0]["body"]["reasoning_effort"] == "low"
        assert seen[0]["body"]["max_tokens"] == 470
        assert seen[0]["body"]["response_format"] == {"type": "json_object"}

        # Short classifier calls do not request reasoning_effort or inflate max_tokens.
        await llm.classify("test", model="meta-llama/llama-prompt-guard-2-86m")
        assert "reasoning_effort" not in seen[1]["body"]
        assert seen[1]["body"]["max_tokens"] == 8
    finally:
        await llm.aclose()
