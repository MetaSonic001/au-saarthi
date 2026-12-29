"""Agent tool layer: deposit rates, site search, the calculators, and the all-product tools (agent/bank_tools.py)."""

from __future__ import annotations

import ast
import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from saarthi.agent import bank_tools, catalog
from saarthi.agent.guard import ToolGuard
from saarthi.agent.ledger import EvidenceLedger, ToolEvidence
from saarthi.calculators.deposits import fd_by_year
from saarthi.calculators.registry import TOOL_REGISTRY, export_tool_schemas, run_tool
from saarthi.conversion import journeys as jr
from saarthi.domain import Card, source_kind
from saarthi.rag import rate_tables as rtab
from saarthi.rag import savings_overview as so
from saarthi.rag.intent import INCOME_AS_LOAN, is_income
from saarthi.rag.retriever import Retriever
from saarthi.rag.tenure import special_row
from saarthi.rag.verify import _normalize_digits, calc_result_numbers, number_values

# Deposit calculators whose rate arguments must match AU's published tables (via `lookup_rate`),
# the user's question, or a cited source sentence in the ledger.
_DEPOSIT_RATE_GATED_TOOLS = frozenset(
    {
        "calc_fd",
        "calc_fd_payout",
        "calc_rd",
        "rd_monthly_for_goal",
        "compare_fd_vs_rd",
        "plan_goal",
        "calc_fd_ladder",
        "calc_premature_withdrawal",
        "calc_maturity_date",
        "calc_effective_yield",
        "calc_real_return",
    }
)
_DEPOSIT_RATE_FIELDS = (
    "rate_pct",
    "quarterly_rate_pct",
    "monthly_rate_pct",
    "fd_rate_pct",
    "rd_rate_pct",
    "booked_rate_pct",
    "card_rate_for_elapsed_pct",
    "annual_rate_pct",
    "nominal_rate_pct",
    "single_fd_rate_pct",
)
_EXPLICIT_DAYS_RE = re.compile(r"\b\d+\s*(?:days?|din|दिन)\b", re.I)
_LOAN_RATE_GATED_TOOLS = frozenset({"calc_emi", "calc_loan_eligibility", "calc_loan_prepayment"})
_LOAN_RATE_FIELDS = ("annual_rate_pct", "rate_pct")
_TRACEABLE_CONSTANTS: frozenset[float] = frozenset({0, 1, 2, 3, 4, 6, 7, 10, 12, 30, 31, 52, 100, 360, 365, 366, 1000, 100000, 10000000})
_RATE_PCT_WORD = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per\s*cent|pct)\b", re.I)


class LookupRateInput(BaseModel):
    """Strict input schema for discovering AU's live published interest rate from indexed tables."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    product: Literal["fd", "rd", "savings"] = Field(..., description="Deposit product: fd, rd, or savings.")
    tenure_months: float | None = Field(
        default=None,
        gt=0,
        le=120,
        description="Tenure in months (for FD/RD). ALWAYS use this for years/months (e.g. 1 year=12, 2 years=24, 3 years=36, 5 years=60) so band edges match AU's tables.",
    )
    tenure_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description="Exact tenure in days ONLY when the customer explicitly gives a day count (e.g. 45 days, 180 days). Never multiply years by 365.25.",
    )
    category: Literal["regular", "senior"] = Field(default="regular", description="Customer category (senior = resident 60+).")
    amount: float | None = Field(default=None, ge=0, le=1e11, description="Deposit/balance amount in INR.")
    payout: Literal["cumulative", "monthly", "quarterly"] = Field(default="cumulative", description="Payout mode for FD.")


class SearchAuInput(BaseModel):
    """Strict input schema for retrieving grounded sentences from AU's indexed website pages."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=2, max_length=240, description="Focused English search query for AU website content.")
    k: int = Field(default=4, ge=1, le=8, description="Number of chunks to retrieve (1 to 8).")


_EXTRA_INPUT_MODELS: dict[str, type[BaseModel]] = {
    "lookup_rate": LookupRateInput,
    "search_au": SearchAuInput,
}


def build_input_models() -> dict[str, type[BaseModel]]:
    models: dict[str, type[BaseModel]] = dict(_EXTRA_INPUT_MODELS)
    for name, spec in TOOL_REGISTRY.items():
        models[name] = spec.input_model
    models.update({name: model for name, (model, _) in bank_tools.INPUTS.items()})
    return models


def build_tool_guard(names: list[str] | None = None) -> ToolGuard:
    models = build_input_models()
    return ToolGuard({k: v for k, v in models.items() if names is None or k in names})


def agent_tool_schemas(names: list[str] | None = None) -> list[dict[str, Any]]:
    """OpenAI-format tool schemas: every tool, or only the named ones in that order (agent/router.py)."""
    extra = [
        {
            "type": "function",
            "function": {
                "name": "lookup_rate",
                "description": (
                    "Look up AU Small Finance Bank's official published interest rate, tenure band, compounding, "
                    "effective date, and citation from AU's indexed rate tables. For a question about the rate itself: "
                    "calc_fd and calc_rd find the rate on their own."
                ),
                "parameters": LookupRateInput.model_json_schema(),
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_au",
                "description": (
                    "Search AU Small Finance Bank's indexed public website pages and PDFs for fees, rules, "
                    "eligibility, penalties, TDS, or loan interest-rate ranges."
                ),
                "parameters": SearchAuInput.model_json_schema(),
            },
        },
    ]
    every = {t["function"]["name"]: t for t in [*extra, *export_tool_schemas(), *bank_tools.schemas().values()]}
    return list(every.values()) if names is None else [every[n] for n in names if n in every]


@dataclass
class ToolContext:
    reader: jr.PageReader
    retriever: Retriever
    cfg: dict[str, Any]
    ledger: EvidenceLedger
    question: str = ""
    lang: str = "en"
    customer_text: str = ""  # everything the customer wrote that a planning figure may come from
    told: str = ""  # this chat's earlier answers: every figure in them was checked before it was shown
    customer: dict[str, Any] = field(default_factory=dict)  # facts kept about the person asked about (agent/people.py)
    extra_urls: list[str] = field(default_factory=list)
    plan: list[dict[str, Any]] = field(default_factory=list)  # the calculation behind the last answer
    seen_calls: dict[str, ToolEvidence] = field(default_factory=dict)
    per_call_timeout_s: float = 5.0
    term_given: bool = True  # False: the customer has not said how long the money can stay


