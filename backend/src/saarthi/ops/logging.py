"""Structured JSON logs (CloudWatch-friendly) with a masking processor: no credential ever reaches a log."""

from __future__ import annotations

import logging
import re
import sys
from typing import Any

import structlog

from saarthi.privacy.rules import mask

_SENSITIVE_KEYS = frozenset({"authorization", "x-admin-key", "x-origin-verify", "cookie", "set-cookie", "x-capture-token"})


def _mask_values(_: Any, __: str, event: dict[str, Any]) -> dict[str, Any]:
    for k, v in list(event.items()):
        if k.lower() in _SENSITIVE_KEYS:
            event[k] = "[hidden]"
        elif k == "request_id" and re.fullmatch(r"[0-9a-f]{32}", str(v)):
            continue  # our own random id: digits in it are not an OTP, and masking it breaks tracing
        elif isinstance(v, str) and k not in ("timestamp", "level", "logger"):
            event[k] = mask(v).text
    return event


def setup_logging(json_logs: bool = True, level: str = "INFO") -> None:
    renderer = structlog.processors.JSONRenderer() if json_logs else structlog.dev.ConsoleRenderer(colors=False)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            _mask_values,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(stream=sys.stdout, level=level, format="%(message)s")
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
