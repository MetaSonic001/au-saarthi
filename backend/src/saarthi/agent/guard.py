"""Tool-call safety guard: allowlist, Pydantic schema validation, PII screening, injection rejection, dedupe."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from saarthi import privacy as pii
from saarthi.security.injection import detect


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    validated_args: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None
    dedup_key: str = ""


def _iter_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                out.append(k)
            out.extend(_iter_strings(v))
    elif isinstance(obj, (list, tuple)):
        for x in obj:
            out.extend(_iter_strings(x))
    return out


def canonical_call_key(tool_name: str, args: dict[str, Any]) -> str:
    """Stable hashable key for identical `(tool_name, args)` deduplication within a single turn."""
    try:
        serialized = json.dumps(args, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str)
    except (TypeError, ValueError):
        serialized = repr(sorted(args.items()))
    return f"{tool_name}:{serialized}"


class ToolGuard:
    """Screens every LLM-issued tool call before execution."""

    def __init__(self, input_models: dict[str, type[BaseModel]]) -> None:
        self._input_models = dict(input_models)

    def check(self, tool_name: str, raw_args: Any) -> GuardResult:
        if tool_name not in self._input_models:
            return GuardResult(
                ok=False,
                validated_args={},
                error_code="unknown_tool",
                error_message=f"Tool {tool_name!r} is not allowed. Available: {sorted(self._input_models)}",
            )
        if not isinstance(raw_args, dict):
            return GuardResult(
                ok=False,
                validated_args={},
                error_code="invalid_args",
                error_message="Tool arguments must be a JSON object.",
            )
        if "_raw" in raw_args and len(raw_args) == 1:
            return GuardResult(
                ok=False,
                validated_args={},
                error_code="invalid_json",
                error_message="Tool arguments could not be parsed as valid JSON.",
            )

        # A search still runs without a number that looks like the customer's ("5000 10000" reads as an account number).
        if tool_name == "search_au" and isinstance(raw_args.get("query"), str):
            query = pii.mask(raw_args["query"])
            if set(query.found) == {"account_number"}:
                raw_args = {**raw_args, "query": query.text}

        # Screen every string key/value for credentials/PII and prompt-injection payloads.
        for s in _iter_strings(raw_args):
            if not s.strip():
                continue
            masked = pii.mask(s)
            if masked.has_credentials:
                return GuardResult(
                    ok=False,
                    validated_args={},
                    error_code="pii_blocked",
                    error_message=f"Tool arguments rejected: sensitive credential/PII detected ({', '.join(masked.found)}).",
                )
            inj = detect(s)
            if inj.is_attack:
                return GuardResult(
                    ok=False,
                    validated_args={},
                    error_code="injection_blocked",
                    error_message=f"Tool arguments rejected: unsafe instruction pattern ({', '.join(inj.labels)}).",
                )

        model = self._input_models[tool_name]
        try:
            validated = model.model_validate(raw_args)
        except ValidationError as exc:
            first_errs = "; ".join(f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('msg', '')}" for e in exc.errors()[:3])
            return GuardResult(
                ok=False,
                validated_args={},
                error_code="validation_error",
                error_message=f"Invalid arguments for {tool_name}: {first_errs}",
            )
        except Exception as exc:
            return GuardResult(
                ok=False,
                validated_args={},
                error_code="validation_error",
                error_message=f"Invalid arguments for {tool_name}: {exc}",
            )

        args_dict = validated.model_dump()
        return GuardResult(
            ok=True,
            validated_args=args_dict,
            dedup_key=canonical_call_key(tool_name, args_dict),
        )
