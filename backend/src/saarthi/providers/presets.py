"""Pick the LLM provider from the key that was given, and fill in that provider's URL, models and reasoning setting.

Precedence:
1. SAARTHI_LLM_PROVIDER=bedrock / fake / openai_compat (explicit) is kept.
2. SAARTHI_LLM_API_KEY: the provider is read from SAARTHI_LLM_BASE_URL when set, else from the key itself
   ("gsk_" = Groq); any other key keeps the repo default (Baseten), as before.
3. Otherwise the first provider-specific key found: Groq, DeepSeek, Baseten, OpenAI.
4. Otherwise, with AWS credentials in the environment: Amazon Bedrock (model ids must be set).
5. Otherwise no LLM: the API runs in offline extractive mode (it already did).

Values set explicitly (SAARTHI_LLM_BASE_URL, SAARTHI_LLM_MODEL_*, SAARTHI_LLM_REASONING_EFFORT, ...) always win.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from saarthi.config import Settings

PRESETS: dict[str, dict[str, Any]] = {
    "groq": {
        "llm_base_url": "https://api.groq.com/openai/v1",
        "llm_model_answer": "openai/gpt-oss-120b",
        "llm_model_fallback": "openai/gpt-oss-20b",
        "llm_model_fast": "openai/gpt-oss-20b",
        "llm_reasoning_effort": "low",  # gpt-oss on Groq accepts low / medium / high, not "minimal"
        "llm_model_judge": "qwen/qwen3-32b",  # a different model family from the answer model
    },
    "baseten": {
        "llm_base_url": "https://inference.baseten.co/v1",
        "llm_model_answer": "zai-org/GLM-5.3-Flash",
        "llm_model_fallback": "zai-org/GLM-5.3-Flash",
        "llm_model_fast": "zai-org/GLM-5.3-Flash",
        "llm_reasoning_effort": "minimal",
        "llm_model_judge": "deepseek-ai/DeepSeek-V4.1-Flash",
    },
    "deepseek": {
        "llm_base_url": "https://api.deepseek.com/v1",
        "llm_model_answer": "deepseek-chat",
        "llm_model_fallback": "deepseek-chat",
        "llm_model_fast": "deepseek-chat",
        "llm_reasoning_effort": None,  # DeepSeek's chat API has no reasoning_effort parameter
        "llm_model_judge": "deepseek-reasoner",
    },
    "openai": {
        "llm_base_url": "https://api.openai.com/v1",
        "llm_model_answer": "gpt-luna",
        "llm_model_fallback": "gpt-luna-mini",
        "llm_model_fast": "gpt-luna-mini",
        "llm_reasoning_effort": "minimal",
        "llm_model_judge": None,
    },
    "bedrock": {"llm_reasoning_effort": None},
}
_KEY_FIELDS = [("groq", "groq_api_key"), ("deepseek", "deepseek_api_key"), ("baseten", "baseten_api_key"), ("openai", "openai_api_key")]
_URL_HINTS = [("groq", "groq.com"), ("baseten", "baseten.co"), ("deepseek", "deepseek.com"), ("openai", "api.openai.com")]
_AWS_ENV = ("AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI", "AWS_WEB_IDENTITY_TOKEN_FILE")


def vendor_from_url(url: str) -> str:
    return next((v for v, hint in _URL_HINTS if hint in (url or "")), "custom")


def vendor_from_key(key: str) -> str:
    return "groq" if key.startswith("gsk_") else "baseten"


def _secret(v: Any) -> str:
    return v.get_secret_value().strip() if v else ""


def resolve(s: Settings) -> None:
    """Fill in s.llm_vendor and the provider's defaults for every LLM field that was not set explicitly."""
    from pydantic import SecretStr

    given = s.model_fields_set
    generic = _secret(s.llm_api_key) or _secret(s.llm_api_keys).split(",")[0].strip()
    if s.llm_provider == "fake":
        vendor = "fake"
    elif s.llm_provider == "bedrock":
        vendor = "bedrock"
    elif generic:
        vendor = vendor_from_url(s.llm_base_url) if "llm_base_url" in given else vendor_from_key(generic)
    else:
        vendor = next((v for v, field in _KEY_FIELDS if _secret(getattr(s, field))), "")
        if vendor:
            s.llm_api_key = SecretStr(_secret(getattr(s, dict(_KEY_FIELDS)[vendor])))
        elif s.llm_provider == "auto" and any(os.environ.get(k) for k in _AWS_ENV):
            vendor = "bedrock"
        else:
            vendor = "none"
    s.llm_vendor = vendor
    if s.llm_provider == "auto":
        s.llm_provider = "bedrock" if vendor == "bedrock" else "openai_compat"
    for field, value in PRESETS.get(vendor, {}).items():
        if field not in given:
            setattr(s, field, value)
    if vendor == "bedrock" and "llm_model_answer" not in given:
        raise ValueError("Bedrock needs model ids: set SAARTHI_LLM_MODEL_ANSWER, SAARTHI_LLM_MODEL_FALLBACK and SAARTHI_LLM_MODEL_FAST")


def reasoning_supported(vendor: str, model: str) -> bool:
    """Only send reasoning_effort where the provider/model accepts it (Groq: gpt-oss only; DeepSeek, Bedrock: never)."""
    if vendor in ("deepseek", "bedrock"):
        return False
    if vendor == "groq":
        return "gpt-oss" in model
    return True
