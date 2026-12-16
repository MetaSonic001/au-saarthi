"""LLM access behind one small interface.

- OpenAICompatLLM: any OpenAI-compatible /chat/completions endpoint (GroqCloud locally; OpenAI GPT Luna,
  vLLM, or an India-hosted gateway in production). Switching vendors is configuration, not code.
- BedrockLLM: Amazon Bedrock Converse API (ap-south-1), optional.
- FakeLLM: deterministic, offline. Runs the tests, and is an "extractive mode" when no key is configured.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from saarthi.config import Settings
from saarthi.lang import content_terms

log = structlog.get_logger(__name__)


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    def json(self) -> dict[str, Any]:
        return parse_json(self.text)


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    name: str

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        json_mode: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 700,
        timeout: float | None = None,
    ) -> LLMResult: ...

    async def aclose(self) -> None: ...


def parse_json(text: str) -> dict[str, Any]:
    """Tolerant JSON parse: strips code fences and trailing prose."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def _reset_seconds(r: httpx.Response) -> float:
    """Seconds until the provider's limit resets: retry-after, or Groq's x-ratelimit-reset-tokens ("41.4s", "1m2s")."""
    ra = r.headers.get("retry-after")
    if ra:
        try:
            return float(ra)
        except ValueError:
            pass
    v = r.headers.get("x-ratelimit-reset-tokens") or r.headers.get("x-ratelimit-reset-requests") or ""
    m = re.fullmatch(r"(?:(\d+)m)?([\d.]+)(ms|s)", v)
    if not m:
        return 0.0
    secs = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
    return secs + 60 * int(m.group(1) or 0)


class RateLimited(LLMError):
    def __init__(self, wait_s: float) -> None:
        super().__init__(f"rate limited for {wait_s:.1f}s")
        self.wait_s = wait_s


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, RateLimited):
        return exc.wait_s <= 6  # short waits are worth it; long ones fail fast to the fallback model
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (408, 409, 429, 500, 502, 503, 504)
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError))


_backoff = wait_exponential_jitter(initial=0.4, max=4)


def _wait(state: Any) -> float:
    exc = state.outcome.exception() if state.outcome else None
    if isinstance(exc, RateLimited):
        return min(6.0, exc.wait_s + 0.2)
    return float(_backoff(state))


class OpenAICompatLLM:
    name = "openai_compat"

    def __init__(self, settings: Settings) -> None:
        if not settings.llm_api_key:
            raise LLMError("SAARTHI_LLM_API_KEY is not set")
        self.settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"},
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=5.0),
            limits=httpx.Limits(max_connections=settings.llm_max_concurrency * 2, max_keepalive_connections=settings.llm_max_concurrency),
        )
        self._sem = asyncio.Semaphore(settings.llm_max_concurrency)

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None):  # type: ignore[no-untyped-def]
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        effort = self.settings.llm_reasoning_effort or ("low" if "gpt-oss" in model else None)
        if effort and max_tokens > 16:
            body["reasoning_effort"] = effort
            body["max_tokens"] = max_tokens + 250  # room for brief reasoning without truncating JSON/answers
        t0 = time.perf_counter()
        async with self._sem:
            async for attempt in AsyncRetrying(stop=stop_after_attempt(3), wait=_wait, retry=retry_if_exception(_retryable), reraise=True):
                with attempt:
                    r = await self._client.post("/chat/completions", json=body, timeout=timeout or self.settings.llm_timeout_s)
                    if r.status_code == 429:
                        raise RateLimited(_reset_seconds(r))
                    r.raise_for_status()
        data = r.json()
        msg = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        return LLMResult(
            text=msg.get("content") or "",
            model=model,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=(time.perf_counter() - t0) * 1000,
            raw={"id": data.get("id")},
        )

    async def classify(self, text: str, model: str) -> dict[str, Any]:
        """Prompt-guard style classifier models return a label (or a score) as plain text."""
        res = await self.chat([{"role": "user", "content": text}], model=model, max_tokens=8, timeout=4)
        return {"label": res.text.strip(), "model": model}

    async def aclose(self) -> None:
        await self._client.aclose()