async def _best_term(name: str, args: dict[str, Any], ctx: ToolContext) -> tuple[dict[str, Any], str]:
    """The customer gave no time and the model picked a term AU pays less for: work out AU's best-paying term instead, and
    say so. Done once, so a second call with a term the money really needs goes through."""
    product = {"calc_fd": "fd", "calc_fd_payout": "fd", "calc_rd": "rd"}.get(name)
    if ctx.term_given or not product or not isinstance(args.get("months"), (int, float)):
        return args, ""
    if not any(ctx.ledger.tools[t].tool == "lookup_rate" for t in ctx.ledger.tool_order):
        await _run_lookup_rate({"product": product, "category": args.get("category") or "regular", "tenure_months": args["months"]}, ctx)
    for tid in reversed(ctx.ledger.tool_order):
        ev = ctx.ledger.tools[tid]
        top = (ev.data or {}).get("highest_band")
        if ev.tool == "lookup_rate" and not ev.error and top and ev.data.get("product") == product:
            lo, hi = top["months"]
            if lo - 1e-6 <= args["months"] <= hi + 1e-6:
                return args, ""
            ctx.term_given = True
            fld = "quarterly_rate_pct" if name == "calc_fd_payout" else "rate_pct"
            return (
                {**args, "months": round(hi), fld: top["rate_pct"], "tenure_band": top["tenure"]},
                f"The customer gave no time, so this is for {round(hi)} months, where AU pays most, not {args['months']:g}. "
                f"Call again with {args['months']:g} only if they named that time or need it. ",
            )
    return args, ""


def _question_rates(question: str) -> set[float]:
    if not question:
        return set()
    q_pct, _, _ = number_values(question)
    norm = _normalize_digits(question)
    for m in _RATE_PCT_WORD.finditer(norm):
        try:
            q_pct.add(float(m.group(1)))
        except ValueError:
            pass
    return q_pct


def _iter_source_texts(ledger: EvidenceLedger, *, articles: bool = True) -> list[str]:
    texts = [str(v["text"]) for v in ledger.sid_map.values() if v.get("text") and (articles or source_kind(v["chunk"].url) != "blog")]
    for item in ledger.sources:
        if isinstance(item, dict):
            if isinstance(item.get("text"), str):
                texts.append(item["text"])
            for s in item.get("sentences") or []:
                if isinstance(s, dict) and isinstance(s.get("text"), str):
                    texts.append(s["text"])
    return texts


def _lookup_rate_values(ledger: EvidenceLedger) -> set[float]:
    rates: set[float] = set()
    for tid in ledger.tool_order:
        ev = ledger.tools[tid]
        if ev.tool != "lookup_rate" or ev.error:
            continue
        d = ev.data or {}
        for k in ("rate_pct", "annualized_yield_pct"):
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                rates.add(float(v))
        for r in d.get("table_rows") or []:
            if isinstance(r, dict) and isinstance(r.get("rate"), (int, float)) and not isinstance(r.get("rate"), bool):
                rates.add(float(r["rate"]))
        for s in d.get("slabs") or []:
            if isinstance(s, dict) and isinstance(s.get("rate_pct"), (int, float)) and not isinstance(s.get("rate_pct"), bool):
                rates.add(float(s["rate_pct"]))
    return rates


def _search_au_rates(ledger: EvidenceLedger) -> set[float]:
    rates: set[float] = set()
    for tid in ledger.tool_order:
        ev = ledger.tools[tid]
        if ev.tool != "search_au" or ev.error:
            continue
        pct, _, _ = number_values(ev.summary)
        rates.update(pct)
        for hit in (ev.data or {}).get("hits") or []:
            if isinstance(hit, dict) and isinstance(hit.get("text"), str):
                hp, _, _ = number_values(hit["text"])
                rates.update(hp)
    return rates


def _source_rates(ledger: EvidenceLedger, *, articles: bool = True) -> set[float]:
    """Rates in the pages found. `articles=False`: without AU's blog, whose rates are worked examples and old news."""
    rates: set[float] = set()
    for text in _iter_source_texts(ledger, articles=articles):
        pct, _, _ = number_values(text)
        rates.update(pct)
    return rates


def _rate_matches(val: float, allowed: set[float], tol: float = 0.005) -> bool:
    return any(abs(val - a) < tol for a in allowed)


def _published_for(name: str, args: dict[str, Any], ledger: EvidenceLedger, variant: str = "retail") -> dict[str, Any] | None:
    """The row AU publishes for the tenure and customer a maturity is worked out for, from the tables already looked up."""
    product = {"calc_fd": "fd", "calc_rd": "rd", "rd_monthly_for_goal": "rd", "calc_fd_payout": "fd"}.get(name)
    months = args.get("months")
    if not product or not isinstance(months, (int, float)):
        return None
    for tid in reversed(ledger.tool_order):
        ev = ledger.tools[tid]
        d = ev.data or {}
        if (
            ev.tool == "lookup_rate"
            and not ev.error
            and (d.get("product"), d.get("category"), d.get("variant")) == (product, args.get("category") or "regular", variant)
        ):
            return next((r for r in d["table_rows"] if r["months"][0] - 1e-6 <= months <= r["months"][1] + 1e-6), None)
    return None


