"""Bounded tool-calling AgentRunner loop with guardrails, dedupe, timeouts, and graceful fallback."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi.agent.bank_tools import customer_figures, same_tenure, stems
from saarthi.agent.ledger import EvidenceLedger, ToolEvidence
from saarthi.agent.state import extract_slots_from_text
from saarthi.agent.tools import ToolContext, agent_tool_schemas, build_tool_guard, execute_agent_tool
from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang
from saarthi.ops import calls as model_calls
from saarthi.providers.llm import LLM, LLMResult, parse_json
from saarthi.rag import prompts, trace
from saarthi.rag import rate_overview as ro
from saarthi.rag.claims import NOT_STATED, NOT_STATED_HI
from saarthi.rag.retriever import Retriever
from saarthi.rag.verify import (
    CITE_ANY,
    CITE_S,
    CITE_T,
    _is_trusted_number,
    _split_provenance_segments,
    few_citations,
    number_values,
    reason_code,
    source_numbers,
    verify_answer,
)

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
_MARKS = re.compile(r"\[\d+\](?:\s*\[\d+\])+")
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


_PAISE = re.compile(r"₹\s?(\d[\d,]{3,})(\.\d{1,2})(?!\d|\s*(?:lakh|crore|लाख|करोड़))")  # paise on a rupee estimate
_CITE_RUN = re.compile(r"\[[ST]\d+\](?:[ \t]*\[[ST]\d+\]){3,}")
_TRAILING_FOLLOWUPS = re.compile(r'\s[*"]*follow-?ups[*"]*\s*:\s*[*"]*\s*(\[.*)$', re.I | re.S)


def _split_followups(text: str) -> tuple[str, list[str]]:
    """The model's next questions, when it wrote them as the last lines of the answer instead of in "followups". Its own
    question to the customer, set apart by a blank line, stays in the answer."""
    lines, tail = text.rstrip().split("\n"), []
    while lines and (m := re.fullmatch(r"\s*(?:[-*•]\s*)?([^\[\]]{4,160}\?)\s*", lines[-1])):
        tail.insert(0, (lines.pop(), m.group(1)))
    if not tail or not lines:
        return text, []
    if re.fullmatch(r"[\s*#]*follow-?ups?[\s*:]*", lines[-1], re.I):
        lines.pop()
    elif len(tail) == 1:
        return text, []
    elif not lines[-1].strip():
        lines.append(tail.pop(0)[0])
    return "\n".join(lines).rstrip(), [q for _, q in tail]


_JSON_TAIL = re.compile(r'"\s*[}\]]*\s*,\s*[{\[]*\s*"follow-?ups"\s*:\s*(.*)$', re.I | re.S)


_OBJECT_TAIL = re.compile(r'(?:```(?:json)?\s*)?\{\s*"(?:next|follow-?ups|answerable|product|journey)"\s*:', re.I)

# ... or a whole object after the prose: `... narrow the estimate. {"followups":["..."]}`
_JSON_OBJ_TAIL = re.compile(r'\s*\{\s*"follow-?ups"\s*:\s*(.*)$', re.I | re.S)


def _object(**props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# The shape of the final answer, for models that can be held to one. Asked for only in words, the model wrote the part
# after "answer" a different way each time, and the product button or the next questions were lost with it.
FINAL_SCHEMA = _object(
    answerable={"type": "boolean"},
    answer={"type": "string"},
    next={
        "anyOf": [
            {"type": "null"},
            _object(product={"type": "string"}, apply={"type": "boolean"}),
            _object(journey={"type": "string"}, known={"type": "array", "items": _object(step={"type": "string"}, option={"type": "string"})}),
        ]
    },
    followups={"type": "array", "items": {"type": "string"}},
)


def _offer(value: Any) -> dict[str, Any]:
    """The next step as a dict; steps already answered come as a list from models held to FINAL_SCHEMA."""
    out = dict(value) if isinstance(value, dict) else {}
    if isinstance(out.get("known"), list):
        out["known"] = {str(k.get("step")): k.get("option") for k in out["known"] if isinstance(k, dict)}
    return out


def _id_range(m: re.Match[str]) -> str:
    kind, a, b = m.group(1), int(m.group(2)), int(m.group(3))
    return "".join(f"[{kind}{i}]" for i in range(a, min(b, a + 2) + 1))


def _normalize_agent_citations(text: str) -> str:
    """Normalize `[ S1 ]`, `[S1, T1]`, `【T1】` to `[S1][T1]`."""
    text = re.sub(r"[【〔]\s*([ST]\d+)\s*[】〕]", r"[\1]", text)
    text = re.sub(r"\[\s*([ST])(\d+)\s*[-–]\s*\1?(\d+)\s*\]", _id_range, text)  # "[S5–S11]"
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
    columns = 0  # of the table being read; a row with fewer cells is filled, or the chat would not draw the table
    for line in t.split("\n"):
        if line.count("**") % 2 == 1:
            line = re.sub(r"\*\*\s*$", "", line)
            if line.count("**") % 2 == 1:
                line = line.replace("**", "")
        row = line.strip()
        if row.startswith("|") and row.endswith("|") and row.count("|") >= 3:
            cells = row.count("|") - 1
            columns = columns or cells
            if cells < columns and not re.fullmatch(r"[|:\-\s]+", row):
                line = row + " — |" * (columns - cells)
        else:
            columns = 0
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


def _render_tool_fallback(ledger: EvidenceLedger, lang: Lang, trusted_link: Any, own: set[float] | None = None) -> Answer | None:
    """Synthesize a deterministic verified answer when tools succeeded but the LLM failed mid-loop."""
    calc_evs = [ledger.tools[tid] for tid in ledger.tool_order if ledger.tools[tid].calc_result is not None and not ledger.tools[tid].error]
    if own is not None:  # a sum on an amount the customer never gave ("₹1 lakh for a year", for a question about shares) answers nothing
        sums = ("principal", "monthly_deposit", "amount", "monthly")
        calc_evs = [e for e in calc_evs if all(_is_trusted_number(float(e.args[k]), own) for k in sums if e.args.get(k))]
    if not calc_evs:
        return None
    if all(e.calc_result is not None and e.calc_result.calculator == "expression" for e in calc_evs) and any(
        ev.tool in _LOOKUPS or ev.tool == "lookup_rate" for ev in ledger.tools.values()
    ):
        return None  # a side sum ("0.15") in an answer about products or rates says nothing on its own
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
        lbl = str(sm.get("label") or "").strip() or {"en": "Calculated result", "hi": "हिसाब", "hinglish": "Calculated result"}[L]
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
                periodic_unit = "/mo" if dsm.get("payout_frequency") == "monthly" else "/qtr" if dsm.get("payout_frequency") == "quarterly" else ""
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
                    elbl = str(esm.get("label") or "").strip() or {"en": "Calculated result", "hi": "हिसाब", "hinglish": "Calculated result"}[L]
                    bullets.append(f"- **{elbl}:** **{_fmt_calc_value(eval_num, elbl)}**")
    title = res.title
    if res.kpis:  # planning tools carry their own headline figures, labelled in each language
        title = {"en": "Here is an estimate from your figures", "hi": "आपके आँकड़ों से यह अनुमान है", "hinglish": "Aapke figures se ye estimate hai"}[L]
        bullets = [f"- **{k['label'].get(L) or k['label']['en']}:** **{k['value']}**" for k in res.kpis]
    headline = f"**{title}**" + (f" {cite_suffix}" if cite_suffix else "")
    fb_cards = ledger.cards()
    has_calc_card = any(c.type == "calc_result" for c in fb_cards)
    if res.kpis:  # why a figure is not for what was asked ("AU's personal loans run up to 5 years") must not be lost
        bullets += [f"- {n}" for n in res.assumptions if L == "en" and n.startswith(("AU's page", "Worked out for"))][:1]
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


_LOOKUPS = frozenset({"list_products", "product_facts", "search_au"})


def _cite_sentences(text: str, ledger: EvidenceLedger) -> str:
    """A claim citing a whole lookup ([T2]) is pointed at the sentences of it that carry the claim, so the checks and
    the customer both see the exact source. Figures count most, then shared words."""
    lookups = {tid: ev for tid, ev in ledger.tools.items() if ev.tool in _LOOKUPS and ev.source_ids}
    if not lookups:
        return text
    out = []
    for line in text.split("\n"):
        for seg in re.split(r"(?<=\])\s+(?=[^\[\s])", line) if CITE_T.search(line) else [line]:
            ids = [t for t in CITE_T.findall(seg) if t in lookups]
            if ids:
                plain = CITE_ANY.sub(" ", seg)
                words, nums = stems(plain), set().union(*number_values(plain))
                scored = []
                for sid in dict.fromkeys(s for t in ids for s in lookups[t].source_ids):
                    src = str(ledger.sid_map[sid]["text"])
                    hit = 3 * len(nums & set().union(*number_values(src))) + len(words & stems(src))
                    scored.append((hit, sid))
                best = [sid for hit, sid in sorted(scored, key=lambda x: -x[0])[:2] if hit > 0]
                for t in ids:
                    seg = seg.replace(f"[{t}]", "".join(f"[{s}]" for s in best) if best else "", 1)
                    best = []
            out.append(seg)
            out.append(" ")
        out[-1] = "\n"
    return "".join(out).strip()


def _page_stating(figures: set[float], sentence: str, ledger: EvidenceLedger, cited: list[str]) -> str | None:
    """The sentence read in this run that states all these figures and is about the same thing, or None.

    A model often cites the line above the one with the figure. Three shared words are asked for, so ₹50,000 of lounge
    spend is never backed by a page that happens to mention ₹50,000 of something else."""
    words = stems(sentence)
    pages = {ledger.sid_map[s]["chunk"].url for s in cited if s in ledger.sid_map and "chunk" in ledger.sid_map[s]}
    best, score = None, (False, 0)
    for sid, v in ledger.sid_map.items():
        src = str(v["text"])
        if not figures <= source_numbers(src):
            continue
        # a line of the page already cited needs one word in common ("0.99% Forex Markup"), any other page three
        # and that page comes first: ₹20,000 about one card is not backed by another card's ₹20,000
        same = "chunk" in v and v["chunk"].url in pages
        n = len(words & stems(src))
        if (same, n) > score and n >= (1 if same else 3):
            best, score = sid, (same, n)
    return best


def _attribute(text: str, ledger: EvidenceLedger, question: str, own: set[float] | None = None) -> str:
    """Add the id of the tool that produced a figure to a sentence that states the figure without it.

    Models put "[T1]" on one bullet and forget it on the next. The figure is still the tool's, and which tool is a matter
    of record, so it is looked up here instead of being sent back for a rewrite. A figure no tool produced is left as it
    is: the number check then rejects it."""
    tools = ledger.tool_numbers_map()
    asked = set().union(*number_values(question))
    out = text
    for seg in _split_provenance_segments(text):
        body = CITE_ANY.sub(" ", seg)
        cited = CITE_S.findall(seg)
        have = asked | source_numbers(" ".join(str(ledger.sid_map[s]["text"]) for s in cited if s in ledger.sid_map))  # exact, as the check is
        worked_out = set().union(*(tools.get(t, set()) for t in CITE_T.findall(seg)))
        said = {v for v in set().union(*number_values(body)) if not (v <= 10 and v == int(v))} | {v for v in number_values(body)[0] if v == 0}
        open_ = {v for v in said - have if not _is_trusted_number(v, worked_out)}
        # a percentage in the sentence taken of the customer's own amount ("80% of your ₹5 lakh") is that sum, not a new fact
        shares = {a * p / 100 for a in own or () if a >= 1000 for p in number_values(body)[0] if 0 < p <= 100}
        open_ = {v for v in open_ if not _is_trusted_number(v, (own or set()) | shares)}
        add: list[str] = []
        for tid in reversed(ledger.tool_order):
            if open_ and tid in tools and (hit := {v for v in open_ if _is_trusted_number(v, tools[tid])}):
                add.append(tid)
                open_ -= hit
        if open_ and (page := _page_stating(open_, body, ledger, cited)):
            add.insert(0, page)
            open_ = set()
        for v in sorted(open_):  # a fee, an income and a markup in one sentence usually stand in three places
            if page := _page_stating({v}, body, ledger, cited):
                add.insert(0, page)
                open_ = open_ - {v}
        add = list(dict.fromkeys(add))
        if add:  # a figure still open after this fails the check on its own
            ids, body = "".join(f"[{t}]" for t in reversed(add)), seg.rstrip()
            cell = body.endswith("|") and body.startswith("|")  # in a table the id goes inside the last cell
            out = out.replace(seg, (f"{body[:-1].rstrip()} {ids} |" if cell else body + ids) + seg[len(body) :], 1)
    return out


def _without_failing_lines(text: str, check: Any) -> str | None:
    """The answer without the sentences, bullets or table rows that fail the checks; None when what is left is no answer.

    One wrong line used to cost the customer the whole reply. The first sentence must stand (it is the answer), a table
    keeps its head and at least two rows, and the result is checked again as a whole."""
    out: list[str] = []
    dropped = rows = 0
    first = True
    for line in text.split("\n"):
        if not line.strip() or re.fullmatch(r"[|:\-\s]+", line):
            out.append(line)
            continue
        table = line.lstrip().startswith("|")
        parts = [line] if table else [p for p in re.split(r"(?<=[.!?।\]])(?<!p\.a\.)(?<!Rs\.)(?<!e\.g\.)\s+(?=[^\[\s])", line) if p]
        good = [p for p in parts if check(p, False).ok]
        if first and not table and (not good or good[0] != parts[0]):
            return None
        first = False
        dropped += len(parts) - len(good)
        rows += bool(table and good)
        if good:
            out.append(" ".join(good))
    kept = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    if not dropped or (0 < rows < 3) or not check(kept).ok:
        return None
    return kept


def _one_card(cards: list[Card], text: str) -> list[Card]:
    """One card at most: the last calculation, else the last list. A reply with its own table needs no second one."""
    if "\n|" in f"\n{text}":
        return []
    calcs = [c for c in cards if c.type == "calc_result"]
    return (calcs or cards)[-1:]


def _backing(ev: ToolEvidence) -> list[str]:
    """The pages behind a cited tool result: a calculation's own rate sources, or the first two sentences of a lookup."""
    return ev.source_ids if ev.calc_result is not None else ev.source_ids[:2]