class BedrockLLM:
    """Amazon Bedrock Converse adapter (lazy boto3 import so it stays optional)."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3  # type: ignore[import-not-found]

        self._client = boto3.client("bedrock-runtime", region_name=settings.bedrock_region)
        self._sem = asyncio.Semaphore(settings.llm_max_concurrency)

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None):  # type: ignore[no-untyped-def]
        system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        convo = [{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages if m["role"] != "system"]
        t0 = time.perf_counter()
        async with self._sem:
            resp = await asyncio.to_thread(
                self._client.converse,
                modelId=model,
                system=system,
                messages=convo,
                inferenceConfig={"temperature": temperature, "maxTokens": max_tokens},
            )
        text = "".join(c.get("text", "") for c in resp["output"]["message"]["content"])
        u = resp.get("usage", {})
        return LLMResult(text, model, u.get("inputTokens", 0), u.get("outputTokens", 0), (time.perf_counter() - t0) * 1000)

    async def aclose(self) -> None:
        return None


Responder = Callable[[list[dict[str, str]], str, bool], str]


class FakeLLM:
    """Offline LLM. Default responder implements the two tasks Saarthi uses (understand, answer)
    extractively from the JSON context in the prompt, so the full pipeline runs with no API key."""

    name = "fake"

    def __init__(self, responder: Responder | None = None) -> None:
        self.responder = responder or extractive_responder
        self.calls: list[dict[str, Any]] = []

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None):  # type: ignore[no-untyped-def]
        self.calls.append({"model": model, "messages": messages})
        text = self.responder(messages, model, json_mode)
        prompt_tokens = sum(len(m["content"]) for m in messages) // 4
        return LLMResult(text, model, prompt_tokens, len(text) // 4, 1.0)

    async def aclose(self) -> None:
        return None


def extractive_responder(messages: list[dict[str, str]], model: str, json_mode: bool) -> str:
    system = messages[0]["content"] if messages else ""
    user = messages[-1]["content"] if messages else ""
    payload_m = re.search(r"<payload>(.*?)</payload>", user, re.S)
    payload = json.loads(payload_m.group(1)) if payload_m else {}
    if "TASK: understand" in system:
        from saarthi.lang import detect_lang, hinglish_to_english

        q = payload.get("question", "")
        lang = detect_lang(q).value
        search = hinglish_to_english(q) if lang == "hinglish" else q
        prev = payload.get("history", [])
        if prev and len(q.split()) <= 6 and re.search(r"\b(aur|and|what about|uska|iska|that|it|this|those|them|wahi|same)\b", q, re.I):
            search = f"{prev[-1].get('search', '')} {search}".strip()
        parts = [p.strip() for p in re.split(r"\?|\band also\b|\baur\b(?=.{12,})", search) if len(p.strip().split()) >= 3]
        return json.dumps(
            {"language": lang, "search_query": search, "sub_questions": parts[:3] if len(parts) > 1 else [], "is_followup": bool(prev), "topic": ""}
        )
    if "TASK: answer" in system:
        sents = payload.get("SOURCES", [])
        if not sents:
            return json.dumps({"answerable": False, "answer": "", "followups": [], "action_ids": []})
        qtok = content_terms(payload.get("search_query") or payload.get("QUESTION", ""))

        def overlap(s: dict[str, Any]) -> int:
            return len(qtok & content_terms(f"{s['text']} {s.get('page', '')}"))

        scored = sorted(sents, key=lambda s: -overlap(s))
        # Answer only when a sentence covers a good share of what was asked (a real LLM judges this itself).
        need = max(2, round(len(qtok) * 0.4))
        top = [s for s in scored[:2] if overlap(s) >= need]
        if not top:
            return json.dumps({"answerable": False, "answer": "", "followups": [], "action_ids": []})
        answer = " ".join(f"{s['text']} [{s['id']}]" for s in top)
        actions = payload.get("ALLOWED_ACTIONS", [])
        return json.dumps(
            {
                "answerable": True,
                "answer": answer,
                "simple": None,
                "followups": [],
                "action_ids": [actions[0]["id"]] if actions else [],
                "card": None,
            }
        )
    return "{}"