def _check_rate_gate(name: str, args: dict[str, Any], ctx: ToolContext) -> tuple[str, float, str] | None:
    """Return `(field_name, offending_rate, error_message)` if a rate argument lacks provenance, else None."""
    if name in _DEPOSIT_RATE_GATED_TOOLS:
        allowed = _lookup_rate_values(ctx.ledger) | _source_rates(ctx.ledger, articles=False)
        if name != "calc_fd_payout":  # what an FD pays out every month is asked of AU's own rate
            allowed |= _question_rates(ctx.question)
        to_check: list[tuple[str, float]] = []
        for fld in _DEPOSIT_RATE_FIELDS:
            v = args.get(fld)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                to_check.append((fld, float(v)))
        for idx, v in enumerate(args.get("rung_rates_pct") or []):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                to_check.append((f"rung_rates_pct[{idx}]", float(v)))
        for fld, val in to_check:
            if not _rate_matches(val, allowed):
                return (
                    fld,
                    val,
                    f"rate {val:g}% is not from AU's published table; call lookup_rate first (product, tenure, category)",
                )
        for fld, variant in (("rate_pct", "retail"), ("quarterly_rate_pct", "retail"), ("monthly_rate_pct", "monthly")):
            used = args.get(fld)
            row = _published_for(name, args, ctx.ledger, variant)
            if row and isinstance(used, (int, float)) and not _rate_matches(used, {row["rate"]} | _question_rates(ctx.question)):
                return (
                    fld,
                    float(used),
                    f"AU's rate for {args['months']:g} months ({row['tenure']}) is {row['rate']:g}%, not {used:g}%; "
                    "call again with it, or with a number of months that earns the rate you meant",
                )
        return None

    if name in _LOAN_RATE_GATED_TOOLS:
        earlier = {float(v) for p in ctx.plan for k, v in p.get("inputs", {}).items() if k in _LOAN_RATE_FIELDS and isinstance(v, (int, float))}
        allowed = (
            _question_rates(f"{ctx.customer_text}\n{ctx.question}") | _search_au_rates(ctx.ledger) | _source_rates(ctx.ledger) | earlier
        )  # checked when it was first used
        to_check = []
        for fld in _LOAN_RATE_FIELDS:
            v = args.get(fld)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                to_check.append((fld, float(v)))
        for idx, v in enumerate(args.get("sensitivity_rates_pct") or []):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                to_check.append((f"sensitivity_rates_pct[{idx}]", float(v)))
        for fld, val in to_check:
            if not _rate_matches(val, allowed):
                return (
                    fld,
                    val,
                    f"rate {val:g}% is not from the user's question or AU's published pages; call search_au first or ask the user for the rate",
                )
        return None

    return None


