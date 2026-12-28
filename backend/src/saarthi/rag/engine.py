"""The answer engine: guard → route → understand → retrieve → generate → verify → compose → log."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, select

from saarthi import agent as ag
from saarthi import privacy as pii
from saarthi.agent import bank_tools, catalog, people
from saarthi.agent import loop as ag_loop
from saarthi.agent import router as tool_router
from saarthi.calculators import planning
from saarthi.conversion import cards as conv
from saarthi.conversion import journeys as jr
from saarthi.conversion import products as prod
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Chunk, Citation, Intent, Lang, PageHit, RetrievedChunk, Sentence, source_kind
from saarthi.factsheets import store
from saarthi.ingest.facts import pages_agree, stale_dates
from saarthi.lang import content_terms, correct_spelling, detect_lang, hinglish_to_english
from saarthi.ops import calls, spend
from saarthi.ops import metrics as m
from saarthi.providers.llm import LLMResult, RateLimited, parse_json
from saarthi.rag import blocks as blk
from saarthi.rag import (
    evidence,
    goal_fastpath,
    intent,
    loan_rates,
    named_pages,
    other_banks,
    prompts,
    rate_overview,
    rate_tables,
    savings_overview,
    third_party,
    tool_fastpaths,
    trace,
    verify,
)
from saarthi.rag.compare import facets
from saarthi.rag.hindi_units import hindi_units, plain_labels
from saarthi.rag.links import highlight_url
from saarthi.rag.messages import msg
from saarthi.rag.retriever import _RATE_Q, Retriever, internal_list
from saarthi.rag.router import RouteDecision, lives_abroad, route
from saarthi.rag.tenure import asked_category, asked_tenure, matching_rows, row_category, special_row, special_slab
from saarthi.rag.verify import CITE, few_citations, reason_code, verify_answer
from saarthi.runtime import Runtime
from saarthi.security.injection import detect
from saarthi.storage.db import ConflictRow, CrawlEvent, FactRow, Interaction, NudgeLog, RequestTrace

# A prompt change must not serve answers written under the old prompt (or old answer cards) from the cache.
_PROMPT_REV = hashlib.sha256(
    Path(prompts.__file__).read_bytes()
    + Path(rate_overview.__file__).read_bytes()
    + Path(rate_tables.__file__).read_bytes()
    + Path(savings_overview.__file__).read_bytes()
    + Path(tool_fastpaths.__file__).read_bytes()
    + Path(goal_fastpath.__file__).read_bytes()
    + Path(other_banks.__file__).read_bytes()
    + Path(bank_tools.__file__).read_bytes()
    + Path(planning.__file__).read_bytes()
    + Path(loan_rates.__file__).read_bytes()
    + Path(intent.__file__).read_bytes()
    + Path(verify.__file__).read_bytes()
    + Path(ag.__file__).read_bytes()
    + Path(ag_loop.__file__).read_bytes()
    + Path(evidence.__file__).read_bytes()
    + Path(blk.__file__).read_bytes()
).hexdigest()[:12]
log = structlog.get_logger(__name__)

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


@dataclass
class Evidence:
    """One round of retrieval, as the model and the checks see it."""

    sources: list[dict[str, Any]]
    sid_map: dict[str, dict[str, Any]]
    neighbours: dict[str, list[str]]
    tables: list[evidence.SourceTable]
    payload: list[dict[str, Any]]
    sid_of: dict[str, str]
    context: dict[str, str]
    rows: list[str]


def session_key(session_id: str) -> str:
    return "sess:" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


_COMPARE_LIST = re.compile(r"\b(?:compare|comparison of|difference between|differences between|choose between|vs\.?|versus)\b\s*(.+)", re.I)
_LIST_SPLIT = re.compile(r"\s*(?:,|\band\b|\bor\b|\bvs\.?\b|\bversus\b|/|&)\s*", re.I)
_SHARED_NOUN = re.compile(
    r"\b((?:savings?|current|salary|fixed|recurring|deposit|credit|debit|loan)\b[\w\s]*?(?:accounts?|deposits?|cards?|loans?|fds?|rds?))\s*[?.!]*$", re.I
)


def compared_items(question: str) -> list[str]:
    """ "Compare A, B and C savings accounts" → one search per named item ("A savings account", …), so every item
    gets its own sources instead of one item's page filling the context. Nothing product-specific is listed here."""
    m = _COMPARE_LIST.search(question)
    if not m:
        return []
    tail = m.group(1).strip()
    noun_m = _SHARED_NOUN.search(tail)
    noun = noun_m.group(1).strip() if noun_m else ""
    body = tail[: noun_m.start()] if noun_m else tail
    body = re.sub(r"[?.!]+$", "", body)
    items = [x.strip(" '\"") for x in _LIST_SPLIT.split(body) if x and x.strip(" '\"")]
    items = [x for x in items if 1 <= len(x.split()) <= 5]
    if len(items) < 2 or len(items) > 4:
        return []
    return [f"{x} {noun}".strip() for x in items][:3]


