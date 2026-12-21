"""Bounded tool-calling AgentRunner loop with guardrails, dedupe, timeouts, and graceful fallback."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext, agent_tool_schemas, build_tool_guard, execute_agent_tool
from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Intent, Lang
from saarthi.providers.llm import LLM, LLMResult, parse_json
from saarthi.rag import prompts
from saarthi.rag import rate_overview as ro
from saarthi.rag.retriever import Retriever
from saarthi.rag.verify import CITE_ANY, CITE_S, CITE_T, verify_answer

log = structlog.get_logger(__name__)

_AGENT_TRIGGER = re.compile(
    r"\b(calculate|calculator|how\s+much|maturity|interest\s+on|earn|emi|goal|target|ladder|premature|"
    r"break|tds|payout|monthly\s+payout|monthly\s+income|quarterly\s+payout|what\s+if|compare|comparison|vs\.?|versus|"
    r"difference|afford|eligib\w*\s+loan|foir|maturity\s+date|tax[- ]?saver|80c|"
    r"post[- ]?tax|after[- ]?tax|tax\s+slab|real\s+return|effective\s+(?:annual\s+)?yield|"
    r"annuali[sz]ed\s+yield|pre[- ]?pay|prepayment|part[- ]?payment|foreclos\w*|"
    r"simple\s+(?:vs|versus|and)\s+compound)\b"
    r"|कितना|ब्याज|कैलकुलेटर|ईएमआई|तुलना|महंगाई|असली\s+रिटर्न|टैक्स\s+स्लैब|kitna|byaj|biaz|agar",
    re.I,
)
_HAS_NUMBER = re.compile(r"[\d\u0966-\u096f]")
# Words that also appear in plain information questions ("difference between cumulative and payout FDs", "compare
# these accounts"): they start the (costly) tool loop only with a figure in the question or a calculation word.
_SOFT_TRIGGER = re.compile(
    r"compare|comparison|vs\.?|versus|difference|payout|monthly\s+payout|monthly\s+income|quarterly\s+payout|break|premature|what\s+if|tax[- ]?saver|80c",
    re.I,
)
_HARD_TRIGGER = re.compile(r"\b(calculate|calculator|how\s+much|maturity|interest\s+on|earn|emi|goal|target|ladder|afford)\b", re.I)
_DERIVED_TRIGGER = re.compile(
    r"\b(total|difference|more|less|save|saving|after[- ]?tax|post[- ]?tax|tax\s+slab|inflation|real\s+return|"
    r"pre[- ]?pay|prepayment|part[- ]?pay|foreclose|yield|effective|double|how\s+long|"
    r"kitne\s+saal|kitna\s+milega)\b|बचत\s+कितनी|टैक्स\s+के\s+बाद",
    re.I,
)


def should_run_agent(question: str, search_query: str = "", *, is_slot_followup: bool = False) -> bool:
    """True when a question warrants the tool-calling agent loop instead of plain single-shot RAG."""
    if is_slot_followup:
        return True
    combined = f"{question} {search_query}"
    m = _AGENT_TRIGGER.search(combined)
    if m and not (_SOFT_TRIGGER.fullmatch(m.group(0)) and not _HAS_NUMBER.search(question) and not _HARD_TRIGGER.search(combined)):
        return True
    return bool(_HAS_NUMBER.search(question) and _DERIVED_TRIGGER.search(combined))


@dataclass
class AgentOutcome:
    answer: Answer | None = None
    fell_back: bool = False
    reason: str = ""
    steps: int = 0
    repairs: int = 0
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    llm_results: list[LLMResult] = field(default_factory=list)


def _normalize_agent_citations(text: str) -> str:
    """Normalize `[ S1 ]`, `[S1, T1]`, `【T1】` to `[S1][T1]`."""
    text = re.sub(r"[【〔]\s*([ST]\d+)\s*[】〕]", r"[\1]", text)
    return re.sub(
        r"\[\s*([ST]\d+(?:\s*[,;/&]\s*[ST]\d+)*)\s*\]",
        lambda m: "".join(f"[{x}]" for x in re.findall(r"[ST]\d+", m.group(1))),
        text,
    )


_NON_CURRENCY_LABEL = re.compile(
    r"\b(pct|percent|percentage|rate|yield|return|ratio|month|months|year|years|day|days|multiplier|factor)\b"
    r"|%|रिटर्न|दर|महीने|साल",
    re.I,
)


def _fmt_calc_value(val: float, label: str = "") -> str:
    if abs(val) < 1 or (label and _NON_CURRENCY_LABEL.search(label)):
        if abs(val - round(val)) < 0.005:
            return str(round(val))
        return f"{val:.2f}".rstrip("0").rstrip(".")
    if abs(val - round(val)) < 0.005:
        return ro.inr(float(round(val)))
    return f"₹{val:,.2f}"


def _sanitize_markdown(text: str) -> str:
    """Clean stray markdown headings, empty code fences, and unbalanced ** so raw tokens never leak."""
    t = re.sub(r"(?im)^#{1,6}\s+(?:result(?:\s+card)?|परिणाम|answer|summary)\s*\n+", "", text)
    t = re.sub(r"(?m)^#{1,6}\s+(.+)$", r"**\1**", t)
    t = re.sub(r"```\s*```", "", t)
    cleaned_lines: list[str] = []
    for line in t.split("\n"):
        if line.count("**") % 2 == 1:
            line = re.sub(r"\*\*\s*$", "", line)
            if line.count("**") % 2 == 1:
                line = line.replace("**", "")
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


def _render_tool_fallback(ledger: EvidenceLedger, lang: Lang, trusted_link: Any) -> Answer | None:
    """Synthesize a deterministic verified answer when tools succeeded but the LLM failed mid-loop."""
    calc_evs = [ledger.tools[tid] for tid in ledger.tool_order if ledger.tools[tid].calc_result is not None and not ledger.tools[tid].error]
    if not calc_evs:
        return None
    L = lang.value
    # Prefer the last non-'expression' calc result for the main card/bullets; include any 'calculate' result as a bullet.
    primary_evs = [e for e in calc_evs if e.calc_result is not None and e.calc_result.calculator != "expression"]
    expr_evs = [e for e in calc_evs if e.calc_result is not None and e.calc_result.calculator == "expression"]
    ev = primary_evs[-1] if primary_evs else calc_evs[-1]
    res = ev.calc_result
    assert res is not None
    backing_sids = list(dict.fromkeys(ev.source_ids))
    citations, order = ledger.build_citations(backing_sids)
    cite_suffix = "".join(f"[{order[sid]}]" for sid in backing_sids if sid in order)
    sm = res.summary
    bullets: list[str] = []
    if res.calculator == "expression":
        lbl = str(sm.get("label") or "").strip() or {"en": "Calculated result", "hi": "गणना परिणाम", "hinglish": "Calculated result"}[L]
        if isinstance(sm.get("result"), (int, float)):
            bullets.append(f"- **{lbl}:** **{_fmt_calc_value(float(sm['result']), lbl)}**")
    else:
        # When multiple distinct primary calculators ran (e.g. FD payout + savings interest), show one concise
        # headline bullet for each option so none is silently dropped.
        distinct_primary: list[Any] = []
        seen_calcs: set[str] = set()
        for pe in reversed(primary_evs):
            if pe.calc_result is not None and pe.calc_result.calculator not in seen_calcs:
                seen_calcs.add(pe.calc_result.calculator)
                distinct_primary.append(pe.calc_result)
        if len(distinct_primary) > 1:
            for dr in reversed(distinct_primary[-3:]):
                dsm = dr.summary
                periodic_unit = (
                    "/mo"
                    if dsm.get("payout_frequency") == "monthly"
                    else "/qtr"
                    if dsm.get("payout_frequency") == "quarterly"
                    else ""
                )
                for hk, unit in (
                    ("monthly_payout", "/mo"),
                    ("periodic_payout", periodic_unit),
                    ("payout_amount", ""),
                    ("annual_interest", "/yr"),
                    ("maturity", ""),
                    ("emi", "/mo"),
                    ("net_interest", ""),
                    ("interest_saved", ""),
                ):
                    hv = dsm.get(hk)
                    if isinstance(hv, (int, float)) and not isinstance(hv, bool):
                        bullets.append(f"- **{dr.title}:** **{ro.inr(float(hv))}{unit}**")
                        break
                else:
                    for pk in ("real_rate_pct", "post_tax_real_rate_pct", "annualised_effective_yield_pct", "post_tax_yield_pct"):
                        pv = dsm.get(pk)
                        if isinstance(pv, (int, float)) and not isinstance(pv, bool):
                            bullets.append(f"- **{dr.title}:** **{float(pv):.2f}%**")
                            break
        currency_fields = (
            ("maturity", {"en": "Maturity value", "hi": "मैच्योरिटी राशि", "hinglish": "Maturity value"}[L]),
            ("total_maturity", {"en": "Total maturity", "hi": "कुल मैच्योरिटी", "hinglish": "Total maturity"}[L]),
            ("total_interest", {"en": "Total interest", "hi": "कुल ब्याज", "hinglish": "Total interest"}[L]),
            ("interest", {"en": "Interest", "hi": "ब्याज", "hinglish": "Interest"}[L]),
            ("gross_interest", {"en": "Gross interest", "hi": "कुल ब्याज", "hinglish": "Gross interest"}[L]),
            ("tax", {"en": "Estimated tax", "hi": "अनुमानित कर", "hinglish": "Estimated tax"}[L]),
            ("net_interest", {"en": "Post-tax interest", "hi": "कर के बाद ब्याज", "hinglish": "Post-tax interest"}[L]),
            ("annual_interest", {"en": "Annual interest", "hi": "सालाना ब्याज", "hinglish": "Annual interest"}[L]),
            ("interest_saved", {"en": "Interest saved", "hi": "ब्याज की बचत", "hinglish": "Interest saved"}[L]),
            ("net_saving", {"en": "Net saving", "hi": "शुद्ध बचत", "hinglish": "Net saving"}[L]),
            ("charge_amount", {"en": "Prepayment charge", "hi": "प्रीपेमेंट शुल्क", "hinglish": "Prepayment charge"}[L]),
            ("emi", {"en": "Monthly EMI", "hi": "मासिक EMI", "hinglish": "Monthly EMI"}[L]),
            ("original_emi", {"en": "Original EMI", "hi": "पुरानी EMI", "hinglish": "Original EMI"}[L]),
            ("new_emi", {"en": "New EMI", "hi": "नई EMI", "hinglish": "New EMI"}[L]),
            ("total_payable", {"en": "Total payable", "hi": "कुल देय राशि", "hinglish": "Total payable"}[L]),
            ("payout_amount", {"en": "Periodic payout", "hi": "आवधिक भुगतान", "hinglish": "Periodic payout"}[L]),
            ("periodic_payout", {"en": "Periodic payout", "hi": "आवधिक भुगतान", "hinglish": "Periodic payout"}[L]),
            ("annual_payout", {"en": "Annual payout", "hi": "सालाना भुगतान", "hinglish": "Annual payout"}[L]),
            ("payout", {"en": "Payout amount", "hi": "भुगतान राशि", "hinglish": "Payout amount"}[L]),
            ("penalty_cost", {"en": "Penalty cost", "hi": "पेनल्टी लागत", "hinglish": "Penalty cost"}[L]),
            ("max_loan", {"en": "Eligible loan amount", "hi": "पात्र लोन राशि", "hinglish": "Eligible loan amount"}[L]),
            ("max_emi", {"en": "Maximum EMI", "hi": "अधिकतम EMI", "hinglish": "Maximum EMI"}[L]),
            ("monthly_deposit", {"en": "Monthly deposit", "hi": "मासिक जमा", "hinglish": "Monthly deposit"}[L]),
            ("total_deposited", {"en": "Total deposited", "hi": "कुल जमा", "hinglish": "Total deposited"}[L]),
            ("estimated_tds", {"en": "Estimated TDS", "hi": "अनुमानित TDS", "hinglish": "Estimated TDS"}[L]),
        )
        percent_fields = (
            ("real_rate_pct", {"en": "Real return", "hi": "असली रिटर्न", "hinglish": "Real return"}[L]),
            ("post_tax_real_rate_pct", {"en": "Post-tax real return", "hi": "कर के बाद असली रिटर्न", "hinglish": "Post-tax real return"}[L]),
            ("annualised_effective_yield_pct", {"en": "Effective annual yield", "hi": "प्रभावी वार्षिक यील्ड", "hinglish": "Effective annual yield"}[L]),
            ("total_return_pct", {"en": "Total return", "hi": "कुल रिटर्न", "hinglish": "Total return"}[L]),
            ("post_tax_yield_pct", {"en": "Post-tax yield", "hi": "कर के बाद यील्ड", "hinglish": "Post-tax yield"}[L]),
            ("pre_tax_yield_pct", {"en": "Pre-tax yield", "hi": "कर-पूर्व यील्ड", "hinglish": "Pre-tax yield"}[L]),
            ("effective_annual_yield_pct", {"en": "Effective annual yield", "hi": "प्रभावी वार्षिक यील्ड", "hinglish": "Effective annual yield"}[L]),
            ("effective_rate_pct", {"en": "Effective rate", "hi": "प्रभावी दर", "hinglish": "Effective rate"}[L]),
            ("average_yield_pct", {"en": "Average yield", "hi": "औसत यील्ड", "hinglish": "Average yield"}[L]),
        )
        month_fields = (
            ("months_saved", {"en": "Months saved", "hi": "बचे महीने", "hinglish": "Months saved"}[L]),
            ("new_months", {"en": "New tenure", "hi": "नई अवधि", "hinglish": "New tenure"}[L]),
        )
        has_pct = any(isinstance(sm.get(k), (int, float)) and not isinstance(sm.get(k), bool) for k, _ in percent_fields)
        has_mo = any(isinstance(sm.get(k), (int, float)) and not isinstance(sm.get(k), bool) for k, _ in month_fields)
        currency_cap = 2 if (has_pct or has_mo) else 3
        for k, label in currency_fields:
            if len(bullets) >= currency_cap:
                break
            v = sm.get(k)
            if not (isinstance(v, (int, float)) and not isinstance(v, bool)):
                continue
            if k == "charge_amount" and float(v) == 0.0:
                continue
            if k == "net_saving" and isinstance(sm.get("interest_saved"), (int, float)) and abs(float(v) - float(sm["interest_saved"])) < 0.01:
                continue
            if k == "gross_interest" and isinstance(sm.get("net_interest"), (int, float)):
                continue
            bullets.append(f"- **{label}:** **{ro.inr(float(v))}**")
        for k, label in percent_fields:
            if len(bullets) >= 3:
                break
            v = sm.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                bullets.append(f"- **{label}:** **{float(v):.2f}%**")
        for k, label in month_fields:
            if len(bullets) >= 3:
                break
            v = sm.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                unit = "महीने" if L == "hi" else "months"
                bullets.append(f"- **{label}:** **{round(float(v))} {unit}**")
        if len(bullets) < 3 and isinstance(sm.get("maturity_date"), str) and sm["maturity_date"]:
            mlbl = {"en": "Maturity date", "hi": "मैच्योरिटी तिथि", "hinglish": "Maturity date"}[L]
            bullets.append(f"- **{mlbl}:** **{sm['maturity_date']}**")
        # Include the latest 'calculate' (`expression`) result as a bullet when present alongside a primary card,
        # except avoid appending a raw decimal ratio (< 1) that contradicts percentage headline cards.
        if expr_evs and len(bullets) < 3:
            esm = expr_evs[-1].calc_result.summary if expr_evs[-1].calc_result is not None else {}
            if isinstance(esm.get("result"), (int, float)) and not isinstance(esm.get("result"), bool):
                eval_num = float(esm["result"])
                if not (res.calculator in ("real_return", "effective_yield") and abs(eval_num) < 1):
                    elbl = str(esm.get("label") or "").strip() or {"en": "Calculated result", "hi": "गणना परिणाम", "hinglish": "Calculated result"}[L]
                    bullets.append(f"- **{elbl}:** **{_fmt_calc_value(eval_num, elbl)}**")
    headline = f"**{res.title}**" + (f" {cite_suffix}" if cite_suffix else "")
    fb_cards = ledger.cards()
    has_calc_card = any(c.type == "calc_result" for c in fb_cards)
    parts = [headline, *bullets]
    if not has_calc_card and res.disclaimer:
        parts.extend(["", res.disclaimer])
    text = "\n".join(parts).strip()
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=citations,
        cards=fb_cards,
        verified=True,
    )


class AgentRunner:
    """Bounded multi-step tool-calling agent runner."""

    def __init__(
        self,
        llm: LLM,
        reader: jr.PageReader,
        retriever: Retriever,
        *,
        max_steps: int = 8,
        per_call_timeout_s: float = 5.0,
        total_timeout_s: float = 30.0,
    ) -> None:
        self.llm = llm
        self.reader = reader
        self.retriever = retriever
        self.max_steps = max(1, min(8, max_steps))
        self.per_call_timeout_s = per_call_timeout_s
        self.total_timeout_s = total_timeout_s
        self.guard = build_tool_guard()

    async def run(
        self,
        *,
        question: str,
        search_query: str,
        lang: Lang,
        model: str,
        cfg: dict[str, Any],
        ledger: EvidenceLedger,
        history: list[dict[str, str]] | None = None,
        extra_urls: list[str] | None = None,
        slots_summary: dict[str, Any] | None = None,
        trusted_link: Any = lambda _u: True,
        breaker_open: bool = False,
        emit: Any = None,
    ) -> AgentOutcome:
        if breaker_open:
            return AgentOutcome(fell_back=True, reason="breaker_open")
        if not getattr(self.llm, "supports_tools", True):
            return AgentOutcome(fell_back=True, reason="provider_no_tools")

        t0 = time.monotonic()
        schemas = agent_tool_schemas()
        messages = prompts.agent_messages(
            question=question,
            search_query=search_query,
            lang=lang.value,
            sources=ledger.sources,
            history=history or [],
            slots=slots_summary,
        )
        ctx = ToolContext(
            reader=self.reader,
            retriever=self.retriever,
            cfg=cfg,
            ledger=ledger,
            question=question,
            extra_urls=list(extra_urls or []),
            per_call_timeout_s=self.per_call_timeout_s,
        )
        outcome = AgentOutcome()
        repairs_done = 0

        for step in range(self.max_steps):
            if time.monotonic() - t0 > self.total_timeout_s:
                log.info("agent.timeout", step=step, elapsed_s=round(time.monotonic() - t0, 2))
                fb = _render_tool_fallback(ledger, lang, trusted_link)
                if fb:
                    outcome.answer = fb
                    outcome.reason = "total_timeout_fallback"
                    return outcome
                outcome.fell_back = True
                outcome.reason = "total_timeout"
                return outcome

            outcome.steps = step + 1
            try:
                res = await self.llm.chat(
                    messages,
                    model=model,
                    json_mode=False,
                    tools=schemas,
                    tool_choice="auto",
                    max_tokens=900,
                    timeout=min(15.0, max(2.0, self.total_timeout_s - (time.monotonic() - t0))),
                )
            except Exception as exc:
                detail = getattr(getattr(exc, "response", None), "text", "") or ""
                recovered = _recover_final_answer(detail, {t["function"]["name"] for t in schemas if "function" in t})
                if recovered is not None:
                    # gpt-oss sent its final JSON answer as a call to a tool that does not exist ("json"); the provider
                    # refused it (tool_use_failed) but returned the generation: use it as the final message.
                    log.info("agent.final_answer_recovered", step=step)
                    res = LLMResult(text=recovered, model=model)
                else:
                    log.warning("agent.llm_failed", step=step, error=repr(exc), detail=detail[:400])
                    fb = _render_tool_fallback(ledger, lang, trusted_link)
                    if fb:
                        outcome.answer = fb
                        outcome.reason = "llm_error_tool_fallback"
                        return outcome
                    outcome.fell_back = True
                    outcome.reason = "llm_error"
                    return outcome

            outcome.llm_results.append(res)

            if not res.tool_calls:
                if step == 0 and not ledger.tool_order:
                    # Provider or FakeLLM chose not to emit any tool calls -> hand back to standard RAG path.
                    outcome.fell_back = True
                    outcome.reason = "no_tool_calls"
                    return outcome
                ans, problems = self._finalize_with_problems(res.text, ledger, question, lang, trusted_link)
                if ans is not None:
                    outcome.answer = ans
                    return outcome
                # One bounded self-repair turn when verification fails and steps/time remain.
                if repairs_done < 1 and step + 1 < self.max_steps and (time.monotonic() - t0) <= self.total_timeout_s:
                    repairs_done += 1
                    outcome.repairs = repairs_done
                    log.info("agent.repair", step=step + 1, problems=problems[:5])
                    messages.append({"role": "assistant", "content": res.text or ""})
                    prob_txt = "; ".join(problems[:5]) if problems else "verification failed"
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Your previous answer failed verification: {prob_txt}. "
                                "Fix this before answering: never compute arithmetic mentally (call `calculate` "
                                "with variables from earlier tool outputs for any derived number), call `lookup_rate` "
                                "for deposit rates, and cite every number with the [T#] or [S#] that produced it."
                            ),
                        }
                    )
                    continue
                fb = _render_tool_fallback(ledger, lang, trusted_link)
                if fb:
                    outcome.answer = fb
                    outcome.reason = "verify_failed_tool_fallback"
                    return outcome
                outcome.fell_back = True
                outcome.reason = "verify_failed"
                return outcome

            # Append assistant message with tool_calls for multi-turn tool protocol.
            messages.append(
                {
                    "role": "assistant",
                    "content": res.text or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.raw_arguments or json.dumps(tc.arguments)},
                        }
                        for tc in res.tool_calls
                    ],
                }
            )

            for tc in res.tool_calls:
                if emit:
                    await emit({"type": "status", "stage": "calculating"})
                ev = await execute_agent_tool(tc.name, tc.arguments, ctx, self.guard)
                outcome.tool_trace.append(
                    {
                        "step": step + 1,
                        "tid": ev.tid,
                        "tool": ev.tool,
                        "deduped": ev.deduped,
                        "error": ev.error,
                    }
                )
                tool_payload = {
                    "ref": ev.tid,
                    "tool": ev.tool,
                    "summary": ev.summary,
                    "data": ev.data,
                    "error": ev.error,
                }
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(tool_payload, ensure_ascii=False, default=str),
                    }
                )

        # Max steps exhausted: request one final synthesis call with tool_choice="none".
        try:
            final_res = await self.llm.chat(
                [
                    *messages,
                    {
                        "role": "user",
                        "content": (
                            "Tool step limit reached. Write the final verified answer now using ONLY the tool "
                            "outputs [T#] and sources [S#] above. Output JSON with keys "
                            '{"answerable": true, "answer": "...", "followups": []}.'
                        ),
                    },
                ],
                model=model,
                json_mode=True,
                tools=schemas,
                tool_choice="none",
                max_tokens=900,
                timeout=10.0,
            )
            outcome.llm_results.append(final_res)
            ans = self._finalize(final_res.text, ledger, question, lang, trusted_link)
            if ans is not None:
                outcome.answer = ans
                outcome.reason = "max_steps_synthesized"
                return outcome
        except Exception as exc:
            log.warning("agent.final_synthesis_failed", error=repr(exc))

        fb = _render_tool_fallback(ledger, lang, trusted_link)
        if fb:
            outcome.answer = fb
            outcome.reason = "max_steps_tool_fallback"
            return outcome
        outcome.fell_back = True
        outcome.reason = "max_steps_exhausted"
        return outcome

    def _finalize(
        self,
        raw_text: str,
        ledger: EvidenceLedger,
        question: str,
        lang: Lang,
        trusted_link: Any,
    ) -> Answer | None:
        ans, _ = self._finalize_with_problems(raw_text, ledger, question, lang, trusted_link)
        return ans

    def _finalize_with_problems(
        self,
        raw_text: str,
        ledger: EvidenceLedger,
        question: str,
        lang: Lang,
        trusted_link: Any,
    ) -> tuple[Answer | None, list[str]]:
        answer_text = raw_text.strip()
        followups: list[str] = []
        if answer_text.startswith("{") or "```" in answer_text:
            try:
                parsed = parse_json(answer_text)
                if parsed.get("answerable") is False:
                    return None, ["answer marked not answerable"]
                answer_text = str(parsed.get("answer") or "").strip()
                followups = [str(f)[:120] for f in (parsed.get("followups") or [])][:3]
            except Exception:
                pass
        if not answer_text:
            return None, ["empty answer text"]

        answer_text = _normalize_agent_citations(answer_text)
        tool_nums = ledger.tool_numbers_map()
        vres = verify_answer(
            answer_text,
            extra_texts=[],
            sources=ledger.sources_text_map(),
            neighbours=ledger.neighbours,
            question=question,
            trusted_link=trusted_link,
            context=ledger.context_map(),
            lang=lang.value,
            tool_numbers=tool_nums,
            require_citation=True,
        )
        if not vres.ok:
            log.info("agent.verify_failed", problems=vres.problems[:5], answer=answer_text[:250])
            return None, list(vres.problems)

        # Collect cited [S#] ids plus rate citations backing any cited [T#] tool outputs.
        cited_sids = list(CITE_S.findall(answer_text))
        for tid in CITE_T.findall(answer_text):
            ev = ledger.tools.get(tid)
            if ev:
                cited_sids.extend(ev.source_ids)
        citations, order = ledger.build_citations(list(dict.fromkeys(cited_sids)))

        # Replace [S#] with clickable [n] citation numbers; map [T#] to its backing rate source citation(s) if any.
        def _replace(m: re.Match[str]) -> str:
            tok = m.group(1)
            if tok.startswith("S") and tok in order:
                return f"[{order[tok]}]"
            if tok.startswith("T") and (ev := ledger.tools.get(tok)) and ev.source_ids:
                nums = [order[sid] for sid in ev.source_ids if sid in order]
                if nums:
                    return "".join(f"[{n}]" for n in dict.fromkeys(nums))
            return ""

        clean_text = CITE_ANY.sub(_replace, answer_text)
        clean_text = _sanitize_markdown(clean_text)
        clean_text = re.sub(r"\s+([.,;:])", r"\1", clean_text)
        clean_text = re.sub(r"(\[\d+\])(\s*\1)+", r"\1", clean_text)
        clean_text = re.sub(r"[ \t]{2,}", " ", clean_text).strip()

        return (
            Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.INFORMATION,
                lang=lang,
                text=clean_text,
                citations=citations,
                cards=ledger.cards(),
                followups=followups,
                verified=True,
            ),
            [],
        )


def _recover_final_answer(detail: str, tool_names: set[str]) -> str | None:
    """The JSON answer inside a provider `tool_use_failed` error, when the model called a tool that does not exist
    (gpt-oss on Groq calls an imaginary `json` tool for its final answer). Anything else returns None."""
    if "tool_use_failed" not in detail:
        return None
    try:
        gen = json.loads(json.loads(detail)["error"]["failed_generation"])
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(gen, dict) or gen.get("name") in tool_names or not isinstance(gen.get("arguments"), dict):
        return None
    args = gen["arguments"]
    return json.dumps(args, ensure_ascii=False) if "answer" in args else None