def _expression_literals(expr: str) -> list[float]:
    """Extract numeric literals from a Python expression via AST (ignores variable names)."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return []
    out: list[float] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            out.append(float(node.value))
    return out


def _traceable_number_pool(ctx: ToolContext) -> set[float]:
    pool: set[float] = set(_TRACEABLE_CONSTANTS)
    for nums in ctx.ledger.tool_numbers_map().values():
        pool.update(nums)
    for text in _iter_source_texts(ctx.ledger):
        sp, si, spl = number_values(text)
        pool.update(sp)
        pool.update(si)
        pool.update(spl)
    if ctx.question:
        qp, qi, qpl = number_values(ctx.question)
        pool.update(qp)
        pool.update(qi)
        pool.update(qpl)
    return pool.union(bank_tools._known_numbers(ctx), *number_values(ctx.told))  # and what was said earlier in the chat, by them or to them


def _is_traceable_value(val: float, pool: set[float]) -> bool:
    if val in pool:
        return True
    tol = 0.005 if (abs(val) < 100 and val != int(val)) else 0.011
    return any(abs(val - t) <= tol for t in pool)


def _check_calculate_traceability(args: dict[str, Any], ctx: ToolContext) -> tuple[str, float, str] | None:
    """Ensure every literal in `calculate.expression` and every `calculate.variables` value is traceable."""
    pool = _traceable_number_pool(ctx)
    expr = str(args.get("expression") or "")
    for lit in _expression_literals(expr):
        if not _is_traceable_value(abs(lit), pool) and not _is_traceable_value(lit, pool):
            return (
                "expression",
                lit,
                f"number {lit:g} in calculate expression is not traceable to a prior tool output, source sentence, or the user's question",
            )
    variables = args.get("variables") or {}
    if isinstance(variables, dict):
        for k, v in variables.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fv = float(v)
                if not _is_traceable_value(fv, pool):
                    return (
                        f"variables.{k}",
                        fv,
                        f"number {fv:g} in calculate variable '{k}' is not traceable to a prior tool output, source sentence, or the user's question",
                    )
    return None


def _savings_slab_for(slabs: list[rtab.SavingsSlab], amount: float) -> rtab.SavingsSlab:
    for s in slabs:
        hi_ok = s.hi is None or amount < s.hi
        if amount >= s.lo and hi_ok:
            return s
    return slabs[-1]


_TERM_HEAD = {
    "en": ("Tenure", "Regular", "Senior citizen"),
    "hi": ("अवधि", "सामान्य", "वरिष्ठ नागरिक"),
    "hinglish": ("Tenure", "Regular", "Senior citizen"),
}


def _best_by_term(tables: list[rtab.RateTable], product: str, ctx: ToolContext) -> tuple[Card | None, list[dict[str, Any]]]:
    """The highest published rate for a short (up to a year), medium (up to three) and long deposit."""
    regular, senior = (rtab.pick(tables, product, who) for who in ("regular", "senior"))
    out: list[dict[str, Any]] = []
    for lo, hi in ((0, 12), (12, 36), (36, 1e9)):
        rows = [r for r in (regular.rows if regular else []) if lo < r.band[1] <= hi]
        if not rows or not regular:
            continue
        best = max(rows, key=lambda r: r.rate)
        also = senior.at(best.band[1]) if senior else None
        sid = ctx.ledger.add_source(best.sentence, best.chunk, effective=regular.effective)
        out.append({"tenure": best.tenure, "regular": best.rate, "senior": also.rate if also else None, "source_id": sid})
    if len(out) < 2:
        return None, out
    cells = [[b["tenure"], f"{b['regular']:.2f}%", f"{b['senior']:.2f}%" if b["senior"] else "—"] for b in out]
    return Card(type="table", title=f"{product.upper()} rates (p.a.)", data={"columns": list(_TERM_HEAD.get(ctx.lang, _TERM_HEAD["en"])), "rows": cells}), out


async def _bulk_rate(args: dict[str, Any], amount: float, ctx: ToolContext) -> ToolEvidence:
    """A deposit of ₹3 crore or more has its own published rates, by amount and tenure."""
    from saarthi.rag import rate_overview as ro

    bulk = await ro.bulk_rates(ctx.reader, ctx.cfg, amount)
    if bulk is None:
        return ctx.ledger.add_tool("lookup_rate", args, "AU's bulk deposit rate for this amount was not found on its pages.", error="rate_not_found")
    months = args.get("tenure_months") or (args["tenure_days"] / 30.4375 if args.get("tenure_days") else None)
    row = bulk.at(float(months)) if months else bulk.best
    if row is None:
        return ctx.ledger.add_tool("lookup_rate", args, "AU's bulk deposit table has no rate for this tenure.", error="tenure_not_covered")
    rate = row["rates"][bulk.slab]
    hit = bulk.sentences.get(row["sentence_id"])
    ids = [ctx.ledger.add_source(*hit, effective=bulk.table.effective)] if hit else []
    data = {
        "product": "fd",
        "variant": "bulk",
        "for": "non-financial depositors; financial institutions have a separate table",
        "amount_slab": bulk.label,
        "tenure_band": row["tenure"],
        "rate_pct": rate,
        "highest_for_this_amount": months is None,
        "effective": bulk.table.effective,
        "url": bulk.table.url,
        "source_ids": ids,
        "table_rows": [{"tenure": r["tenure"], "rate": r["rates"][bulk.slab]} for r in bulk.rows],
    }
    summary = f"AU bulk FD rate for {bulk.label}, {row['tenure']}: {rate:.2f}% p.a. (retail rates do not apply from ₹3 crore)."
    return ctx.ledger.add_tool("lookup_rate", args, summary, data=data, verified_numbers={float(rate)}, source_ids=ids)


def _next_band(rows: Any, row: Any, asked: float) -> Any:
    """The band that starts within days of the tenure asked for and pays clearly more; None when there is none."""
    if not asked or row.band[1] - asked > 0.5:
        return None
    after = [r for r in rows if row.band[1] - 0.01 <= r.band[0] <= asked + 0.5 and r is not row]
    best = min(after, key=lambda r: r.band[0], default=None)
    return best if best is not None and best.rate >= row.rate + 0.25 else None


async def _run_lookup_rate(args: dict[str, Any], ctx: ToolContext) -> ToolEvidence:
    product: str = args["product"]
    category: str = args.get("category") or "regular"
    tenure_months: float | None = args.get("tenure_months")
    tenure_days: int | None = args.get("tenure_days")
    amount: float | None = args.get("amount")
    payout: str = args.get("payout") or "cumulative"

    if product == "savings":
        slabs, chunks = await so.discover_slabs_for(ctx.reader, ctx.cfg, ctx.extra_urls)
        if not slabs:
            return ctx.ledger.add_tool(
                "lookup_rate",
                args,
                "No published savings interest rate slab table was found in the indexed AU pages.",
                error="rate_not_found",
            )
        bal = float(amount) if amount is not None else 100_000.0
        matched = _savings_slab_for(slabs, bal)
        source_ids: list[str] = []
        vnums: set[float] = set()
        for s in slabs:
            vnums.add(float(s.rate))
            sc = so._find_sentence_chunk(chunks, s.sentence_id)
            if sc:
                source_ids.append(ctx.ledger.add_source(sc[0], sc[1], effective=s.effective))
        data: dict[str, Any] = {
            "product": "savings",
            "category": category,
            "matched_slab": matched.label,
            "rate_pct": matched.rate,
            "rate_text": matched.rate_text,
            "rule": matched.rule,
            "effective": matched.effective,
            "url": matched.url,
            "slabs": [{"label": s.label, "lo": s.lo, "hi": s.hi, "rate_pct": s.rate, "rule": s.rule} for s in slabs],
            "source_ids": list(dict.fromkeys(source_ids)),
        }
        summary = f"AU Savings rate for ₹{bal:,.0f}: {matched.rate:.2f}% p.a. ({matched.label}; {matched.rule}) effective {matched.effective or 'current'}."
        return ctx.ledger.add_tool(
            "lookup_rate",
            args,
            summary,
            data=data,
            verified_numbers=vnums,
            source_ids=source_ids,
        )

    if product == "fd" and (code := _currency_in(ctx.question)) and not re.search(r"\bNR[EO]\b|₹|\brupees?\b", ctx.question, re.I):
        return await _fcnr_looked_up(args, code, float(tenure_months or (tenure_days or 365) / 30.4375), ctx)

    # FD / RD rate table lookup
    if amount is not None and amount >= rtab.RETAIL_FD_MAX_EXCLUSIVE and product == "fd":
        return await _bulk_rate(args, float(amount), ctx)

    variant = payout if (product == "fd" and payout in ("monthly", "quarterly")) else "retail"
    tables = await rtab.tables_for(ctx.reader, ctx.cfg, product, ctx.extra_urls)
    table = rtab.pick(tables, product, category, variant)
    if table is None and variant != "retail":
        table = rtab.pick(tables, product, category, "retail")
    if table is None:
        return ctx.ledger.add_tool(
            "lookup_rate",
            args,
            f"No published {category} {product.upper()} rate table was found in the indexed AU pages.",
            error="rate_not_found",
        )

    # Whole-year snap: if the LLM converted e.g. "3 years" / "3 साल" to 1096 days (3 × 365.25) instead of 36 months,
    # snap back to exact months so it never drifts into the "36 months 1 day to 45 months" band.
    if tenure_days is not None and tenure_months is None and not _EXPLICIT_DAYS_RE.search(ctx.question or ""):
        approx_years = round(tenure_days / 365.25)
        if 1 <= approx_years <= 10 and abs(tenure_days - approx_years * 365.25) <= 2.0:
            tenure_months = float(approx_years * 12)
            tenure_days = None

    row: jr.RateRow | None = None
    if tenure_days is not None:
        row = table.at_days(int(tenure_days))
    elif tenure_months is not None:
        row = table.at(float(tenure_months))
    else:
        row = table.highest

    if row is None:
        return ctx.ledger.add_tool(
            "lookup_rate",
            args,
            f"No published {category} {product.upper()} rate band covers tenure "
            f"{f'{tenure_days} days' if tenure_days is not None else f'{tenure_months} months'}.",
            error="tenure_not_covered",
        )

    sid = ctx.ledger.add_source(row.sentence, row.chunk, effective=table.effective)
    comp = table.compounding(row) or 4
    yld = table.yields.get(row.sentence.id)
    vnums = {float(row.rate)}
    if tenure_months is not None:
        vnums.add(float(tenure_months))
    if tenure_days is not None:
        vnums.add(float(tenure_days))
    if yld is not None:
        vnums.add(float(yld))
    for tok in f"{row.tenure} {table.effective or ''}".replace(",", "").split():  # the date the rate applies from, too
        try:
            vnums.add(float(tok))
        except ValueError:
            pass
    data = {
        "product": product,
        "category": category,
        "variant": table.variant,
        "tenure_band": row.tenure,
        "rate_pct": row.rate,
        "rate_text": row.rate_text,
        "annualized_yield_pct": yld,
        "compounding": comp,
        "effective": table.effective,
        "url": table.url,
        "source_id": sid,
        "source_ids": [sid],
        "table_rows": [{"tenure": r.tenure, "rate": r.rate, "months": list(r.band)} for r in table.rows],
    }
    asked = float(tenure_months) if tenure_months is not None else (tenure_days or 0) / 30.4375
    if better := _next_band(table.rows, row, asked):  # 6 months earns 5.25%, 6 months and 1 day 6.35%
        data["next_band"] = {
            "tenure": better.tenure,
            "rate_pct": better.rate,
            "source_id": ctx.ledger.add_source(better.sentence, better.chunk, effective=table.effective),
        }
        data["source_ids"].append(data["next_band"]["source_id"])
        vnums.add(float(better.rate))
    other = None
    if category == "regular" and (seniors := rtab.pick(tables, product, "senior", table.variant)):  # else the model fills it in by itself
        other = next((r for r in seniors.rows if r.band == row.band), None)
    if other:
        data["senior"] = {"rate_pct": other.rate, "source_id": ctx.ledger.add_source(other.sentence, other.chunk, effective=table.effective)}
        data["source_ids"].append(data["senior"]["source_id"])
        vnums.add(float(other.rate))
    top = max(table.rows, key=lambda r: r.rate)
    if top.rate > row.rate:  # so that a customer who gave no time hears AU's best rate, not a term nobody asked for
        data["highest_band"] = {
            "tenure": top.tenure,
            "rate_pct": top.rate,
            "months": list(top.band),
            "source_id": ctx.ledger.add_source(top.sentence, top.chunk, effective=table.effective),
        }
        data["source_ids"].append(data["highest_band"]["source_id"])
        vnums.add(float(top.rate))
    card = None
    if tenure_months is None and tenure_days is None and amount is None:  # "what FDs do you have?": the range, not one row
        card, data["best_by_term"] = _best_by_term(tables, product, ctx)
        for best in data["best_by_term"]:
            vnums |= {best["regular"], best["senior"] or best["regular"]}
            data["source_ids"].append(best["source_id"])
    summary = (
        f"AU {category} {product.upper()} rate for {row.tenure}: {row.rate:.2f}% p.a. (compounding={comp}, effective={table.effective or 'current'}) [{sid}]."
    )
    if other:
        summary += f" Senior citizens (resident, 60 or older) get {other.rate:.2f}% for the same time [{data['senior']['source_id']}]."
    if product == "fd" and category == "regular" and re.search(r"\bNRE\b", f"{table.title} {table.section} {row.sentence.text}"):
        summary += " AU's table for this rate covers resident, NRE and NRO deposits alike; an NRE deposit runs for 12 months or more."
    return ctx.ledger.add_tool(
        "lookup_rate",
        args,
        summary,
        data=data,
        verified_numbers=vnums,
        source_ids=data["source_ids"],
        card=card,
    )


async def _run_search_au(args: dict[str, Any], ctx: ToolContext) -> ToolEvidence:
    query = re.sub(r"\bsite:\S+\s*", "", str(args["query"])).strip() or str(args["query"])
    k = int(args.get("k") or 4)
    chunks = await ctx.retriever.search([query], query, k=k)
    hits: list[dict[str, Any]] = []
    source_ids: list[str] = []
    words = bank_tools.stems(query)
    for rc in chunks:
        c = rc.chunk
        # the sentences that carry the query's words, not whichever come first in the passage
        ranked = bank_tools.rank_sentences(bank_tools.current_sentences([c]), words)[:6]
        for _, s, _c in sorted(ranked, key=lambda x: x[1].id):
            if special_row(c, s.text, f"{ctx.question} {ctx.customer_text}"):
                continue
            sid = ctx.ledger.add_source(s, c)
            source_ids.append(sid)
            hits.append({"id": sid, "title": c.title, "url": c.url, "text": s.text[:320]})
    if not hits:
        return ctx.ledger.add_tool("search_au", args, "No matching AU pages found.", data={"hits": []})
    summary = f"Found {len(hits)} cited sentences from AU pages."
    return ctx.ledger.add_tool("search_au", args, summary, data={"hits": hits}, source_ids=source_ids)


def _row_used(looked: ToolEvidence, args: dict[str, Any]) -> list[str]:
    """The one row of a looked-up table whose rate a deposit was worked out with, not the bands beside it."""
    d = looked.data
    if d.get("category") != (args.get("category") or "regular"):
        return []
    rows = [(d.get("rate_pct"), d.get("source_id")), *((b.get("rate_pct"), b.get("source_id")) for b in (d.get("next_band"), d.get("highest_band")) if b)]
    return next(([str(sid)] for rate, sid in rows if sid and rate == args.get("rate_pct")), [])


async def _published_rate(name: str, args: dict[str, Any], ctx: ToolContext) -> tuple[dict[str, Any], ToolEvidence | None]:
    """AU's own rate for a deposit whose rate the model left out: one call then does the lookup and the sum. Returns the
    completed arguments, or the lookup that found none."""
    row = _published_for(name, args, ctx.ledger)
    if row is None or args.get("days"):
        tenure = {"tenure_days": args["days"]} if args.get("days") else {"tenure_months": args.get("months")}
        looked = await _run_lookup_rate({"product": "fd" if name == "calc_fd" else "rd", "category": args.get("category") or "regular", **tenure}, ctx)
        if looked.error:
            return args, looked
        found = {"rate": looked.data["rate_pct"], "tenure": looked.data["tenure_band"], "compounding": looked.data["compounding"]}
    else:
        table = next(
            t for i in reversed(ctx.ledger.tool_order) if (t := ctx.ledger.tools[i]).tool == "lookup_rate" and row in (t.data or {}).get("table_rows", [])
        )
        found = {**row, "compounding": table.data["compounding"]}
    return {**args, "rate_pct": found["rate"], "tenure_band": found["tenure"], "compounding": found["compounding"]}, None


async def _at_customers_rate(name: str, args: dict[str, Any], ctx: ToolContext) -> tuple[float, ToolEvidence] | None:
    """A rate that only the customer named is a claim, never AU's rate: AU's own rate, and the same sum at it."""
    said = args.get("rate_pct")
    if name not in ("calc_fd", "calc_rd") or said is None or args.get("nri") or not _rate_matches(said, _question_rates(ctx.question)):
        return None
    if _rate_matches(said, _lookup_rate_values(ctx.ledger)):
        return None
    own = {k: v for k, v in args.items() if k not in ("rate_pct", "tenure_band", "compounding")}
    filled, failed = await _published_rate(name, own, ctx)
    if failed is not None or _rate_matches(said, {filled["rate_pct"]}):
        return None
    return filled["rate_pct"], await _run_calc_tool(name, own, ctx)


async def _payout_rate(args: dict[str, Any], ctx: ToolContext) -> tuple[dict[str, Any], ToolEvidence | None]:
    """AU's rates for an FD that pays its interest out, both the full one and the one printed for monthly payouts."""
    found, failed = await _published_rate("calc_fd", {k: args[k] for k in ("months", "category") if k in args}, ctx)
    if failed is not None:
        return args, failed
    if (args.get("payout") or "monthly") == "monthly":
        await _run_lookup_rate({"product": "fd", "category": args.get("category") or "regular", "tenure_months": args["months"], "payout": "monthly"}, ctx)
    return {**args, "quarterly_rate_pct": found["rate_pct"], "tenure_band": found["tenure_band"]}, None