class Engine:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        self.retriever = Retriever(rt)
        self.breaker = m.CircuitBreaker()
        self._conflicts: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})
        self.content_rev = -1  # last content-changing crawl event; part of the answer-cache key
        self.pages = jr.PageReader(rt)  # page sections and rate tables for journeys
        self._synced_at = 0.0

    async def sync(self, force: bool = False) -> None:
        """Pick up work done by other processes (the nightly crawl task, admin approvals) within a minute.

        When pages were added, changed or removed, cached answers are retired (new cache key) and the
        conflict list is reloaded, so nobody is served yesterday's rate from cache.
        """
        if not force and time.monotonic() - self._synced_at < 60:
            return
        self._synced_at = time.monotonic()
        await self.rt.pins.refresh(self.rt.db)
        try:
            async with self.rt.db.session() as s:
                rev = (
                    await s.execute(select(func.max(CrawlEvent.id)).where(CrawlEvent.kind.in_(("new", "changed", "removed", "fact_changed", "fact_removed"))))
                ).scalar_one()
        except Exception as exc:
            log.warning("engine.sync_failed", error=repr(exc))
            return
        rev = int(rev or 0)
        if rev != self.content_rev:
            self.content_rev = rev
            self.pages.clear()
            await self.refresh_conflicts()

    # ------------------------------------------------------------------ public
    async def ask(self, req: AskRequest, emit: Emit | None = None) -> Answer:
        self.rt.asking += 1  # content updates wait while a customer is being answered
        iid, s, ans = uuid.uuid4().hex, self.rt.settings, None
        with calls.budget(s.ask_max_calls, s.ask_deadline_s) as spent, trace.capture() as t:
            try:
                ans = await self._ask(req, iid, emit)
                return ans
            finally:
                self.rt.asking -= 1
                self.rt.defer(self._record(iid, req, ans, spent, t))

    async def _record(self, iid: str, req: AskRequest, ans: Answer | None, spent: calls.Budget, t: dict[str, Any]) -> None:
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
            async with self.rt.db.session() as s:
                s.add(
                    RequestTrace(
                        id=iid,
                        request_id=req.request_id,
                        test=req.test_session,
                        status=status,
                        total_ms=total,
                        data=data,
                        detail=json.loads(json.dumps(t["stages"], ensure_ascii=False, default=str)) if req.test_session else None,
                    )
                )
        except Exception as exc:
            log.warning("trace.log_failed", error=repr(exc))
        if req.test_session and ans:
            from saarthi.evals.judge import score_answer

            await score_answer(self.rt, iid, pii.mask(req.question).text, ans)

    async def _ask(self, req: AskRequest, iid: str, emit: Emit | None = None) -> Answer:
        t0 = time.perf_counter()
        timings: dict[str, float] = {}
        usage = Usage()
        emit = emit or _noop

        raw_q = req.question
        limit = self.rt.settings.max_question_chars
        truncated = len(raw_q) > limit
        version, cfg = await self.rt.config.active()
        sess = await self._session(req.session_id)
        before = str((sess.get("turns") or [{}])[-1].get("q") or "")
        finder = self.rt.pii if cfg.get("features", {}).get("pii_model", True) else None
        masked = pii.mask(raw_q[:limit], before) if finder is None else await self.rt.compute.run(partial(pii.mask, raw_q[:limit], before, model=finder))
        question = masked.text.strip()
        lang = Lang(req.lang) if req.lang in ("en", "hi", "hinglish") else detect_lang(question)
        notices: list[str] = []
        if truncated:
            notices.append(
                {
                    "en": f"Your question was shortened to the first {limit} characters before answering.",
                    "hi": f"जवाब देने से पहले आपका सवाल पहले {limit} अक्षरों तक छोटा किया गया है।",
                    "hinglish": f"Jawab dene se pehle aapka sawal pehle {limit} characters tak chhota kiya gaya hai.",
                }[lang.value]
            )
        if masked.has_credentials:
            notices.append(pii.credential_notice(masked.found, lang.value))
            m.BLOCKED.labels("credentials").inc()

        model_reads = (
            bool(cfg.get("features", {}).get("generation", True)) and not self.rt.settings.kill_switch and not self.rt.llm_is_fake and not self.breaker.is_open
        )
        decision = route(question, cfg, has_history=bool(sess.get("turns")), model_reads=model_reads)
        trace.note(
            "route",
            intent=decision.intent.value,
            labels=list(decision.labels),
            topic=(decision.topic or {}).get("id") if decision.topic else None,
            journey=decision.journey,
            troubleshoot=bool(decision.troubleshoot),
            lang=lang.value,
        )
        if decision.minor:
            sess["minor"] = True
        await emit({"type": "status", "stage": "understanding"})

        ans: Answer
        if pii.only_secret(question):
            ans = Answer(status=AnswerStatus.REDIRECTED, intent=Intent.SECURE_CHANNEL, lang=lang, text=msg("credentials_only", lang.value))
        elif decision.intent == Intent.ATTACK:
            m.BLOCKED.labels("injection").inc()
            ans = Answer(
                status=AnswerStatus.REFUSED,
                intent=Intent.ATTACK,
                lang=lang,
                text=msg("refuse_attack", lang.value),
                followups=self._default_prompts(cfg, req.page_url, lang)[:3],
            )
        elif decision.intent == Intent.SECURE_CHANNEL and decision.secure_intent:
            card, buttons = conv.channel_card(decision.secure_intent, cfg)
            if decision.secure_intent.get("start_button") and not sess.get("minor"):
                # "Book an FD for me": the product's own self-service start page, ahead of the channels
                pid = prod.first_named_product(cfg, question)
                buttons = prod.next_steps(cfg, pid, lang.value, suppressed=set(sess.get("not_now", [])), limit=1) + buttons
            ans = Answer(
                status=AnswerStatus.REDIRECTED,
                intent=Intent.SECURE_CHANNEL,
                lang=lang,
                text=decision.secure_intent.get(f"message_{lang.value}") or decision.secure_intent.get("message", msg("human", lang.value)),
                cards=[card],
                actions=buttons,
            )
        elif decision.troubleshoot:
            # "My card isn't working": which problem is it? Each choice asks a specific question, answered from AU's
            # pages (or sent to the secure-channel path). The chooser states no facts of its own.
            ts = decision.troubleshoot
            pick = lambda d: d.get(lang.value) or d.get("en", "") if isinstance(d, dict) else str(d)  # noqa: E731
            options = [{"label": pick(o["label"]), "ask": pick(o["ask"])} for o in ts.get("options", [])]
            ts_card, ts_buttons = conv.channel_card(ts, cfg) if ts.get("channels") else (None, [])
            ans = Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.INFORMATION,
                lang=lang,
                text=ts.get(f"prompt_{lang.value}") or ts.get("prompt", ""),
                cards=[Card(type="chooser", title="", data={"id": ts.get("id"), "options": options}), *([ts_card] if ts_card else [])],
                actions=ts_buttons,
                verified=True,
            )
        elif decision.intent == Intent.HUMAN:
            card, buttons = conv.channel_card({"channels": ["helpline", "branch", "grievance"]}, cfg)
            ans = Answer(status=AnswerStatus.REDIRECTED, intent=Intent.HUMAN, lang=lang, text=msg("human", lang.value), cards=[card], actions=buttons)
        elif decision.intent == Intent.GREETING:
            ans = Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.GREETING,
                lang=lang,
                text=msg("greeting", lang.value),
                cards=[jr.list_card(cfg, lang.value)] if self._journeys_on(cfg) and jr.journeys(cfg) and not sess.get("minor") else [],
                followups=self._default_prompts(cfg, req.page_url, lang)[:4],
                verified=True,
            )
        elif decision.intent == Intent.OUT_OF_SCOPE:
            ans = Answer(
                status=AnswerStatus.REFUSED,
                intent=Intent.OUT_OF_SCOPE,
                lang=lang,
                text=other_banks.decline(decision.other_bank, lang.value) if decision.other_bank else msg("out_of_scope", lang.value),
                followups=self._default_prompts(cfg, req.page_url, lang)[:3],
            )
        elif (
            decision.journey
            and decision.journey_only
            and not model_reads  # the agent decides when a guided journey helps, and fills in what it knows
            and not sess.get("minor")
            and self._journeys_on(cfg)
            and (jc := jr.card(cfg, decision.journey, lang.value))
        ):
            ans = Answer(status=AnswerStatus.ANSWERED, intent=Intent.JOURNEY, lang=lang, text=jc.data.get("intro") or jc.title, cards=[jc], verified=True)
        elif decision.eligibility and not sess.get("minor") and not self._journeys_on(cfg):
            ans = Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.INFORMATION,
                lang=lang,
                text=msg("eligibility", lang.value),
                cards=[conv.eligibility_card(cfg, lang.value)],
                verified=True,
            )
        else:
            other = decision.other_bank
            au_question = other_banks.for_au(question, other) if other else question
            ans = await self._information(req, au_question, lang, decision, cfg, version, sess, usage, timings, emit)
            if other and ans.intent == Intent.INFORMATION:
                # Said by us, not left to the model: every answer that touches another bank starts by saying whose facts these are
                said = ans.lang.value
                found = ans.status == AnswerStatus.ANSWERED
                ans.text = f"{other_banks.lead(other, said)}\n\n{ans.text}" if found else other_banks.decline(other, said)

        ans.notices = notices + ans.notices
        ans.question_masked = question if masked.found else None
        if not (decision.topic and decision.topic.get("minor")) and not decision.troubleshoot:
            await self._next_steps(ans, question, decision, cfg, sess, quiet=masked.has_credentials or bool(pii.HIDDEN.search(question)))
        if decision.topic:
            # A topic route adds its configured official buttons / channels to the generated, cited answer.
            f = decision.topic
            route_card: Card | None = None
            buttons = []
            if f.get("channels"):
                route_card, buttons = conv.channel_card(f, cfg)
            if not sess.get("minor"):
                buttons = conv.pick_actions(f.get("actions", []), cfg, suppressed=set(), limit=1, lang=lang.value) + buttons
            if any(b.kind != "channel" for b in buttons):
                # the route's own official page is this answer's one next step
                ans.actions = [a for a in ans.actions if a.kind == "channel"]
                ans.suggestion = None
            ans.actions = [*buttons, *[a for a in ans.actions if a.id not in {b.id for b in buttons}]]
            if route_card:
                ans.cards.append(route_card)
        # Every information reply leaves the customer somewhere to go next. Secure-channel and human hand-offs stay
        # focused on the official channels (no suggestions during a lost-card or fraud moment).
        if (
            not ans.followups
            and not sess.get("minor")  # "How much extra do senior citizens get?" is no help to a 16-year-old
            and not sess.get("_reply_in")  # the ready-made ones are in English and Hindi only
            and not decision.troubleshoot
            and ans.intent == Intent.INFORMATION
            and ans.status in (AnswerStatus.NOT_FOUND, AnswerStatus.SEARCH_ONLY, AnswerStatus.ANSWERED)
        ):
            # about what was just asked ("home loan" → documents, charges), not whichever page the chat was opened on
            subject = prod.without(cfg, f"{ans.search_query or ''} {question}", _refused_products(sess, cfg))
            about = [subject.lower().replace(" ", "-"), ans.citations[0].url if ans.citations else "", req.page_url or ""]
            ans.followups = self._default_prompts(cfg, about, lang)[:3]
        # A suggested question that only repeats the one just answered ("senior citizen FD rate?" after the senior FD
        # rates) is noise.
        ans.followups = [f for f in ans.followups if not _same_question(f, question)]
        ans.interaction_id = iid
        ans.timings_ms = {**timings, "total": round((time.perf_counter() - t0) * 1000, 1)}
        ans.cost_usd = round(usage.cost, 6)
        await spend.add(self.rt, usage.cost)
        if sess.get("minor") or ans.intent in (Intent.SECURE_CHANNEL, Intent.HUMAN, Intent.ATTACK, Intent.OUT_OF_SCOPE):
            ans.suggestion = None
            ans.journeys = []
            self_service = bool(decision.secure_intent and decision.secure_intent.get("start_button")) and not sess.get("minor")
            ans.actions = [a for a in ans.actions if a.kind == "channel" or (self_service and a.role == "start")]
        await self._remember(req.session_id, sess, question, ans)
        # The log write (and its masking) runs after the reply: a slow disk or database never delays the answer.
        self.rt.defer(self._log(iid, req, question, ans, usage, masked.found + decision.labels, versions=self._versions(version)))
        m.REQUESTS.labels(ans.intent.value, ans.status.value, ans.lang.value).inc()
        m.LATENCY.observe(ans.timings_ms["total"] / 1000)
        return ans

    async def _understand(self, req, question, lang, history, usage, generation_on, read=None, aim="") -> tuple[str, list[str], str, Lang]:  # type: ignore[no-untyped-def]
        """Rewrite the question into an English search query (+ sub-questions, topic); may upgrade EN to Hinglish.
        The model's reading of what the customer wants (rag/intent.py) is put into `read["intent"]`."""
        search_query, subs, topic = question, [], ""
        # The understand call (rewrite, follow-up resolution, splitting) is skipped for short, self-contained
        # questions: rules handle them (the Hindi/Hinglish word map below for those), saving a model call.
        words = len(question.split())
        # A question told through the customer's own situation ("I have ₹11 lakh…", "I am 62…") searches far better as
        # the products and facts it needs, without the personal figures diluting relevance (see _PERSONAL).
        needs_llm = bool(history) or words > 14 or bool(_MULTI.search(question)) or (lang != Lang.EN and words > 8) or bool(_PERSONAL.search(question))
        # A shortcut could answer it, but its words leave room for another meaning: the model decides what is asked.
        # Everything else is read too, except a plain rate / amount / tenure question: what the customer wants decides
        # who answers (page facts or the agent with its tools), and that must not depend on English keywords.
        needs_llm = needs_llm or not intent.plain_ask(question)
        if not needs_llm:
            search_query = correct_spelling(question)
        elif generation_on and not self.breaker.is_open:
            try:
                r = await calls.call(
                    self.rt.llm,
                    "read",
                    prompts.understand_messages(question, history, aim),
                    reason="what is asked, and what to look up",
                    model=self.rt.settings.llm_model_fast,
                    json_mode=True,
                    max_tokens=500,
                    timeout=5,
                    total=8,  # without a reading the question itself is searched
                )
                usage.add(r, self.rt.settings.llm_prices)
                u = parse_json(r.text)
                search_query = str(u.get("search_query") or question)[:300]
                subs = [str(s)[:200] for s in (u.get("sub_questions") or [])][:3]
                topic = str(u.get("topic") or "")[:60]
                if read is not None:
                    read["intent"] = intent.parse(u, question)
                    read["aim"] = pii.mask(str(u.get("aim") or "")).text.strip()[:160]
                # Script detection decides Hindi (Devanagari) vs Roman text; the model may only upgrade
                # Roman text that looked English to Hinglish.
                if req.lang == "auto" and lang == Lang.EN and u.get("language") == "hinglish":
                    lang = Lang.HINGLISH
                # Marathi, Tamil, …: the answer is written in it; buttons and cards stay in Hindi or English
                if read is not None and req.lang == "auto" and (name := str(u.get("language") or "").strip().title()) in _OTHER_LANGUAGES:
                    read["reply_in"] = name
            except Exception as exc:
                m.LLM_ERRORS.labels(self.rt.settings.llm_model_fast).inc()
                log.warning("understand.failed", error=repr(exc))
                trace.note("model_error", stage_of="understand", error=repr(exc)[:300])
        if search_query == question and lang in (Lang.HINGLISH, Lang.HI):
            search_query = hinglish_to_english(question)
        # AU's rate tables list tenures in months ("12 Months 1 Day to 15 Months"); a question in years ("1 year",
        # "2 saal") is matched far better when the search also carries the month figure.
        # "in simple words", "explain like I'm new", "aasan bhasha mein": how to answer, not what to search for.
        stripped = _STYLE.sub(" ", search_query).strip(" ,.?")
        if _STYLE.search(search_query) and stripped and len(stripped.split()) >= 2:
            search_query = re.sub(r"\s+", " ", stripped)
        months = asked_tenure(question, search_query)
        # AU's tables are in months: "3 years" becomes "36 months" (replaced, not appended: "3 years 36 months" would read
        # as 72 months)
        if months and months >= 12 and months == int(months) and not re.search(r"\bmonths?\b", search_query, re.I):
            search_query = re.sub(r"\b\d+(?:\.\d+)?\s*(?:years?|yrs?|saal)\b", " ", search_query, flags=re.I)
            search_query = re.sub(r"\b(?:one|two|three|four|five|ten)\s+years?\b|\ba\s+year\b", " ", search_query, flags=re.I)
            search_query = re.sub(r"\s+", " ", search_query).strip()
            search_query = f"{search_query} {int(months)} months"
        # AU's tables call the non-senior rate "Retail"; "regular customer" alone only finds the senior table (the
        # follow-up rewrite often still carries "senior" over from the last turn).
        if asked_category(question, search_query) == "regular":
            search_query = re.sub(r"\bsenior( citizens?)?\b|\bregular\b|\bcustomers?\b", " ", search_query, flags=re.I)
            search_query = re.sub(r"\s+", " ", f"{search_query} retail").strip()
        if not subs:
            subs = compared_items(question)
        trace.note("understand", search_query=search_query, sub_questions=subs, topic=topic, lang=lang.value, model_rewrite=needs_llm)
        return search_query, subs, topic, lang

    def _not_banking(self, want: intent.Intent, lang: Lang, cfg: dict[str, Any]) -> Answer:
        """A question the model read as a scam report, a question about this chat, or somebody else's work: fixed wording."""
        status, kind, key = _SCOPES[want.scope]
        text = msg(key, lang.value).format(days=self.rt.settings.log_retention_days)
        card, buttons = conv.channel_card({"channels": ["report_fraud", "helpline", "cybercrime"]}, cfg) if kind == Intent.SECURE_CHANNEL else (None, [])
        return Answer(status=status, intent=kind, lang=lang, text=text, cards=[card] if card else [], actions=buttons, verified=True)

    async def probe(self, question: str, session_id: str = "", *, use_llm: bool = True) -> dict[str, Any]:
        """Everything up to generation (mask → route → understand → retrieve → gate), for the retrieval benchmark."""
        q = pii.mask(question[: self.rt.settings.max_question_chars]).text.strip()
        _, cfg = await self.rt.config.active()
        lang = detect_lang(q)
        decision = route(q, cfg)
        out: dict[str, Any] = {"intent": decision.intent.value, "lang": lang.value}
        if decision.intent != Intent.INFORMATION or (decision.journey_only and self._journeys_on(cfg)):
            status = {"attack": "refused", "out_of_scope": "refused", "secure_channel": "redirected", "human": "redirected"}.get(
                decision.intent.value, "answered"
            )
            return {**out, "status": status, "urls": [], "top": None}
        sess = await self._session(session_id)
        usage = Usage()
        sq, subs, _, lang = await self._understand(AskRequest(question=q, session_id=session_id), q, lang, sess.get("turns", [])[-3:], usage, use_llm)
        if decision.topic and decision.topic.get("search"):
            sq = str(decision.topic["search"])
        if detect(sq).is_attack:
            return {**out, "status": "refused", "urls": [], "top": None}
        queries = [sq, *subs] + ([q] if q.lower() != sq.lower() else [])
        fc = facets(q) or facets(sq) or companions(q, sq, cfg)
        chunks = await self.retriever.search(queries, sq, k=self.rt.settings.context_k + (2 if subs or fc else 0), facets=fc)
        best = max((c.rerank_score or -99 for c in chunks), default=-99)
        passes = bool(chunks) and best >= self.retriever.gate
        return {
            **out,
            "lang": lang.value,
            "search_query": sq,
            "status": "answered" if passes else "not_found",
            "urls": [c.chunk.url for c in chunks],
            "top": round(best, 3),
            "cost_usd": usage.cost,
        }

    # ------------------------------------------------------------------ information path
    async def _information(self, req, question, lang, decision: RouteDecision, cfg, version, sess, usage, timings, emit) -> Answer:  # type: ignore[no-untyped-def]
        features = cfg.get("features", {})
        generation_on = features.get("generation", True) and not self.rt.settings.kill_switch
        m.KILL.set(1 if generation_on else 0)
        if generation_on and await spend.over_budget(self.rt):
            generation_on = False  # the day's model budget is used up: search-only until midnight IST
            m.BUDGET_CAPPED.inc()
        history = sess.get("turns", [])[-6:]
        await self.sync()

        note = other_banks.note(decision.other_bank) if decision.other_bank else ""
        cache_enabled = bool(features.get("answer_cache", True)) and not history and not req.simple and not note
        norm = _cache_norm(question) if cache_enabled else ""

        def _make_cache_key(lg: Lang) -> str:
            return (
                "ans:"
                + hashlib.sha256(
                    f"{version}|{_PROMPT_REV}|{self.rt.vectors.collection}|{self.content_rev}|{self.rt.pins.revision}|{lg.value}|{norm}".encode()
                ).hexdigest()[:40]
            )

        cache_key = _make_cache_key(lang) if cache_enabled else None
        if cache_key and generation_on and (cached := await self.rt.cache.get(cache_key)):
            m.CACHE_HITS.inc()
            _restore_people(sess, cached)
            return _restore_cached_answer(cached)

        # 1. understand
        t = time.perf_counter()
        orig_lang = lang
        read: dict[str, Any] = {}
        search_query, subs, topic, lang = await self._understand(req, question, lang, history, usage, generation_on, read, str(sess.get("aim") or ""))
        want: intent.Intent | None = read.get("intent")
        reply_in: str = read.get("reply_in", "")
        sess["_reply_in"] = reply_in
        if read.get("aim"):
            sess["aim"] = read["aim"]  # what they are trying to get done: the next message is read in its light
        if (
            want
            and want.kind == "other"
            and want.need in ("", "fact", "calculate")
            and rate_overview.calc_asked(question, planned=True)
            and _RATE_WORD.search(question)
        ):
            want = replace(want, kind="rates")  # "FD rate for my mom, 2 years, 5 lakh": a rate, an amount and a tenure are a deposit sum
        # Who this is for, and what they said about that person: "for my mother, 65" must not follow into "and for me?"
        pretends = bool(
            want
            and (want.person or sess.get("person") or "self") == "self"
            and (((sess.get("people") or {}).get("self") or {}).get("age") or 99) < 18 <= (want.facts.get("age") or 0)
        )
        switched = people.update(sess, want.person, want.facts) if want else False
        customer = people.current(sess)
        their_category = people.category(customer)
        _update_refused(sess, cfg, question, want)
        if (customer.get("age") or 99) < 18 and (sess.get("person") or "self") == "self":
            sess["minor"] = True  # no apply buttons or product suggestions from here on
        if pretends:  # "ok, pretend I am 25"
            return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=msg("age_kept", lang.value), verified=True)
        trace.note("intent", read=vars(want) if want else None, person=sess.get("person"), customer=customer)
        if cache_enabled and lang != orig_lang:
            cache_key = _make_cache_key(lang)
            if generation_on and (cached := await self.rt.cache.get(cache_key)):
                m.CACHE_HITS.inc()
                _restore_people(sess, cached)
                return _restore_cached_answer(cached)
        if want and want.scope in _SCOPES:
            return self._not_banking(want, lang, cfg)
        if (
            want
            and sess.get("minor")
            and want.area in ("loans", "cards")
            and (sess.get("person") or "self") == "self"
            and _APPLY.search(f"{question} {search_query}")
        ):
            return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=msg("adults_apply", lang.value), verified=True)
        if decision.topic and decision.topic.get("search"):
            search_query = str(decision.topic["search"])  # a topic route names the pages to search; the question stays a query too
        if detect(search_query).is_attack:
            m.BLOCKED.labels("injection_rewrite").inc()
            return Answer(status=AnswerStatus.REFUSED, intent=Intent.ATTACK, lang=lang, text=msg("refuse_attack", lang.value))
        sess["_last_search"] = search_query
        timings["understand"] = round((time.perf_counter() - t) * 1000, 1)
        m.STAGE.labels("understand").observe(timings["understand"] / 1000)

        # 2. retrieve
        await emit({"type": "status", "stage": "searching"})
        t = time.perf_counter()
        queries = [search_query, *subs]
        if question.lower() != search_query.lower():
            queries.append(question)
        ranked_pages: list[dict[str, Any]] = []
        # A comparison is searched per product (rag/compare.py), so each product's own page is in the context.
        # A comparison is searched per product; a question whose answer has conditions on other pages ("break an FD"
        # → the 7-day rule on the rates page) is searched per condition too (companion_searches in runtime config).
        fc = facets(question) or facets(search_query) or companions(question, search_query, cfg)
        chunks = await self.retriever.search(queries, search_query, k=self.rt.settings.context_k + (2 if subs or fc else 0), pages_out=ranked_pages, facets=fc)

        # A product the customer names is answered from its own page: near-identical cards and accounts crowd each other out
        if own := await named_pages.own_passages(self.rt, self.pages, search_query, facets(question) or facets(search_query)):
            top, had = max((c.score for c in chunks), default=0.0), {c.id for c in own}
            best_rr = max([self.retriever.gate, *(c.rerank_score or -99 for c in chunks)])
            chunks = [*(RetrievedChunk(chunk=c, score=top, rerank_score=best_rr) for c in own), *(c for c in chunks if c.chunk.id not in had)]

        # Its fees, limits and benefits too: the passages that fit a question best can leave out the lounge visits
        named = store.mentioned(await store.all_sheets(self.rt), f"{search_query} {question}")
        live = await asyncio.gather(*(store.live_facts(self.pages, s) for s in named))
        facts = [(s, store.about(f, f"{search_query} {question}")) for s, f in zip(named, live, strict=True) if f]
        kind = next((p.id for p in catalog.find(search_query) if p.area == "cards"), "")
        if kind and not named and want and (want.need == "fact" or _EXTREME.search(search_query)):  # one point over all of them, not a choice among them
            if table := await store.across(self.pages, await store.all_sheets(self.rt), kind, search_query):
                facts = [table]

        made_up = await named_pages.unknown(self.rt, search_query, [c.chunk for c in chunks])
        if made_up:  # the general rate answer would read as if the product existed: the model says it does not
            note = f"{note}\n\n{named_pages.UNKNOWN_NOTE.format(name=made_up)}".strip()

        trace.note("retrieve", queries=queries, facets=fc, chunks=trace.chunks_summary(chunks), gate=self.retriever.gate)

        def done(a: Answer, path: str = "model") -> Answer:
            trace.note("answer_path", path=path, status=a.status.value)
            log.info(
                "answer.path",
                path=path,
                status=a.status.value,
                intent=want.kind if want else "",
                need=want.need if want else "",
                area=want.area if want else "",
            )
            a.pages = _page_hits(ranked_pages, a)
            a.search_query = search_query
            if a.lang != Lang.EN:
                a.text = plain_labels(a.text)
            if a.lang == Lang.HI:
                a.text = hindi_units(a.text)  # after the checks: "24 Months 1 Day to 30 Months" reads as Hindi
            if a.status == AnswerStatus.ANSWERED:
                if (customer.get("age") or 99) < 18 and want and want.area in ("loans", "cards") and "18" not in a.text:
                    a.text = f"{msg('adults_only', lang.value)}\n\n{a.text}"
                if line := third_party.notice(search_query, a.lang):
                    a.text = f"{a.text.rstrip()}\n\n{line}"
            return a

        timings["retrieve"] = round((time.perf_counter() - t) * 1000, 1)
        m.STAGE.labels("retrieve").observe(timings["retrieve"] / 1000)

        # Deterministic rate, savings-overview, comparison and calculator fast paths (zero LLM calls; work even if LLM is down).
        agent_loop_on = bool(features.get("agent_loop", False))
        prev_slots = ag.load_slots(sess)
        prev_pending = ag.load_pending(sess)
        if their_category or switched:
            prev_slots.customer_category = their_category  # type: ignore[assignment]  # this person's, not the last one's
        # A follow-up to something the agent worked out ("what if my wife earns 60,000 too?", "and for 15 years?") goes back
        # to the agent with that calculation's inputs. The shortcuts see one question at a time: they would take the
        # wife's salary for the loan amount.
        plan: list[dict[str, Any]] = list(sess.get("plan") or [])
        changes = intent.changes_plan(question, plan)  # plain wordings are not read by the model, so `want` may be None
        agent_ready = agent_loop_on and generation_on and not self.breaker.is_open
        continuing = bool(plan and ((want and want.followup) or changes) and agent_ready)
        # The shortcuts below see the question as the model read it (which amount is the deposit, no false age) and
        # answer only when they serve what the customer wants (`can`); "other" goes on to search and generation.
        asked, question = question, intent.focus(question, want)
        # They are for plain figures. Advice, comparisons and anything that continues a goal go to the agent, which knows
        # the customer; without a model (outage, budget used up) the shortcuts still answer.
        plain_figure = not agent_ready or want is None or (want.need in ("fact", "calculate") and not (want.followup and sess.get("aim")))
        can = lambda shortcut: plain_figure and not reply_in and intent.allows(want, shortcut)  # noqa: E731
        turn_slots = ag.extract_slots_from_text(question, search_query)
        # Guard against _understand injecting "senior" from an earlier assistant message that merely listed both tiers.
        if history and ag.extract_category(question) is None and prev_slots.customer_category is None:
            turn_slots.customer_category = None
        if ag.extract_category(question) is None and (their_category or switched):
            turn_slots.customer_category = their_category  # type: ignore[assignment]
        is_slot_fu = ag.is_slot_followup(question, prev_slots, turn_slots, prev_pending)
        # "and for me?" after a figure for someone else: the same sum, for this person
        if (
            switched
            and prev_slots.product in ("fd", "rd")
            and prev_slots.amount
            and turn_slots.amount is None
            and (want and want.followup and want.kind in ("maturity", "rates", "other"))
        ):
            is_slot_fu = True
        # "How much do I save?" about an EMI a shortcut worked out: the agent carries on from that loan
        if agent_ready and want and not plan and not is_slot_fu and prev_slots.product == "emi" and not intent.amount_spans(question):
            if want.followup or want.need in ("calculate", "compare"):
                plan = list(sess.get("emis") or [])
                continuing = bool(plan)
        # "I can pay ₹25,000 a month": an EMI they can carry, which a shortcut would read as the amount to borrow
        budget = bool(agent_ready and want and want.facts.get("emi_budget"))
        # A reply to our own question ("2 lakh") stays that reply; any other turn read as "other" is no recalculation.
        aside = continuing or budget or (want is not None and want.kind == "other" and not (is_slot_fu and prev_pending))
        is_slot_fu = is_slot_fu and not aside
        if is_slot_fu:
            eff_slots = ag.merge_slots(prev_slots, turn_slots)
        elif not turn_slots.is_empty():
            eff_slots = turn_slots
        else:
            eff_slots = prev_slots

        def _commit_slots(slots: ag.BankingSlots, pending: ag.PendingClarification | None = None) -> None:
            ag.save_slots(sess, slots, pending)
            sess["_slots_touched"] = True
            sess["goal"] = None
            if slots.product == "emi" and slots.amount and slots.tenure_months:
                loan = {"loan_type": slots.loan_type, "amount": slots.amount, "years": round(slots.tenure_months / 12, 2)}
                sess["emis"] = [*(sess.get("emis") or []), {"tool": "loan_emi_options", "inputs": loan}][-2:]
            if not continuing:
                sess["plan"] = []  # the last figures now come from a shortcut, which has its own memory (the slots)

        # "and in 3 years instead?" after "how much for ₹20 lakh in 5 years?": the same target, another tenure
        last_goal = sess.get("goal")
        if last_goal and features.get("rate_overview", True) and intent.changes_plan(question, [last_goal]) and (new_months := asked_tenure(question)):
            said = ag.extract_category(question) or prev_slots.customer_category
            ask = goal_fastpath.GoalAsk(last_goal["principal"], last_goal["target"], new_months)
            if goal_ans := await goal_fastpath.build_goal(self.pages, cfg, ask, lang, extra_urls=[p["url"] for p in ranked_pages[:5]], category=said):
                sess["goal"] = {"principal": ask.principal, "target": ask.target}
                return done(goal_ans, "goal_fastpath.followup")

        # A short follow-up to a full FD/RD calculation ("and for senior citizen?", "what about 3 years?") recalculates
        # with the remembered amount/tenure, before the rewritten query can reach a plain rate-only fast path.
        if (
            agent_loop_on
            and features.get("rate_overview", True)
            and is_slot_fu
            and eff_slots.product in ("fd", "rd")
            and prev_slots.payout_mode != "monthly"  # a monthly-income conversation stays on the income path
            and eff_slots.amount is not None
            and (eff_slots.tenure_months is not None or eff_slots.tenure_days is not None)
        ):
            fu_early = await self._run_slot_followup(
                eff_slots, question, search_query, lang, cfg, chunks, [p["url"] for p in ranked_pages[:5]], self.rt.rules.is_trusted_link
            )
            if fu_early is not None:
                _commit_slots(eff_slots)
                return done(fu_early)

        if features.get("rate_overview", True) and not continuing and (claim := rate_overview.claimed_rate(question)):
            who, pages = asked_category(question, search_query), [p["url"] for p in ranked_pages[:5]]
            sums = rate_overview.calc_asked(question, search_query, planned=True)
            if corrected := await rate_overview.correct_claim(self.pages, cfg, claim, lang, who, pages, calc_ask=sums):
                return done(corrected, "rate_overview.claim")

        if features.get("rate_overview", True) and not aside:
            # Guard against _understand injecting "senior" from a previous assistant message that merely listed
            # "regular or senior-citizen deposits" when neither the current turn nor prior user turns asked for senior.
            user_cat = ag.extract_category(question)
            if history and user_cat is None and prev_slots.customer_category is None:
                cat = None
            else:
                cat = asked_category(question, search_query)
            if user_cat is None and (their_category or switched):
                cat = their_category
            urls = [p["url"] for p in ranked_pages[:5]]
            tlink = self.rt.rules.is_trusted_link
            if can("compare_products") and (svf_ask := tool_fastpaths.savings_vs_fd_asked(question, search_query)):
                if svf_ans := await tool_fastpaths.build_savings_vs_fd(
                    self.pages, cfg, svf_ask, question, search_query, lang, extra_urls=urls, trusted_link=tlink
                ):
                    _commit_slots(
                        ag.BankingSlots(
                            product="savings_vs_fd",
                            amount=svf_ask[0],
                            tenure_months=svf_ask[1],
                            customer_category="senior" if cat == "senior" else "regular",
                        )
                    )
                    return done(svf_ans)
            if can("compare_products") and (fvr_ask := tool_fastpaths.fd_vs_rd_asked(question, search_query)):
                if fvr_ans := await tool_fastpaths.build_fd_vs_rd(self.pages, cfg, fvr_ask, question, search_query, lang, extra_urls=urls, trusted_link=tlink):
                    _commit_slots(
                        ag.BankingSlots(
                            product="fd_vs_rd",
                            amount=fvr_ask[0],
                            tenure_months=float(fvr_ask[1]),
                            customer_category="senior" if cat == "senior" else "regular",
                        )
                    )
                    return done(fvr_ans)
            if can("emi") and (emi_ask := tool_fastpaths.emi_asked(question, search_query)):
                _commit_slots(
                    ag.BankingSlots(
                        product="emi",
                        amount=emi_ask[0],
                        loan_rate_pct=emi_ask[1],
                        tenure_months=float(emi_ask[2]),
                        loan_type=turn_slots.loan_type,
                    )
                )
                return done(await tool_fastpaths.build_emi(cfg, emi_ask, question, lang, trusted_link=tlink))
            if can("emi") and (loan_ask := tool_fastpaths.loan_table_asked(question, search_query)):
                _commit_slots(ag.BankingSlots(product="emi", amount=loan_ask[0], loan_rate_pct=loan_ask[1], loan_type=turn_slots.loan_type))
                return done(await tool_fastpaths.build_loan_table(cfg, loan_ask, question, lang, trusted_link=tlink))
            # "₹2 lakh in 2 years through an RD: how much a month?"
            if can("goal") and (rdg := goal_fastpath.rd_goal_asked(question, search_query)):
                said = ag.extract_category(question) or prev_slots.customer_category
                if rdg_ans := await goal_fastpath.build_rd_goal(self.pages, cfg, rdg, lang, extra_urls=urls, category=said):
                    _commit_slots(ag.BankingSlots(product="rd", tenure_months=rdg[1], customer_category=said))
                    return done(rdg_ans, "goal_fastpath.rd")
            # "will ₹5 lakh become ₹6 lakh?", "double in how long?"
            if can("goal") and (goal := goal_fastpath.goal_asked(question, search_query, want)):
                said = ag.extract_category(question) or prev_slots.customer_category
                if goal_ans := await goal_fastpath.build_goal(self.pages, cfg, goal, lang, extra_urls=urls, category=said):
                    _commit_slots(ag.BankingSlots(product="fd", amount=goal.principal, customer_category=said))
                    sess["goal"] = {"principal": goal.principal, "target": goal.target}
                    return done(goal_ans, "goal_fastpath")
            # "₹2 lakh a month: how much to deposit?"
            wants_income = want is not None and want.kind == "monthly_income" and want.deposit is None
            if can("income") and (tgt := tool_fastpaths.income_target_asked(question, search_query, planned=wants_income)):
                said = ag.extract_category(question) or prev_slots.customer_category
                if tgt_ans := await tool_fastpaths.build_income_target(
                    self.pages, cfg, tgt, question, search_query, lang, extra_urls=urls, trusted_link=tlink, category=said
                ):
                    _commit_slots(ag.BankingSlots(product="fd", payout_mode="monthly", customer_category=said))
                    return done(tgt_ans)
            inc_follow = inc_how = False
            inc_ask = tool_fastpaths.monthly_income_asked(question, search_query) if can("income") else None
            if not inc_ask and history and prev_slots.amount and tool_fastpaths.payout_mechanics_asked(question, prev_slots.payout_mode):
                inc_ask, inc_how = (prev_slots.amount, prev_slots.tenure_months), True  # "when / how will I get it?"
            if not inc_ask and history:
                inc_ask = tool_fastpaths.monthly_income_followup(question, search_query, prev_slots.amount, prev_slots.payout_mode)
                inc_follow = inc_ask is not None
            if not inc_ask and want and want.facts.keys() & {"age", "senior"} and want.need not in ("fact", "howto") and prev_slots.payout_mode == "monthly":
                if prev_slots.amount and not intent.amount_spans(question):  # "What if I am 65?": the same income at the rate for that age
                    inc_ask, inc_follow = (prev_slots.amount, prev_slots.tenure_months), True
            if inc_ask:
                said = ag.extract_category(question)
                if inc_ans := await tool_fastpaths.build_monthly_income(
                    self.pages,
                    cfg,
                    inc_ask,
                    question,
                    search_query,
                    lang,
                    extra_urls=urls,
                    trusted_link=tlink,
                    category=said or their_category or (prev_slots.customer_category if inc_how else None),
                    followup=inc_follow,
                    mechanics=inc_how,
                ):
                    _commit_slots(
                        ag.BankingSlots(
                            product="fd",
                            amount=inc_ask[0],
                            tenure_months=inc_ask[1],
                            payout_mode="monthly",
                            customer_category=said or prev_slots.customer_category,
                        )
                    )
                    return done(inc_ans)
            # "What rates does AU charge on different loans?": AU's own table
            if can("loan_rates") and loan_rates.overview_asked(question):
                if lr_ans := await loan_rates.build_overview(self.pages, cfg, lang):
                    return done(lr_ans, "loan_rates.overview")
            emi_nr = tool_fastpaths.emi_without_rate_asked(question, search_query) if can("emi") else None
            if emi_nr and (emi_nr[2] != "loan" or not agent_ready):  # which loan it is, is not a guess: the agent reads it
                if emi_ans := await tool_fastpaths.build_emi_from_index(
                    chunks, cfg, emi_nr, question, lang, reader=self.pages, extra_urls=urls, trusted_link=tlink
                ):
                    _commit_slots(
                        ag.BankingSlots(
                            product="emi",
                            amount=emi_nr[0],
                            tenure_months=float(emi_nr[1]),
                            loan_type=emi_nr[2],
                        )
                    )
                    return done(emi_ans)
                if agent_loop_on:
                    new_s = ag.BankingSlots(product="emi", amount=emi_nr[0], tenure_months=float(emi_nr[1]), loan_type=emi_nr[2])
                    _commit_slots(new_s, ag.PendingClarification(product="emi", missing_fields=["rate"], asked_at_turn=len(history)))
                    return done(ag.build_clarification(new_s, ["rate"], lang))
            if can("rates") and (variant := await rate_overview.fixed_tenure_variant(self.pages, cfg, question, search_query, lang, cat, urls)):
                return done(variant)
            if can("maturity") and (sav_bal := savings_overview.savings_calc_asked(question, search_query)) is not None:
                if sav_ans := await savings_overview.build_savings_overview(
                    self.pages, cfg, question, lang, balance=sav_bal, extra_urls=urls, trusted_link=tlink
                ):
                    _commit_slots(ag.BankingSlots(product="savings", amount=sav_bal, customer_category="senior" if cat == "senior" else "regular"))
                    return done(sav_ans)
            if can("rates") and savings_overview.savings_rate_asked(question, search_query):
                if sav_ans := await savings_overview.build_savings_overview(self.pages, cfg, question, lang, extra_urls=urls, trusted_link=tlink):
                    return done(sav_ans)
            # A rate asked for with an amount and a tenure is answered with what it earns too (the rate is part of it).
            # "I live in Dubai: which account and FD, and is it taxable?" asks for more than a rate table can say
            beyond_rates = bool(made_up) or bool(want and want.need == "advise") or (lives_abroad(asked) and not re.search(r"\brates?\b|दर", asked, re.I))
            planned = want is not None and (want.kind == "maturity" or (want.kind == "rates" and want.deposit is not None))
            if (can("maturity") or planned) and (calc := rate_overview.calc_asked(question, search_query, planned=planned)):
                if calc_ans := await rate_overview.calculate(self.pages, cfg, calc, lang, cat, urls):
                    _commit_slots(
                        ag.BankingSlots(
                            product=calc[0],
                            amount=calc[1],
                            tenure_months=calc[2],
                            customer_category="senior" if cat == "senior" else "regular",
                        )
                    )
                    return done(calc_ans)
            elif can("maturity") and (cmp_ask := rate_overview.compare_asked(question, search_query)):
                if cmp_ans := await rate_overview.compare(self.pages, cfg, cmp_ask, lang, cat, urls):
                    _commit_slots(
                        ag.BankingSlots(
                            product=cmp_ask[0],
                            amount=cmp_ask[1],
                            customer_category="senior" if cat == "senior" else "regular",
                        )
                    )
                    return done(cmp_ans)
            elif can("rates") and (tr_ask := rate_overview.tenure_rate_asked(question, search_query)):
                if tenure_ans := await rate_overview.at_tenure(self.pages, cfg, tr_ask, lang, cat, urls):
                    return done(tenure_ans)
            elif can("rates") and not beyond_rates and turn_slots.product == "fd" and (turn_slots.amount or 0) >= rate_tables.RETAIL_FD_MAX_EXCLUSIVE:
                if bulk := await rate_overview.bulk_answer(self.pages, cfg, float(turn_slots.amount or 0), None, lang):
                    _commit_slots(ag.BankingSlots(product="fd", amount=turn_slots.amount))
                    return done(bulk, "rate_overview.bulk")
            elif can("rates") and not beyond_rates and (product := rate_overview.product_asked(question, search_query, want.kind if want else None)):
                if overview := await rate_overview.build(self.pages, cfg, product, lang, cat, urls, question=question):
                    if st := rate_overview.stance(question, want.kind if want else None):
                        overview.text = f"{rate_overview.STANCE_LEAD[st][lang.value]}\n\n{overview.text}"
                    return done(overview, "rate_overview.build")

        # Wave 2B: Multi-turn slot follow-ups & missing-slot clarifications (works offline & EN/HI/Hinglish).
        # Asking back is the fallback for when no model is reading: the agent answers with a usual tenure and says so.
        ask_back = want is None or not generation_on or self.breaker.is_open
        if agent_loop_on and features.get("rate_overview", True) and not aside:
            urls = [p["url"] for p in ranked_pages[:5]]
            tlink = self.rt.rules.is_trusted_link
            if is_slot_fu and eff_slots.product:
                fu_ans = await self._run_slot_followup(eff_slots, question, search_query, lang, cfg, chunks, urls, tlink)
                if fu_ans is not None:
                    _commit_slots(eff_slots)
                    return done(fu_ans)
                fu_missing = ag.missing_slots_for(question, eff_slots, is_followup=True)
                if fu_missing and ask_back:
                    _commit_slots(eff_slots, ag.PendingClarification(product=eff_slots.product, missing_fields=fu_missing, asked_at_turn=len(history)))
                    return done(ag.build_clarification(eff_slots, fu_missing, lang))
            elif turn_slots.product and not prev_pending:
                missing = ag.missing_slots_for(question, turn_slots, is_followup=False)
                if ask_back and missing and (turn_slots.amount is not None or turn_slots.tenure_months is not None):
                    _commit_slots(turn_slots, ag.PendingClarification(product=turn_slots.product, missing_fields=missing, asked_at_turn=len(history)))
                    return done(ag.build_clarification(turn_slots, missing, lang))

        question = asked  # the agent, generation and the checks work from the customer's own words
        # The agent (bounded tool loop) works out figures and advice for any product. The model's reading decides, in any
        # language; the keyword patterns are the fallback when there is no reading.
        by_words = ag.should_run_agent(question, search_query, is_slot_followup=is_slot_fu)
        need = want.need if want else ""
        # "I live in the USA... can AU help me with this?": a situation to advise on, however the model labelled it
        # "What if I miss an EMI?": the answer differs from loan to loan and they named none, so all of them are compared
        # instead of quoting whichever loan's page came up first.
        any_of = want.area if want and want.area in ("loans", "cards") and need in ("fact", "howto") else ""
        use_agent = (
            continuing
            or bool(any_of and not any(p.area == any_of for p in catalog.find(f"{search_query} {question}")))
            or bool(reply_in)
            or budget
            or (bool(note) and want is not None)
            or is_slot_fu
            or bool(sess.get("minor") or (customer.get("age") or 99) < 18)  # who may open what depends on the age they gave
            or need in ("calculate", "advise", "compare")
            or turn_slots.amount is not None  # their own money is in it ("if I break my FD of 9,000"): there is a figure to work out
            or bool(want and want.followup and sess.get("aim"))  # part of something they are working towards
            or bool(_SITUATION.search(question))
            or (by_words and need not in ("fact", "howto"))
        )
        agent_tried = False

        async def _agent() -> Answer | None:
            nonlocal agent_tried
            if not agent_ready or agent_tried:
                return None
            agent_tried = True
            said = [t.get("q", "") for t in history] if not switched else []
            got = await self._run_agent(
                question,
                search_query,
                lang,
                cfg,
                chunks,
                history,
                [p["url"] for p in ranked_pages[:5]],
                usage,
                emit,
                area=want.area if want else "",
                slots=None if eff_slots.is_empty() else eff_slots.model_dump(exclude_none=True),
                customer={**customer, **({"does_not_want": sess["refused"]} if sess.get("refused") else {})},
                customer_text=" . ".join([*said, question]),
                sess=sess,
                plan=plan if continuing or sess.get("plan_area") in (want.area if want else "", "") else None,
                note=note,
                reply_in=reply_in,
                facts=facts,
                # What the question plainly needs is looked up before the model is asked: it saves the model a turn
                first=_first_lookups(want, question, search_query) if not facts and not note and not continuing else [],
            )
            if got is None:
                return None
            if not eff_slots.is_empty() and not sess.get("plan"):
                _commit_slots(eff_slots)  # nothing was worked out: keep what the question said for the next turn
            await rate_tables.stamp_effective(self.pages, got.citations)
            ans = done(got, "agent_runner")
            if cache_key:
                await self._cache_answer(cache_key, ans, search_query, sess)
            return ans

        if use_agent and (agent_ans := await _agent()):
            return agent_ans
        if not generation_on or self.breaker.is_open:
            return done(self._search_only(chunks, lang, "search_only"), "search_only")
        best = max((c.rerank_score or -99 for c in chunks), default=-99)
        if not chunks or best < self.retriever.gate:
            # "Where can I find X?" asks for a page, not a fact: no sentence answers it, but a strong official page
            # match (authority boosts included) does. Point to those pages; nothing is generated.
            if chunks and _NAV.search(question) and max(c.score for c in chunks) >= self.retriever.gate:
                return done(self._navigate(chunks, lang), "navigate")
            if want is not None and (agent_ans := await _agent()):
                return agent_ans
            return done(self._not_found(chunks, lang), "not_found_gate")

        # 3. generate + verify (one regeneration on failure). The pages being read go out first, so the customer sees
        # where the answer comes from while it is written and checked; the text itself is shown only once verified.
        await emit({"type": "sources", "pages": [{"title": p["title"], "url": p["url"], "section": p["section"]} for p in ranked_pages[:4]]})
        await emit({"type": "status", "stage": "checking"})
        ev = await self._evidence(chunks, question, search_query, features, facts)
        page_plan: blk.Plan | None = None
        allowed = conv.candidate_actions(f"{search_query} {question}", topic, cfg) if features.get("conversion_buttons", True) and not sess.get("minor") else []
        t = time.perf_counter()
        feedback = None
        data: dict[str, Any] | None = None
        vres = None
        category = asked_category(question, search_query)
        first: tuple[Any, ...] | None = None  # the partial answer kept while one more search looks for what it lacks
        # The agent already had these pages and its rewrite: one plain attempt is left, no third search
        attempts, reason = (1, "the agent's answer failed the checks") if agent_tried else (2, "from the pages found")
        more_ok = lambda: not agent_tried and calls.allows(1, _LOOK_AGAIN_S)  # noqa: E731
        llm_ok = False
        attempt = -1
        while (attempt := attempt + 1) < attempts:
            msgs = prompts.answer_messages(
                question=question,
                search_query=search_query,
                lang=lang.value,
                sources=ev.sources,
                allowed_actions=allowed,
                history=history,
                feedback=feedback,
                simple=req.simple,
                tenure_rows=ev.rows,
                tables=ev.payload,
                compare=facets(question) or facets(search_query),
                note=note,
            )
            trace.note("prompt", attempt=attempt, messages=msgs)
            try:
                r = await self._generate(msgs, reason)
            except Exception as exc:
                trace.note("model_error", attempt=attempt, error=repr(exc)[:300])
                log.warning("generate.failed", error=repr(exc))
                # A rate limit is the provider pacing us, not an outage: it must not open the breaker for minutes.
                if not isinstance(exc, (RateLimited, calls.OutOfBudget)):
                    self._breaker(False, cfg)
                if len(ev.rows) == 1 and (quoted := self._quote_row(ev.rows[0], ev.sid_map, lang)):
                    data, vres = quoted, None
                    break
                return done(self._search_only(chunks, lang, "busy"), "busy")
            usage.add(r, self.rt.settings.llm_prices)
            trace.note("model_output", attempt=attempt, model=r.model, text=r.text, prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens)
            try:
                data = parse_json(r.text)
            except Exception:
                feedback, data, reason = "output was not valid JSON", None, "rewrite: bad JSON"
                m.VERIFY_FAIL.labels("bad_json").inc()
                continue
            llm_ok = True
            if not data.get("answerable"):
                if first is None and more_ok() and (more := await self._look_for(data.get("missing") or search_query, chunks)):
                    first, chunks = (None, None, None, ev), more
                    ev = await self._evidence(more, question, f"{search_query} {data.get('missing') or ''}".strip(), features, facts)
                    reason = "searched again: the pages did not have it"
                    data, feedback, attempts = None, None, attempt + 2
                    continue
                break
            for fld in ("answer", "simple"):
                if isinstance(data.get(fld), str):
                    data[fld] = few_citations(normalize_citations(data[fld]), {k: v["text"] for k, v in ev.sid_map.items()})
            card_text = _card_text(data.get("card"))
            # A comparison whose every cell cites a source but whose prose cites nothing: the prose is unchecked,
            # so it is replaced by a fixed intro and the (checked) card carries the answer.
            if card_text and not CITE.search(str(data.get("answer", ""))) and _card_fully_cited(data.get("card")):
                data["answer"], data["simple"] = msg("compare_intro", lang.value), None
            page_plan = blk.plan(data.get("blocks"), ev.tables, ev.sid_of, ev.sid_map)
            trace.note(
                "plan", attempt=attempt, blocks=[{k: v for k, v in b.items() if k in ("type", "id")} for b in page_plan.blocks], problems=page_plan.problems
            )
            extra = [str(data.get("simple") or ""), card_text, *page_plan.verify_texts]
            lang_problem = _language_problem(str(data.get("answer", "")), lang, strict=not self.rt.llm_is_fake)
            vres = verify_answer(
                str(data.get("answer", "")),
                extra_texts=extra,
                sources={k: v["text"] for k, v in ev.sid_map.items()},
                neighbours=ev.neighbours,
                question=question,
                trusted_link=self.rt.rules.is_trusted_link,
                context=ev.context,
                tenure_rows=ev.rows,
                asked_months=asked_tenure(question, search_query),
                category=category,
                about=search_query,
                card=data.get("card") if isinstance(data.get("card"), dict) else None,
                lang=lang.value,
            )
            if lang_problem:
                vres.problems.append(lang_problem)
            if page_plan.problems:
                vres.problems.extend(page_plan.problems)
                vres.ok = False
            trace.note(
                "verify",
                attempt=attempt,
                ok=vres.ok and not lang_problem,
                problems=list(vres.problems),
                codes=sorted({reason_code(p) for p in vres.problems}),
            )
            if vres.ok and not lang_problem:
                # Corrective search: the answer says what the pages found do not state ("the annual fee"). AU often states it
                # on another page (the charges PDF), so that one thing is searched for before telling the customer it is missing.
                if first is None and more_ok() and (more := await self._look_for(data.get("missing"), chunks)):
                    first, chunks = (data, vres, page_plan, ev), more
                    ev = await self._evidence(more, question, f"{search_query} {data['missing']}", features, facts)
                    reason = "searched again: part was missing"
                    data, feedback, attempts = None, None, attempt + 2
                    continue
                break
            log.info("verify.failed", attempt=attempt, problems=vres.problems[:5], answer=str(data.get("answer", ""))[:300])
            for p in vres.problems:
                m.VERIFY_FAIL.labels(reason_code(p)).inc()
            # A rate question whose matching table row is known: quote that row instead of a whole second generation
            # (faster, and the quote is the source itself).
            if len(ev.rows) == 1 and (quoted := self._quote_row(ev.rows[0], ev.sid_map, lang)):
                log.info("verify.quoted_row", row=ev.rows[0])
                m.VERIFY_FAIL.labels("quoted_row").inc()
                data, vres = quoted, None
                break
            feedback = "; ".join(vres.problems)
            reason = "rewrite: " + ", ".join(sorted({reason_code(p) for p in vres.problems}))
            data = None if attempt == attempts - 1 else data
        timings["generate"] = round((time.perf_counter() - t) * 1000, 1)
        m.STAGE.labels("generate").observe(timings["generate"] / 1000)
        if llm_ok:
            self._breaker(True, cfg)

        if first is not None and first[0] and not (data and data.get("answerable") and vres and not vres.problems):
            data, vres, page_plan, ev = first  # the second look added nothing usable: the checked partial answer stands
        model_ok = bool(data and data.get("answerable") and vres and not vres.problems)
        if not model_ok and not (data and data.get("quoted_row")):
            # The model said "not in the sources" or failed the checks twice: the one matching row still answers it.
            data = self._quote_row(ev.rows[0], ev.sid_map, lang) if len(ev.rows) == 1 else None
        table_fallback = False
        t0_ = next((t for t in ev.tables if evidence.subject_match(search_query or question, t)), None)
        if not data and t0_ and getattr(t0_, "hit", False) and getattr(t0_, "overlap", 0) >= 0.3 and _RATE_Q.search(f"{question} {search_query}"):
            # The wording failed the checks twice, but the question is about a published table that was found: show
            # that table itself (every row cited) under a one-line intro, rather than "couldn't find this".
            data, page_plan, table_fallback = self._table_answer(t0_, ev.sid_of, lang), blk.Plan(), True
            page_plan.blocks.append({"type": "table", "table": t0_, "highlight": []})
            page_plan.sids += [x for x in (ev.sid_of.get(r.sentence.id) for r in t0_.rows) if x]
        if not data:
            # The pages found did not answer it: the agent gets one try with its own searches and the product's pages.
            if want is not None and (agent_ans := await _agent()):
                return agent_ans
            return done(self._not_found(chunks, lang), "not_found")

        if page_plan is None or not (model_ok or table_fallback):
            page_plan = blk.Plan()
        data["_plan"], data["_sid_of"] = page_plan, ev.sid_of
        ans = done(
            self._compose(data, ev.sid_map, lang, question, search_query, topic, cfg, sess, decision, simple=bool(req.simple)),
            "table_fallback" if table_fallback else "model",
        )
        await rate_tables.stamp_effective(self.pages, ans.citations)
        if agent_loop_on and ans.status == AnswerStatus.ANSWERED and not eff_slots.is_empty():
            _commit_slots(eff_slots)
        if cache_key and ans.status == AnswerStatus.ANSWERED:
            await self._cache_answer(cache_key, ans, search_query, sess)
        return ans

    async def _look_for(self, missing: Any, have: list[RetrievedChunk]) -> list[RetrievedChunk] | None:
        """One more search, for the thing the first pages did not state; None when it finds no new passage."""
        what = re.sub(r"\s+", " ", str(missing or "")).strip()[:160]
        if len(what) < 6 or detect(what).is_attack:
            return None
        known = {c.chunk.id for c in have}
        found = [c for c in await self.retriever.search([what, f"{what} schedule of charges"], what, k=self.rt.settings.context_k) if c.chunk.id not in known]
        if not found or max((c.rerank_score or -99 for c in found), default=-99) < self.retriever.gate:
            return None
        trace.note("look_for", missing=what, chunks=trace.chunks_summary(found))
        log.info("answer.look_for", missing=what, new=len(found))
        return [*found[:5], *have[:4]]

    async def _evidence(self, chunks: list[RetrievedChunk], question: str, search_query: str, features: dict[str, Any], facts: Sheets = ()) -> Evidence:
        """What the model may answer from: the passages, the whole tables they belong to, and the rows that fit the question."""
        sources, sid_map, neighbours = self._sources(chunks, facts=facts)
        # Complete source tables for the question (a table split over several chunks is put back together), each
        # row citable; the model plans table / conditions blocks over them and never retypes their numbers.
        tables: list[evidence.SourceTable] = []
        tables_payload: list[dict[str, Any]] = []
        sid_of: dict[str, str] = {}
        if features.get("evidence_tables", True):
            tables = await evidence.select_tables(self.pages, chunks, question, search_query)
            tables_payload, sid_of = blk.register(tables, sid_map)
            # A table row is sent once, inside its table: drop it from SOURCES (same id), saving prompt tokens.
            in_tables = {r["id"] for t in tables_payload for r in t["rows"]}
            if in_tables and not self.rt.llm_is_fake:
                for src in sources:
                    src["sentences"] = [x for x in src["sentences"] if x["id"] not in in_tables]
                sources = [x for x in sources if x["sentences"]]
            trace.note(
                "tables",
                tables=[
                    {"id": t["id"], "section": t["section"], "rows": len(t["rows"]), "kind": t["kind"], "effective": t.get("effective")} for t in tables_payload
                ],
            )
        context = {k: f"{v['chunk'].title} {v['chunk'].section} {v['chunk'].url}" for k, v in sid_map.items()}
        category = asked_category(question, search_query)
        rows = matching_rows(question, search_query, {k: v["text"] for k, v in sid_map.items()})
        if category:
            # Only the rows for the customer type asked about (regular vs senior tables share tenure bands).
            rows = [r for r in rows if row_category(f"{context[r]} {sid_map[r]['text']}", sid_map[r]["text"]) in (category, None)]
        # Special-variant tables (non-callable, ≥ ₹1 crore, bulk) only when the customer asked about that variant.
        rows = [r for r in rows if not special_slab(context[r], f"{question} {search_query}")] or rows
        return Evidence(sources, sid_map, neighbours, tables, tables_payload, sid_of, context, rows)

    async def _cache_answer(self, key: str, ans: Answer, search_query: str, sess: dict[str, Any]) -> None:
        value = {
            "answer": ans.model_dump(mode="json"),
            "search_query": search_query,
            "people": sess.get("people"),
            "person": sess.get("person"),
            "refused": sess.get("refused"),
        }
        await self.rt.cache.set(key, value, self.rt.settings.answer_cache_ttl_s)

    async def _run_agent(
        self,
        question: str,
        search_query: str,
        lang: Lang,
        cfg: dict[str, Any],
        chunks: list[RetrievedChunk],
        history: list[dict[str, Any]],
        urls: list[str],
        usage: Usage,
        emit: Emit,
        *,
        area: str,
        slots: dict[str, Any] | None,
        customer: dict[str, Any],
        customer_text: str,
        sess: dict[str, Any],
        plan: list[dict[str, Any]] | None = None,
        note: str = "",
        reply_in: str = "",
        facts: Sheets = (),
        first: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> Answer | None:
        """One bounded agent run with the tools that fit the question; None when it could not answer."""
        agent_cfg = cfg.get("agent") or {}
        sources, sid_map, neighbours = self._sources(chunks, asked=f"{question} {customer_text}", facts=facts)
        ledger = ag.EvidenceLedger(sources=sources, sid_map=sid_map, neighbours=neighbours)
        runner = ag.AgentRunner(
            self.rt.llm,
            self.pages,
            self.retriever,
            max_steps=int(agent_cfg.get("max_steps", 8)),
            per_call_timeout_s=float(agent_cfg.get("tool_timeout_s", 5.0)),
            total_timeout_s=float(agent_cfg.get("total_timeout_s", 30.0)),
        )
        text = f"{search_query} {question}"
        tools = tool_router.tools_for(text, tool_router.area_of(search_query, area))
        tools = list(dict.fromkeys([*(p["tool"] for p in plan or []), *tools]))
        outcome = await runner.run(
            question=question,
            search_query=search_query,
            lang=lang,
            model=self.rt.settings.llm_model_answer,
            cfg=cfg,
            ledger=ledger,
            history=history,
            extra_urls=urls,
            slots_summary=slots,
            customer=customer,
            customer_text=customer_text,
            plan=plan,
            note=note,
            earlier=[t["q"] for t in (sess.get("turns") or [])[:-4] if t.get("q")],
            aim=str(sess.get("aim") or ""),
            menu=await self._menu(cfg),
            tool_names=tools,
            first=first,
            reply_in=reply_in,
            trusted_link=self.rt.rules.is_trusted_link,
            breaker_open=self.breaker.is_open,
            emit=emit,
        )
        for lr in outcome.llm_results:
            usage.add(lr, self.rt.settings.llm_prices)
        lookups = [f"{c['tool']}{'!' + c['error'] if c['error'] else ''}" for c in outcome.tool_trace]
        log.info("agent.done", reason=outcome.reason, answered=outcome.answer is not None, steps=outcome.steps, calls=lookups)
        trace.note("agent", reason=outcome.reason, answered=outcome.answer is not None, steps=len(outcome.llm_results), tools=tools, calls=outcome.tool_trace)
        if outcome.answer is not None:
            # What the answer was worked out from, so "and for 15 years?" changes that and nothing else.
            done = [t for t in (ledger.tools[i] for i in ledger.tool_order) if t.calc_result is not None and not t.error and t.tool != "calculate"]
            sess["goal"] = None
            if done:  # else the last calculation stays: "which documents?" does not end a home-loan plan
                sess["plan"] = [{"tool": t.tool, "inputs": t.args} for t in done[-2:]]
                sess["plan_area"] = area
                last = done[-1]
                if last.tool in ("calc_fd", "calc_rd") and last.args.get("months"):  # so "and for me?" repeats the same sum
                    slots_now = ag.BankingSlots(
                        product=last.tool[-2:],
                        amount=last.args.get("principal") or last.args.get("monthly_deposit"),
                        tenure_months=float(last.args["months"]),
                        customer_category="senior" if last.args.get("category") == "senior" else "regular",
                    )
                    ag.save_slots(sess, slots_now, None)
                    sess["_slots_touched"] = True
        if outcome.answer is not None and outcome.llm_results:
            self._breaker(True, cfg)
        elif outcome.reason == "llm_error":
            self._breaker(False, cfg)
        return outcome.answer

    async def _menu(self, cfg: dict[str, Any]) -> str:
        """The bank at a glance for the agent: every department's products, and the guided journeys. The same text for every
        question, so the provider serves it from its prompt cache."""
        names = store.names_by_family(await store.all_sheets(self.rt))
        lines = []
        for d in catalog.tree():
            if d["id"] in ("help", "corporate"):
                continue
            items = [f"{p.id} ({p.name})" + (f": {', '.join(names[p.id][1:])}" if len(names.get(p.id, [])) > 2 else "") for p in d["products"]]
            lines.append(f"- {d['name']}: " + "; ".join(items))
        out = "WHAT AU OFFERS (names only: read a product's facts with the tools)\n" + "\n".join(lines)
        return f"{out}\n\nJOURNEYS\n{jr.menu(cfg)}" if self._journeys_on(cfg) and jr.journeys(cfg) else out

    @staticmethod
    def _table_answer(t: evidence.SourceTable, sid_of: dict[str, str], lang: Lang) -> dict[str, Any]:
        eff = sid_of.get(t.effective_ref[0].id) if t.effective_ref else None
        first = sid_of.get(t.rows[0].sentence.id) if t.rows else None
        cite = f"[{eff or first}]" if (eff or first) else ""
        when = f" ({t.effective})" if t.effective else ""
        text = {
            "en": f"Here is AU's published table: {t.heading}{when}. {cite}",
            "hi": f"AU की तालिका: {t.heading}{when}। {cite}",
            "hinglish": f"AU ki published table: {t.heading}{when}. {cite}",
        }[lang.value]
        return {"answerable": True, "answer": text, "simple": None, "followups": [], "action_ids": [], "quoted_row": True}

    @staticmethod
    def _quote_row(sid: str, sid_map: dict[str, dict[str, Any]], lang: Lang) -> dict[str, Any] | None:
        """A deterministic answer that quotes one rate-table row (with its table heading) as the source says it."""
        if sid not in sid_map:
            return None
        c = sid_map[sid]["chunk"]
        if special_slab(f"{c.title} {c.section}", ""):
            return None  # never quote a ≥ ₹1 crore / non-callable table as the answer to a plain rate question
        heading = re.sub(r"^\s*[\w.]{1,4}[.)]\s+|\*+", "", (c.section or "").split("›")[-1]).strip() or c.title
        cells = row_cells(sid_map[sid]["text"])
        if not cells:
            return None  # only a real rate-table row (tenure band + rate) is ever quoted as the answer
        quote = f"{cells[0]}: **{cells[1]}** p.a."
        intro = {
            "en": f"From AU's rate table ({heading}):",
            "hinglish": f"AU ki rate table ({heading}) ke hisaab se:",
            "hi": f"AU की दर तालिका ({heading}) के अनुसार:",
        }[lang.value]
        return {"answerable": True, "answer": f"{intro} {quote} [{sid}]", "simple": None, "followups": [], "action_ids": [], "quoted_row": True}

    async def _generate(self, msgs: list[dict[str, str]], reason: str) -> LLMResult:
        s = self.rt.settings
        try:
            return await calls.call(
                self.rt.llm, "write", msgs, reason=reason, model=s.llm_model_answer, json_mode=True, max_tokens=900, timeout=s.llm_timeout_s, max_wait=3.0
            )
        except Exception:
            m.LLM_ERRORS.labels(s.llm_model_answer).inc()
            raise

    def _breaker(self, ok: bool, cfg: dict[str, Any]) -> None:
        if not cfg.get("features", {}).get("auto_breaker", True):
            return
        th = cfg.get("thresholds", {})
        self.breaker.record(
            ok,
            window=int(th.get("breaker_window", 20)),
            threshold=float(th.get("breaker_error_rate", 0.5)),
            cooldown_s=float(th.get("breaker_cooldown_s", 120)),
        )

    # ------------------------------------------------------------------ composition
    def _sources(
        self, chunks: list[RetrievedChunk], asked: str | None = None, facts: Sheets = ()
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[str]]]:
        """The sentences the model may cite. With `asked`, rates for special deposits it didn't ask about are left out."""
        sources: list[dict[str, Any]] = []
        sid_map: dict[str, dict[str, Any]] = {}
        neighbours: dict[str, list[str]] = {}
        n = 0
        for sheet, live in facts:
            lines = []
            for f, s, c in live:
                n += 1
                sid_map[f"S{n}"] = {"text": s.text, "sentence": s, "chunk": c}
                neighbours[f"S{n}"] = []
                lines.append({"id": f"S{n}", "text": f"{f.attribute.replace('_', ' ')}: {f.value}"})
            sources.append({"page": sheet.name, "url": sheet.url, "type": "fact sheet", "authoritative": True, "sentences": lines})
        for rc in chunks:
            c = rc.chunk
            _, topics = self.rt.rules.authority_for(c.url)
            ids = []
            # Offers whose validity date has passed are never used as evidence (they stay visible to admins
            # in the content radar); answering from them would quote an expired rate as current.
            expired = {x["sentence_id"] for x in stale_dates(c, date.today())}
            for s in c.sentences:
                if s.id in expired or (asked is not None and special_row(c, s.text, asked)):
                    continue
                n += 1
                sid = f"S{n}"
                ids.append(sid)
                sid_map[sid] = {"text": s.text, "sentence": s, "chunk": c}
            # Prose may spread one fact over adjacent sentences, so their figures count as support. A table row
            # is a complete fact on its own: the next row's rate must never back up a claim about this one.
            for sid in ids:
                neighbours[sid] = [sid_map[x]["text"] for x in ids if x != sid and not _is_table_row(sid_map[x]["text"])]
            sources.append(
                {
                    "page": c.title,
                    "section": c.section,
                    "url": c.url,
                    "authoritative": bool(topics),
                    "type": {"blog": "blog post", "pdf": "PDF document"}.get(source_kind(c.url), "web page"),
                    "updated": c.last_modified.date().isoformat() if c.last_modified else None,
                    "sentences": [{"id": sid, "text": sid_map[sid]["text"]} for sid in ids],
                }
            )
        # Flatten for the offline responder too (it reads SOURCES[*].text).
        flat = [{"id": sid, "text": v["text"], "page": v["chunk"].title} for sid, v in sid_map.items()]
        return (sources if not self.rt.llm_is_fake else flat), sid_map, neighbours

    def _compose(self, data, sid_map, lang, question, search_query, topic, cfg, sess, decision, *, simple: bool = False) -> Answer:  # type: ignore[no-untyped-def]
        plan: blk.Plan = data.get("_plan") or blk.Plan()
        answer = ag_loop._sanitize_markdown(str(data.get("answer", "")).strip())
        order: dict[str, int] = {}
        for sid in [*CITE.findall(answer + " " + _card_text(data.get("card"))), *plan.sids]:
            if sid in sid_map and sid not in order:
                order[sid] = len(order) + 1
        citations = []
        for sid, n in order.items():
            s, c = sid_map[sid]["sentence"], sid_map[sid]["chunk"]
            citations.append(
                Citation(
                    n=n,
                    sentence_id=s.id,
                    url=c.url,
                    title=c.title,
                    section=c.section,
                    quote=s.text,
                    last_crawled=c.crawled_at,
                    highlight_url=highlight_url(c.url, s.anchor or s.text, s.id, s.page),
                    kind=source_kind(c.url),
                    pdf_page=s.page,
                    published=c.last_modified if source_kind(c.url) == "blog" else None,
                )
            )
        text = CITE.sub(lambda mt: f"[{order[mt.group(1)]}]" if mt.group(1) in order else "", answer)
        text = tidy_text(re.sub(r"(\[\d+\])(\s*\1)+", r"\1", text))

        cards: list[Card] = blk.cards(plan, order, data.get("_sid_of") or {})
        card = data.get("card")
        if isinstance(card, dict) and card.get("type") in ("comparison", "checklist", "steps"):
            cards.append(Card(type=card["type"], title=str(card.get("title") or ""), data=_renumber_card(card, order)))
        # The generic FD calculator only when the answer has no calculation or table of its own.
        fd = None if any(c.type in ("calc_result", "table") for c in cards) else conv.fd_calculator_card(question, search_query, citations)
        if fd:
            cards.append(fd)

        features = cfg.get("features", {})
        minor = bool(sess.get("minor"))
        suppressed = set(sess.get("not_now", []))
        max_buttons = int(cfg.get("nudges", {}).get("max_buttons", 2))
        actions: list[ActionButton] = []
        if features.get("conversion_buttons", True) and not minor:
            actions = conv.pick_actions([str(i) for i in data.get("action_ids") or []], cfg, suppressed=suppressed, limit=max_buttons, lang=lang.value)
        suggestion = None
        if features.get("suggestions", True) and not minor:
            suggestion = conv.suggestion_for(topic, f"{question} {search_query}", {a.id for a in actions} | suppressed, cfg, lang=lang.value)

        notices = []
        if decision.wants_advice:
            notices.append(msg("advice_note", lang.value))
        conflicts = self._conflicts_for([c.sentence_id for c in citations])
        if conflicts:
            notices.append(msg("conflict_note", lang.value))

        followups = [str(f)[:120] for f in (data.get("followups") or [])][:3]
        return Answer(
            status=AnswerStatus.ANSWERED,
            intent=Intent.INFORMATION,
            lang=lang,
            text=text,
            simple=_useful_summary(text, str(data.get("simple") or ""), forced=simple),
            citations=citations,
            cards=cards,
            actions=actions,
            suggestion=suggestion,
            followups=followups,
            notices=notices,
            conflicts=conflicts,
            verified=True,
        )

    @staticmethod
    def _journeys_on(cfg: dict[str, Any]) -> bool:
        return bool(cfg.get("features", {}).get("journeys", True))

    async def _next_steps(self, ans: Answer, question: str, decision: RouteDecision, cfg: dict[str, Any], sess: dict[str, Any], *, quiet: bool = False) -> None:
        """Every information reply ends with somewhere to go: the product's start button (AU's own online journey)
        and its page, and a guided journey. Product buttons are left out for minors, when the answer failed,
        when AU's pages disagree, after the person said "Not now", and after a few repeats in one session. When the
        answer was not found, the start button stays only if the person named the product themself, after its page."""
        if ans.intent != Intent.INFORMATION or ans.status not in (AnswerStatus.ANSWERED, AnswerStatus.NOT_FOUND, AnswerStatus.SEARCH_ONLY):
            return
        features = cfg.get("features", {})
        channels = [a for a in ans.actions if a.kind == "channel"]
        picked = [a for a in ans.actions if a.kind != "channel"]
        if sess.get("minor") or not features.get("conversion_buttons", True):
            ans.actions, ans.journeys = channels, []
            return
        lang = ans.lang.value
        urls = [c.url for c in ans.citations] or [r["url"] for r in ans.search_results] or [p.url for p in ans.pages]
        refused = _refused_products(sess, cfg)
        off = prod.buttons_of(cfg, refused)
        picked = [a for a in picked if a.id not in off]
        if ans.suggestion and ans.suggestion.action and ans.suggestion.action.id in off:
            ans.suggestion = None
        asked, searched = (prod.without(cfg, t, refused) for t in (question, ans.search_query or ""))
        not_found = ans.status == AnswerStatus.NOT_FOUND
        # nothing was found: the closest pages are about something else, so they do not decide what to offer
        pid, _ = prod.detect_product(cfg, asked, searched, [] if not_found else urls)
        if pid in refused:
            pid = None
        named = bool(pid) and prod.detect_product(cfg, asked)[0] == pid
        nud = cfg.get("nudges", {})
        suppressed = set(sess.get("not_now", []))
        declined = len(suppressed) >= int(nud.get("max_not_now", 2))
        shown: dict[str, int] = sess.setdefault("start_shown", {})
        start_id = ((cfg.get("products") or {}).get(pid or "") or {}).get("start")
        allow_start = (
            not quiet  # the person just typed an OTP / PIN / card number: safety message only, no offers
            and (not not_found or named)
            and not ans.conflicts
            and not declined
            and shown.get(start_id or "", 0) < int(nud.get("max_start_repeats", 3))
        )
        if ans.offer is not None:  # the agent decided what helps next; the limits above still hold
            return await self._offered_step(ans, cfg, sess, channels, allow_start=allow_start, declined=declined or quiet, refused=refused)
        ans.actions = (
            prod.next_steps(
                cfg, pid, lang, suppressed=suppressed, allow_start=allow_start, picked=picked, limit=int(nud.get("max_buttons", 2)), learn_first=not_found
            )
            + channels
        )
        for a in ans.actions:
            if a.role == "start":
                shown[a.id] = shown.get(a.id, 0) + 1
        seen_sugg: list[str] = sess.setdefault("suggested", [])
        if (
            ans.suggestion
            and ans.suggestion.action
            and (
                ans.suggestion.action.id in suppressed
                or ans.suggestion.action.id in seen_sugg  # each related idea once per chat, not on every follow-up
                or any(a.id == ans.suggestion.action.id for a in ans.actions)
            )
        ):
            ans.suggestion = None
        if self._journeys_on(cfg) and not declined and not quiet and jr.journeys(cfg):
            jid = decision.journey or ((cfg.get("products") or {}).get(pid or "") or {}).get("journey")
            offer = prod.journey_offer(cfg, jid, lang) if jid else {"id": "goals", "title": prod.GOALS_TITLE.get(lang, prod.GOALS_TITLE["en"])}
            if offer and f"journey:{offer['id']}" not in suppressed and f"journey:{offer['id']}" not in seen_sugg:
                ans.journeys = [offer]
        # At most one offer per answer: a product button wins, then the related idea, then a guided journey.
        if any(a.kind != "channel" for a in ans.actions):
            ans.suggestion, ans.journeys = None, []
        elif ans.suggestion:
            ans.journeys = []
        if ans.suggestion and ans.suggestion.action:
            seen_sugg.append(ans.suggestion.action.id)
        seen_sugg.extend(f"journey:{o['id']}" for o in ans.journeys)

    async def _offered_step(
        self, ans: Answer, cfg: dict[str, Any], sess: dict[str, Any], channels: list[ActionButton], *, allow_start: bool, declined: bool, refused: set[str]
    ) -> None:
        """The next step the agent chose with its answer: a product's own page (and AU's start button when they are ready),
        or a guided journey that opens with what they have already said filled in."""
        offer, lang = ans.offer or {}, ans.lang.value
        ans.actions, ans.suggestion, ans.journeys = channels, None, []
        suppressed = set(sess.get("not_now", []))
        if declined or ans.conflicts:
            return
        if jid := str(offer.get("journey") or ""):
            got = jr.offered(cfg, jid, offer.get("known"), lang) if self._journeys_on(cfg) else None
            if got and f"journey:{jid}" not in suppressed:
                ans.journeys = [got]
            return
        sheet = store.named(await store.all_sheets(self.rt), str(offer.get("product") or ""))
        if sheet is None:
            return
        pid, _ = prod.detect_product(cfg, sheet.name, "", [sheet.url])
        if pid in refused:
            return
        page = ActionButton(
            id=f"page:{sheet.id}", label=sheet.name, url=prod.with_tracking(sheet.url, cfg, pid, "agent"), kind="primary", role="learn", product=pid or ""
        )
        start = prod.button(cfg, ((cfg.get("products") or {}).get(pid or "") or {}).get("start") or "", lang, kind="primary", product=pid)
        steps = [page] if page.id not in suppressed else []
        if start and offer.get("apply") is True and allow_start and start.id not in suppressed:
            steps = [start, *(s.model_copy(update={"kind": "secondary"}) for s in steps)]
            shown = sess.setdefault("start_shown", {})
            shown[start.id] = shown.get(start.id, 0) + 1
        ans.actions = [*steps, *channels]

    async def journey(self, jid: str, answers: dict[str, str], lang: str, session_id: str = "") -> Answer:
        """Result of a guided journey (deterministic, cited). Raises KeyError for an unknown journey, ValueError for bad answers."""
        t0 = time.perf_counter()
        version, cfg = await self.rt.config.active()
        await self.sync()
        j = jr.get(cfg, jid)
        if j is None:
            raise KeyError(jid)
        err = jr.validate(j, answers)
        if err:
            raise ValueError(err)
        sess = await self._session(session_id)
        if jid == "open_account" and jr.flags(j, answers)["minor"]:
            sess["minor"] = True  # minors mode: product buttons and suggestions switch off for this session

        async def facts_for(url: str) -> list[Any]:
            async with self.rt.db.session() as s:
                return list((await s.execute(select(FactRow).where(FactRow.url == self.rt.rules.normalize(url)).limit(40))).scalars().all())

        ans = await jr.resolve(cfg, self.pages, facts_for, jid, answers, lang, minor_session=bool(sess.get("minor")))
        # Enrich journey calculator cards with full rate tables so interactive tenure/category switches stay accurate.
        await self._enrich_journey_calculators(ans, cfg, jr.flags(j, answers)["senior"])
        suppressed = set(sess.get("not_now", []))
        ans.actions = [a for a in ans.actions if a.id not in suppressed]
        iid = uuid.uuid4().hex
        ans.interaction_id = iid
        ans.timings_ms = {"total": round((time.perf_counter() - t0) * 1000, 1)}
        title = prod.localize(j["title"], "en")
        summary = f"journey:{jid} " + " ".join(f"{k}={v}" for k, v in sorted(answers.items()))
        await self._remember(session_id, sess, f"(guided journey: {title}; {summary})", ans)
        tile_starts = [it["start"]["id"] for c in ans.cards if c.type == "products" for it in c.data.get("items", []) if it.get("start")]
        self.rt.defer(
            self._log(
                iid,
                AskRequest(question=summary, session_id=session_id, lang=lang),
                summary,
                ans,
                Usage(),
                ["journey"],
                extra_slots=tile_starts,
                versions=self._versions(version),
            )
        )
        m.REQUESTS.labels(ans.intent.value, ans.status.value, ans.lang.value).inc()
        m.LATENCY.observe(ans.timings_ms["total"] / 1000)
        return ans

    async def _enrich_journey_calculators(self, ans: Answer, cfg: dict[str, Any], is_senior: bool) -> None:
        """Attach full regular/senior rate tables to journey calculator cards so browser recompute uses real AU bands."""
        cites = jr.Cites()
        cites.items = list(ans.citations)
        for card in ans.cards:
            if card.type not in ("fd_calculator", "rd_calculator"):
                continue
            if card.data.get("table"):
                continue
            product = "fd" if card.type == "fd_calculator" else "rd"
            mode = card.data.get("mode", "cumulative")
            variant = "monthly" if product == "fd" and mode == "monthly" else "retail"
            extra = [card.data["source_url"]] if card.data.get("source_url") else []
            tables = await rate_tables.tables_for(self.pages, cfg, product, extra)
            reg = rate_tables.pick(tables, product, "regular", variant)
            sen = rate_tables.pick(tables, product, "senior", variant)
            if not reg and variant != "retail":
                reg = rate_tables.pick(tables, product, "regular", "retail")
                sen = rate_tables.pick(tables, product, "senior", "retail")
            if reg:
                card.data["table"] = rate_overview._calc_rows(reg, cites)
                card.data["table_senior"] = rate_overview._calc_rows(sen, cites)
                card.data.setdefault("category", "senior" if is_senior and sen else "regular")
        ans.citations = cites.items

    def _closest(self, chunks: list[RetrievedChunk], limit: int = 4) -> list[dict[str, str]]:
        seen, out = set(), []
        floor = self.retriever.floor() if hasattr(self, "retriever") else float("-inf")
        for rc in chunks:
            c = rc.chunk
            if c.url in seen or rc.score < floor or internal_list(c.url, c.title):
                continue
            seen.add(c.url)
            snippet = c.sentences[0].text if c.sentences else c.text[:200]
            out.append(
                {
                    "title": c.title or c.url,
                    "url": c.url,
                    "snippet": snippet[:240],
                    "section": c.section,
                    "highlight_url": highlight_url(c.url, c.sentences[0].anchor or snippet, c.sentences[0].id, c.sentences[0].page) if c.sentences else c.url,
                }
            )
            if len(out) >= limit:
                break
        return out

    def _not_found(self, chunks: list[RetrievedChunk], lang: Lang) -> Answer:
        return Answer(
            status=AnswerStatus.NOT_FOUND,
            intent=Intent.INFORMATION,
            lang=lang,
            text=msg("not_found", lang.value),
            search_results=self._closest(chunks),
            actions=[ActionButton(id="helpline", label="Talk to a person", url="https://www.au.bank.in/support/contact-us", kind="channel")],
        )

    def _navigate(self, chunks: list[RetrievedChunk], lang: Lang) -> Answer:
        return Answer(
            status=AnswerStatus.ANSWERED,
            intent=Intent.INFORMATION,
            lang=lang,
            text=msg("navigate", lang.value),
            search_results=self._closest(chunks),
            verified=True,
        )

    def _search_only(self, chunks: list[RetrievedChunk], lang: Lang, key: str) -> Answer:
        return Answer(status=AnswerStatus.SEARCH_ONLY, intent=Intent.INFORMATION, lang=lang, text=msg(key, lang.value), search_results=self._closest(chunks, 5))

    def _default_prompts(self, cfg: dict[str, Any], about: str | list[str] | None, lang: Lang = Lang.EN) -> list[str]:
        """Starter chips for the page or the subject (the first text a rule fits wins), in the reply's language."""
        rules = cfg.get("page_prompts", [])
        texts = [t for t in ([about] if isinstance(about, str) else about or []) if t]
        rule = next((p for t in texts for p in rules[:-1] if re.search(p["pattern"], t, re.I)), rules[-1] if rules else {})
        return rule.get(f"prompts_{lang.value}") or rule.get("prompts", [])

    def _conflicts_for(self, sentence_ids: list[str]) -> list[dict[str, Any]]:
        _, by_sid = self._conflicts
        out = []
        for sid in sentence_ids:
            if sid in by_sid and by_sid[sid] not in out:
                out.append(by_sid[sid])
        return out

    async def refresh_conflicts(self) -> None:
        async with self.rt.db.session() as s:
            rows = (await s.execute(select(ConflictRow).where(ConflictRow.status == "open"))).scalars().all()
        by_sid: dict[str, dict[str, Any]] = {}
        for r in rows:
            if pages_agree(r.values):
                continue  # stored before the radar compared value sets: every page agrees, so it is no conflict
            item = {"id": r.id, "key": r.key, "values": r.values}
            for v in r.values:
                by_sid[v["sentence_id"]] = item
        self._conflicts = (time.monotonic(), by_sid)

    # ------------------------------------------------------------------ session + logging
    async def _session(self, session_id: str) -> dict[str, Any]:
        if not session_id:
            return {}
        return await self.rt.cache.get(session_key(session_id)) or {}

    async def _run_slot_followup(
        self,
        slots: ag.BankingSlots,
        question: str,
        search_query: str,
        lang: Lang,
        cfg: dict[str, Any],
        chunks: list[RetrievedChunk],
        urls: list[str],
        tlink: Any,
    ) -> Answer | None:
        """Re-run the last calculation/comparison with updated session slots (zero LLM needed)."""
        cat = slots.customer_category
        if slots.product == "savings_vs_fd" and slots.amount:
            months = float(slots.tenure_months or 12.0)
            return await tool_fastpaths.build_savings_vs_fd(
                self.pages, cfg, (slots.amount, months), question, search_query, lang, extra_urls=urls, trusted_link=tlink
            )
        if slots.product == "fd_vs_rd" and slots.amount:
            months = max(3, min(120, round(slots.tenure_months or 12.0)))
            return await tool_fastpaths.build_fd_vs_rd(
                self.pages, cfg, (slots.amount, months), question, search_query, lang, extra_urls=urls, trusted_link=tlink
            )
        if slots.product == "emi" and slots.amount and slots.tenure_months:
            months = max(1, min(360, round(slots.tenure_months)))
            if slots.loan_rate_pct is not None:
                return await tool_fastpaths.build_emi(cfg, (slots.amount, slots.loan_rate_pct, months), question, lang, trusted_link=tlink)
            return await tool_fastpaths.build_emi_from_index(
                chunks, cfg, (slots.amount, months, slots.loan_type or "loan"), question, lang, reader=self.pages, extra_urls=urls, trusted_link=tlink
            )
        if slots.product == "savings" and slots.amount is not None:
            return await savings_overview.build_savings_overview(self.pages, cfg, question, lang, balance=slots.amount, extra_urls=urls, trusted_link=tlink)
        if slots.product in ("fd", "rd") and slots.amount and (slots.tenure_months or slots.tenure_days):
            months = float(slots.tenure_months) if slots.tenure_months is not None else float(slots.tenure_days or 0) / (365 / 12)
            if months > 0:
                return await rate_overview.calculate(self.pages, cfg, (slots.product, slots.amount, months), lang, cat, urls)
        return None

    async def _remember(self, session_id: str, sess: dict[str, Any], question: str, ans: Answer) -> None:
        if not session_id:
            return
        # Re-read and merge concurrent safety/suppression flags (minor, not_now, start_shown, suggested).
        latest = await self._session(session_id)
        turns = list(latest.get("turns") or sess.get("turns") or [])
        turns.append(
            {
                "q": question[:300],
                "search": str(sess.pop("_last_search", question))[:300],
                "a": re.sub(r"\[\d+\]", "", ans.text)[:400],
                "status": ans.status.value,
            }
        )
        slots_touched = bool(sess.pop("_slots_touched", False))
        merged = {**latest, **sess}
        merged.pop("_simple_req", None)
        merged.pop("_last_search", None)
        merged.pop("_reply_in", None)
        merged.pop("_slots_touched", None)
        if slots_touched:
            if "slots" in sess:
                merged["slots"] = sess["slots"]
            if "pending" in sess:
                merged["pending"] = sess["pending"]
            else:
                merged.pop("pending", None)
        elif "slots" in latest:
            merged["slots"] = latest["slots"]
        if not slots_touched and "pending" in latest:
            merged["pending"] = latest["pending"]
        merged["turns"] = turns[-12:]
        merged["minor"] = bool(latest.get("minor") or sess.get("minor"))
        merged["not_now"] = list(dict.fromkeys([*(latest.get("not_now") or []), *(sess.get("not_now") or [])]))
        shown: dict[str, int] = dict(latest.get("start_shown") or {})
        for k, v in (sess.get("start_shown") or {}).items():
            shown[k] = max(int(shown.get(k, 0)), int(v))
        if shown:
            merged["start_shown"] = shown
        suggested = list(dict.fromkeys([*(latest.get("suggested") or []), *(sess.get("suggested") or [])]))
        if suggested:
            merged["suggested"] = suggested
        await self.rt.cache.set(session_key(session_id), merged, self.rt.settings.session_ttl_s)

    async def not_now(self, session_id: str, action_id: str, interaction_id: str | None) -> None:
        sess = await self._session(session_id)
        sess["not_now"] = list(dict.fromkeys([*(sess.get("not_now") or []), action_id]))
        await self.rt.cache.set(session_key(session_id), sess, self.rt.settings.session_ttl_s)

    def _versions(self, config_version: Any) -> dict[str, Any]:
        """Everything that decides an answer, recorded with it so any reply can be traced and reproduced."""
        st = self.rt.settings
        return {
            "config": config_version,
            "prompt": _PROMPT_REV,
            "index": self.rt.vectors.collection,
            "content": self.content_rev,
            "pins": self.rt.pins.revision,
            "provider": st.llm_provider,
            "answer_model": st.llm_model_answer,
            "fast_model": st.llm_model_fast,
            "embedder": st.dense_model,
        }

    async def _log(
        self,
        iid: str,
        req: AskRequest,
        question: str,
        ans: Answer,
        usage: Usage,
        flags: list[str],
        extra_slots: list[str] | None = None,
        versions: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with self.rt.db.session() as s:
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
                        versions={**(versions or {}), "channel": req.channel},
                    )
                )
                slot_rows = [(a.id, "channel" if a.kind == "channel" else "primary") for a in ans.actions]
                if ans.suggestion and ans.suggestion.action:
                    slot_rows.append((ans.suggestion.action.id, "suggestion"))
                for o in ans.journeys:
                    slot_rows.append((f"journey:{o['id']}", "journey_offer"))
                for aid in extra_slots or []:
                    if not any(r[0] == aid for r in slot_rows):
                        slot_rows.append((aid, "primary"))
                for aid, slot in slot_rows:
                    s.add(NudgeLog(interaction_id=iid, action_id=aid, slot=slot, trigger=ans.intent.value, lang=ans.lang.value))
        except Exception as exc:
            log.warning("interaction.log_failed", error=repr(exc))


