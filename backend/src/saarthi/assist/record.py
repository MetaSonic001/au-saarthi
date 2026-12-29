"""The chat's memory and the log of each answer. Written after the reply, so a slow disk never delays it."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi import privacy as pii
from saarthi.assistant import AskRequest, session_key
from saarthi.domain import Answer
from saarthi.ops import calls
from saarthi.ops import metrics as m
from saarthi.providers.llm import LLMResult
from saarthi.rag import trace
from saarthi.storage.db import Interaction, NudgeLog, RequestTrace

log = structlog.get_logger(__name__)


@dataclass
class Usage:
    prompt: int = 0
    completion: int = 0
    cost: float = 0.0
    calls: list[str] = field(default_factory=list)

    def add(self, r: LLMResult, prices: Mapping[str, tuple[float, ...]]) -> None:
        self.prompt += r.prompt_tokens
        self.completion += r.completion_tokens
        self.cost += m.cost_usd(prices, r.model, r.prompt_tokens, r.completion_tokens, r.cached_tokens)
        self.calls.append(r.model)
        m.LLM_TOKENS.labels(r.model, "prompt").inc(r.prompt_tokens)
        m.LLM_TOKENS.labels(r.model, "completion").inc(r.completion_tokens)


async def remember(rt: Any, session_id: str, sess: dict[str, Any], question: str, search: str, ans: Answer) -> None:
    """Add the turn. What another request of the same chat saved meanwhile (a "Not now", a stated age) is kept."""
    if not session_id:
        return
    latest = await rt.cache.get(session_key(session_id)) or {}
    turns = [*(latest.get("turns") or sess.get("turns") or [])]
    turns.append({"q": question[:300], "search": search[:300], "a": re.sub(r"\[\d+\]", "", ans.text)[:400], "status": ans.status.value})
    touched = sess.pop("_slots_touched", False)
    merged = {k: v for k, v in {**latest, **sess}.items() if not k.startswith("_")}
    if not touched:
        merged.update({k: latest[k] for k in ("slots", "pending") if k in latest})
    merged["turns"] = turns[-12:]
    if ans.citations:  # what "after 3 years?" is asked about
        merged["cited"] = [
            c.model_dump(mode="json", include={"sentence_id", "url", "title", "section", "quote", "pdf_page", "effective"}) for c in ans.citations[:12]
        ]
    merged["minor"] = bool(latest.get("minor") or sess.get("minor"))
    for key in ("not_now", "suggested"):
        if both := list(dict.fromkeys([*(latest.get(key) or []), *(sess.get(key) or [])])):
            merged[key] = both
    shown = dict(latest.get("start_shown") or {})
    for k, v in (sess.get("start_shown") or {}).items():
        shown[k] = max(int(shown.get(k, 0)), int(v))
    if shown:
        merged["start_shown"] = shown
    await rt.cache.set(session_key(session_id), merged, rt.settings.session_ttl_s)


async def interaction(
    rt: Any, iid: str, req: AskRequest, question: str, ans: Answer, usage: Usage, flags: list[str], versions: dict[str, Any], also: list[str] | None = None
) -> None:
    try:
        async with rt.db.session() as s:
            s.add(
                Interaction(
                    id=iid,
                    session_hash=hashlib.sha256((req.session_id or iid).encode()).hexdigest()[:32],
                    lang=ans.lang.value,
                    intent=ans.intent.value,
                    status=ans.status.value,
                    question_masked=pii.mask(question).text[:1000],
                    answer_text=pii.mask(ans.text).text[:4000],
                    citations=[c.url for c in ans.citations],
                    actions=[a.id for a in ans.actions],
                    flags=sorted(set(flags)),
                    latency_ms=ans.timings_ms.get("total", 0),
                    cost_usd=usage.cost,
                    tokens={"prompt": usage.prompt, "completion": usage.completion, "models": usage.calls},
                    verified=ans.verified,
                    page_url=(req.page_url or "")[:1000] or None,
                    search_query=(pii.mask(ans.search_query).text[:500] if ans.search_query else None),
                    pages=[{"rank": p.rank, "url": p.url, "title": p.title, "snippet": p.snippet, "cited": p.cited} for p in ans.pages],
                    evidence=[{"n": c.n, "url": c.url, "quote": c.quote} for c in ans.citations],
                    versions={**versions, "channel": req.channel},
                )
            )
            slots = {a.id: "channel" if a.kind == "channel" else "primary" for a in ans.actions}
            if ans.suggestion and ans.suggestion.action:
                slots.setdefault(ans.suggestion.action.id, "suggestion")
            for o in ans.journeys:
                slots.setdefault(f"journey:{o['id']}", "journey_offer")
            for aid in also or []:
                slots.setdefault(aid, "primary")
            for aid, slot in slots.items():
                s.add(NudgeLog(interaction_id=iid, action_id=aid, slot=slot, trigger=ans.intent.value, lang=ans.lang.value))
    except Exception as exc:
        log.warning("interaction.log_failed", error=repr(exc))


async def timing(rt: Any, iid: str, req: AskRequest, ans: Answer | None, spent: calls.Budget, t: dict[str, Any]) -> None:
    """Where the time went, for every question, answered or not. A test session also keeps prompts and passages."""
    total = ans.timings_ms.get("total", 0) if ans else round((time.perf_counter() - spent.t0) * 1000)
    data = {
        "calls": spent.calls,
        "steps": trace.timeline(t),
        "timings": ans.timings_ms if ans else {},
        "retries": sum(max(0, sum(x["result"] != "queued" for x in c.get("tries", [])) - 1) for c in spent.calls),
    }
    status = ans.status.value if ans else "failed"
    log.info("answer.trace", interaction=iid, status=status, total_ms=total, **data)
    try:
        async with rt.db.session() as s:
            detail = json.loads(json.dumps(t["stages"], ensure_ascii=False, default=str)) if req.test_session else None
            s.add(RequestTrace(id=iid, request_id=req.request_id, test=req.test_session, status=status, total_ms=total, data=data, detail=detail))
    except Exception as exc:
        log.warning("trace.log_failed", error=repr(exc))
    if req.test_session and ans:
        from saarthi.evals.judge import score_answer

        await score_answer(rt, iid, pii.mask(req.question).text, ans)