async def _early_closure_rates(args: dict[str, Any], ctx: ToolContext) -> tuple[dict[str, Any], ToolEvidence | None]:
    """AU's rates for the tenure an FD was booked for and for the time it was held."""
    out = dict(args)
    for fld, kind in (("booked_rate_pct", "original"), ("card_rate_for_elapsed_pct", "elapsed")):
        if out.get(fld) is not None:
            continue
        days, months = args.get(f"{kind}_days"), args.get(f"{kind}_months")
        if not days and not months:
            continue  # the calculator says what is missing
        tenure = {"tenure_days": days} if days else {"tenure_months": months}
        looked = await _run_lookup_rate({"product": "fd", "category": args.get("category") or "regular", **tenure}, ctx)
        if looked.error:
            return args, looked
        out[fld] = looked.data["rate_pct"]
    return out, None


_CURRENCY = {
    "AUD": r"\bAUD\b|australian dollars?",
    "CAD": r"\bCAD\b|canadian dollars?",
    "SGD": r"\bSGD\b|singapore dollars?",
    "USD": r"\bUSD\b|\$|\bdollars?\b|डॉलर",
    "GBP": r"\bGBP\b|£|\bpounds?\b|पाउंड",
    "EUR": r"\bEUR\b|€|\beuros?\b|यूरो",
    "JPY": r"\bJPY\b|¥|\byen\b",
}