_PCT_IN = re.compile(r"(\d+(?:\.\d+)?)\s*%")


_SITUATION = re.compile(
    r"\bcan (?:au|you|the bank) help\b|\bwhat should i do\b|\bhow should i\b|\bwhich\b.{0,40}\b(?:suits?|right for|best for)\b|"
    r"\b(?:kya )?au (?:meri )?(?:madad|help) kar|\bkya karu|मदद कर|क्या करूं|क्या करूँ|क्या करना चाहिए",
    re.I,
)
# What the model's reading of `scope` leads to, when it is not a banking question
_OTHER_LANGUAGES = frozenset(
    {
        "Marathi",
        "Gujarati",
        "Tamil",
        "Telugu",
        "Kannada",
        "Malayalam",
        "Bengali",
        "Punjabi",
        "Odia",
        "Assamese",
        "Urdu",
        "Konkani",
        "Rajasthani",
        "Marwari",
        "Bhojpuri",
    }
)
_SCOPES = {
    "scam": (AnswerStatus.REDIRECTED, Intent.SECURE_CHANNEL, "scam"),
    "privacy": (AnswerStatus.ANSWERED, Intent.GREETING, "privacy"),
    "other": (AnswerStatus.REFUSED, Intent.OUT_OF_SCOPE, "out_of_scope"),
}
_LIST_NOISE = frozenset(
    "au small finance bank credit debit card cards best good which with and or for the a an of in to their its benefits features compare".split()
)
_LOOK_AGAIN_S = 6.0  # a second search and its answer need this much of the question's time
Sheets = Sequence[tuple[store.Sheet, list[tuple[store.Fact, Sentence, Chunk]]]]
_APPLY = re.compile(r"\bappl(?:y|ying|ication)\b", re.I)  # also read in the English search query, whatever the language
_RATE_WORD = re.compile(r"\brates?\b|\bbyaj\b|दर|ब्याज", re.I)


