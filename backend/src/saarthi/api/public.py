"""Public, versioned API used by the widget: /v1/chat, /v1/chat/stream, voice, feedback, events, sources."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any, Literal

import structlog
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from saarthi import privacy as pii
from saarthi.api.once import Once
from saarthi.api.security import rate_limit
from saarthi.assist.service import Assistant
from saarthi.assistant import AskRequest, session_key
from saarthi.conversion import journeys as jr
from saarthi.conversion.cards import match_eligibility
from saarthi.domain import Answer
from saarthi.runtime import Runtime
from saarthi.storage.db import FactRow, Interaction, NudgeLog, PageFeedback, utcnow

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/v1", tags=["public"])


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_\-]*$")
    lang: Literal["auto", "en", "hi", "hinglish"] = "auto"
    page_url: str | None = Field(default=None, max_length=1000)
    simple: bool = False
    # One id per question asked: a repeated request with it joins the same run instead of asking twice (api/once.py)
    request_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_\-]*$")
    test_session: str = Field(default="", max_length=16, pattern=r"^[a-z0-9]*$")  # code from the console (api/traces.py)


class FeedbackIn(BaseModel):
    interaction_id: str = Field(max_length=40)
    rating: Literal[-1, 1]
    note: str | None = Field(default=None, max_length=500)


class PageFeedbackIn(BaseModel):
    interaction_id: str = Field(max_length=40, pattern=r"^[a-f0-9]+$")
    chosen_url: str | None = Field(default=None, max_length=1000)  # None = "none of these pages"


class EventIn(BaseModel):
    type: Literal[
        "click",
        "not_now",
        "citation_open",
        "highlight",
        "journey_start",
        "copy",
        "share",
        "calc_change",
        "calc_recompute",
        "source_expand",
    ]
    interaction_id: str = Field(max_length=40)
    action_id: str | None = Field(default=None, max_length=64)
    session_id: str = Field(default="", max_length=64)


class JourneyIn(BaseModel):
    id: str = Field(max_length=40, pattern=r"^[a-z0-9_]+$")
    answers: dict[str, str] = Field(max_length=8)
    lang: Literal["en", "hi", "hinglish"] = "en"
    session_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_\-]*$")


class EligibilityIn(BaseModel):
    answers: dict[str, str]
    lang: Literal["en", "hi", "hinglish"] = "en"
    session_id: str = Field(default="", max_length=64)


def _rt(request: Request) -> Runtime:
    return request.app.state.rt


def _engine(request: Request) -> Assistant:
    return request.app.state.engine


def _req(body: ChatIn, request: Request | None = None) -> AskRequest:
    # Benchmarks and load tests send x-saarthi-test: 1, so their questions never count as customer activity.
    test = request is not None and request.headers.get("x-saarthi-test") == "1"
    return AskRequest(
        question=body.question,
        session_id=body.session_id,
        lang=body.lang,
        page_url=body.page_url,
        simple=body.simple,
        channel="test" if test or body.test_session else "widget",
        request_id=body.request_id,
        test_session=body.test_session,
    )


def _check_question_len(question: str, rt: Runtime) -> None:
    limit = rt.settings.max_question_chars
    if len(question) > limit:
        raise HTTPException(422, f"Question is too long (maximum {limit} characters). Please shorten it and try again.")


def _check_room(rt: Runtime) -> None:
    """A full server says so at once: better than taking a question it will time out on."""
    if rt.asking >= rt.settings.max_asking:
        raise HTTPException(503, "We're getting a lot of questions right now. Please try again in a few seconds.", headers={"retry-after": "5"})


async def _events(body: ChatIn, request: Request) -> AsyncIterator[dict[str, Any]]:
    """Admits the question and returns its events: a new run, or the one already answering this request_id."""
    rt = _rt(request)
    once: Once = request.app.state.once
    _check_question_len(body.question, rt)
    await rate_limit(request, rt.cache, rt.settings, body.session_id)
    if body.test_session and not await rt.cache.get(f"testsess:{body.test_session}"):
        body.test_session = ""  # ended, or never started by an administrator: an ordinary question
    key = once.key(body.request_id, body.session_id, body.question)
    if not (body.request_id and await once.known(key)):
        _check_room(rt)

    async def work(emit: Any) -> dict[str, Any]:
        ans = await asyncio.wait_for(_engine(request).ask(_req(body, request), emit), timeout=rt.settings.request_timeout_s)
        return {"type": "answer", "answer": ans.model_dump(mode="json")}

    return once.events(key, work, shared=bool(body.request_id))


@router.post("/chat", response_model=Answer)
async def chat(body: ChatIn, request: Request) -> Any:
    last: dict[str, Any] = {}
    async for ev in await _events(body, request):
        last = ev
    if last.get("type") == "answer":
        return last["answer"]
    if last.get("code") == "timeout":
        raise HTTPException(504, "The answer took too long. Please try again.")
    raise HTTPException(500, "Something went wrong. Please try again.")


@router.post("/chat/stream")
async def chat_stream(body: ChatIn, request: Request) -> StreamingResponse:
    """Server-sent events. "status" and "sources" report progress; exactly one "answer" or "error" ends the stream.
    Clients ignore event types and stages they do not know."""
    events = await _events(body, request)

    async def gen():  # type: ignore[no-untyped-def]
        try:
            async for ev in events:
                if ev["type"] == "error":
                    ev = {**ev, "message": "The answer took too long." if ev.get("code") == "timeout" else "Something went wrong. Please try again."}
                yield f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            await events.aclose()  # type: ignore[attr-defined]

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"cache-control": "no-cache", "x-accel-buffering": "no"})


_OIDC_CACHE: dict[str, Any] = {}


@router.get("/auth/config")
async def auth_config(request: Request) -> dict[str, Any]:
    """Public sign-in settings for the admin console (no secrets): OIDC endpoints from the IdP's discovery document."""
    s = _rt(request).settings
    if not (s.admin_oidc_issuer and s.admin_oidc_audience):
        return {"oidc": None}
    if s.admin_oidc_issuer not in _OIDC_CACHE:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=5) as c:
                d = (await c.get(f"{s.admin_oidc_issuer.rstrip('/')}/.well-known/openid-configuration")).json()
            _OIDC_CACHE[s.admin_oidc_issuer] = {
                "authorization_endpoint": d["authorization_endpoint"],
                "token_endpoint": d["token_endpoint"],
                "end_session_endpoint": d.get("end_session_endpoint"),
            }
        except Exception as exc:
            log.warning("oidc.discovery_failed", error=repr(exc))
            return {"oidc": None}
    return {"oidc": {**_OIDC_CACHE[s.admin_oidc_issuer], "client_id": s.admin_oidc_audience, "scope": "openid email"}}