def _currency_in(text: str) -> str:
    return next((code for code, pat in _CURRENCY.items() if re.search(pat, text, re.I)), "")


def _currency(ctx: ToolContext, amount: float) -> str:
    """The foreign currency an amount was given in, "" for rupees. Their latest message that has the amount decides."""
    for line in reversed([*ctx.customer_text.split("\n"), ctx.question]):
        _, inr, plain = number_values(line)
        if amount in inr | plain:
            return _currency_in(line)
    return ""


async def _fcnr_rate(ctx: ToolContext, code: str, months: float, amount: float = 0) -> tuple[float, str, str] | None:
    """AU's rate for a deposit in this currency and time: (rate, its row of the table, source id)."""
    fcnr = catalog.get("fcnr")
    for path in fcnr.urls if fcnr else ():
        for chunk in await ctx.reader.chunks(catalog.BASE + path):
            columns: list[int] = []
            for s in chunk.sentences:
                cells = [c.strip() for c in s.text.strip(" |").split("|")]
                named = [i for i, c in enumerate(cells) if re.search(rf"\b{code}\b", c)]
                if named:  # the heading row; a currency may have a second column for large amounts
                    limits = {i: min(number_values(re.sub(rf"\b{code}\b", " ", cells[i]))[2], default=0) for i in named}
                    columns = [i for i in named if ">" in cells[i] and 0 < limits[i] <= amount] or named
                    continue
                years = [int(y) for y in re.findall(r"(\d+)\s*(?:yrs?|years?)\b", cells[0], re.I)]
                if not columns or not years or len(cells) <= columns[0]:
                    continue
                fits = months == years[0] * 12 if len(years) == 1 else years[0] * 12 <= months < years[1] * 12
                if fits and (rate := number_values(cells[columns[0]])[0]):
                    return min(rate), cells[0], ctx.ledger.add_source(s, chunk)
    return None


async def _fcnr_looked_up(args: dict[str, Any], code: str, months: float, ctx: ToolContext) -> ToolEvidence:
    found = await _fcnr_rate(ctx, code, months, float(args.get("amount") or 0))
    if found is None:
        return ctx.ledger.add_tool(
            "lookup_rate", args, f"AU has no FCNR (B) rate for {code} and this time: they run from 1 to 5 years.", error="rate_not_found"
        )
    rate, row, sid = found
    return ctx.ledger.add_tool(
        "lookup_rate",
        args,
        f"AU's FCNR (B) deposit rate for {code}, {row}: {rate:.2f}% p.a. [{sid}]. AU's rupee rates do not apply to money in {code}.",
        data={"product": "fcnr", "currency": code, "tenure_band": row, "rate_pct": rate, "source_ids": [sid]},
        verified_numbers={rate, months, months / 12},
        source_ids=[sid],
    )