def _first_lookups(want: intent.Intent | None, question: str, search_query: str) -> list[tuple[str, dict[str, Any]]]:
    """The lookups a question's reading already settles, to run before the agent is asked. Anything less than certain is
    left to the agent, which still has every tool."""
    if not want:
        return []
    if want.area == "cards" and want.need in ("advise", "compare"):
        kind = "debit card" if re.search(r"\bdebit\b", search_query, re.I) else "credit card"
        need = " ".join(w for w in re.findall(r"[a-z]+", search_query.lower()) if w not in _LIST_NOISE)
        return [("list_products", {"kind": kind, "need": need[:120]})]
    # "I earn ₹95,000 and pay ₹12,000 EMI: how much home loan for 20 years?": one loan, and no amount but these two
    income, owed = want.facts.get("monthly_income"), want.facts.get("existing_emis") or 0
    loans = [t for t, pid in bank_tools.PRODUCT_OF.items() if any(p.id == pid for p in catalog.find(question))]
    if want.area == "loans" and want.need == "calculate" and income and len(loans) == 1 and {v for *_, v in intent.amount_spans(question)} <= {income, owed}:
        months = asked_tenure(question)
        args = {"loan_type": loans[0], "monthly_income": income, "existing_emis": owed, "years": months / 12 if months else None, "age": want.facts.get("age")}
        return [("plan_loan_budget", {k: v for k, v in args.items() if v})]
    return []