# Not customer questions: links, credentials, marketing lines, and blog-teaser titles ("SIP vs Lumpsum: Which…?").
_Q_SKIP = re.compile(r"click|here|login|log in|otp|password|pin\b|why choose|why is au|the best bank|what are you waiting|:| vs\.? ", re.I)


def f_on(cfg: dict[str, Any], name: str) -> bool:
    return bool(cfg.get("features", {}).get(name, True))


def _fallback_prompts(cfg: dict[str, Any]) -> list[str]:
    rules = cfg.get("page_prompts", [])
    return list(rules[-1].get("prompts", [])) if rules else []


def page_questions(chunks: list[Any], limit: int = 3) -> list[str]:
    """Customer questions the page itself asks and answers ("Can I break my FD before maturity?"), in page order."""
    out: list[str] = []
    for c in chunks:
        texts = [c.section.split(" › ")[-1]] if c.section else []
        texts += [s.text for s in c.sentences]
        for t in texts:
            t = re.sub(r"\s+", " ", t).strip(" -–:")
            if t.endswith("?") and 15 <= len(t) <= 90 and t[0].isupper() and not _Q_SKIP.search(t) and t not in out:
                out.append(t)
                if len(out) >= limit:
                    return out
    return out


@router.get("/widget/config")
async def widget_config(request: Request, page_url: str | None = None) -> dict[str, Any]:
    rt = _rt(request)
    version, cfg = await rt.config.active()
    prompts: list[str] = []
    by_lang: dict[str, list[str]] = {}
    for p in cfg.get("page_prompts", []):
        if re.search(p["pattern"], page_url or "", re.I):
            prompts = p["prompts"]
            by_lang = {lg: p.get(f"prompts_{lg}") or p["prompts"] for lg in ("en", "hi", "hinglish")}
            break
    # The page's own questions (its FAQ headings, as crawled) come first, so every AU page gets hints that fit it,
    # not only the few page groups configured by hand. Config prompts fill the rest and cover hi/hinglish.
    path = re.sub(r"^https?://[^/]+", "", page_url or "").split("?")[0].strip("/")
    if path and f_on(cfg, "page_questions"):  # the home page keeps the general starter questions
        try:
            own = page_questions(await request.app.state.engine.pages.chunks(page_url))
        except Exception:  # an unindexed page or a vector-store hiccup must not break the widget
            own = []
        if own:
            prompts = list(dict.fromkeys([*own, *(prompts or _fallback_prompts(cfg))]))[:4]
            by_lang = {**by_lang, "en": prompts} if by_lang else {"en": prompts}
    f = cfg.get("features", {})
    gen = f.get("generation", True) and not rt.settings.kill_switch and not request.app.state.engine.breaker.is_open
    return {
        "config_version": version,
        "api_version": "v1",
        "generation": gen,
        "voice_input": bool(f.get("voice_input", True)),
        "voice_output": bool(f.get("voice_output", True)),
        "server_stt": rt.stt.enabled,
        "disclosure": cfg.get("disclosure", {}),
        "prompts": prompts,
        "prompts_by_lang": by_lang,
        "journeys": [{"id": j["id"], "title": j["title"]} for j in jr.journeys(cfg)] if f.get("journeys", True) else [],
        "human": {"label": "Talk to a person", "url": "https://www.au.bank.in/support/contact-us"},
    }