async def _in_foreign_currency(args: dict[str, Any], code: str, ctx: ToolContext) -> ToolEvidence:
    """An FCNR (B) deposit: AU's rate for that currency, never the one for rupees. Simple interest up to a year, then half-yearly."""
    months = float(args.get("months") or (args.get("days") or 0) / 30.4375)
    found = await _fcnr_rate(ctx, code, months, float(args["principal"]))
    if found is None:
        return ctx.ledger.add_tool(
            "calc_fd",
            args,
            f"This money is in {code}, and AU has no FCNR (B) rate for this time: these deposits run from 1 to 5 years. AU's rupee rates do not apply, so give no amount.",
            data={"currency": code},
            error="rate_not_found",
        )
    rate, row, sid = found
    terms = {"rate_pct": rate, "compounding": 0 if months <= 12 else 2, "nri": True, "category": "regular", "tax_saver": False, "tenure_band": row}
    res = await asyncio.to_thread(run_tool, "calc_fd", {**args, **terms})
    got = {k: res.summary[k] for k in ("principal", "total_interest", "maturity")}
    return ctx.ledger.add_tool(
        "calc_fd",
        args,
        f"FCNR (B) deposit, every amount in {code}, never in rupees: {', '.join(f'{k}={v}' for k, v in got.items())}, at AU's {rate:g}% p.a. for {code}, {row}.",
        data={"summary": got, "currency": code, "rate_pct": rate, "source_ids": [sid]},
        verified_numbers={float(v) for v in got.values()} | {float(round(v)) for v in got.values()} | {rate, months, months / 12},
        source_ids=[sid],
    )


async def _run_calc_tool(name: str, args: dict[str, Any], ctx: ToolContext) -> ToolEvidence:
    if name == "calc_fd" and (code := _currency(ctx, float(args["principal"]))):
        return await _in_foreign_currency(args, code, ctx)
    if name in ("calc_fd", "calc_rd", "rd_monthly_for_goal") and args.get("rate_pct") is None:
        args, failed = await _published_rate(name, args, ctx)
        if failed is not None:
            return failed
    if name == "calc_fd_payout" and args.get("quarterly_rate_pct") is None:
        args, failed = await _payout_rate(args, ctx)
        if failed is not None:
            return failed
    if name == "calc_post_tax_return":  # on the interest just worked out, never on a figure the model carried over (0 gave "0.00% after tax")
        sums = [e.calc_result.summary for t in reversed(ctx.ledger.tool_order) if (e := ctx.ledger.tools[t]).tool in ("calc_fd", "calc_rd") and e.calc_result]
        if done := next((x for x in sums if abs(float(x.get("total_principal") or x["principal"]) - args["principal"]) < 1), None):
            args = {**args, "interest": done["total_interest"]}
        elif args["interest"] <= 0:
            return ctx.ledger.add_tool(
                name,
                args,
                "Work out the deposit with calc_fd first, then call this with its interest.",
                data={"error_code": "no_interest"},
                error="no_interest",
            )
    at_aus = await _at_customers_rate(name, args, ctx)
    if name == "calc_emi" and is_income(ctx.customer_text or ctx.question, float(args.get("principal") or 0)):
        return ctx.ledger.add_tool(name, args, INCOME_AS_LOAN, data={"error_code": "income_as_loan"}, error="income_as_loan")
    args, note = await _best_term(name, args, ctx)
    if at_aus:
        note = (
            f"NOT AU'S RATE: {args['rate_pct']:g}% is only what the customer said. AU's rate for this is {at_aus[0]:g}%, worked out in [{at_aus[1].tid}]: "
            f"{at_aus[1].summary}. Say AU's rate and result first; this one only as what {args['rate_pct']:g}% would give. "
        )
    if name == "calc_premature_withdrawal" and (args.get("booked_rate_pct") is None or args.get("card_rate_for_elapsed_pct") is None):
        args, failed = await _early_closure_rates(args, ctx)
        if failed is not None:
            return failed
        unsaid = args.get("booked_rate_pct") is None
        if unsaid:  # AU uses the lower of the two rates, and that is nearly always the one for the time held
            args["booked_rate_pct"] = args.get("card_rate_for_elapsed_pct")
        note = "They did not say how long it was booked for: say this is an estimate. " if unsaid else ""
        note += "Worked out at AU's rates of today; AU uses the rates of the day it was booked: say so, and say what the early-closure penalty is. "
    if name == "calc_fd_payout" and (args.get("payout") or "monthly") == "monthly" and (paid := _published_for(name, args, ctx.ledger, "monthly")):
        # AU prints the rate for monthly payouts, already lowered: use it as it is, never lower it a second time
        full = _published_for(name, args, ctx.ledger)
        args = {**args, "monthly_rate_pct": paid["rate"], "quarterly_rate_pct": full["rate"] if full else args["quarterly_rate_pct"]}
    gate_err = _check_rate_gate(name, args, ctx)
    if gate_err is not None:
        fld, bad_rate, msg = gate_err
        return ctx.ledger.add_tool(
            name,
            args,
            msg,
            data={"error_code": "rate_not_grounded", "field": fld, "rate_pct": bad_rate},
            error="rate_not_grounded",
        )
    if name == "calculate":
        trace_err = _check_calculate_traceability(args, ctx)
        if trace_err is not None:
            fld, bad_num, msg = trace_err
            return ctx.ledger.add_tool(
                name,
                args,
                msg,
                data={"error_code": "untraceable_number", "field": fld, "number": bad_num},
                error="untraceable_number",
            )

    # For live savings & savings-vs-FD calls, ALWAYS fetch indexed slabs from `ctx.reader` (zero hardcoded rates).
    live_slabs: list[rtab.SavingsSlab] = []
    live_slab_sids: list[str] = []
    call_args = dict(args)
    if name == "calc_savings_interest" or (name == "compare_savings_vs_fd" and not call_args.get("savings_slabs")):
        live_slabs, sav_chunks = await so.discover_slabs_for(ctx.reader, ctx.cfg, ctx.extra_urls)
        if not live_slabs:
            return ctx.ledger.add_tool(
                name,
                args,
                "No published savings interest slab table was found in AU's indexed pages.",
                data={"error_code": "rate_not_found"},
                error="rate_not_found",
            )
        for s in live_slabs:
            sc = so._find_sentence_chunk(sav_chunks, s.sentence_id)
            if sc:
                live_slab_sids.append(ctx.ledger.add_source(sc[0], sc[1], effective=s.effective))
        if name == "compare_savings_vs_fd":
            call_args["savings_slabs"] = [{"lo": s.lo, "hi": s.hi, "rate": s.rate, "label": s.label, "rule": s.rule} for s in live_slabs]

    if name == "calc_savings_interest":
        from saarthi.calculators.deposits import calc_savings_interest as _calc_sav

        slab_dicts = [{"lo": s.lo, "hi": s.hi, "rate": s.rate, "label": s.label, "rule": s.rule} for s in live_slabs]
        res = await asyncio.to_thread(
            _calc_sav,
            balance=float(call_args["balance"]),
            days_in_month=int(call_args.get("days_in_month", 30)),
            category=call_args.get("category", "regular"),
            slabs=slab_dicts,
        )
    else:
        res = await asyncio.to_thread(run_tool, name, call_args)
    vnums = calc_result_numbers(res)
    # Attach rate citation(s) from any earlier lookup_rate calls (and discovered savings slabs) in this same turn.
    backing_sids: list[str] = list(live_slab_sids)
    effective = None  # the date AU's table gives itself
    for prev_tid in ctx.ledger.tool_order:
        prev = ctx.ledger.tools[prev_tid]
        if prev.tool == "lookup_rate" and not prev.error and prev.source_ids:
            own = _row_used(prev, args) if name in ("calc_fd", "calc_rd") else []
            backing_sids = own or [*backing_sids, *prev.source_ids]
            effective = prev.data.get("effective") if own else effective
            if own:
                break
    backing_sids = list(dict.fromkeys(backing_sids))
    interactive_kind = "emi" if name == "calc_emi" else "savings" if name == "calc_savings_interest" else None
    card_data = so.enrich_calc_result_for_widget(res, slabs=live_slabs if name == "calc_savings_interest" else None, interactive_kind=interactive_kind)
    if backing_sids:
        card_data["backing_source_ids"] = backing_sids
    card = Card(type="calc_result", title=res.title, data=card_data)
    data: dict[str, Any] = {
        "calculator": res.calculator,
        "title": res.title,
        "summary": res.summary,
        "rate_used": res.rate_used,
        "tax_and_safety": res.tax_and_safety,
        "alternatives": res.alternatives,
        "source_ids": list(dict.fromkeys(backing_sids)),
        **({"customer_rate": args["rate_pct"], "au_rate": at_aus[0], "au_tid": at_aus[1].tid} if at_aus else {"best_term": True} if note else {}),
    }
    if name == "calc_fd" and res.inputs["months"] > 12:
        data["by_year"] = fd_by_year(res.inputs["principal"], res.inputs["rate_pct"], (res.inputs["months"]) / 12, res.inputs["compounding"])
        vnums |= {float(v) for y in data["by_year"] for v in y.values()} | {float(round(v)) for y in data["by_year"] for v in y.values()}
    summary_parts = [f"{k}={v}" for k, v in res.summary.items() if isinstance(v, (int, float, str))]
    summary = f"{note}{res.title}: " + ", ".join(summary_parts[:8]) + (f", AU's rate effective {effective}" if effective else "")
    return ctx.ledger.add_tool(
        name,
        args,
        summary,
        data=data,
        calc_result=res,
        verified_numbers=vnums,
        source_ids=backing_sids,
        card=card,
    )


