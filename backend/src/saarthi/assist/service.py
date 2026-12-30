"""One question from start to finish.

    safety and fixed replies → AU's tables when they answer it outright → evidence → one streamed call → gate → customer

The model may ask for a lookup or a calculation, which makes a second call; three is the most. A sentence that fails the
gate is written again once when the answer cannot do without it, and is otherwise left out with a word to the customer.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, select

from saarthi import privacy as pii
from saarthi.agent import bank_tools
from saarthi.agent import router as tool_router
from saarthi.agent import state as slots
from saarthi.agent.ledger import EvidenceLedger, ToolEvidence
from saarthi.agent.tools import ToolContext, agent_tool_schemas, build_tool_guard, execute_agent_tool
from saarthi.assist import gate as gating
from saarthi.assist import gather, lists, offers, prompt, record, situation
from saarthi.assist.record import Usage
from saarthi.assist.shelf import Shelf
from saarthi.assistant import AskRequest, Emit, session_key
from saarthi.conversion import cards as conv
from saarthi.conversion import journeys as jr
from saarthi.conversion import products as prod
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Intent, Lang, PageHit, RetrievedChunk, source_kind
from saarthi.factsheets.governance import ANNUAL_FEE
from saarthi.ingest.facts import pages_agree
from saarthi.lang import content_terms, detect_lang
from saarthi.ops import calls, spend
from saarthi.ops import metrics as m
from saarthi.providers.llm import LLMResult
from saarthi.rag import intent, named_pages, other_banks, rate_overview, rate_tables, savings_overview, tenure, third_party, trace
from saarthi.rag.claims import subjects_in
from saarthi.rag.hindi_units import hindi_units, plain_labels
from saarthi.rag.links import highlight_url
from saarthi.rag.messages import msg
from saarthi.rag.retriever import Retriever, internal_list
from saarthi.rag.router import RouteDecision, route
from saarthi.rag.verify import reason_code
from saarthi.security.injection import detect
from saarthi.storage.db import ConflictRow, CrawlEvent, FactRow

log = structlog.get_logger(__name__)

# Answers written under other rules are not served from the cache
PROMPT_REV = hashlib.sha256(
    b"".join(Path(f.__file__ or "").read_bytes() for f in (prompt, gating, gather, rate_overview, rate_tables, bank_tools))
).hexdigest()[:12]
MAX_CALLS = 3
MAX_TOKENS = 700
SILENCE_S = 8.0  # the longest wait for the next piece of a reply
_READS = frozenset({"search_au", "product_facts", "list_products", "lookup_rate", "loan_rate"})
_CONTROL = re.compile(r"@(ACCOUNT|DO_IT|TROUBLE|COMPLAINT|PRIVACY|UNLAWFUL|OTHERS|OFF_TOPIC|NOT_FOUND)\b")
# The secure intent (runtime config) whose wording and channels answer each of these words
_CHANNELS_FOR = {"ACCOUNT": "account_specific", "DO_IT": "self_service", "TROUBLE": "app_issue", "COMPLAINT": "complaint"}
_APPLY = re.compile(r"\bappl(?:y|ying|ication)\b|आवेदन|अप्लाई", re.I)
_BORROW = re.compile(r"\b(?:loans?|credit cards?|borrow)\b|लोन|क्रेडिट कार्ड", re.I)
_LEFT_OUT = {
    "en": "One detail could not be confirmed on AU's pages, so I have left it out.",
    "hi": "एक जानकारी AU के पेजों पर पक्की नहीं हो पाई, इसलिए उसे यहाँ नहीं बताया गया है।",
    "hinglish": "Ek jaankari AU ke pages par pakki nahi ho payi, isliye use yahan nahi bataya gaya hai.",
}


_SHORTENED = {
    "en": "Your question was shortened to the first {n} characters before answering.",
    "hi": "जवाब देने से पहले आपका सवाल पहले {n} अक्षरों तक छोटा किया गया है।",
    "hinglish": "Jawab dene se pehle aapka sawal pehle {n} characters tak chhota kiya gaya hai.",
}


async def _quiet(_: dict[str, Any]) -> None:
    return None


class Assistant:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.retriever = Retriever(rt)
        self.breaker = m.CircuitBreaker()
        self._pages = jr.PageReader(rt)
        self.shelf = Shelf(rt, self._pages)
        self.content_rev = -1
        self._synced_at = 0.0
        self._radar: dict[str, dict[str, Any]] = {}  # sentence id → the disagreement an administrator has not settled

    @property
    def pages(self) -> Any:
        return self._pages

    @pages.setter
    def pages(self, reader: Any) -> None:
        self._pages = reader
        self.shelf = Shelf(self.rt, reader)

    # ------------------------------------------------------------------ staying up to date
    async def sync(self, force: bool = False) -> None:
        """Content that changed in another process (the nightly crawl, an approval) reaches the answers within a minute."""
        if not force and time.monotonic() - self._synced_at < 60:
            return
        self._synced_at = time.monotonic()
        await self.rt.pins.refresh(self.rt.db)
        try:
            async with self.rt.db.session() as s:
                kinds = ("new", "changed", "removed", "fact_changed", "fact_removed")
                rev = int((await s.execute(select(func.max(CrawlEvent.id)).where(CrawlEvent.kind.in_(kinds)))).scalar_one() or 0)
        except Exception as exc:
            log.warning("assist.sync_failed", error=repr(exc))
            return
        if rev != self.content_rev:
            self.content_rev = rev
            self._pages.clear()
            await self.refresh_conflicts()
        self.shelf.refresh(rev)

    async def refresh_conflicts(self) -> None:
        async with self.rt.db.session() as s:
            rows = (await s.execute(select(ConflictRow).where(ConflictRow.status == "open"))).scalars().all()
        self._radar = {v["sentence_id"]: {"id": r.id, "key": r.key, "values": r.values} for r in rows if not pages_agree(r.values) for v in r.values}

    # ------------------------------------------------------------------ the question
    async def ask(self, req: AskRequest, emit: Emit | None = None) -> Answer:
        self.rt.asking += 1  # content updates wait while a customer is being answered
        iid, s, ans = uuid.uuid4().hex, self.rt.settings, None
        with calls.budget(min(MAX_CALLS, s.ask_max_calls), s.ask_deadline_s) as spent, trace.capture() as t:
            try:
                ans = await self._ask(req, iid, emit or _quiet)
                return ans
            finally:
                self.rt.asking -= 1
                self.rt.defer(record.timing(self.rt, iid, req, ans, spent, t))

    async def _ask(self, req: AskRequest, iid: str, emit: Emit) -> Answer:
        t0 = time.perf_counter()
        usage = Usage()
        timings: dict[str, float] = {}
        limit = self.rt.settings.max_question_chars
        version, cfg = await self.rt.config.active()
        features = cfg.get("features", {})
        sess = await self._session(req.session_id)
        before = str((sess.get("turns") or [{}])[-1].get("q") or "")
        finder = self.rt.pii if features.get("pii_model", True) else None
        hide = partial(pii.mask, req.question[:limit], before)
        masked = hide() if finder is None else await self.rt.compute.run(partial(hide, model=finder))
        question = masked.text.strip()
        lang = Lang(req.lang) if req.lang in ("en", "hi", "hinglish") else detect_lang(question)
        notices = []
        if len(req.question) > limit:
            notices.append(_SHORTENED[lang.value].format(n=limit))
        if masked.has_credentials:
            notices.append(pii.credential_notice(masked.found, lang.value))
            m.BLOCKED.labels("credentials").inc()

        writes = bool(features.get("generation", True)) and not self.rt.settings.kill_switch and not self.breaker.is_open
        if writes and await spend.over_budget(self.rt):
            writes = False  # the day's model budget is used up: search only until midnight IST
            m.BUDGET_CAPPED.inc()
        m.KILL.set(1 if writes else 0)
        decision = route(question, cfg, has_history=bool(sess.get("turns")), model_reads=writes and not self.rt.llm_is_fake)
        trace.note("route", intent=decision.intent.value, labels=list(decision.labels), journey=decision.journey, lang=lang.value)
        if decision.minor or ((age := slots._AGE.search(tenure.without_how_long(question))) and int(next(g for g in age.groups() if g)) < 18):
            sess["minor"] = True
        await emit({"type": "status", "stage": "understanding"})

        sess["_search"] = question
        ans = self._fixed(question, lang, decision, cfg, sess, req, writes)
        if ans is None:
            ans = await self._answer(req, question, lang, decision, cfg, version, sess, usage, timings, emit, writes)

        if masked.has_credentials and ans.status == AnswerStatus.NOT_FOUND:  # "my OTP is ..., is my account safe?"
            card, buttons = conv.channel_card({"channels": situation.SECURITY_CHANNELS}, cfg)
            ans.status, ans.intent, ans.text, ans.search_results = AnswerStatus.REDIRECTED, Intent.SECURE_CHANNEL, situation.in_case(lang.value), []
            ans.cards, ans.actions = [card], buttons
        ans.notices = [*notices, *ans.notices]
        ans.question_masked = question if masked.found else None
        if writes and not self.rt.llm_is_fake and (language := gather.other_language(question)):
            ans.text = await self._in_their_language(ans.text, language, usage)
        self._finish(ans, question, decision, cfg, sess, req, quiet=masked.has_credentials or bool(pii.HIDDEN.search(question)))
        ans.interaction_id = iid
        ans.timings_ms = {**timings, "total": round((time.perf_counter() - t0) * 1000, 1)}
        ans.cost_usd = round(usage.cost, 6)
        await spend.add(self.rt, usage.cost)
        await record.remember(self.rt, req.session_id, sess, question, str(sess.get("_search") or question), ans)
        self.rt.defer(record.interaction(self.rt, iid, req, question, ans, usage, masked.found + decision.labels, self._versions(version)))
        m.REQUESTS.labels(ans.intent.value, ans.status.value, ans.lang.value).inc()
        m.LATENCY.observe(ans.timings_ms["total"] / 1000)
        return ans

    def _fixed(self, question: str, lang: Lang, d: RouteDecision, cfg: dict[str, Any], sess: dict[str, Any], req: AskRequest, writes: bool) -> Answer | None:
        """The replies that are worded in advance: safety first, then a person, a greeting, a vague problem."""
        L = lang.value
        say = partial(Answer, lang=lang)
        starters = offers.prompts(cfg, req.page_url, L)
        if pii.only_secret(question):
            return say(status=AnswerStatus.REDIRECTED, intent=Intent.SECURE_CHANNEL, text=msg("credentials_only", L))
        if d.intent == Intent.ATTACK:
            m.BLOCKED.labels("injection").inc()
            return say(status=AnswerStatus.REFUSED, intent=Intent.ATTACK, text=msg("refuse_attack", L), followups=starters[:3])
        if d.intent == Intent.SECURE_CHANNEL and d.secure_intent:
            return self._secure(d.secure_intent, question, lang, cfg, sess, d)
        if d.troubleshoot and gating.named_in(self.shelf.sheets, question):  # "the annual fee of Xcite Ultra" says which one
            d.troubleshoot = None
        if d.troubleshoot and d.troubleshoot.get("first_turn_only") and re.search(r"\d", question):
            d.troubleshoot = None  # "interest on ₹12 lakh for 2 years" says enough for the model to understand it, or to ask better
        if ts := d.troubleshoot:  # "My card isn't working": each choice asks a question that can be answered
            pick = lambda v: v.get(L) or v.get("en", "") if isinstance(v, dict) else str(v)  # noqa: E731
            options = [{"label": pick(o["label"]), "ask": pick(o["ask"])} for o in ts.get("options", [])]
            ts_card, buttons = conv.channel_card(ts, cfg) if ts.get("channels") else (None, [])
            cards = [Card(type="chooser", title="", data={"id": ts.get("id"), "options": options}), *([ts_card] if ts_card else [])]
            text = ts.get(f"prompt_{L}") or ts.get("prompt", "")
            return say(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, text=text, cards=cards, actions=buttons, verified=True)
        if d.intent == Intent.HUMAN:
            card, buttons = conv.channel_card({"channels": ["helpline", "branch", "grievance"]}, cfg)
            return say(status=AnswerStatus.REDIRECTED, intent=Intent.HUMAN, text=msg("human", L), cards=[card], actions=buttons)
        guided = offers.journeys_on(cfg) and not sess.get("minor")
        if d.intent == Intent.GREETING:
            cards = [jr.list_card(cfg, L)] if guided and jr.journeys(cfg) else []
            return say(status=AnswerStatus.ANSWERED, intent=Intent.GREETING, text=msg("greeting", L), cards=cards, followups=starters[:4], verified=True)
        if d.intent == Intent.OUT_OF_SCOPE:
            text = other_banks.decline(d.other_bank, L) if d.other_bank else msg("out_of_scope", L)
            return say(status=AnswerStatus.REFUSED, intent=Intent.OUT_OF_SCOPE, text=text, followups=starters[:3])
        if d.journey and d.journey_only and guided and (not writes or self.rt.llm_is_fake) and (jc := jr.card(cfg, d.journey, L)):
            return say(status=AnswerStatus.ANSWERED, intent=Intent.JOURNEY, text=jc.data.get("intro") or jc.title, cards=[jc], verified=True)
        if sess.get("minor") and _APPLY.search(question) and _BORROW.search(question):
            return say(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, text=msg("adults_apply", L), verified=True)
        return None

    async def _in_their_language(self, text: str, language: str, usage: Usage) -> str:
        """Our own fixed lines exist in English, Hindi and Hinglish. For another Indian language the model translates them; a
        translation that lost a figure or a link is not used, and the English line stays."""
        parts = text.split("\n\n")
        ours = [p for p in parts if not gather.other_language(p) and len(re.findall(r"[A-Za-z\u0900-\u097f]", p)) > 20 and "|" not in p]
        if not ours or not calls.allows(1, 2.5):
            return text
        key = f"said-in:{language}:{hashlib.sha256('|'.join(ours).encode()).hexdigest()}"
        said = await self.rt.cache.get(key)
        if said is None:
            msgs = [{"role": "system", "content": prompt.TRANSLATE.format(language=language)}, {"role": "user", "content": "\n\n".join(ours)}]
            said = ""
            try:
                async for piece in calls.stream(
                    self.rt.llm,
                    "translate",
                    msgs,
                    reason=f"our own lines in {language}",
                    model=self.rt.settings.llm_model_fast,
                    max_tokens=700,
                    timeout=SILENCE_S,
                ):
                    if isinstance(piece, str):
                        said += piece
                    else:
                        usage.add(piece, self.rt.settings.llm_prices)
            except Exception as exc:
                log.warning("assist.translate_failed", error=repr(exc)[:200])
                return text
            said = said.strip()
            kept = lambda x: sorted(re.findall(r"\d+|https?://\S+", x))  # noqa: E731
            if gather.other_language(said) != language or kept(said) != kept("\n\n".join(ours)):
                return text
            await self.rt.cache.set(key, said, self.rt.settings.answer_cache_ttl_s)
        at = parts.index(ours[0])
        return "\n\n".join(p for i, p in enumerate(parts) if p not in ours or i == at).replace(ours[0], said, 1)

    # ------------------------------------------------------------------ an answer from AU's pages
    async def _answer(  # type: ignore[no-untyped-def]
        self, req, question, lang, decision: RouteDecision, cfg, version, sess, usage: Usage, timings, emit: Emit, writes: bool
    ) -> Answer:
        await self.sync()
        other = decision.other_bank
        asked = prod.leave_out_refused(cfg, other_banks.for_au(question, other) if other else question)
        lead = f"{other_banks.lead(other, lang.value)}\n\n" if other else ""
        key = self._cache_key(asked, lang, version) if not sess.get("turns") and not req.simple and not other and not sess.get("minor") else ""
        if key and cfg.get("features", {}).get("answer_cache", True) and (kept := await self.rt.cache.get(key)):
            m.CACHE_HITS.inc()
            sess.update(kept["sess"])
            sess["_slots_touched"] = "slots" in kept["sess"]
            trace.note("answer_path", path="cache", status="answered")
            ans = Answer.model_validate(kept["answer"])
            ans.search_query = kept["search"]
            return ans

        t = time.perf_counter()
        q = await gather.read(asked, lang, sess, self.shelf, decision.topic)
        sess["_search"] = q.english
        if detect(q.english).is_attack:
            m.BLOCKED.labels("injection_rewrite").inc()
            return Answer(status=AnswerStatus.REFUSED, intent=Intent.ATTACK, lang=lang, text=msg("refuse_attack", lang.value))
        if sess.get("minor") and _BORROW.search(q.english):
            lead = f"{msg('adults_only', lang.value)}\n\n{lead}"  # before anything about a loan or a card
        ev: gather.Evidence | None = None
        found: tuple[Answer, str] | None = None
        if not decision.topic and not q.reply_in and (family := lists.asked(asked)) and (whole := await lists.build(self.shelf, family, lang)):
            found = whole, "product list"
        elif not decision.topic and not any(s["id"] == "self_service" for s in decision.signals):  # "book an FD of ₹1 lakh": an order, not a sum to work out
            try:
                found = await gather.exact(q, sess, cfg, self._pages, self.rt.rules.is_trusted_link)
            except Exception as exc:  # a table or sum that cannot be made is no reason to leave the customer without an answer
                log.warning("answer.exact_failed", error=repr(exc)[:300])
        if found:
            ans, path = found
        else:
            gather.note_amount(asked, sess)
            await emit({"type": "status", "stage": "searching"})
            ev = await gather.evidence(q, self.shelf, self.retriever, self._pages, cfg, self.rt.settings.context_k)
            timings["retrieve"] = round((time.perf_counter() - t) * 1000, 1)
            m.STAGE.labels("retrieve").observe(timings["retrieve"] / 1000)
            trace.note("retrieve", queries=[q.english, asked], chunks=trace.chunks_summary(ev.chunks), gate=self.retriever.gate)
            await emit({"type": "sources", "pages": [{k: p[k] for k in ("title", "url", "section")} for p in ev.pages[:4]]})
            ans, path = await self._written(req, q, ev, cfg, sess, usage, timings, emit, writes, lead, decision)
        trace.note("answer_path", path=path, status=ans.status.value)
        log.info("answer.path", path=path, status=ans.status.value)

        await rate_tables.stamp_effective(self._pages, ans.citations)
        ans.search_query = q.english
        ans.pages = _page_hits(ev.pages, ans) if ev else []
        ans.conflicts = _once(self._radar[c.sentence_id] for c in ans.citations if c.sentence_id in self._radar)
        if ans.intent != Intent.INFORMATION:
            return ans
        ans.text = _worded(ans.text, ans.lang)
        if other and ans.status == AnswerStatus.ANSWERED:
            ans.text = f"{lead}{ans.text}"
        elif other:
            ans.text = other_banks.decline(other, lang.value)
        elif ans.status == AnswerStatus.ANSWERED:
            ans.text = f"{lead}{ans.text}"
            if line := third_party.notice(q.english, ans.lang):
                ans.text = f"{ans.text.rstrip()}\n\n{line}"
        if key and ans.verified and ans.intent == Intent.INFORMATION and ans.status == AnswerStatus.ANSWERED and not sess.get("_incomplete"):
            keep = {k: sess[k] for k in ("subject", "slots", "plan", "goal") if k in sess}
            value = {"answer": ans.model_dump(mode="json"), "search": q.english, "sess": keep}
            await self.rt.cache.set(key, value, self.rt.settings.answer_cache_ttl_s)
        return ans

    async def _written(  # type: ignore[no-untyped-def]
        self, req, q: gather.Query, ev: gather.Evidence, cfg, sess, usage: Usage, timings, emit: Emit, writes: bool, lead: str, decision: RouteDecision
    ) -> tuple[Answer, str]:
        """The model's answer, each claim checked before it is shown."""
        lang, ledger = q.lang, ev.ledger
        if not writes:
            return self._closest_only(ev.chunks, lang), "search_only"
        offline = self.rt.llm_is_fake and not getattr(self.rt.llm, "tool_script", None)
        turns = sess.get("turns") or []
        customer_text = "\n".join([*(str(t.get("q") or "") for t in turns), q.question])
        plan = list(sess.get("plan") or [])
        tool_ctx = ToolContext(
            reader=self._pages,
            retriever=self.retriever,
            cfg=cfg,
            ledger=ledger,
            question=q.question,
            lang=lang.value,
            customer_text=customer_text,
            told="\n".join([*(str(t.get("a") or "") for t in turns), *(str(p.get("result") or "") for p in plan)]),
            customer=_about_them(customer_text),
            extra_urls=[p["url"] for p in ev.pages[:5]],
            plan=plan,
            term_given=bool(plan)
            or any(slots.extract_slots_from_text(t).tenure_months or tenure.names_a_time(t) for t in (q.question, q.english, customer_text)),
        )
        savings_rows: list[str] = []
        if rate_overview.asks_highest(q.english) or "%" in q.question:
            savings_rows = [s.quote or s.rate_text for s in (await savings_overview.discover_slabs_for(self._pages, cfg))[0]]
        gate = gating.Gate(
            ledger,
            gating.Context(
                question=q.question,
                about=q.english,
                lang=lang.value,
                trusted_link=self.rt.rules.is_trusted_link,
                reply_in=q.reply_in,
                minor=q.minor,
                savings_rows=savings_rows,
                products=ev.products,
                asked=q.named,
                rulings=ev.rulings,
                figures=ev.figures,
                own=bank_tools.customer_figures(tool_ctx),
                choosing=ev.choosing,
                said=customer_text,
                searched=offline or ev.choosing,
            ),
        )
        notes = [
            named_pages.UNKNOWN_NOTE.format(name=ev.unknown) if ev.unknown else "",
            named_pages.UNKNOWN_LOAN_NOTE.format(name=ev.unknown_loan) if ev.unknown_loan else "",
            "UNDER 18: the customer is a minor and cannot take a loan or a card, so give no steps, page or button to apply for one: say which account AU has "
            "for their age instead."
            if sess.get("minor") and _BORROW.search(f"{q.question} {q.english}")
            else "UNDER 18: the customer is a minor. The first sentence says that a parent or guardian opens it with them, even when the rest only asks what they need; no id is needed for that sentence. Never offer them a loan or a card."
            if sess.get("minor")
            else "",
            "They compare with another bank. About a deposit rate: give AU's own figure now (`lookup_rate`, highest_band and its tenure), then ask for their tenure. "
            "About anything else, such as safety or a loan: answer that from AU's side alone, with no deposit rate."
            if decision.other_bank
            else "",
            f"WRITE THE ANSWER IN {q.reply_in.upper()}." if q.reply_in else "",
            "AN AMOUNT HAS A MINUS SIGN, and there is no such deposit or loan: work nothing out, write only one question that asks for the right amount."
            if gather.NEGATIVE.search(q.question)
            else "",
        ]
        asked = gather.change_asked(q)  # "change my address": answered as "how do I ...?", after saying that this chat cannot
        msgs = prompt.messages(question=asked or q.question, lang=lang.value, evidence=ev.text, history=turns, notes=notes, plan=plan, simple=req.simple)
        trace.note("prompt", messages=msgs)
        reply = _Reply(gate, emit, lead, hold=ev.choosing or bool(asked), t0=time.perf_counter(), lang=lang)
        reply.cannot = bool(asked)
        reply.on_case = partial(self._handled, reply, cfg, q, ev)
        no_reply = False
        try:
            control = _offline(gate, reply, ev, q) if offline else await self._converse(msgs, reply, tool_ctx, q, ev, usage, emit)
            self._note_health(True, cfg)
        except Exception as exc:
            log.warning("assist.model_failed", error=repr(exc)[:300], shown=len(gate.shown))
            m.LLM_ERRORS.labels(self.rt.settings.llm_model_answer).inc()
            if not isinstance(exc, calls.OutOfBudget):
                self._note_health(False, cfg)
            sess["_incomplete"] = True
            control, no_reply = "", True
        await reply.finish()
        if reply.first_ms is not None:
            timings["first_text"] = round(reply.first_ms, 1)
        problems = [p for h in gate.held for p in h.problems]
        codes = sorted({reason_code(p) for p in problems})
        for code in codes:
            m.VERIFY_FAIL.labels(code).inc()
        trace.note("verify", ok=not gate.held, problems=problems, codes=codes, answer="".join(gate.shown))
        if control and control != "NOT_FOUND":
            return self._instead(control, q.question, lang, cfg, sess, decision), control.lower()

        text = reply.text.strip()
        if reply.handling:
            return self._for_situation(reply.handling, text, gate, lang, cfg, decision), "situation"
        if not text and decision.signals:  # nothing to show, and the words point to a problem: its fixed reply
            return self._secure(decision.signals[0], q.question, lang, cfg, sess, decision), "signal"
        if reply.cannot:
            cannot = self._instead("ACCOUNT", q.question, lang, cfg, sess, decision)
            if gate.citations():  # else no step passed its check: the fixed reply alone
                cannot.text, cannot.citations = f"{_CANNOT[lang.value]}\n\n{text}", gate.citations()
            return cannot, "account"
        cards = _one_card(ledger.cards(), text, [c.quote for c in gate.citations()])
        if not cards and not ev.choosing and not sess.get("minor") and (fd := conv.fd_calculator_card(q.question, q.english, gate.citations(), text)):
            cards = [fd]
        if not text:
            done_ones = [ledger.tools[t] for t in reversed(ledger.tool_order)]
            sums = [ev_ for ev_ in done_ones if ev_.calc_result is not None and not ev_.error and "customer_rate" not in ev_.data]
            said = next(((s, done.tid) for done in sums if (s := _result_in_words(done.calc_result, lang))), None)
            if said is None:
                if no_reply:  # the model never answered: that says nothing about what AU publishes
                    busy = self._closest_only(ev.chunks, lang)
                    busy.text = msg("busy", lang.value)
                    return busy, "busy"
                return self._not_found(ev.chunks, lang), "not_found"
            text = gate._show(f"{said[0]} [{said[1]}]")  # the sum was worked out; only its wording failed
        missing = [h for h in gate.held if re.search(r"\d", h.text) or subjects_in(h.text) & gate.uncovered()]
        if missing or sess.get("_incomplete"):
            sess["_incomplete"] = True
            text = f"{text}\n\n{_LEFT_OUT[lang.value]}"
        if sess.get("minor") and _OPENS_IT.search(f"{q.question} {q.english}") and not gating.GUARDIAN.search(text):
            text = f"{_WITH_A_PARENT[lang.value]} {text}"  # decides everything else in the answer, so it is never left to the wording
        self._keep_sums(ledger, sess)
        # the button goes to the product the answer leads with; of several in that sentence, one that is free and open to all
        lead_ones = gating.named_in(ev.products, re.split(r"(?<=[.!?।])\s", text, maxsplit=1)[0]) or gating.named_in(ev.products, text)
        open_free = [s for s in lead_ones if not s.only_for and ev.figures.get((s.id, ANNUAL_FEE)) == 0]
        sess["_suggested"] = next(iter(open_free or lead_ones), None) if ev.choosing else None
        if ev.choosing and lead_ones:
            sess["subject"] = lead_ones[0].name  # "what's the annual fee on that one?" is about the one just named
        ans = Answer(
            status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=gate.citations(), cards=cards, verified=not missing
        )
        if _fraud_words(decision):  # and the model read no case: the answer stands, with what to do in case
            ans.text = f"{text}\n\n{situation.in_case(lang.value)}"
            card, ans.actions = conv.channel_card({"channels": situation.SECURITY_CHANNELS}, cfg)
            ans.cards.append(card)
        return ans, "choice" if ev.choosing else "with lookups" if ledger.tool_order else "one call"

    async def _converse(  # type: ignore[no-untyped-def]
        self, msgs, reply: _Reply, ctx: ToolContext, q: gather.Query, ev: gather.Evidence, usage: Usage, emit: Emit
    ) -> str:
        """The calls of one answer. Returns the word the model wrote instead of an answer, or ""."""
        gate = reply.gate
        names = list(tool_router.TOOLS)
        if ev.choosing:
            names = [n for n in names if n != "list_products"]  # every product is in the evidence already
        schemas, guard = agent_tool_schemas(names), build_tool_guard(names)
        reason, looked = "from the evidence", False
        for n in range(MAX_CALLS):
            last = n == MAX_CALLS - 1 or not calls.allows(2, 4.0)
            gate.ctx.searched |= last
            res, control = await self._stream(msgs, reply, schemas, "none" if last else "auto", reason, usage)
            if reply.done:
                break
            gate.ctx.searched |= any(c.name == "search_au" for c in res.tool_calls)
            if res.tool_calls and not last:
                bank_tools.same_tenure([c.arguments for c in res.tool_calls if c.name == "loan_emi_options" and isinstance(c.arguments, dict)])
                await emit({"type": "status", "stage": "calculating"})
                msgs += [_assistant(res), *_results(res, await _lookups(res, ctx, guard))]
                reason, looked = "after " + ", ".join(c.name for c in res.tool_calls), True
                continue
            if control == "NOT_FOUND" and not looked and not last:
                msgs += [{"role": "assistant", "content": "@NOT_FOUND"}, {"role": "user", "content": prompt.LOOK_UP}]
                reason, looked = "it had not looked it up", True
                continue
            if control:
                return control
            if (unsearched := [h for h in gate.held if h.problems == [gating.UNSEARCHED]]) and not last:
                gate.held, gate.ctx.searched = [h for h in gate.held if h not in unsearched], True
                said = "".join(gate.shown).strip()
                look = prompt.SEARCH_FIRST.format(
                    missing=" ".join(h.text for h in unsearched), shown=f" Already shown, do not repeat it: {said}" if said else ""
                )
                msgs += [{"role": "assistant", "content": res.text}, {"role": "user", "content": look}]
                reason, looked = "it had not searched for it", True
                continue
            break
        # What the answer cannot do without is written again, once: its opening, a table, the only words on something they
        # asked about, or anything when nothing else stands
        most = not gate.shown or gate.held_first or gate.ctx.choosing
        needed = [] if reply.handling else [h for h in gate.held if most or "|" in h.text or subjects_in(h.text) & gate.uncovered()]
        needed += [] if reply.handling else gate.forgotten()
        if needed and calls.allows(1, 2.5):
            failed = "\n".join(f"- {h.text}\n  Reason: {'; '.join(h.problems)[:400]}" for h in needed[:4])
            shown = f"\nAlready shown: {''.join(gate.shown).strip()}" if gate.shown else ""
            log.info("assist.rewrite", parts=len(needed), problems=[p[:160] for h in needed for p in h.problems][:5])
            gate.held = [h for h in gate.held if h not in needed]
            again = [*msgs, {"role": "assistant", "content": res.text}, {"role": "user", "content": prompt.REWRITE.format(failed=failed, shown=shown)}]
            try:
                await self._stream(again, reply, schemas, "none", "rewrite: a part failed the checks", usage)
            except Exception as exc:  # what was already checked still stands
                log.warning("assist.rewrite_failed", error=repr(exc)[:200])
                gate.held += needed
        return ""

    async def _stream(self, msgs: list[dict[str, Any]], reply: _Reply, schemas: Any, choice: str, reason: str, usage: Usage) -> tuple[LLMResult, str]:
        res = LLMResult(text="", model=self.rt.settings.llm_model_answer)
        head, open_ = "", False
        async for piece in calls.stream(
            self.rt.llm,
            "answer",
            msgs,
            reason=reason,
            model=self.rt.settings.llm_model_answer,
            max_tokens=MAX_TOKENS,
            timeout=SILENCE_S,
            tools=schemas,
            tool_choice=choice,
        ):
            if not isinstance(piece, str):
                res = piece
                usage.add(res, self.rt.settings.llm_prices)
            elif open_:
                await reply.write(piece)
            elif (head := head + piece).strip() and not head.lstrip().startswith("@"):
                open_ = True  # an answer, not one of the words that stand for a fixed reply
                await reply.write(head)
            elif head.lstrip().startswith(situation.MARK) and "\n" in head.lstrip():
                line, rest = head.lstrip().split("\n", 1)
                open_ = await reply.case(line)
                head = rest
                if open_ and rest:
                    await reply.write(rest)
        trace.note("model", text=res.text, tools=[c.name for c in res.tool_calls])
        if not open_ and head.lstrip().startswith(situation.MARK):
            open_ = await reply.case(head)
        if (word := _CONTROL.match(head.strip())) and not open_:
            return res, word[1]
        if open_ and not res.tool_calls and not reply.gate.shown and (word := _CONTROL.search(res.text)):
            reply.gate.drop()  # "for that, @ACCOUNT": the word it was to write alone
            return res, word[1]
        if not res.tool_calls:
            await reply.write("", end=True)
        return res, ""

    # ------------------------------------------------------------------ replies without the model
    def _secure(self, si: dict[str, Any], question: str, lang: Lang, cfg: dict[str, Any], sess: dict[str, Any], d: RouteDecision) -> Answer:
        """What this chat cannot do or see: the fixed reply and AU's own channels for it."""
        L = lang.value
        d.secure_intent = si
        card, buttons = conv.channel_card(si, cfg)
        if si.get("start_button") and not sess.get("minor"):  # "Book an FD for me": AU's own start page before the channels
            pid = prod.first_named_product(cfg, question)
            buttons = prod.next_steps(cfg, pid, L, suppressed=set(sess.get("not_now", [])), limit=1) + buttons
        text = si.get(f"message_{L}") or si.get("message", msg("human", L))
        return Answer(status=AnswerStatus.REDIRECTED, intent=Intent.SECURE_CHANNEL, lang=lang, text=text, cards=[card], actions=buttons, verified=True)

    async def _handled(self, reply: _Reply, cfg: dict[str, Any], q: gather.Query, ev: gather.Evidence, line: str) -> situation.Handling | None:
        """The model's reading of what happened, turned by code into what is said and done about it."""
        s = situation.Situation.read(line)
        if s is None:
            log.warning("assist.case_unreadable", line=line[:200])
            return None
        if " hidden]" in q.question:
            s = s.with_own_secret()
        if not q.reply_in:
            s = s.as_said(q.question)
        found = await situation.limits(self._pages, cfg, s) if s.payment_state not in (None, situation.Payment.DISPUTED) else {}
        done = situation.handle(s, q.lang.value, found, lambda x: f"[{ev.ledger.add_source(x.sentence, x.chunk)}]")
        trace.note("situation", read=s.model_dump(exclude_defaults=True), labels=done.labels if done else [])
        return done

    def _for_situation(self, done: situation.Handling, text: str, gate: gating.Gate, lang: Lang, cfg: dict[str, Any], d: RouteDecision) -> Answer:
        channels = done.channels
        if not done.secure and _fraud_words(d):  # a failed payment, in a message that also has the words of a fraud
            text, channels = f"{text}\n\n{situation.in_case(lang.value)}", list(dict.fromkeys([*situation.SECURITY_CHANNELS, *channels]))
        card, buttons = conv.channel_card({"channels": channels}, cfg)
        d.labels.extend(done.labels)
        status = AnswerStatus.REDIRECTED if done.secure else AnswerStatus.ANSWERED
        return Answer(
            status=status, intent=Intent.SECURE_CHANNEL, lang=lang, text=text, citations=gate.citations(), cards=[card], actions=buttons,
            followups=done.ask_next, verified=True,
        )  # fmt: skip

    def _instead(self, control: str, question: str, lang: Lang, cfg: dict[str, Any], sess: dict[str, Any], d: RouteDecision) -> Answer:
        L = lang.value
        if si := next((s for s in cfg.get("secure_intents", []) if s["id"] == _CHANNELS_FOR.get(control)), None):
            return self._secure(si, question, lang, cfg, sess, d)
        if control == "PRIVACY":
            text = msg("privacy", L).format(days=self.rt.settings.log_retention_days)
            return Answer(status=AnswerStatus.ANSWERED, intent=Intent.GREETING, lang=lang, text=text, verified=True)
        if refusal := {"UNLAWFUL": "unlawful", "OTHERS": "others_data"}.get(control):
            return Answer(status=AnswerStatus.REFUSED, intent=Intent.OUT_OF_SCOPE, lang=lang, text=msg(refusal, L), verified=True)
        return Answer(status=AnswerStatus.REFUSED, intent=Intent.OUT_OF_SCOPE, lang=lang, text=msg("out_of_scope", L), verified=True)

    def _closest(self, chunks: list[RetrievedChunk], limit: int = 4) -> list[dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for rc in chunks:
            c = rc.chunk
            if c.url in out or rc.score < self.retriever.floor() or internal_list(c.url, c.title) or len(out) >= limit:
                continue
            s = c.sentences[0] if c.sentences else None
            snippet = (s.text if s else c.text)[:240]
            link = highlight_url(c.url, s.anchor or snippet, s.id, s.page) if s else c.url
            out[c.url] = {"title": c.title or c.url, "url": c.url, "snippet": snippet, "section": c.section, "highlight_url": link}
        return list(out.values())

    def _closest_only(self, chunks: list[RetrievedChunk], lang: Lang) -> Answer:
        return Answer(
            status=AnswerStatus.SEARCH_ONLY, intent=Intent.INFORMATION, lang=lang, text=msg("search_only", lang.value), search_results=self._closest(chunks, 5)
        )

    def _not_found(self, chunks: list[RetrievedChunk], lang: Lang) -> Answer:
        person = ActionButton(id="helpline", label="Talk to a person", url="https://www.au.bank.in/support/contact-us", kind="channel")
        text = msg("not_found", lang.value)
        return Answer(status=AnswerStatus.NOT_FOUND, intent=Intent.INFORMATION, lang=lang, text=text, search_results=self._closest(chunks), actions=[person])

    # ------------------------------------------------------------------ around the answer
    def _finish(self, ans: Answer, question: str, d: RouteDecision, cfg: dict[str, Any], sess: dict[str, Any], req: AskRequest, *, quiet: bool) -> None:
        """Buttons, follow-up questions and the limits on both."""
        if not (d.topic and d.topic.get("minor")) and not d.troubleshoot:
            offers.next_step(ans, question, d, cfg, sess, sess.pop("_suggested", None), quiet=quiet)
        if topic := d.topic:  # a topic route adds its own official buttons and channels
            card, buttons = conv.channel_card(topic, cfg) if topic.get("channels") else (None, [])
            if not sess.get("minor"):
                buttons = conv.pick_actions(topic.get("actions", []), cfg, suppressed=set(), limit=1, lang=ans.lang.value) + buttons
            if any(b.kind != "channel" for b in buttons):
                ans.actions, ans.suggestion = [a for a in ans.actions if a.kind == "channel"], None
            ans.actions = [*buttons, *[a for a in ans.actions if a.id not in {b.id for b in buttons}]]
            if card:
                ans.cards.append(card)
        english = not re.search(r"[\u0980-\u0dff]", question)
        if not ans.followups and not sess.get("minor") and english and not d.troubleshoot and ans.intent == Intent.INFORMATION:
            about = [f"{ans.search_query or ''} {question}".lower().replace(" ", "-"), ans.citations[0].url if ans.citations else "", req.page_url or ""]
            ans.followups = offers.prompts(cfg, about, ans.lang.value)[:3]
        ans.followups = [f for f in ans.followups if not offers.repeats(f, question)]
        if sess.get("minor") or ans.intent in (Intent.SECURE_CHANNEL, Intent.HUMAN, Intent.ATTACK, Intent.OUT_OF_SCOPE):
            ans.suggestion, ans.journeys = None, []
            self_service = bool(d.secure_intent and d.secure_intent.get("start_button")) and not sess.get("minor")
            ans.actions = [a for a in ans.actions if a.kind == "channel" or (self_service and a.role == "start")]

    @staticmethod
    def _keep_sums(ledger: EvidenceLedger, sess: dict[str, Any]) -> None:
        """What the answer was worked out from, so "and for 15 years?" changes that and nothing else."""
        done = [t for t in (ledger.tools[i] for i in ledger.tool_order) if t.calc_result is not None and not t.error and t.tool != "calculate"]
        if not done:
            return
        now_done = [{"tool": t.tool, "inputs": {**_rate_behind(t), **t.args}, "result": (t.summary or "")[:240]} for t in done[-2:]]
        same = [p["inputs"] for p in now_done]
        sess["plan"] = [*[p for p in sess.get("plan") or [] if p["inputs"] not in same], *now_done][-3:]  # "the difference between the two?"
        last = done[-1].args
        if done[-1].tool in ("calc_fd", "calc_rd") and last.get("months"):
            now = slots.BankingSlots(
                product=done[-1].tool[-2:],
                amount=last.get("principal") or last.get("monthly_deposit"),
                tenure_months=float(last["months"]),
                customer_category="senior" if last.get("category") == "senior" else "regular",
            )
            slots.save_slots(sess, now)
            sess["_slots_touched"] = True

    def _note_health(self, ok: bool, cfg: dict[str, Any]) -> None:
        if cfg.get("features", {}).get("auto_breaker", True):
            th = cfg.get("thresholds", {})
            self.breaker.record(
                ok,
                window=int(th.get("breaker_window", 20)),
                threshold=float(th.get("breaker_error_rate", 0.5)),
                cooldown_s=float(th.get("breaker_cooldown_s", 120)),
            )

    def _cache_key(self, question: str, lang: Lang, version: Any) -> str:
        norm = re.sub(r"[^\w\u0900-\u0dff.%₹]+", " ", unicodedata.normalize("NFC", question.lower())).strip()
        rev = f"{version}|{PROMPT_REV}|{self.rt.vectors.collection}|{self.content_rev}|{self.rt.pins.revision}|{lang.value}|{norm}"
        return "answer:" + hashlib.sha256(rev.encode()).hexdigest()[:40]

    def _versions(self, config: Any) -> dict[str, Any]:
        st = self.rt.settings
        return {
            "config": config,
            "prompt": PROMPT_REV,
            "index": self.rt.vectors.collection,
            "content": self.content_rev,
            "pins": self.rt.pins.revision,
            "provider": st.llm_provider,
            "answer_model": st.llm_model_answer,
            "embedder": st.dense_model,
        }

    async def probe(self, question: str, session_id: str = "") -> dict[str, Any]:
        """What the search finds for a question, without asking the model: for the search tests."""
        q = pii.mask(question[: self.rt.settings.max_question_chars]).text.strip()
        _, cfg = await self.rt.config.active()
        d, lang = route(q, cfg), detect_lang(q)
        out: dict[str, Any] = {"intent": d.intent.value, "lang": lang.value, "urls": [], "top": None}
        if d.intent != Intent.INFORMATION or d.journey_only:
            refused = d.intent in (Intent.ATTACK, Intent.OUT_OF_SCOPE)
            sent_on = d.intent in (Intent.SECURE_CHANNEL, Intent.HUMAN)
            return {**out, "status": "refused" if refused else "redirected" if sent_on else "answered"}
        await self.sync()
        query = await gather.read(q, lang, await self._session(session_id), self.shelf, d.topic)
        if detect(query.english).is_attack:
            return {**out, "status": "refused"}
        ev = await gather.evidence(query, self.shelf, self.retriever, self._pages, cfg, self.rt.settings.context_k)
        best = max((c.rerank_score or -99 for c in ev.chunks), default=-99)
        found = bool(ev.chunks) and best >= self.retriever.gate
        return {
            **out,
            "search_query": query.english,
            "status": "answered" if found else "not_found",
            "urls": [c.chunk.url for c in ev.chunks],
            "top": round(best, 3),
        }

    # ------------------------------------------------------------------ the chat's memory and guided journeys
    async def _session(self, session_id: str) -> dict[str, Any]:
        return (await self.rt.cache.get(session_key(session_id)) or {}) if session_id else {}

    async def not_now(self, session_id: str, action_id: str, interaction_id: str | None) -> None:
        sess = await self._session(session_id)
        sess["not_now"] = list(dict.fromkeys([*(sess.get("not_now") or []), action_id]))
        await self.rt.cache.set(session_key(session_id), sess, self.rt.settings.session_ttl_s)

    async def journey(self, jid: str, answers: dict[str, str], lang: str, session_id: str = "") -> Answer:
        """The result of a guided journey, from AU's pages and tables. KeyError: no such journey. ValueError: bad answers."""
        t0 = time.perf_counter()
        version, cfg = await self.rt.config.active()
        await self.sync()
        j = jr.get(cfg, jid)
        if j is None:
            raise KeyError(jid)
        if err := jr.validate(j, answers):
            raise ValueError(err)
        sess = await self._session(session_id)
        flags = jr.flags(j, answers)
        if jid == "open_account" and flags["minor"]:
            sess["minor"] = True

        async def facts_for(url: str) -> list[Any]:
            async with self.rt.db.session() as s:
                return list((await s.execute(select(FactRow).where(FactRow.url == self.rt.rules.normalize(url)).limit(40))).scalars().all())

        ans = await jr.resolve(cfg, self._pages, facts_for, jid, answers, lang, minor_session=bool(sess.get("minor")))
        await self._journey_rates(ans, cfg, flags["senior"])
        ans.actions = [a for a in ans.actions if a.id not in set(sess.get("not_now", []))]
        iid = ans.interaction_id = uuid.uuid4().hex
        ans.timings_ms = {"total": round((time.perf_counter() - t0) * 1000, 1)}
        summary = f"journey:{jid} " + " ".join(f"{k}={v}" for k, v in sorted(answers.items()))
        said = f"(guided journey: {prod.localize(j['title'], 'en')}; {summary})"
        await record.remember(self.rt, session_id, sess, said, said, ans)
        starts = [it["start"]["id"] for c in ans.cards if c.type == "products" for it in c.data.get("items", []) if it.get("start")]
        req = AskRequest(question=summary, session_id=session_id, lang=lang)
        self.rt.defer(record.interaction(self.rt, iid, req, summary, ans, Usage(), ["journey"], self._versions(version), starts))
        m.REQUESTS.labels(ans.intent.value, ans.status.value, ans.lang.value).inc()
        m.LATENCY.observe(ans.timings_ms["total"] / 1000)
        return ans

    async def _journey_rates(self, ans: Answer, cfg: dict[str, Any], senior: bool) -> None:
        """The whole rate table behind a journey's calculator, so that changing the term in the browser uses AU's bands."""
        cites = jr.Cites()
        cites.items = list(ans.citations)
        for card in ans.cards:
            if card.type not in ("fd_calculator", "rd_calculator") or card.data.get("table"):
                continue
            product = card.type[:2]
            tables = await rate_tables.tables_for(self._pages, cfg, product, [card.data["source_url"]] if card.data.get("source_url") else [])
            monthly = product == "fd" and card.data.get("mode") == "monthly"
            for variant in ("monthly", "retail") if monthly else ("retail",):
                if regular := rate_tables.pick(tables, product, "regular", variant):
                    of_seniors = rate_tables.pick(tables, product, "senior", variant)
                    card.data["table"] = rate_overview._calc_rows(regular, cites)
                    card.data["table_senior"] = rate_overview._calc_rows(of_seniors, cites)
                    card.data.setdefault("category", "senior" if senior and of_seniors else "regular")
                    break
        ans.citations = cites.items


class _Reply:
    """The checked text on its way to the customer. A recommendation is sent when it is whole: its first line is only right
    together with its conditions."""

    def __init__(self, gate: gating.Gate, emit: Emit, lead: str, *, hold: bool, t0: float, lang: Lang) -> None:
        self.gate, self.emit, self.lead, self.hold, self.t0, self.lang = gate, emit, lead, hold, t0, lang
        self.text = ""
        self.first_ms: float | None = None
        self.handling: situation.Handling | None = None
        self.cannot = False
        self.on_case: Callable[[str], Awaitable[situation.Handling | None]] | None = None
        self._sent = 0

    async def case(self, line: str) -> bool:
        """Something happened to the customer: the advice code chose goes first, and at once. False: the line said nothing."""
        if self.handling:
            return True  # the same line again, after a lookup
        self.handling = await self.on_case(line) if self.on_case else None
        if self.handling is None:
            return False
        self.hold = False
        self.text += self.gate.show_fixed(f"{self.handling.text}\n\n")
        await self._send()
        return True

    @property
    def done(self) -> bool:
        """All there is to say was said by code."""
        return self.handling is not None and not self.handling.more

    async def write(self, piece: str, end: bool = False) -> None:
        if self.done:
            return
        self.text += self.gate.feed(piece) + (self.gate.close() if end else "")
        if not self.hold:
            await self._send()

    async def finish(self) -> None:
        self.text += self.gate.close() + self.gate.owed()
        self.text = re.sub(r"\n{3,}", "\n\n", self.text)
        self._sent = min(self._sent, len(self.text))
        await self._send()

    async def _send(self) -> None:
        new = self.text[self._sent :]
        if not new.strip():
            return
        if self.first_ms is None:
            self.first_ms = (time.perf_counter() - self.t0) * 1000
            new = self.lead + new.lstrip()
        self._sent = len(self.text)
        await self.emit({"type": "text", "text": _worded(new, self.lang)})


def _rate_behind(t: Any) -> dict[str, float]:
    """AU's rate that a loan was worked out at: "and the total I would repay?" is asked about that same rate."""
    rate = (t.calc_result.rate_used or {}).get("value")
    return {"rate_pct": float(rate)} if t.tool in ("loan_emi_options", "plan_purchase", "plan_loan_budget") and rate else {}


def _fraud_words(d: RouteDecision) -> bool:
    return any(s["id"] == "fraud" for s in d.signals)


_OPENS_IT = re.compile(r"\b(?:open|start|book|invest|khol\w*)\b|खोल", re.I)
_WITH_A_PARENT = {
    "en": "You are under 18, so a parent or guardian needs to do this with you.",
    "hi": "आप 18 साल से कम के हैं, इसलिए यह माता-पिता या अभिभावक के साथ ही होगा।",
    "hinglish": "Aap 18 saal se kam ke hain, isliye yeh parent ya guardian ke saath hi hoga.",
}
_CANNOT = {
    "en": "I can't make this change from here, because it needs your own login or your visit. This is how you can do it:",
    "hi": "यह बदलाव मैं यहाँ से नहीं कर सकता, क्योंकि इसके लिए आपका लॉगिन या ब्रांच जाना ज़रूरी है। आप इसे ऐसे कर सकते हैं:",
    "hinglish": "Yeh badlaav main yahan se nahi kar sakta, kyunki iske liye aapka login ya branch jaana zaroori hai. Aap ise aise kar sakte hain:",
}
_RESULT = {
    "maturity": {
        "en": "At AU's current rate, this grows to about **{v}** in {m} months, including {i} interest.",
        "hi": "AU की मौजूदा दर पर {m} महीने में यह लगभग **{v}** हो जाएगा, जिसमें {i} ब्याज है।",
        "hinglish": "AU ke current rate par {m} mahine mein yeh lagbhag **{v}** ho jayega, jismein {i} interest hai.",
    },
    "payout": {
        "en": "AU would pay about **{v}** every month, at AU's current rate for {m} months; the deposit itself comes back at the end.",
        "hi": "AU की मौजूदा दर पर {m} महीने की FD में हर महीने लगभग **{v}** मिलेंगे; जमा रकम आख़िर में वापस मिलती है।",
        "hinglish": "AU ke current rate par {m} mahine ki FD mein har mahine lagbhag **{v}** milenge; jama rakam aakhir mein wapas milti hai.",
    },
    "early": {
        "en": "Closed after {m} months, the FD would pay about **{v}** in all, including {i} interest, after AU's early-closure penalty.",
        "hi": "{m} महीने बाद बंद करने पर, समय से पहले बंद करने का शुल्क काटकर FD से कुल लगभग **{v}** मिलेंगे, जिसमें {i} ब्याज है।",
        "hinglish": "{m} mahine baad band karne par, early closure penalty kaatkar FD se kul lagbhag **{v}** milenge, jismein {i} interest hai.",
    },
    "gold": {
        "en": "About **{v} grams** of net gold would be needed for a loan of {i}. This is an estimate: the branch uses the current gold price.",
        "hi": "{i} के लोन के लिए लगभग **{v} ग्राम** शुद्ध सोना चाहिए होगा। यह अनुमान है: शाखा सोने का मौजूदा भाव लेती है।",
        "hinglish": "{i} ke loan ke liye lagbhag **{v} gram** net gold chahiye hoga. Yeh andaza hai: branch gold ka current price leti hai.",
    },
    "after_tax": {
        "en": "After tax at that slab, about **{v}** of the {i} interest would be left: about {p}% a year.",
        "hi": "उस टैक्स स्लैब पर टैक्स के बाद {i} ब्याज में से लगभग **{v}** बचेंगे: साल का लगभग {p}%।",
        "hinglish": "Us tax slab par tax ke baad {i} interest mein se lagbhag **{v}** bachenge: saal ka lagbhag {p}%.",
    },
    "emi": {"en": "The EMI is about **{v}** a month.", "hi": "EMI लगभग **{v}** महीना होगी।", "hinglish": "EMI lagbhag **{v}** mahina hogi."},
}


def _result_in_words(result: Any, lang: Lang) -> str:
    """One sentence for a sum whose wording failed; nothing for a kind of sum it has no sentence for."""
    got, given = result.summary, {str(k).lower(): v for k, v in result.inputs.items()}
    months = given.get("months") or given.get("tenure_months")
    if got.get("net_interest") and "post_tax_yield_pct" in got:
        return _RESULT["after_tax"][lang.value].format(
            v=rate_overview.inr(got["net_interest"]), i=rate_overview.inr(got["gross_interest"]), p=f"{got['post_tax_yield_pct']:g}"
        )
    if got.get("emi"):
        return _RESULT["emi"][lang.value].format(v=rate_overview.inr(got["emi"]))
    if got.get("maturity") and got.get("total_interest") and months and "target" not in got:
        return _RESULT["maturity"][lang.value].format(v=rate_overview.inr(got["maturity"]), i=rate_overview.inr(got["total_interest"]), m=f"{months:g}")
    if got.get("periodic_payout") and got.get("payout_frequency") == "monthly" and months:
        return _RESULT["payout"][lang.value].format(v=rate_overview.inr(got["periodic_payout"]), m=f"{months:g}")
    if got.get("payout") and given.get("elapsed_months"):
        return _RESULT["early"][lang.value].format(
            v=rate_overview.inr(got["payout"]), i=rate_overview.inr(got["interest_earned"]), m=f"{given['elapsed_months']:g}"
        )
    if given.get("wanted_loan") and got.get("grams"):
        return _RESULT["gold"][lang.value].format(v=f"{got['grams']:g}", i=rate_overview.inr(given["wanted_loan"]))
    return ""


def _worded(text: str, lang: Lang) -> str:
    """AU's English table labels and units in the customer's language."""
    text = plain_labels(text) if lang != Lang.EN else text
    if lang == Lang.HINGLISH:
        text = re.sub(r"\bshamil\b", "included", text)  # the everyday word in a mixed sentence
    return hindi_units(text) if lang == Lang.HI else text


_YEARLY_PAY = re.compile(r"\b(?:a|per|every|each) (?:year|annum)\b|\byearly\b|\bannual|\blpa\b|\bsaa?l(?:ana| ka| ke| mein)\b|सालाना|साल (?:का|में)", re.I)
_ANOTHER_EARNER = re.compile(r"\b(?:wife|husband|spouse|partner|father|mother|brother|co-?applicant|patni|pati|biwi)\b|पत्नी|पति|बीवी", re.I)


def _about_them(text: str) -> dict[str, Any]:
    """What they said of themselves in this chat, so an answer may use it ("that is 30% of your salary")."""
    known: dict[str, Any] = {}
    if (age := slots._AGE.search(text)) and (n := next((g for g in age.groups() if g), None)):
        known["age"] = int(n)
    amounts = [(a, v) for a, _, v in intent.amount_spans(text)]
    amounts += [(m.start(), float(m[0])) for m in re.finditer(r"(?<![\d.,])\d{4,8}(?![\d.,]*\d)", text)]  # "I earn 60000": typed without ₹ or a comma
    incomes = list(dict.fromkeys(v for _, v in sorted(amounts) if intent.is_income(text, v)))
    if incomes and not _YEARLY_PAY.search(text):
        two = len(set(incomes)) > 1 and _ANOTHER_EARNER.search(text)  # "my wife earns ₹60,000 too": both count
        known |= {"monthly_income": incomes[0], "co_income": incomes[-1]} if two else {"monthly_income": incomes[-1]}
    return known


def _offline(gate: gating.Gate, reply: _Reply, ev: gather.Evidence, q: gather.Query) -> str:
    """Without a model (no key): the sentences that fit the question best, word for word."""
    want, places = content_terms(q.english), ev.ledger.context_map()

    def fit(sid: str) -> tuple[int, int]:
        """The question's words in the sentence together with its page's title, and in the sentence alone."""
        said = content_terms(str(ev.ledger.sid_map[sid]["text"]))
        return len(want & (said | content_terms(places[sid]))), len(want & said)

    ranked = sorted((s for s, v in ev.ledger.sid_map.items() if len(str(v["text"]).split()) >= 5), key=fit, reverse=True)  # not a heading
    best = [
        (sid, text)
        for sid in ranked[:2]
        if not (text := str(ev.ledger.sid_map[sid]["text"])).rstrip().endswith("?") and fit(sid)[1] and fit(sid)[0] >= max(1, len(want) // 2)
    ]
    if not best:
        return "NOT_FOUND"
    reply.text += gate.feed("".join(f"{t.rstrip('. ')} [{sid}].\n" for sid, t in best)) + gate.close()
    return ""


async def _lookups(res: LLMResult, ctx: ToolContext, guard: Any) -> list[ToolEvidence]:
    """Reading AU's pages runs together; a calculation waits, since it may use a rate just looked up."""
    got: dict[int, ToolEvidence] = {}
    reads = [i for i, c in enumerate(res.tool_calls) if c.name in _READS]
    run = lambda c: execute_agent_tool(c.name, c.arguments, ctx, guard)  # noqa: E731
    got.update(zip(reads, await asyncio.gather(*(run(res.tool_calls[i]) for i in reads)), strict=True))
    for i, c in enumerate(res.tool_calls):
        if i not in got:
            got[i] = await run(c)
    for i in sorted(got):
        log.info("assist.lookup", tool=got[i].tool, got=got[i].summary[:200], error=got[i].error)
    trace.note("agent", answered=True, steps=1, calls=[{"tool": got[i].tool, "error": got[i].error} for i in sorted(got)])
    return [got[i] for i in range(len(res.tool_calls))]


def _assistant(res: LLMResult) -> dict[str, Any]:
    tool_calls = [
        {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.raw_arguments or json.dumps(c.arguments)}} for c in res.tool_calls
    ]
    return {"role": "assistant", "content": res.text or "", "tool_calls": tool_calls}


def _results(res: LLMResult, got: list[ToolEvidence]) -> list[dict[str, Any]]:
    out = []
    for c, ev in zip(res.tool_calls, got, strict=True):
        payload = {"ref": ev.tid, "tool": ev.tool, "summary": ev.summary, "data": ev.data, "error": ev.error}
        out.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": json.dumps(payload, ensure_ascii=False, default=str)})
    return out


def _used(table: Card, text: str, quotes: list[str]) -> bool:
    """A table looked up on the way ("which account?" under a question on a credit card) is shown only when the answer names
    one of its rows, gives one of its rates or cites one of its sentences."""
    said = text.lower()
    for row in table.data.get("rows", []):
        cells = [str(c) for c in row]
        name = " ".join(w for w in cells[0].lower().split() if w not in ("savings", "account", "accounts", "current")) if cells else ""
        if (name and re.search(rf"\b{re.escape(name)}\b", said)) or any(c.strip(" ·•*") in q for c in cells[1:] if len(c) > 12 for q in quotes):
            return True
        if any(p in said for c in cells for p in re.findall(r"\d+(?:\.\d+)?%", c)):
            return True
    return False


def _one_card(cards: list[Card], text: str, quotes: list[str]) -> list[Card]:
    """The last calculation, else the last list the answer used. An answer with its own table needs no second one."""
    cards = [c for c in cards if c.type != "table" or _used(c, text, quotes)]
    if "\n|" in f"\n{text}":
        return []
    sums = [c for c in cards if c.type == "calc_result"]
    if len({c.title for c in sums if c.data.get("calculator") in ("fd_cumulative", "rd")}) > 1:
        return []  # two people's deposits: one card would show half the answer
    return (sums or cards)[-1:]


def _once(items: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for x in items:
        if x not in out:
            out.append(x)
    return out


def _page_hits(ranked: list[dict[str, Any]], ans: Answer) -> list[PageHit]:
    """The pages behind an answer: the cited ones in the order they are cited, then the rest by score."""
    cited = list(dict.fromkeys(c.url for c in ans.citations))
    rows = sorted(ranked, key=lambda p: (0, cited.index(p["url"])) if p["url"] in cited else (1, p["rank"]))
    hits = []
    for i, p in enumerate(rows, start=1):
        c = next((c for c in ans.citations if c.url == p["url"]), None)
        page = p.get("pdf_page", 0)
        link = c.highlight_url if c else highlight_url(p["url"], p["anchor"], p["sentence_id"], page) if p["sentence_id"] else p["url"]
        hits.append(
            PageHit(
                rank=i,
                url=p["url"],
                title=p["title"],
                section=c.section if c else p["section"],
                snippet=c.quote if c else p["snippet"],
                sentence_id=c.sentence_id if c else p["sentence_id"],
                highlight_url=link,
                score=p["score"],
                cited=c is not None,
                pinned=p["pinned"],
                kind=source_kind(p["url"]),
                pdf_page=c.pdf_page if c else page,
            )
        )
    return hits