@router.post("/voice/transcribe")
async def transcribe(request: Request, audio: UploadFile = File(...), lang: str = Form("auto"), session_id: str = Form("")) -> dict[str, Any]:
    rt = _rt(request)
    await rate_limit(request, rt.cache, rt.settings, session_id)
    _, cfg = await rt.config.active()
    if not cfg.get("features", {}).get("voice_input", True) or not rt.stt.enabled:
        raise HTTPException(503, "voice input is not available")
    data = await audio.read(rt.settings.stt_max_bytes + 1)
    if len(data) > rt.settings.stt_max_bytes:
        raise HTTPException(413, "audio too long (max ~60 s)")
    ctype = (audio.content_type or "audio/webm").split(";")[0]
    if ctype not in ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/m4a", "audio/aac"):
        raise HTTPException(415, "unsupported audio type")
    try:
        text = await rt.stt.transcribe(data, audio.filename or "speech.webm", ctype, lang)
    except Exception as exc:
        log.warning("stt.failed", error=repr(exc))
        raise HTTPException(502, "could not transcribe audio") from exc
    masked = pii.mask(text)  # audio is never stored; the transcript is masked before it goes anywhere
    return {"text": masked.text, "masked": masked.found}


@router.post("/feedback")
async def feedback(body: FeedbackIn, request: Request) -> dict[str, bool]:
    rt = _rt(request)
    await rt.drain()  # the answer's log row is written after the reply
    await rate_limit(request, rt.cache, rt.settings, "", bucket="w:", per_minute=rt.settings.rate_limit_per_minute * 3)
    async with rt.db.session() as s:
        await s.execute(
            update(Interaction).where(Interaction.id == body.interaction_id).values(feedback=body.rating, feedback_note=pii.mask(body.note or "").text or None)
        )
    return {"ok": True}