async def execute_agent_tool(
    name: str,
    raw_args: Any,
    ctx: ToolContext,
    guard: ToolGuard,
) -> ToolEvidence:
    """Validate via `ToolGuard`, deduplicate identical calls, run under timeout, and record in `EvidenceLedger`."""
    checked = guard.check(name, raw_args)
    if not checked.ok:
        given = raw_args if isinstance(raw_args, dict) else {}
        nothing = any(given.get(k) == 0 for k in ("amount", "principal", "price", "wanted_loan", "monthly_deposit", "monthly"))
        return ctx.ledger.add_tool(
            name,
            given,
            "The amount is zero, so there is nothing to work out. Write only one question that asks for the real amount."
            if nothing
            else checked.error_message or "Tool call rejected.",
            data={"error_code": checked.error_code, "error": checked.error_message},
            error=checked.error_code or "guard_rejected",
        )

    if checked.dedup_key in ctx.seen_calls:
        prev = ctx.seen_calls[checked.dedup_key]
        return ToolEvidence(
            tid=prev.tid,
            tool=prev.tool,
            args=prev.args,
            summary=f"(duplicate call — reuse [{prev.tid}]) {prev.summary}",
            data=prev.data,
            calc_result=prev.calc_result,
            verified_numbers=prev.verified_numbers,
            source_ids=prev.source_ids,
            card=None,
            deduped=True,
            error=prev.error,
        )

    async def _dispatch() -> ToolEvidence:
        if name == "lookup_rate":
            return await _run_lookup_rate(checked.validated_args, ctx)
        if name == "search_au":
            return await _run_search_au(checked.validated_args, ctx)
        if name in bank_tools.INPUTS:
            return await bank_tools.run(name, checked.validated_args, ctx)
        return await _run_calc_tool(name, checked.validated_args, ctx)

    try:
        ev = await asyncio.wait_for(_dispatch(), timeout=ctx.per_call_timeout_s)
    except TimeoutError:
        ev = ctx.ledger.add_tool(
            name,
            checked.validated_args,
            f"Tool {name} timed out after {ctx.per_call_timeout_s:.1f}s.",
            data={"error_code": "timeout"},
            error="timeout",
        )
    except Exception as exc:
        ev = ctx.ledger.add_tool(
            name,
            checked.validated_args,
            f"Tool {name} failed: {exc}",
            data={"error_code": "execution_error", "error": str(exc)},
            error="execution_error",
        )

    # a term we put in place of the model's is not the answer to its own call: asked again, that one is worked out
    if ev.error not in ("rate_not_grounded", "untraceable_number") and not ev.data.get("best_term"):
        ctx.seen_calls[checked.dedup_key] = ev
    return ev