def _asks_for_detail(answer: str, ledger: EvidenceLedger) -> bool:
    """A short question back ("AU publishes no rate for this loan. What rate were you quoted?") after a tool found that very
    detail missing: there is no page to cite. Its figures are still checked, so only the customer's own can appear."""
    asked = any(t.error in ("rate_not_published", "input_not_given") for t in ledger.tools.values())
    return asked and len(answer) <= 350 and "%" not in answer and bool(re.search(r"\?|please (?:share|tell)|बताइए|बताएँ|bata(?:iye|ein|o)", answer, re.I))


# Lookups only read AU's pages, so those asked for together run together. Calculators wait: they may use a rate just looked up.
_LOOKUPS = frozenset({"search_au", "product_facts", "list_products", "lookup_rate", "loan_rate"})
_TWO_TURNS_S = 5.0  # a turn that asks for tools needs another to answer


async def _run_tools(wanted: list[tuple[str, Any]], ctx: ToolContext, guard: Any) -> list[ToolEvidence]:
    got: dict[int, ToolEvidence] = {}
    reads = [i for i, (name, _) in enumerate(wanted) if name in _LOOKUPS]
    got.update(zip(reads, await asyncio.gather(*(execute_agent_tool(*wanted[i], ctx, guard) for i in reads)), strict=True))
    for i, (name, args) in enumerate(wanted):
        if i not in got:
            got[i] = await execute_agent_tool(name, args, ctx, guard)
    return [got[i] for i in range(len(wanted))]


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
        customer: dict[str, Any] | None = None,
        customer_text: str = "",
        plan: list[dict[str, Any]] | None = None,
        note: str = "",
        earlier: list[str] | None = None,
        aim: str = "",
        menu: str = "",
        tool_names: list[str] | None = None,
        first: list[tuple[str, dict[str, Any]]] | None = None,  # lookups already known to be needed
        reply_in: str = "",  # another Indian language than Hindi, by name
        trusted_link: Any = lambda _u: True,
        breaker_open: bool = False,
        emit: Any = None,
    ) -> AgentOutcome:
        if breaker_open:
            return AgentOutcome(fell_back=True, reason="breaker_open")
        if not getattr(self.llm, "supports_tools", True):
            return AgentOutcome(fell_back=True, reason="provider_no_tools")

        self.reply_in = reply_in
        t0 = time.monotonic()
        schemas = agent_tool_schemas(tool_names)
        guard = build_tool_guard(tool_names)
        messages = prompts.agent_messages(
            question=question,
            search_query=search_query,
            lang=reply_in or lang.value,
            sources=ledger.sources,
            history=history or [],
            slots=slots_summary,
            customer=customer,
            plan=plan,
            note=note,
            earlier=earlier,
            aim=aim,
            menu=menu,
        )
        ctx = ToolContext(
            reader=self.reader,
            retriever=self.retriever,
            cfg=cfg,
            ledger=ledger,
            question=question,
            lang=lang.value,
            customer_text=customer_text or question,
            customer=dict(customer or {}),
            plan=list(plan or []),
            extra_urls=list(extra_urls or []),
            per_call_timeout_s=self.per_call_timeout_s,
            # the English search query too: "ஒரு வருடத்தில்" is a year there
            term_given=bool(plan) or any(extract_slots_from_text(t).tenure_months for t in (question, search_query, customer_text) if t),
        )
        outcome = AgentOutcome()
        repairs_done, told = 0, False
        fallback: Answer | None = None  # the first try without its failing line, should the second try fail too

        if first:
            calls = [{"id": f"first_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(first)]
            messages.append({"role": "assistant", "content": "", "tool_calls": calls})
            for i, ((name, _), ev) in enumerate(zip(first, await _run_tools(first, ctx, guard), strict=True)):
                outcome.tool_trace.append({"step": 0, "tid": ev.tid, "tool": ev.tool, "deduped": ev.deduped, "error": ev.error})
                got = {"ref": ev.tid, "tool": ev.tool, "summary": ev.summary, "data": ev.data, "error": ev.error}
                messages.append({"role": "tool", "tool_call_id": f"first_{i}", "name": name, "content": json.dumps(got, ensure_ascii=False, default=str)})

        reason = "with the first lookups" if first else "from the pages found"
        for step in range(self.max_steps):
            if time.monotonic() - t0 > self.total_timeout_s:
                log.info("agent.timeout", step=step, elapsed_s=round(time.monotonic() - t0, 2))
                fb = fallback or _render_tool_fallback(ledger, lang, trusted_link, customer_figures(ctx))
                if fb:
                    outcome.answer = fb
                    outcome.reason = "total_timeout_fallback"
                    return outcome
                outcome.fell_back = True
                outcome.reason = "total_timeout"
                return outcome

            outcome.steps = step + 1
            # The customer is waiting: once there is evidence and most of the time is used, the next turn must answer.
            last = bool(ledger.tool_order) and (
                step + 1 == self.max_steps or time.monotonic() - t0 > self.total_timeout_s * 0.55 or not model_calls.allows(2, _TWO_TURNS_S)
            )
            try:
                left = max(2.0, self.total_timeout_s - (time.monotonic() - t0))
                # The whole call, retries included, stays inside the budget: the customer is waiting.
                res = await model_calls.call(
                    self.llm,
                    "agent",
                    messages,
                    reason=reason,
                    model=model,
                    json_mode=False,
                    tools=schemas,
                    tool_choice="none" if last else "auto",
                    max_tokens=900,
                    timeout=min(12.0, left),
                    total=left,
                    max_wait=2.0,
                    **({"schema": FINAL_SCHEMA} if getattr(self.llm, "supports_schema", False) else {}),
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
                    fb = fallback or _render_tool_fallback(ledger, lang, trusted_link, customer_figures(ctx))
                    if fb:
                        outcome.answer = fb
                        outcome.reason = "llm_error_tool_fallback"
                        return outcome
                    outcome.fell_back = True
                    outcome.reason = "out_of_budget" if isinstance(exc, model_calls.OutOfBudget) else "llm_error"
                    return outcome

            outcome.llm_results.append(res)

            if not res.tool_calls:
                said = res.text or ""
                missing = NOT_STATED.search(said) or NOT_STATED_HI.search(said) or re.search(r'"answerable"\s*:\s*false', said) or not CITE_S.search(said)
                if step == 0 and not ledger.tool_order and missing:
                    # The first passages did not have it, or the reply names no page for what it says. Have it looked up: that is
                    # no reason to tell the customer that AU does not say it.
                    reason = "it had not looked it up"
                    messages.append({"role": "assistant", "content": res.text or ""})
                    messages.append(
                        {
                            "role": "user",
                            "content": "The customer has not seen this. Look up with the tools what you say without a page or say AU does not state, then answer.",
                        }
                    )
                    continue
                if step == 0 and not ledger.tool_order:
                    # Answered from the pages already found: fine when it is cited and passes the checks. Otherwise
                    # hand back to the standard search-and-answer path.
                    if (direct := self._finalize(res.text, ledger, question, lang, trusted_link, search_query, customer_figures(ctx))) is not None:
                        outcome.answer = direct
                        outcome.reason = "direct"
                        return outcome
                spent = repairs_done >= 1 or time.monotonic() - t0 > self.total_timeout_s * 0.6  # no time for another try: keep what is right
                ans, problems = self._finalize_with_problems(res.text, ledger, question, lang, trusted_link, search_query, customer_figures(ctx), salvage=spent)
                if ans is not None:
                    done = next((t for t in reversed(ledger.tool_order) if ledger.tools[t].calc_result is not None), None)
                    if not told and done and "[T" not in said and NOT_STATED.search(said):
                        # "I can't confirm the amount", with the amount worked out one step earlier: ask for it once
                        told, fallback, reason = True, fallback or ans, "it left out a worked-out figure"
                        messages.append({"role": "assistant", "content": said})
                        messages.append(
                            {"role": "user", "content": f"[{done}] has the figure you say you cannot give. Write the whole answer as new, with it."}
                        )
                        continue
                    outcome.answer = ans
                    return outcome
                # One bounded self-repair turn when verification fails and steps/time remain.
                if fallback is not None:
                    outcome.answer, outcome.reason = fallback, "first_try_kept"
                    return outcome
                # On the last step the rewrite is the closing call after this loop.
                if repairs_done < 1 and (time.monotonic() - t0) <= self.total_timeout_s and model_calls.allows(1, 3.0):
                    repairs_done += 1
                    outcome.repairs, reason = repairs_done, "rewrite: failed the checks"
                    fallback, _ = self._finalize_with_problems(
                        res.text, ledger, question, lang, trusted_link, search_query, customer_figures(ctx), salvage=True
                    )
                    log.info("agent.repair", step=step + 1, problems=problems[:5])
                    messages.append({"role": "assistant", "content": res.text or ""})
                    prob_txt = "; ".join(problems[:5]) if problems else "verification failed"
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Your previous answer failed verification: {prob_txt}. "
                                "Fix this before answering: never compute arithmetic mentally (call `calculate` "
                                "with variables from earlier tool outputs for any derived number; `loan_emi_options` again for another loan amount), call `lookup_rate` "
                                "for deposit rates, and cite every number with the [T#] or [S#] that produced it. "
                                'The customer never saw that answer: write the whole answer as new (no "remains", "earlier estimate", "correction").'
                            ),
                        }
                    )
                    continue
                fb = _render_tool_fallback(ledger, lang, trusted_link, customer_figures(ctx))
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

            if emit:
                await emit({"type": "status", "stage": "calculating"})
            same_tenure([tc.arguments for tc in res.tool_calls if tc.name == "loan_emi_options" and isinstance(tc.arguments, dict)])
            reason = "after " + ", ".join(tc.name for tc in res.tool_calls)
            for tc, ev in zip(res.tool_calls, await _run_tools([(tc.name, tc.arguments) for tc in res.tool_calls], ctx, guard), strict=True):
                outcome.tool_trace.append(
                    {
                        "step": step + 1,
                        "tid": ev.tid,
                        "tool": ev.tool,
                        "deduped": ev.deduped,
                        "error": ev.error,
                    }
                )
                log.info("agent.tool", tool=tc.name, args=json.dumps(tc.arguments, ensure_ascii=False, default=str)[:300], got=ev.summary[:300], error=ev.error)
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
            final_res = await model_calls.call(
                self.llm,
                "agent",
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
                reason="its turns are used up: answer now",
            )
            outcome.llm_results.append(final_res)
            ans = self._finalize(final_res.text, ledger, question, lang, trusted_link, search_query, customer_figures(ctx))
            if ans is not None:
                outcome.answer = ans
                outcome.reason = "max_steps_synthesized"
                return outcome
        except Exception as exc:
            log.warning("agent.final_synthesis_failed", error=repr(exc))

        fb = fallback or _render_tool_fallback(ledger, lang, trusted_link, customer_figures(ctx))
        if fb:
            outcome.answer = fb
            outcome.reason = "first_try_kept" if fallback else "max_steps_tool_fallback"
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
        about: str = "",
        own: set[float] | None = None,
    ) -> Answer | None:
        ans, _ = self._finalize_with_problems(raw_text, ledger, question, lang, trusted_link, about, own, salvage=True)
        return ans

    def _finalize_with_problems(
        self,
        raw_text: str,
        ledger: EvidenceLedger,
        question: str,
        lang: Lang,
        trusted_link: Any,
        about: str = "",
        own: set[float] | None = None,
        salvage: bool = False,
    ) -> tuple[Answer | None, list[str]]:
        answer_text = raw_text.strip()
        followups: list[str] = []
        offer: dict[str, Any] = {}
        # Some models write the answer in prose and then again as JSON: the JSON is the one asked for.
        if (at := answer_text.find('{"answerable"')) > 0:
            answer_text = answer_text[at:]
        elif not answer_text.startswith("{") and (m_fu := _TRAILING_FOLLOWUPS.search(answer_text)):
            followups = [x[:120] for x in re.findall(r'"([^"]{4,160})"', m_fu.group(1))][:3]
            answer_text = answer_text[: m_fu.start()].strip()
        if m_json := (_JSON_OBJ_TAIL.search(answer_text) or _JSON_TAIL.search(answer_text)) if not answer_text.startswith("{") else None:
            # the end of a JSON answer that lost its head: `..."}],"followups":["..."]}`
            followups = followups or [x[:120] for x in re.findall(r'"([^"]{4,160})"', m_json.group(1))][:3]
            answer_text = answer_text[: m_json.start()].strip()
        # Prose with the rest of the JSON after it: `... 7.25% a year. {"next": {...}, "followups": [...]}`
        if not answer_text.startswith("{") and (tail := _OBJECT_TAIL.search(answer_text)):
            try:
                rest = parse_json(answer_text[tail.start() :])
                followups = followups or [str(f)[:120] for f in (rest.get("followups") or [])][:3]
                offer = _offer(rest.get("next"))
            except Exception:  # cut off half way: the answer before it still stands
                log.info("agent.tail_dropped")
            answer_text = answer_text[: tail.start()].strip()
        if answer_text.startswith("{") or "```" in answer_text:
            try:
                parsed = parse_json(answer_text)
                if parsed.get("answerable") is False:
                    return None, ["answer marked not answerable"]
                answer_text = str(parsed.get("answer") or "").strip()
                followups = [str(f)[:120] for f in (parsed.get("followups") or [])][:3]
                offer = _offer(parsed.get("next"))
            except Exception:
                pass
        log.info("agent.offer", offer=offer, followups=len(followups))
        answer_text, asked = _split_followups(answer_text)
        followups = followups or [q[:120] for q in asked][:3]
        answer_text = re.sub(r'"\s*[}\]][}\]\s]*$', "", answer_text)  # the tail of a JSON answer that lost its head
        if not answer_text:
            return None, ["empty answer text"]

        answer_text = few_citations(_normalize_agent_citations(answer_text), ledger.sources_text_map())
        answer_text = _attribute(_cite_sentences(answer_text, ledger), ledger, question, own)
        tool_nums = ledger.tool_numbers_map()
        # "AU publishes no rate for this [T1]", where T1 found nothing: a statement about what is missing needs no id.
        answer_text = CITE_T.sub(lambda m: m.group(0) if m.group(1) in tool_nums else "", answer_text)
        cite = not _asks_for_detail(answer_text, ledger)

        def check(text: str, whole: bool = True) -> Any:
            return verify_answer(
                text,
                extra_texts=[],
                sources=ledger.sources_text_map(),
                neighbours=ledger.neighbours,
                question=question,
                trusted_link=trusted_link,
                context=ledger.context_map(),
                lang=getattr(self, "reply_in", "") or lang.value,
                about=about,
                tool_numbers=tool_nums,
                trusted_numbers=(own or set()) | {a * p / 100 for a in own or () if a >= 1000 for p in number_values(text)[0] if 0 < p <= 100},
                require_citation=cite and whole,
            )

        vres = check(answer_text)
        trace.note("verify", ok=vres.ok, problems=list(vres.problems), answer=answer_text, codes=sorted({reason_code(p) for p in vres.problems}))
        if not vres.ok:
            log.info("agent.verify_failed", problems=vres.problems[:5], answer=answer_text[:400])
            kept = _without_failing_lines(answer_text, check) if salvage else None
            if kept is None:
                return None, list(vres.problems)
            log.info("agent.lines_dropped", before=len(answer_text), after=len(kept))
            answer_text = kept

        # Collect cited [S#] ids plus rate citations backing any cited [T#] tool outputs.
        answer_text = _CITE_RUN.sub(lambda m: "".join(re.findall(r"\[[ST]\d+\]", m.group(0))[:3]), answer_text)  # three sources a sentence is plenty
        cited_sids = list(CITE_S.findall(answer_text))
        for tid in CITE_T.findall(answer_text):
            ev = ledger.tools.get(tid)
            if ev:
                cited_sids.extend(_backing(ev))
        citations, order = ledger.build_citations(list(dict.fromkeys(cited_sids)))

        # Replace [S#] with clickable [n] citation numbers; map [T#] to its backing rate source citation(s) if any.
        def _replace(m: re.Match[str]) -> str:
            tok = m.group(1)
            if tok.startswith("S") and tok in order:
                return f"[{order[tok]}]"
            if tok.startswith("T") and (ev := ledger.tools.get(tok)) and ev.source_ids:
                nums = [order[sid] for sid in _backing(ev) if sid in order]
                if nums:
                    return "".join(f"[{n}]" for n in dict.fromkeys(nums))
            return ""

        clean_text = CITE_ANY.sub(_replace, answer_text)
        clean_text = _sanitize_markdown(clean_text)
        clean_text = _PAISE.sub(lambda m: ro.inr(float(m.group(1).replace(",", "") + m.group(2))), clean_text)
        clean_text = re.sub(r"\s+([.,;:])", r"\1", clean_text)
        clean_text = _MARKS.sub(lambda m: "".join(list(dict.fromkeys(re.findall(r"\[\d+\]", m.group(0))))[:3]), clean_text)
        clean_text = re.sub(r"[ \t]{2,}", " ", clean_text).strip()

        return (
            Answer(
                status=AnswerStatus.ANSWERED,
                intent=Intent.INFORMATION,
                lang=lang,
                text=clean_text,
                citations=citations,
                cards=_one_card(ledger.cards(), clean_text),
                followups=followups,
                offer=offer,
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