@router.post("/feedback/page")
async def page_feedback(body: PageFeedbackIn, request: Request) -> dict[str, Any]:
    """User says the page we chose was wrong and picks another (or none). Queued for admin review only."""
    rt = _rt(request)
    await rt.drain()
    await rate_limit(request, rt.cache, rt.settings, "", bucket="w:", per_minute=rt.settings.rate_limit_per_minute * 3)
    async with rt.db.session() as s:
        it = (await s.execute(select(Interaction).where(Interaction.id == body.interaction_id))).scalar_one_or_none()
        if it is None:
            raise HTTPException(404, "unknown interaction")
        pages = it.pages or []
        urls = [p.get("url") for p in pages]
        # Only pages we actually showed can be chosen: no free-form URLs from the browser.
        if body.chosen_url is not None and body.chosen_url not in urls:
            raise HTTPException(422, "chosen page was not offered")
        shown = (it.citations or [None])[0] or (urls[0] if urls else None)
        if body.chosen_url is not None and body.chosen_url == shown:
            return {"ok": True, "queued": False}
        row = (
            await s.execute(select(PageFeedback).where(PageFeedback.interaction_id == it.id, PageFeedback.source == "user"))
        ).scalar_one_or_none() or PageFeedback(interaction_id=it.id, source="user")
        row.question_masked = it.question_masked
        row.search_query = it.search_query or it.question_masked
        row.lang = it.lang
        row.shown_url = shown
        row.chosen_url = body.chosen_url
        row.chosen_rank = urls.index(body.chosen_url) + 1 if body.chosen_url else None
        row.reason = "user picked another page" if body.chosen_url else "user: none of these pages"
        row.status = "open"
        s.add(row)
        it.feedback = -1
    return {"ok": True, "queued": True}


@router.post("/events")
async def events(body: EventIn, request: Request) -> dict[str, bool]:
    rt = _rt(request)
    await rt.drain()  # the answer's log row is written after the reply
    await rate_limit(request, rt.cache, rt.settings, body.session_id or "", bucket="w:", per_minute=rt.settings.rate_limit_per_minute * 3)
    if body.type in ("citation_open", "highlight", "copy", "share", "calc_change", "calc_recompute", "source_expand") and body.interaction_id:
        # Track widget engagement events cleanly without rejecting new client actions.
        async with rt.db.session() as s:
            s.add(
                NudgeLog(
                    interaction_id=body.interaction_id,
                    action_id=body.action_id or body.type,
                    slot=body.type,
                    trigger="widget" if body.type not in ("citation_open", "highlight") else "citation",
                    lang="-",
                    clicked_at=utcnow(),
                )
            )
    if body.type == "journey_start" and body.action_id:
        _, cfg = await rt.config.active()
        if jr.get(cfg, body.action_id):
            async with rt.db.session() as s:
                s.add(
                    NudgeLog(
                        interaction_id=body.interaction_id or "-", action_id=f"journey:{body.action_id}", slot="journey_start", trigger="journey", lang="-"
                    )
                )
        return {"ok": True}
    if body.type in ("click", "not_now") and body.action_id:
        async with rt.db.session() as s:
            row = (
                await s.execute(select(NudgeLog).where(NudgeLog.interaction_id == body.interaction_id, NudgeLog.action_id == body.action_id).limit(1))
            ).scalar_one_or_none()
            if row:
                row.outcome = "clicked" if body.type == "click" else "not_now"
                row.clicked_at = utcnow() if body.type == "click" else None
        if body.type == "not_now" and body.session_id:
            await _engine(request).not_now(body.session_id, body.action_id, body.interaction_id)
    return {"ok": True}


@router.get("/journeys")
async def journey_list(request: Request, lang: Literal["en", "hi", "hinglish"] = "en") -> list[dict[str, str]]:
    _, cfg = await _rt(request).config.active()
    return jr.listing(cfg, lang)


@router.get("/journeys/{jid}")
async def journey_card(jid: str, request: Request, lang: Literal["en", "hi", "hinglish"] = "en") -> dict[str, Any]:
    """The journey's steps (questions and tap options) as a card."""
    _, cfg = await _rt(request).config.active()
    c = jr.card(cfg, jid, lang) if re.fullmatch(r"[a-z0-9_]{1,40}", jid) else None
    if c is None:
        raise HTTPException(404, "unknown journey")
    return c.model_dump()


@router.post("/journey", response_model=Answer)
async def journey(body: JourneyIn, request: Request) -> Answer:
    """Guided journey result: products the person may be eligible for, cited rates and checklists, one next step."""
    rt = _rt(request)
    await rate_limit(request, rt.cache, rt.settings, body.session_id)
    try:
        return await _engine(request).journey(body.id, body.answers, body.lang, body.session_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown journey") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/eligibility")