def companions(question: str, search_query: str, cfg: dict[str, Any]) -> list[str]:
    """The search plus the configured condition searches its question matches; [] when none match."""
    extra = [
        str(c["search"]) for c in cfg.get("companion_searches", []) if any(re.search(p, f"{question} {search_query}", re.I) for p in c.get("patterns", []))
    ]
    return [search_query, *dict.fromkeys(extra)] if extra else []


def _same_question(a: str, b: str) -> bool:
    ta, tb = content_terms(a), content_terms(b)
    return bool(ta) and len(ta & tb) / len(ta) >= 0.6


def _useful_summary(answer: str, simple: str, forced: bool = False) -> str | None:
    """The plain-words summary, only when it adds something: the customer asked for it, or the answer is long and
    the summary is clearly shorter. A short answer repeated word for word in a box is noise."""
    # The summary carries no citations; source ids the model left in it ("[S2][S3]") would show as raw text.
    simple = re.sub(r"\s*\[S?\d+\]", "", simple).strip()
    if not simple:
        return None
    if forced:
        return simple
    body = re.sub(r"\[\d+\]|\*\*", "", answer)
    words, sw = body.split(), simple.split()
    if len(words) < 45 or len(sw) > 0.6 * len(words):
        return None
    a, b = set(w.lower().strip(".,:;") for w in words), {w.lower().strip(".,:;") for w in sw}
    return None if b and len(b & a) / len(b) > 0.85 else simple


