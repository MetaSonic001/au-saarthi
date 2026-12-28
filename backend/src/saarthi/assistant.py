"""What a question to the assistant is made of, and the one place that builds the assistant (assist/service.py)."""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from saarthi.assist.service import Assistant
    from saarthi.runtime import Runtime

Emit = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class AskRequest:
    question: str
    session_id: str = ""
    lang: str = "auto"  # auto | en | hi | hinglish
    page_url: str | None = None
    simple: bool = False
    channel: str = "widget"
    request_id: str = ""
    test_session: str = ""  # a test session started in the console: its questions keep a full trace and are scored


def session_key(session_id: str) -> str:
    return "sess:" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


def build(rt: Runtime) -> Assistant:
    from saarthi.assist.service import Assistant

    return Assistant(rt)