async def eligibility(body: EligibilityIn, request: Request) -> dict[str, Any]:
    rt = _rt(request)
    await rate_limit(request, rt.cache, rt.settings, "", bucket="w:", per_minute=rt.settings.rate_limit_per_minute * 3)
    _, cfg = await rt.config.active()
    valid = {q["id"]: set(q["options"]) for q in cfg.get("eligibility", {}).get("questions", [])}
    if any(k not in valid or v not in valid[k] for k, v in body.answers.items()):
        raise HTTPException(422, "unknown eligibility answer")
    sess = await _engine(request)._session(body.session_id)
    if body.answers.get("age") == "under_18" and body.session_id:
        # Re-read and merge so concurrent chat/not_now writes are never clobbered.
        latest = await _engine(request)._session(body.session_id)
        latest["minor"] = True  # minors mode: product buttons and suggestions switch off for this session
        await rt.cache.set(session_key(body.session_id), latest, rt.settings.session_ttl_s)
        sess = latest
    products = match_eligibility(cfg, body.answers)
    async with rt.db.session() as s:
        for p in products:
            url = rt.rules.normalize(p["url"])
            facts = (await s.execute(select(FactRow).where(FactRow.url == url).limit(40))).scalars().all()
            bal = next((f for f in facts if f.attribute == "min_balance"), None)
            rate = next((f for f in facts if f.attribute == "interest_rate" and f.unit == "%"), None)
            p["facts"] = [
                {"label": "Minimum balance", "value": bal.value, "quote": bal.sentence, "url": url} if bal else None,
                {"label": "Interest rate", "value": rate.value, "quote": rate.sentence, "url": url} if rate else None,
            ]
            p["facts"] = [f for f in p["facts"] if f]
    note = {
        "en": "General information, not personalised advice. Final eligibility is decided by AU when you apply.",
        "hi": "यह सामान्य जानकारी है, व्यक्तिगत सलाह नहीं। अंतिम पात्रता आवेदन के समय AU तय करता है।",
        "hinglish": "Ye general information hai, personal advice nahi. Final eligibility apply karne par AU decide karta hai.",
    }[body.lang]
    return {"products": products, "note": note, "minor_mode": bool(sess.get("minor"))}


@router.get("/sources/{sentence_id}")
async def source_context(sentence_id: str, request: Request) -> dict[str, Any]:
    """Reader view for the citation drawer: the cited sentence with its surrounding text."""
    if not re.fullmatch(r"[a-f0-9]{20}:\d{1,4}", sentence_id):
        raise HTTPException(400, "bad id")
    rt = _rt(request)
    chunk = await rt.vectors.get_chunk(sentence_id.split(":")[0])
    if chunk is None:
        raise HTTPException(404, "source not found (the page may have changed since)")
    return {
        "url": chunk.url,
        "title": chunk.title,
        "section": chunk.section,
        "crawled_at": chunk.crawled_at,
        "sentences": [{"id": s.id, "text": s.text, "cited": s.id == sentence_id} for s in chunk.sentences],
    }


@router.get("/pages/view")
async def page_view(url: str, request: Request) -> dict[str, Any]:
    """Reader view of an indexed page (text as indexed, in order). Used by the demo host page and for
    previews on sites where the widget is not installed. Only pages in the index are served."""
    rt = _rt(request)
    norm = rt.rules.normalize(url)
    ok, _ = rt.rules.is_allowed(norm)
    if not ok:
        raise HTTPException(400, "not an AU page")
    from saarthi.ingest.pipeline import page_id

    chunks = await rt.vectors.scroll_page(page_id(norm))
    if not chunks:
        raise HTTPException(404, "page not indexed")
    sections: list[dict[str, Any]] = []
    for c in sorted(chunks, key=lambda c: c.position):
        sections.append({"section": c.section, "sentences": [{"id": s.id, "text": s.text} for s in c.sentences]})
    return {"url": norm, "title": chunks[0].title, "crawled_at": chunks[0].crawled_at, "sections": sections}