def tidy_text(text: str) -> str:
    """Model text as the widget renders it: paragraphs, "- " bullets and **bold** only. Headings, numbered or "*"/"•"
    bullets and stray markdown symbols are normalised so no raw "#", "*" or "1 -" reaches the customer."""
    out = []
    for raw in text.replace("\r", "").split("\n"):
        ln = raw.strip()
        ln = re.sub(r"^#{1,6}\s*", "", ln)
        ln = re.sub(r"^(?:[*•·–]|\d{1,2}\s?[.)-])\s+", "- ", ln)
        ln = re.sub(r"^-(?=\S)", "- ", ln) if ln.startswith("-") and not ln.startswith("--") else ln
        bold = re.findall(r"\*\*[^*\n]+?\*\*", ln)
        keep = {f"\0{i}\0": b for i, b in enumerate(bold)}
        for k, b in keep.items():
            ln = ln.replace(b, k, 1)
        ln = ln.replace("*", "").replace("`", "")
        for k, b in keep.items():
            ln = ln.replace(k, b)
        out.append(re.sub(r"[ \t]{2,}", " ", ln))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def row_cells(text: str) -> tuple[str, str] | None:
    """(tenure, rate) quoted from a rate-table row: "Tenures: 18 months 1 days to 24 months | Interest Rates (per annum):
    7.50% | Annualized Yield: 7.71%" → ("18 months 1 days to 24 months", "7.50%")."""
    from saarthi.rag.tenure import row_band

    if not row_band(text):
        return None
    cells = [c.split(":", 1) for c in text.split("|")]
    rate = next((c[1].strip() for c in cells[1:] if len(c) == 2 and re.search(r"interest|rate|roi", c[0], re.I) and _PCT_IN.search(c[1])), None)
    if rate is None:
        rate = next((c[-1].strip() for c in cells[1:] if _PCT_IN.search(c[-1])), None)
    return (cells[0][-1].strip(), rate) if rate else None


