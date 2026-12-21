"""The answer engine: guard → route → understand → retrieve → generate → verify → compose → log."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, select

from saarthi.conversion import cards as conv
from saarthi.conversion import journeys as jr
from saarthi.conversion import products as prod
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Citation, Intent, Lang, PageHit, RetrievedChunk, source_kind
from saarthi.ingest.facts import pages_agree, stale_dates
from saarthi.lang import content_terms, correct_spelling, detect_lang, hinglish_to_english
from saarthi.ops import metrics as m
from saarthi.ops import spend
from saarthi.providers.llm import LLMResult, RateLimited, parse_json
from saarthi.rag import blocks as blk
from saarthi.rag import calc as calcmod
from saarthi.rag import evidence, prompts, rate_overview, rate_tables, trace
from saarthi.rag.compare import facets
from saarthi.rag.links import highlight_url
from saarthi.rag.messages import msg
from saarthi.rag.retriever import Retriever, internal_list
from saarthi.rag.router import RouteDecision, route
from saarthi.rag.tenure import asked_category, asked_tenure, matching_rows, row_category, special_slab
from saarthi.rag.retriever import _RATE_Q
from saarthi.rag.verify import CITE, verify_answer
from saarthi.runtime import Runtime
from saarthi.security import pii
from saarthi.security.injection import detect
from saarthi.storage.db import ConflictRow, CrawlEvent, FactRow, Interaction, NudgeLog

# A prompt change must not serve answers written under the old prompt (or old answer cards) from the cache.
_PROMPT_REV = hashlib.sha256(
    b"".join(Path(m.__file__).read_bytes() for m in (prompts, rate_overview, blk, calcmod, evidence))  # type: ignore[arg-type]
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


@dataclass
class Usage:
    prompt: int = 0
    completion: int = 0
    cost: float = 0.0
    calls: list[str] = field(default_factory=list)

    def add(self, r: LLMResult, prices: dict[str, tuple[float, float]]) -> None:
        self.prompt += r.prompt_tokens
        self.completion += r.completion_tokens
        self.cost += m.cost_usd(prices, r.model, r.prompt_tokens, r.completion_tokens)
        self.calls.append(r.model)
        m.LLM_TOKENS.labels(r.model, "prompt").inc(r.prompt_tokens)
        m.LLM_TOKENS.labels(r.model, "completion").inc(r.completion_tokens)


def session_key(session_id: str) -> str:
    return "sess:" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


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
        t0 = time.perf_counter()
        timings: dict[str, float] = {}
        usage = Usage()
        iid = uuid.uuid4().hex
        emit = emit or _noop

        masked = pii.mask(req.question[: self.rt.settings.max_question_chars])
        question = masked.text.strip()
        version, cfg = await self.rt.config.active()
        sess = await self._session(req.session_id)
        lang = Lang(req.lang) if req.lang in ("en", "hi", "hinglish") else detect_lang(question)
        notices: list[str] = []
        if masked.has_credentials:
            notices.append(pii.credential_notice(masked.found, lang.value))
            m.BLOCKED.labels("credentials").inc()

        decision = route(question, cfg)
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
        if masked.has_credentials and len(re.sub(r"\[[A-Z ]+ hidden\]|\W", "", question)) < 12:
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
            card, buttons = conv.channel_card(ts, cfg)
            ans = Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.INFORMATION,
                lang=lang,
                text=ts.get(f"prompt_{lang.value}") or ts.get("prompt", ""),
                cards=[Card(type="chooser", title="", data={"id": ts.get("id"), "options": options}), card],
                actions=buttons,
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
                text=msg("out_of_scope", lang.value),
                followups=self._default_prompts(cfg, req.page_url, lang)[:3],
            )
        elif (
            decision.journey
            and decision.journey_only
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
            ans = await self._information(req, question, lang, decision, cfg, version, sess, usage, timings, emit)

        ans.notices = notices + ans.notices
        if not (decision.topic and decision.topic.get("minor")) and not decision.troubleshoot:
            self._next_steps(ans, question, decision, cfg, sess, quiet=masked.has_credentials)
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
            and not decision.troubleshoot
            and ans.intent == Intent.INFORMATION
            and ans.status in (AnswerStatus.NOT_FOUND, AnswerStatus.SEARCH_ONLY, AnswerStatus.ANSWERED)
        ):
            ans.followups = self._default_prompts(cfg, req.page_url, lang)[:3]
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

    async def _understand(self, req, question, lang, history, usage, generation_on) -> tuple[str, list[str], str, Lang]:  # type: ignore[no-untyped-def]
        """Rewrite the question into an English search query (+ sub-questions, topic); may upgrade EN to Hinglish."""
        search_query, subs, topic = question, [], ""
        # The understand call (rewrite, follow-up resolution, splitting) is skipped for short, self-contained
        # questions: rules handle them (the Hindi/Hinglish word map below for those), saving a model call.
        words = len(question.split())
        # A question told through the customer's own situation ("I have ₹11 lakh…", "I am 62…") searches far better as
        # the products and facts it needs, without the personal figures diluting relevance (see _PERSONAL).
        needs_llm = bool(history) or words > 14 or bool(_MULTI.search(question)) or (lang != Lang.EN and words > 8) or bool(_PERSONAL.search(question))
        if not needs_llm:
            search_query = correct_spelling(question)
        elif generation_on and not self.breaker.is_open:
            try:
                r = await self.rt.llm.chat(
                    prompts.understand_messages(question, history), model=self.rt.settings.llm_model_fast, json_mode=True, max_tokens=220, timeout=6
                )
                usage.add(r, self.rt.settings.llm_prices)
                u = parse_json(r.text)
                search_query = str(u.get("search_query") or question)[:300]
                subs = [str(s)[:200] for s in (u.get("sub_questions") or [])][:3]
                topic = str(u.get("topic") or "")[:60]
                # Script detection decides Hindi (Devanagari) vs Roman text; the model may only upgrade
                # Roman text that looked English to Hinglish.
                if req.lang == "auto" and lang == Lang.EN and u.get("language") == "hinglish":
                    lang = Lang.HINGLISH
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
        if months and months >= 12 and months == int(months) and not re.search(r"\bmonths?\b", search_query, re.I):
            search_query = f"{search_query} {int(months)} months"
        # AU's tables call the non-senior rate "Retail"; "regular customer" alone only finds the senior table (the
        # follow-up rewrite often still carries "senior" over from the last turn).
        if asked_category(question, search_query) == "regular":
            search_query = re.sub(r"\bsenior( citizens?)?\b|\bregular\b|\bcustomers?\b", " ", search_query, flags=re.I)
            search_query = re.sub(r"\s+", " ", f"{search_query} retail").strip()
        trace.note("understand", search_query=search_query, sub_questions=subs, topic=topic, lang=lang.value, model_rewrite=needs_llm)
        return search_query, subs, topic, lang

    async def probe(self, question: str, session_id: str = "") -> dict[str, Any]:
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
        sq, subs, _, lang = await self._understand(AskRequest(question=q, session_id=session_id), q, lang, sess.get("turns", [])[-3:], usage, True)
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
        history = sess.get("turns", [])[-3:]
        sess["_simple_req"] = bool(req.simple)
        await self.sync()

        cache_key = None
        if features.get("answer_cache", True) and not history and not req.simple:
            norm = re.sub(r"\W+", " ", question.lower()).strip()
            cache_key = (
                "ans:"
                + hashlib.sha256(
                    f"{version}|{_PROMPT_REV}|{self.rt.vectors.collection}|{self.content_rev}|{self.rt.pins.revision}|{lang.value}|{norm}".encode()
                ).hexdigest()[:40]
            )
            if generation_on and (cached := await self.rt.cache.get(cache_key)):
                m.CACHE_HITS.inc()
                a = Answer.model_validate(cached)
                a.notices = []
                return a

        # 1. understand
        t = time.perf_counter()
        search_query, subs, topic, lang = await self._understand(req, question, lang, history, usage, generation_on)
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

        trace.note("retrieve", queries=queries, facets=fc, chunks=trace.chunks_summary(chunks), gate=self.retriever.gate)

        def done(a: Answer, path: str = "model") -> Answer:
            trace.note("answer_path", path=path, status=a.status.value)
            a.pages = _page_hits(ranked_pages, a)
            a.search_query = search_query
            return a

        timings["retrieve"] = round((time.perf_counter() - t) * 1000, 1)
        m.STAGE.labels("retrieve").observe(timings["retrieve"] / 1000)

        # A broad rate question ("What are the FD rates?") is answered from AU's rate tables directly: complete
        # (highest, lowest, common tenures, regular and senior), every number cited, no model call.
        # "How much will ₹X for N months earn?" gets the row for that tenure, the maturity and a calculator.
        if features.get("rate_overview", True):
            cat = asked_category(question, search_query)
            urls = [p["url"] for p in ranked_pages[:5]]
            if variant := await rate_overview.fixed_tenure_variant(self.pages, cfg, question, search_query, lang, cat, urls):
                return done(variant, "rate_overview.fixed_tenure_variant")
            # The amount the customer stated in this conversation carries over to a follow-up about another tenure.
            if stated := rate_overview.amount_asked(question):
                sess["amount"] = stated
            if calc := rate_overview.calc_asked(question, search_query, sess.get("amount") if history else None):
                if calc_ans := await rate_overview.calculate(self.pages, cfg, calc, lang, cat, urls):
                    return done(calc_ans, "rate_overview.calculate")
            elif cmp_ask := rate_overview.compare_asked(question, search_query):
                if cmp_ans := await rate_overview.compare(self.pages, cfg, cmp_ask, lang, cat, urls):
                    return done(cmp_ans, "rate_overview.compare")
            elif tr_ask := rate_overview.tenure_rate_asked(question, search_query):
                if tenure_ans := await rate_overview.at_tenure(self.pages, cfg, tr_ask, lang, cat, urls):
                    return done(tenure_ans, "rate_overview.at_tenure")
            elif product := rate_overview.product_asked(question, search_query):
                if overview := await rate_overview.build(self.pages, cfg, product, lang, cat, urls, question=question):
                    return done(overview, "rate_overview.build")
        if not generation_on or self.breaker.is_open:
            return done(self._search_only(chunks, lang, "search_only"), "search_only")
        best = max((c.rerank_score or -99 for c in chunks), default=-99)
        if not chunks or best < self.retriever.gate:
            # "Where can I find X?" asks for a page, not a fact: no sentence answers it, but a strong official page
            # match (authority boosts included) does. Point to those pages; nothing is generated.
            if chunks and _NAV.search(question) and max(c.score for c in chunks) >= self.retriever.gate:
                return done(self._navigate(chunks, lang), "navigate")
            return done(self._not_found(chunks, lang), "not_found_gate")

        # 3. generate + verify (one regeneration on failure). The pages being read go out first, so the customer sees
        # where the answer comes from while it is written and checked; the text itself is shown only once verified.
        await emit({"type": "sources", "pages": [{"title": p["title"], "url": p["url"], "section": p["section"]} for p in ranked_pages[:4]]})
        await emit({"type": "status", "stage": "checking"})
        sources, sid_map, neighbours = self._sources(chunks)
        # Complete source tables for the question (a table split over several chunks is put back together), each
        # row citable; the model plans table / calculation blocks over them and never retypes their numbers.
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
            trace.note("tables", tables=[{"id": t["id"], "section": t["section"], "rows": len(t["rows"]), "kind": t["kind"], "effective": t.get("effective")} for t in tables_payload])
        plan: blk.Plan | None = None
        calc_plan: blk.Plan | None = None
        allowed = conv.candidate_actions(f"{search_query} {question}", topic, cfg) if features.get("conversion_buttons", True) and not sess.get("minor") else []
        t = time.perf_counter()
        feedback = None
        data: dict[str, Any] | None = None
        vres = None
        context = {k: f"{v['chunk'].title} {v['chunk'].section} {v['chunk'].url}" for k, v in sid_map.items()}
        category = asked_category(question, search_query)
        rows = matching_rows(question, search_query, {k: v["text"] for k, v in sid_map.items()})
        if category:
            # Only the rows for the customer type asked about (regular vs senior tables share tenure bands).
            rows = [r for r in rows if row_category(f"{context[r]} {sid_map[r]['text']}", sid_map[r]["text"]) in (category, None)]
        # Special-variant tables (non-callable, ≥ ₹1 crore, bulk) only when the customer asked about that variant.
        rows = [r for r in rows if not special_slab(context[r], f"{question} {search_query}")] or rows
        for attempt in range(2):
            msgs = prompts.answer_messages(
                question=question,
                search_query=search_query,
                lang=lang.value,
                sources=sources,
                allowed_actions=allowed,
                history=history,
                feedback=feedback,
                simple=req.simple,
                tenure_rows=rows,
                tables=tables_payload,
            )
            trace.note("prompt", attempt=attempt, messages=msgs)
            try:
                r = await self._generate(msgs)
            except Exception as exc:
                trace.note("model_error", attempt=attempt, error=repr(exc)[:300])
                log.warning("generate.failed", error=repr(exc))
                # A rate limit is the provider pacing us, not an outage: it must not open the breaker for minutes.
                if not isinstance(exc, RateLimited):
                    self._breaker(False, cfg)
                if len(rows) == 1 and (quoted := self._quote_row(rows[0], sid_map, lang)):
                    data, vres = quoted, None
                    break
                return done(self._search_only(chunks, lang, "busy"), "busy")
            usage.add(r, self.rt.settings.llm_prices)
            trace.note("model_output", attempt=attempt, model=r.model, text=r.text, prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens)
            try:
                data = parse_json(r.text)
            except Exception:
                feedback, data = "output was not valid JSON", None
                m.VERIFY_FAIL.labels("bad_json").inc()
                continue
            if not data.get("answerable"):
                break
            for fld in ("answer", "simple"):
                if isinstance(data.get(fld), str):
                    data[fld] = normalize_citations(data[fld])
            card_text = _card_text(data.get("card"))
            # A comparison whose every cell cites a source but whose prose cites nothing: the prose is unchecked,
            # so it is replaced by a fixed intro and the (checked) card carries the answer.
            if card_text and not CITE.search(str(data.get("answer", ""))) and _card_fully_cited(data.get("card")):
                data["answer"], data["simple"] = msg("compare_intro", lang.value), None
            plan = blk.plan(data.get("blocks"), tables, sid_of, sid_map, str(data.get("answer", "")), rate_overview.amount_asked(question))
            trace.note("plan", attempt=attempt, blocks=[{k: v for k, v in b.items() if k in ("type", "id")} for b in plan.blocks], problems=plan.problems)
            extra = [str(data.get("simple") or ""), card_text, *plan.verify_texts]
            lang_problem = _language_problem(str(data.get("answer", "")), lang, strict=not self.rt.llm_is_fake)
            vres = verify_answer(
                str(data.get("answer", "")),
                extra_texts=extra,
                sources={k: v["text"] for k, v in sid_map.items()},
                neighbours=neighbours,
                question=question,
                trusted_link=self.rt.rules.is_trusted_link,
                context=context,
                tenure_rows=rows,
                asked_months=asked_tenure(question, search_query),
                category=category,
                card=data.get("card") if isinstance(data.get("card"), dict) else None,
                lang=lang.value,
            )
            if lang_problem:
                vres.problems.append(lang_problem)
            if plan.problems:
                vres.problems.extend(plan.problems)
                vres.ok = False
            trace.note("verify", attempt=attempt, ok=vres.ok and not lang_problem, problems=list(vres.problems))
            if vres.ok and not lang_problem:
                break
            log.info("verify.failed", attempt=attempt, problems=vres.problems[:5], answer=str(data.get("answer", ""))[:300])
            for p in vres.problems:
                m.VERIFY_FAIL.labels(p.split(":")[0].split(" ")[0][:24]).inc()
            # A rate question whose matching table row is known: quote that row instead of a whole second generation
            # (faster, and the quote is the source itself).
            if len(rows) == 1 and (quoted := self._quote_row(rows[0], sid_map, lang)):
                log.info("verify.quoted_row", row=rows[0])
                m.VERIFY_FAIL.labels("quoted_row").inc()
                data, vres = quoted, None
                break
            feedback = "; ".join(vres.problems)
            if plan and (plan.calcs or any("calculation" in x for x in plan.problems)):
                feedback += (
                    ". Keep the calculation block(s); write the results only as references like {C1.total} (never type a ₹ figure "
                    "you worked out, in answer or simple); end every sentence with [S#] ids"
                )
            if plan and not plan.problems and plan.calcs:
                calc_plan = plan  # a valid calculation: kept as the fallback if the wording fails again
            data = None if attempt == 1 else data
        timings["generate"] = round((time.perf_counter() - t) * 1000, 1)
        m.STAGE.labels("generate").observe(timings["generate"] / 1000)
        self._breaker(True, cfg)

        model_ok = bool(data and data.get("answerable") and vres and not vres.problems)
        if not model_ok and not (data and data.get("quoted_row")):
            # The model said "not in the sources" or failed the checks twice: the one matching row still answers it.
            data = self._quote_row(rows[0], sid_map, lang) if len(rows) == 1 else None
        table_fallback = False
        if not data and calc_plan is not None and calc_plan.calcs:
            # The wording failed twice but the calculation was valid: show the computed result (from the cited table)
            # under a one-line intro; nothing the model wrote is shown.
            data, plan, table_fallback = self._calc_answer(calc_plan, sid_map, lang), calc_plan, True
            plan.blocks = [b for b in plan.blocks if b["type"] != "conditions"]
        t0_ = tables[0] if tables else None
        if not data and t0_ and getattr(t0_, "hit", False) and getattr(t0_, "overlap", 0) >= 0.3 and _RATE_Q.search(f"{question} {search_query}"):
            # The wording failed the checks twice, but the question is about a published table that was found: show
            # that table itself (every row cited) under a one-line intro, rather than "couldn't find this".
            data, plan, table_fallback = self._table_answer(tables[0], sid_of, lang), blk.Plan(), True
            plan.blocks.append({"type": "table", "table": tables[0], "highlight": []})
            plan.sids += [x for x in (sid_of.get(r.sentence.id) for r in tables[0].rows) if x]
        if not data:
            return done(self._not_found(chunks, lang))

        if plan is None or not (model_ok or table_fallback):
            plan = blk.Plan()
        data["_plan"], data["_sid_of"] = plan, sid_of
        ans = done(self._compose(data, sid_map, lang, question, search_query, topic, cfg, sess, decision))
        await rate_tables.stamp_effective(self.pages, ans.citations)
        if cache_key and ans.status == AnswerStatus.ANSWERED:
            await self.rt.cache.set(cache_key, ans.model_dump(mode="json"), self.rt.settings.answer_cache_ttl_s)
        return ans

    @staticmethod
    def _calc_answer(p: blk.Plan, sid_map: dict[str, dict[str, Any]], lang: Lang) -> dict[str, Any]:
        cid, c = next(iter(p.calcs.items()))
        cite = f"[{c.cites[0]}]" if c.cites else ""
        src = getattr(c, "source", None) or {}
        when = f", effective {src['effective']}" if src.get("effective") else ""
        text = {
            "en": f"{c.result_label}: about **{{{cid}.total}}**, worked out from AU's published rates{when} (an illustration; the working is below). {cite}",
            "hi": f"{c.result_label}: लगभग **{{{cid}.total}}**, AU की प्रकाशित दरों से{when} (एक उदाहरण; हिसाब नीचे है)। {cite}",
            "hinglish": f"{c.result_label}: lagbhag **{{{cid}.total}}**, AU ki published rates se{when} (ek illustration; hisaab neeche hai). {cite}",
        }[lang.value]
        return {"answerable": True, "answer": text, "simple": None, "followups": [], "action_ids": [], "quoted_row": True}

    @staticmethod
    def _table_answer(t: evidence.SourceTable, sid_of: dict[str, str], lang: Lang) -> dict[str, Any]:
        eff = sid_of.get(t.effective_ref[0].id) if t.effective_ref else None
        first = sid_of.get(t.rows[0].sentence.id) if t.rows else None
        cite = f"[{eff or first}]" if (eff or first) else ""
        when = f" ({t.effective})" if t.effective else ""
        text = {
            "en": f"Here is AU's published table: {t.heading}{when}. {cite}",
            "hi": f"AU की प्रकाशित तालिका: {t.heading}{when}। {cite}",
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

    async def _generate(self, msgs: list[dict[str, str]]) -> LLMResult:
        s = self.rt.settings
        try:
            # When the answer model is rate-limited for more than a second, the fallback model (its own limit) answers
            # at once instead of the customer waiting for the limit to reset; the verifier checks it the same way.
            return await self.rt.llm.chat(msgs, model=s.llm_model_answer, json_mode=True, max_tokens=900, timeout=s.llm_timeout_s, max_wait=1.0)
        except Exception as exc:
            m.LLM_ERRORS.labels(s.llm_model_answer).inc()
            log.warning("generate.primary_failed", error=repr(exc), fallback=s.llm_model_fallback)
            return await self.rt.llm.chat(msgs, model=s.llm_model_fallback, json_mode=True, max_tokens=900, timeout=s.llm_timeout_s)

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
    def _sources(self, chunks: list[RetrievedChunk]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[str]]]:
        sources: list[dict[str, Any]] = []
        sid_map: dict[str, dict[str, Any]] = {}
        neighbours: dict[str, list[str]] = {}
        n = 0
        for rc in chunks:
            c = rc.chunk
            _, topics = self.rt.rules.authority_for(c.url)
            ids = []
            # Offers whose validity date has passed are never used as evidence (they stay visible to admins
            # in the content radar); answering from them would quote an expired rate as current.
            expired = {x["sentence_id"] for x in stale_dates(c, date.today())}
            for s in c.sentences:
                if s.id in expired:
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

    def _compose(self, data, sid_map, lang, question, search_query, topic, cfg, sess, decision) -> Answer:  # type: ignore[no-untyped-def]
        plan: blk.Plan = data.get("_plan") or blk.Plan()
        # Result references ({C1.total}) are filled in only now, after the text passed verification: the figures
        # come from the calculation engine, not from the model.
        answer = calcmod.fill(str(data.get("answer", "")).strip(), plan.calcs)
        answer = calcmod.REF.sub("", answer)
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
        fd = None if any(c.type in ("calculation", "table") for c in cards) else conv.fd_calculator_card(question, search_query, citations)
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
            simple=_useful_summary(text, calcmod.REF.sub("", calcmod.fill(str(data.get("simple") or ""), plan.calcs)), forced=bool(sess.get("_simple_req"))),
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

    def _next_steps(self, ans: Answer, question: str, decision: RouteDecision, cfg: dict[str, Any], sess: dict[str, Any], *, quiet: bool = False) -> None:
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
        pid, _ = prod.detect_product(cfg, question, ans.search_query or "", urls)
        not_found = ans.status == AnswerStatus.NOT_FOUND
        named = bool(pid) and prod.detect_product(cfg, question)[0] == pid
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

    async def journey(self, jid: str, answers: dict[str, str], lang: str, session_id: str = "") -> Answer:
        """Result of a guided journey (deterministic, cited). Raises KeyError for an unknown journey, ValueError for bad answers."""
        t0 = time.perf_counter()
        _, cfg = await self.rt.config.active()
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
                versions=self._versions((await self.rt.config.active())[0]),
            )
        )
        m.REQUESTS.labels(ans.intent.value, ans.status.value, ans.lang.value).inc()
        m.LATENCY.observe(ans.timings_ms["total"] / 1000)
        return ans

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

    def _default_prompts(self, cfg: dict[str, Any], page_url: str | None, lang: Lang = Lang.EN) -> list[str]:
        """Starter chips for the page, in the reply's language (falls back to English)."""
        rules = cfg.get("page_prompts", [])
        rule = next((p for p in rules if page_url and re.search(p["pattern"], page_url, re.I)), rules[-1] if rules else {})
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

    async def _remember(self, session_id: str, sess: dict[str, Any], question: str, ans: Answer) -> None:
        if not session_id:
            return
        turns = sess.get("turns", [])
        turns.append(
            {
                "q": question[:300],
                "search": str(sess.pop("_last_search", question))[:300],
                "a": re.sub(r"\[\d+\]", "", ans.text)[:400],
                "status": ans.status.value,
            }
        )
        sess["turns"] = turns[-6:]
        await self.rt.cache.set(session_key(session_id), sess, self.rt.settings.session_ttl_s)

    async def not_now(self, session_id: str, action_id: str, interaction_id: str | None) -> None:
        sess = await self._session(session_id)
        sess.setdefault("not_now", [])
        if action_id not in sess["not_now"]:
            sess["not_now"].append(action_id)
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
            "fallback_model": st.llm_model_fallback,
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
    simple = simple.strip()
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


async def _noop(_: dict[str, Any]) -> None:
    await asyncio.sleep(0)
