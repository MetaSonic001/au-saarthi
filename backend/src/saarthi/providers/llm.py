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
        max_wait: float = 6.0,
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


def _retryable(exc: BaseException, max_wait: float = 6.0) -> bool:
    if isinstance(exc, RateLimited):
        return exc.wait_s <= max_wait  # short waits are worth it; long ones fail fast to the fallback model
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (408, 409, 429, 500, 502, 503, 504)
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError))


_backoff = wait_exponential_jitter(initial=0.4, max=4)


def _wait(state: Any) -> float:
    exc = state.outcome.exception() if state.outcome else None
    if isinstance(exc, RateLimited):
        return 0.0 if exc.wait_s == 0 else min(6.0, exc.wait_s + 0.2)
    return float(_backoff(state))


def _refused_param(error_text: str, body: dict[str, Any]) -> str | None:
    """'temperature' when a 400 error says the model does not support it (reasoning models take only the default).
    A refused reasoning_effort is not dropped: the run would silently change, so that error is raised."""
    low = error_text.lower()
    if "temperature" in body and "temperature" in low and ("unsupported" in low or "not support" in low):
        return "temperature"
    return None


def api_keys(settings: Settings) -> list[str]:
    """The primary key plus SAARTHI_LLM_API_KEYS (comma-separated), in order, without duplicates or blanks."""
    keys: list[str] = []
    raw = [settings.llm_api_key.get_secret_value() if settings.llm_api_key else ""]
    if settings.llm_api_keys:
        raw += settings.llm_api_keys.get_secret_value().split(",")
    for k in raw:
        k = k.strip()
        if k and k not in keys:
            keys.append(k)
    return keys


def reasoning_effort(setting: str | None, model: str, vendor: str = "") -> str | None:
    """The reasoning_effort to send, or None. gpt-oss accepts low / medium / high only, so "minimal" becomes "low"
    (it always runs at low unless told); providers or models that don't take the parameter get none."""
    from saarthi.providers.presets import reasoning_supported

    if not reasoning_supported(vendor, model):
        return None
    if "gpt-oss" in model:
        return "low" if setting in (None, "minimal", "none") else setting
    return setting


class KeyPool:
    """Round-robin over API keys. A key that was rate-limited on a model rests on that model until the provider's
    reset time (providers limit each model separately, so the fallback model can still use it)."""

    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self._next = 0
        self._rest_until: dict[tuple[int, str], float] = {}

    def _until(self, i: int, model: str) -> float:
        return self._rest_until.get((i, model), 0.0)

    def pick(self, model: str = "") -> tuple[int, float]:
        """(key index, seconds to wait). Wait is 0 when some key is free, else the time until the first one is."""
        now = time.monotonic()
        n = len(self.keys)
        for step in range(n):
            i = (self._next + step) % n
            if self._until(i, model) <= now:
                self._next = (i + 1) % n
                return i, 0.0
        i = min(range(n), key=lambda j: self._until(j, model))
        return i, self._until(i, model) - now

    def rest(self, i: int, seconds: float, model: str = "") -> None:
        self._rest_until[(i, model)] = time.monotonic() + max(seconds, 1.0)

    def any_free(self, model: str = "") -> bool:
        now = time.monotonic()
        return any(self._until(i, model) <= now for i in range(len(self.keys)))


class OpenAICompatLLM:
    name = "openai_compat"

    def __init__(self, settings: Settings) -> None:
        keys = api_keys(settings)
        if not keys:
            raise LLMError("no LLM key: set SAARTHI_GROQ_API_KEY, SAARTHI_OPENAI_API_KEY or SAARTHI_LLM_API_KEY")
        self.settings = settings
        self.pool = KeyPool(keys)
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url.rstrip("/"),
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=5.0),
            limits=httpx.Limits(max_connections=settings.llm_max_concurrency * 2, max_keepalive_connections=settings.llm_max_concurrency),
        )
        self._sem = asyncio.Semaphore(settings.llm_max_concurrency)
        # Parameters a model turned down once (e.g. a reasoning model that only takes the default temperature).
        self._unsupported: dict[str, set[str]] = {}

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None, max_wait=6.0):  # type: ignore[no-untyped-def]
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        effort = reasoning_effort(self.settings.llm_reasoning_effort, model, self.settings.llm_vendor)
        if effort and max_tokens > 16:
            body["reasoning_effort"] = effort
            body["max_tokens"] = max_tokens + 250  # room for brief reasoning without truncating JSON/answers
        if self.settings.llm_vendor == "openai":
            body["max_completion_tokens"] = body.pop("max_tokens")  # OpenAI's newer models refuse max_tokens
        t0 = time.perf_counter()
        attempts = 3 + len(self.pool.keys)  # one try per key, plus the usual retries (and one to drop a refused parameter)
        async with self._sem:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(attempts), wait=_wait, retry=retry_if_exception(lambda e: _retryable(e, max_wait)), reraise=True
            ):
                with attempt:
                    i, wait_s = self.pool.pick(model)
                    if wait_s > 0:
                        raise RateLimited(wait_s)
                    for p in self._unsupported.get(model, ()):
                        body.pop(p, None)
                    r = await self._client.post(
                        "/chat/completions",
                        json=body,
                        headers={"Authorization": f"Bearer {self.pool.keys[i]}"},
                        timeout=timeout or self.settings.llm_timeout_s,
                    )
                    if r.status_code == 429:
                        reset = _reset_seconds(r) or 10.0
                        self.pool.rest(i, reset, model)
                        free = self.pool.any_free(model)
                        log.info("llm.key_rate_limited", key=i, model=model, rest_s=round(reset, 1), others_free=free)
                        # Another key is free: switch to it at once instead of waiting.
                        raise RateLimited(0.0 if free else reset)
                    if r.status_code == 400 and (p := _refused_param(r.text, body)):
                        self._unsupported.setdefault(model, set()).add(p)
                        log.info("llm.param_dropped", model=model, param=p)
                        raise RateLimited(0.0)  # retry at once without it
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

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None, max_wait=6.0):  # type: ignore[no-untyped-def]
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

    async def chat(self, messages, *, model, json_mode=False, temperature=0.0, max_tokens=700, timeout=None, max_wait=6.0):  # type: ignore[no-untyped-def]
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