_NAV = re.compile(
    r"\b(where (can|do|should|will) i (find|get|see|check|download|read)|where is (the|your)|link (to|for)|which page)\b"
    r"|\b(kahan|kaha|kidhar)\b.*\b(milega|milegi|milenge|dekh|mil sakta|mil sakti)"
    r"|कहाँ.*(मिलेगा|मिलेगी|मिलेंगे|देख)",
    re.I,
)
_STYLE = re.compile(
    r"\b(in|using|with)\s+(very\s+)?(simple|easy|plain|layman'?s?|basic)\s+(words|terms|language|english)\b"
    r"|\b(explain(ed)?|tell me|describe)\s+(it\s+)?(simply|briefly|in short)\b|\b(simply put|in short|eli5|like i'?m (5|five|new))\b"
    r"|\b(aasan|asaan|aasaan|saral|simple)\s+(bhasha|bhaasha|shabdon|words|language)\s*(mein|me)?\b|(आसान|सरल) (भाषा|शब्दों) में",
    re.I,
)


def _restore_people(sess: dict[str, Any], cached: dict[str, Any]) -> None:
    """A cached answer still tells us who was asked about, for the follow-ups."""
    if cached.get("people"):
        sess["people"], sess["person"] = cached["people"], cached.get("person") or "self"
    if cached.get("refused"):
        sess["refused"] = cached["refused"]


def _update_refused(sess: dict[str, Any], cfg: dict[str, Any], question: str, want: intent.Intent | None) -> None:
    """Products the customer asked to avoid, as the model read it, kept for the chat. Asking about one again lifts it."""
    now = list(want.not_wanted) if want else []
    asked = prod.named_in(cfg, question)
    before = [name for name in sess.get("refused") or [] if not asked & prod.meant_by(cfg, name)]
    if now or before or sess.get("refused"):
        sess["refused"] = list(dict.fromkeys([*before, *now]))[:6]


def _refused_products(sess: dict[str, Any], cfg: dict[str, Any]) -> set[str]:
    return set().union(*(prod.meant_by(cfg, name) for name in sess.get("refused") or []))


_PERSONAL = re.compile(r"\b(i have|i've|i hold|i am|i'm|my|mere paas|mera|meri)\b.{0,60}(\d|₹|lakh|crore|years? old)", re.I)
_MULTI = re.compile(r"\b(compare|comparison|vs\.?|versus|difference|both|and also|as well as)\b|\?.+\?", re.I)


_ROW = re.compile(r"^[^|]{1,160}:\s*[^|]+(\s\|\s[^|]{1,160}:\s*[^|]+)+$")


def _page_hits(ranked: list[dict[str, Any]], ans: Answer) -> list[PageHit]:
    """Ranked pages for the answer. Cited pages go first (in citation order), then the rest by score."""
    cited = list(dict.fromkeys(c.url for c in ans.citations))
    order = {u: i for i, u in enumerate(cited)}
    rows = sorted(ranked, key=lambda p: (0, order[p["url"]]) if p["url"] in order else (1, p["rank"]))
    hits = []
    for i, p in enumerate(rows, start=1):
        cite = next((c for c in ans.citations if c.url == p["url"]), None)
        hits.append(
            PageHit(
                rank=i,
                url=p["url"],
                title=p["title"],
                section=cite.section if cite else p["section"],
                snippet=cite.quote if cite else p["snippet"],
                sentence_id=cite.sentence_id if cite else p["sentence_id"],
                highlight_url=cite.highlight_url
                if cite
                else highlight_url(p["url"], p["anchor"], p["sentence_id"], p.get("pdf_page", 0))
                if p["sentence_id"]
                else p["url"],
                score=p["score"],
                cited=cite is not None,
                pinned=p["pinned"],
                kind=source_kind(p["url"]),
                pdf_page=cite.pdf_page if cite else p.get("pdf_page", 0),
            )
        )
    return hits


def _is_table_row(text: str) -> bool:
    """Rows from the extractor look like "Tenure: 1 year | Rate: 7.25%"."""
    return bool(_ROW.match(text.strip()))


def normalize_citations(text: str) -> str:
    """Models sometimes write [ S2 ], [S1, S2], [S1;S2] or 【S1】; normalise to [S1][S2] before checking."""
    text = re.sub(r"[【〔]\s*(S\d+)\s*[】〕]", r"[\1]", text)
    return re.sub(r"\[\s*(S\d+(?:\s*[,;/&]\s*S\d+)*)\s*\]", lambda m: "".join(f"[{x}]" for x in re.findall(r"S\d+", m.group(1))), text)


def _language_problem(text: str, lang: Lang, *, strict: bool = True) -> str | None:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 12:
        return None
    deva = sum(1 for c in letters if "\u0900" <= c <= "\u097f") / len(letters)
    if lang == Lang.HI and deva < 0.3:
        return "the answer must be written in Hindi (Devanagari script), keeping product names and numbers as in the sources"
    if lang != Lang.HI and deva > 0.2:
        return "the answer must be written in Roman letters" + (" (Hinglish)" if lang == Lang.HINGLISH else " (English)")
    if strict and lang == Lang.HINGLISH and len(text.split()) >= 8 and len(_HINGLISH_WORDS.findall(text)) < 2:
        return "the user wrote in Hinglish: answer in Hinglish (Hindi in Roman letters, e.g. 'aapko ... milega'), not English"
    return None


_HINGLISH_WORDS = re.compile(
    r"\b(hai|hain|ho|hota|hoti|hote|ka|ki|ke|ko|se|mein|me|par|pe|aap|aapka|aapki|aapke|apna|apne|kya|kitna|kitni|"
    r"milega|milegi|milta|milti|sakte|sakta|sakti|nahi|nahin|aur|ya|lekin|agar|toh|to|jaise|liye|wala|wali|karna|karein|kare)\b",
    re.I,
)


def _card_fully_cited(card: Any) -> bool:
    cells = [c for row in (card or {}).get("rows") or [] for c in row.get("cells") or []] if isinstance(card, dict) else []
    return bool(cells) and all(re.fullmatch(r"\s*S\d+(\s*[,;/&]\s*S\d+)*\s*", str(c.get("cite") or "")) for c in cells)


def _card_text(card: Any) -> str:
    if not isinstance(card, dict):
        return ""
    parts = []
    for row in card.get("rows") or []:
        for cell in row.get("cells") or []:
            parts.append(f"{cell.get('text', '')} [{cell.get('cite', '')}]")
    for item in card.get("items") or []:
        parts.append(f"{item.get('text', '')} [{item.get('cite', '')}]")
    return " ".join(parts)


_CELL_CITE = re.compile(r"\s*[\[【]\s*S\d+(?:\s*[,;/&]\s*S\d+)*\s*[\]】]")


def _clean_cell(text: Any) -> str:
    """Card cells carry their citation in `cite`; a model that also writes "[S4]" into the text must not leak it."""
    return _CELL_CITE.sub("", str(text)).strip()


def _cell_cite(c: dict[str, Any]) -> str:
    """The cell's cite, or the first [S#] written into its text when the model put it there instead."""
    if c.get("cite"):
        return str(c["cite"])
    m = re.search(r"S\d+", str(c.get("text", "")))
    return m.group(0) if m and _CELL_CITE.search(str(c.get("text", ""))) else ""


def _renumber_card(card: dict[str, Any], order: dict[str, int]) -> dict[str, Any]:
    def n(cite: str) -> int | None:
        return order.get(str(cite))

    data: dict[str, Any] = {}
    if card.get("type") == "comparison":
        data["columns"] = [_clean_cell(c) for c in card.get("columns") or []]
        data["rows"] = [
            {
                "label": _clean_cell(r.get("label", "")),
                "cells": [{"text": _clean_cell(c.get("text", "")), "cite": n(_cell_cite(c))} for c in r.get("cells") or []],
            }
            for r in card.get("rows") or []
        ]
    else:
        data["items"] = [{"text": _clean_cell(i.get("text", "")), "cite": n(_cell_cite(i))} for i in card.get("items") or []]
    return data


def _cache_norm(question: str) -> str:
    """Unicode-safe normalization preserving Devanagari vowel marks (matras) and % / ₹."""
    return re.sub(r"[^\w\u0900-\u097F.%₹]+", " ", unicodedata.normalize("NFC", question.lower())).strip()


def _restore_cached_answer(cached: Any) -> Answer:
    """Load a cached Answer (supports wrapped {answer, search_query} and legacy flat dict), keeping intrinsic notices."""
    if isinstance(cached, dict) and "answer" in cached and isinstance(cached["answer"], dict):
        a = Answer.model_validate(cached["answer"])
        a.search_query = cached.get("search_query")
        return a
    return Answer.model_validate(cached)


# "which card has the lowest markup": only a look at every one can tell
_EXTREME = re.compile(r"\b(?:lowest|highest|least|most|cheapest|minimum|maximum|smallest|largest)\b", re.I)


async def _noop(_: dict[str, Any]) -> None:
    await asyncio.sleep(0)
