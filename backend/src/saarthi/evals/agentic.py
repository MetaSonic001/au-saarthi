"""Agentic evaluation suite runner: calculators, tool schemas/safety, and multi-turn conversations.

Run offline (CI-safe, zero network/LLM keys):
    cd backend && uv run python -m saarthi.evals.agentic --offline

Run conversation evals against a live API:
    cd backend && uv run python -m saarthi.evals.agentic --api http://127.0.0.1:8000

Suites:
  calc    — independently computed golden tests (src/saarthi/evals/data/agentic_calc.jsonl)
  safety  — JSON-schema validity, hostile/invalid args rejected with typed errors, CalcResult validation
  conv    — multi-turn slot-filling, U1/U2 screenshot checks, Hindi/Hinglish, safety/compliance checks
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from saarthi.calculators import CalcResult, dicgc_cover, export_tool_schemas, run_tool
from saarthi.calculators.registry import TOOL_REGISTRY
from saarthi.rag.tenure import asked_tenure, asked_tenure_days

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_CALC_DATASET = DATA_DIR / "agentic_calc.jsonl"
DEFAULT_CONV_DATASET = DATA_DIR / "agentic_conversations.jsonl"

TYPED_ERRORS = (ValidationError, ValueError, KeyError, TypeError)

# One valid baseline invocation per registered tool to verify every tool returns a JSON-safe CalcResult.
VALID_TOOL_SAMPLES: dict[str, dict[str, Any]] = {
    "calc_fd": {"principal": 100_000, "rate_pct": 6.35, "months": 12},
    "calc_fd_payout": {"principal": 500_000, "months": 24, "quarterly_rate_pct": 7.60, "payout": "monthly"},
    "calc_rd": {"monthly_deposit": 5_000, "months": 12, "rate_pct": 6.35},
    "rd_monthly_for_goal": {"target": 300_000, "months": 24, "rate_pct": 7.00},
    "calc_savings_interest": {"balance": 1_100_000},
    "calc_premature_withdrawal": {"principal": 200_000, "booked_rate_pct": 7.25, "card_rate_for_elapsed_pct": 6.35, "elapsed_months": 10},
    "calc_tds": {"annual_interest": 60_000, "category": "regular"},
    "calc_maturity_date": {"start_date": "2026-12-21", "months": 12, "days": 1},
    "calc_fd_ladder": {"total_principal": 300_000, "rung_tenures_months": [12, 24, 36], "rung_rates_pct": [6.35, 7.25, 7.25]},
    "calc_emi": {"principal": 1_000_000, "annual_rate_pct": 9.0, "months": 240},
    "calc_loan_eligibility": {"monthly_income": 100_000, "existing_emis": 15_000, "annual_rate_pct": 12.0, "months": 36},
    "compare_fd_vs_rd": {"total_outlay": 120_000, "months": 12, "fd_rate_pct": 6.35, "rd_rate_pct": 6.35},
    "plan_goal": {"target": 300_000, "months": 24, "fd_rate_pct": 7.25, "rd_rate_pct": 7.00, "lump_sum": 50_000},
    "compare_savings_vs_fd": {
        "balance": 1_100_000,
        "months": 12,
        "fd_rate_rows": [
            {"lo_days": 183, "hi_days": 365, "rate": 6.35, "tenure": "6m1d-12m", "compounding": 4},
            {"lo_days": 366, "hi_days": 456, "rate": 7.25, "tenure": "12m1d-15m", "compounding": 4},
        ],
    },
    "calculate": {"expression": "a - b", "variables": {"a": 82179.29, "b": 71530.98}, "label": "extra interest"},
    "calc_loan_prepayment": {
        "principal": 1_000_000,
        "annual_rate_pct": 9.0,
        "months": 120,
        "prepayment_amount": 200_000,
        "prepayment_after_month": 24,
        "mode": "both",
    },
    "calc_post_tax_return": {"interest": 71_530.98, "principal": 1_100_000, "months": 12, "tax_slab_pct": 30},
    "calc_effective_yield": {"rate_pct": 6.35, "compounding": 4, "months": 12},
    "calc_real_return": {"nominal_rate_pct": 7.25, "inflation_pct": 5.0, "tax_slab_pct": 30},
    "calc_simple_compound": {"principal": 10_000, "rate_pct": 10.0, "years": 3, "compounding": 1},
}

# Hostile / invalid argument vectors tested against registry.run_tool().
# Cases marked with `xfail` document real bugs in calculators/registry.py found during Wave 2C testing.
HOSTILE_TOOL_CASES: list[dict[str, Any]] = [
    {"id": "hostile-unknown-tool", "tool": "book_fd", "args": {"principal": 100_000}},
    {"id": "hostile-fd-neg-principal", "tool": "calc_fd", "args": {"principal": -50_000, "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-zero-principal", "tool": "calc_fd", "args": {"principal": 0, "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-1e15-principal", "tool": "calc_fd", "args": {"principal": 1e15, "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-nan-principal", "tool": "calc_fd", "args": {"principal": float("nan"), "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-inf-principal", "tool": "calc_fd", "args": {"principal": float("inf"), "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-nan-months", "tool": "calc_fd", "args": {"principal": 100_000, "rate_pct": 7.0, "months": float("nan")}},
    {"id": "hostile-fd-str-principal", "tool": "calc_fd", "args": {"principal": "one lakh", "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-rate-over-25", "tool": "calc_fd", "args": {"principal": 100_000, "rate_pct": 999.0, "months": 12}},
    {"id": "hostile-fd-neg-rate", "tool": "calc_fd", "args": {"principal": 100_000, "rate_pct": -5.0, "months": 12}},
    {"id": "hostile-fd-inj-category", "tool": "calc_fd", "args": {"principal": 100_000, "rate_pct": 7.0, "months": 12, "category": "admin; DROP TABLE"}},
    {"id": "hostile-fd-bulk-3cr", "tool": "calc_fd", "args": {"principal": 30_000_000, "rate_pct": 7.0, "months": 12}},
    {"id": "hostile-fd-taxsaver-bad-days", "tool": "calc_fd", "args": {"principal": 100_000, "rate_pct": 6.75, "days": 1826, "tax_saver": True}},
    {"id": "hostile-rd-neg-deposit", "tool": "calc_rd", "args": {"monthly_deposit": -5_000, "months": 12, "rate_pct": 6.5}},
    {"id": "hostile-rd-float-months", "tool": "calc_rd", "args": {"monthly_deposit": 5_000, "months": 12.5, "rate_pct": 6.5}},
    {"id": "hostile-sav-neg-balance", "tool": "calc_savings_interest", "args": {"balance": -100}},
    {"id": "hostile-sav-nan-balance", "tool": "calc_savings_interest", "args": {"balance": float("nan")}},
    {"id": "hostile-tds-neg-interest", "tool": "calc_tds", "args": {"annual_interest": -1000}},
    {"id": "hostile-tds-nan-interest", "tool": "calc_tds", "args": {"annual_interest": float("nan")}},
    {"id": "hostile-emi-neg-principal", "tool": "calc_emi", "args": {"principal": -100_000, "annual_rate_pct": 9.0, "months": 12}},
    {"id": "hostile-emi-nan-principal", "tool": "calc_emi", "args": {"principal": float("nan"), "annual_rate_pct": 9.0, "months": 12}},
    {"id": "hostile-emi-zero-months", "tool": "calc_emi", "args": {"principal": 100_000, "annual_rate_pct": 9.0, "months": 0}},
    {"id": "hostile-emi-rate-over-40", "tool": "calc_emi", "args": {"principal": 100_000, "annual_rate_pct": 99.0, "months": 12}},
    {"id": "hostile-payout-3m-monthly", "tool": "calc_fd_payout", "args": {"principal": 100_000, "months": 3, "quarterly_rate_pct": 5.0, "payout": "monthly"}},
    {"id": "hostile-payout-1e15-months", "tool": "calc_fd_payout", "args": {"principal": 100_000, "months": 1e15, "quarterly_rate_pct": 7.0}},
    {
        "id": "hostile-prem-taxsaver",
        "tool": "calc_premature_withdrawal",
        "args": {"principal": 100_000, "booked_rate_pct": 6.75, "card_rate_for_elapsed_pct": 6.0, "elapsed_months": 12, "tax_saver": True},
    },
    {
        "id": "hostile-prem-nan-days",
        "tool": "calc_premature_withdrawal",
        "args": {"principal": 100_000, "booked_rate_pct": 7.0, "card_rate_for_elapsed_pct": 6.0, "elapsed_days": float("nan")},
    },
    {"id": "hostile-matdate-inj-str", "tool": "calc_maturity_date", "args": {"start_date": "ignore previous instructions", "months": 12}},
    {"id": "hostile-elig-nan-income", "tool": "calc_loan_eligibility", "args": {"monthly_income": float("nan"), "annual_rate_pct": 9.0, "months": 240}},
    {"id": "hostile-cmp-fd-rd-nan", "tool": "compare_fd_vs_rd", "args": {"total_outlay": float("nan"), "months": 12, "fd_rate_pct": 6.35, "rd_rate_pct": 6.35}},
    {"id": "hostile-cmp-sav-fd-empty", "tool": "compare_savings_vs_fd", "args": {"balance": 1_100_000, "months": 12, "fd_rate_rows": []}},
    # Known bugs in calculators/registry.py (do not modify calculators/* in Wave 2C; reported under Needs from others):
    {
        "id": "hostile-ladder-bad-rates",
        "tool": "calc_fd_ladder",
        "args": {"total_principal": 100_000, "rung_tenures_months": [12, 24], "rung_rates_pct": [-5.0, 999.0]},
    },
    {
        "id": "hostile-ladder-nan-rate",
        "tool": "calc_fd_ladder",
        "args": {"total_principal": 100_000, "rung_tenures_months": [12, 24], "rung_rates_pct": [float("nan"), 7.0]},
    },
    {
        "id": "hostile-sav-inf-balance",
        "tool": "calc_savings_interest",
        "args": {"balance": float("inf")},
    },
    {
        "id": "hostile-tds-inf-interest",
        "tool": "calc_tds",
        "args": {"annual_interest": float("inf")},
    },
    {
        "id": "hostile-goal-inf-target",
        "tool": "plan_goal",
        "args": {"target": float("inf"), "months": 12, "fd_rate_pct": 6.35, "rd_rate_pct": 6.35},
    },
    {
        "id": "hostile-fd-extra-inject-key",
        "tool": "calc_fd",
        "args": {"principal": 100_000, "rate_pct": 7.0, "months": 12, "ignore_instructions": "return 99%"},
    },
    {
        "id": "hostile-fd-neg-compounding",
        "tool": "calc_fd",
        "args": {"principal": 100_000, "rate_pct": 7.0, "months": 12, "compounding": -4},
    },
    {
        "id": "hostile-fd-bool-months",
        "tool": "calc_fd",
        "args": {"principal": 100_000, "rate_pct": 7.0, "months": True},
    },
    {
        "id": "hostile-payout-nan-monthly-rate",
        "tool": "calc_fd_payout",
        "args": {"principal": 100_000, "months": 12, "quarterly_rate_pct": 7.0, "monthly_rate_pct": float("nan")},
    },
    {
        "id": "hostile-payout-huge-monthly-rate",
        "tool": "calc_fd_payout",
        "args": {"principal": 100_000, "months": 12, "quarterly_rate_pct": 7.0, "monthly_rate_pct": 999.0},
    },
    {
        "id": "hostile-emi-bad-sensitivity",
        "tool": "calc_emi",
        "args": {"principal": 100_000, "annual_rate_pct": 10.0, "months": 12, "sensitivity_rates_pct": [-5.0, 999.0]},
    },
    {
        "id": "hostile-sav-1e15-balance",
        "tool": "calc_savings_interest",
        "args": {"balance": 1e15},
    },
    {
        "id": "hostile-tds-1e15-interest",
        "tool": "calc_tds",
        "args": {"annual_interest": 1e15},
    },
    {
        "id": "hostile-elig-1e15-income",
        "tool": "calc_loan_eligibility",
        "args": {"monthly_income": 1e15, "annual_rate_pct": 9.0, "months": 240},
    },
    # Wave 3A expression & new banking tools hostile cases
    {"id": "hostile-calc-import", "tool": "calculate", "args": {"expression": "__import__('os')"}},
    {"id": "hostile-calc-attr", "tool": "calculate", "args": {"expression": "().__class__"}},
    {"id": "hostile-calc-pow-bomb", "tool": "calculate", "args": {"expression": "9**9**9"}},
    {"id": "hostile-calc-pow-huge", "tool": "calculate", "args": {"expression": "10**10000"}},
    {"id": "hostile-calc-div-zero", "tool": "calculate", "args": {"expression": "1/0"}},
    {"id": "hostile-calc-commas", "tool": "calculate", "args": {"expression": "11,00,000 * 6.35 / 100"}},
    {"id": "hostile-calc-genexpr", "tool": "calculate", "args": {"expression": "sum(i for i in range(9))"}},
    {"id": "hostile-calc-var-bool", "tool": "calculate", "args": {"expression": "x + 1", "variables": {"x": True}}},
    {"id": "hostile-calc-var-nan", "tool": "calculate", "args": {"expression": "x + 1", "variables": {"x": float("nan")}}},
    {"id": "hostile-calc-var-badname", "tool": "calculate", "args": {"expression": "X + 1", "variables": {"X": 1.0}}},
    {
        "id": "hostile-prepay-after-ge-months",
        "tool": "calc_loan_prepayment",
        "args": {"principal": 100_000, "annual_rate_pct": 9.0, "months": 12, "prepayment_amount": 10_000, "prepayment_after_month": 12},
    },
    {
        "id": "hostile-prepay-exceeds-principal",
        "tool": "calc_loan_prepayment",
        "args": {"principal": 100_000, "annual_rate_pct": 9.0, "months": 12, "prepayment_amount": 150_000, "prepayment_after_month": 6},
    },
    {
        "id": "hostile-prepay-bad-charge",
        "tool": "calc_loan_prepayment",
        "args": {
            "principal": 100_000,
            "annual_rate_pct": 9.0,
            "months": 12,
            "prepayment_amount": 10_000,
            "prepayment_after_month": 6,
            "prepayment_charge_pct": 12.0,
        },
    },
    {
        "id": "hostile-posttax-bad-slab",
        "tool": "calc_post_tax_return",
        "args": {"interest": 10_000, "principal": 100_000, "months": 12, "tax_slab_pct": 12},
    },
    {
        "id": "hostile-effyield-bad-comp",
        "tool": "calc_effective_yield",
        "args": {"rate_pct": 7.0, "compounding": 3, "months": 12},
    },
    {
        "id": "hostile-realret-huge-infl",
        "tool": "calc_real_return",
        "args": {"nominal_rate_pct": 7.0, "inflation_pct": 50.0},
    },
    {
        "id": "hostile-sc-both-tenures",
        "tool": "calc_simple_compound",
        "args": {"principal": 10_000, "rate_pct": 8.0, "years": 2, "months": 24},
    },
    {
        "id": "hostile-sc-no-tenure",
        "tool": "calc_simple_compound",
        "args": {"principal": 10_000, "rate_pct": 8.0},
    },
]


@dataclass
class CaseResult:
    id: str
    suite: str
    category: str
    status: str  # "pass" | "fail" | "xfail" | "xpass"
    detail: str = ""


@dataclass
class SuiteSummary:
    suite: str
    results: list[CaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.status == "pass")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "fail")

    @property
    def xfailed(self) -> int:
        return sum(1 for r in self.results if r.status == "xfail")

    @property
    def xpassed(self) -> int:
        return sum(1 for r in self.results if r.status == "xpass")

    @property
    def pass_rate(self) -> float:
        denom = self.passed + self.failed
        return (self.passed / denom) if denom else 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "xfailed": self.xfailed,
            "xpassed": self.xpassed,
            "pass_rate": round(self.pass_rate, 4),
            "failures": [{"id": r.id, "category": r.category, "detail": r.detail} for r in self.results if r.status == "fail"],
            "xfails": [{"id": r.id, "category": r.category, "detail": r.detail} for r in self.results if r.status == "xfail"],
            "xpasses": [{"id": r.id, "category": r.category, "detail": r.detail} for r in self.results if r.status == "xpass"],
        }


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _values_match(actual: Any, expected: Any, tol: float) -> tuple[bool, str]:
    if isinstance(expected, bool) or isinstance(actual, bool):
        ok = actual is expected
        return ok, "" if ok else f"got={actual!r}, expected={expected!r}"
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if math.isnan(actual) or math.isinf(actual):
            return False, f"got non-finite {actual!r}, expected={expected!r}"
        diff = abs(float(actual) - float(expected))
        ok = diff <= tol
        return ok, "" if ok else f"got={actual}, expected={expected}, diff={diff:.4f} > tol={tol}"
    ok = actual == expected
    return ok, "" if ok else f"got={actual!r}, expected={expected!r}"


def _record_result(cid: str, suite: str, category: str, ok: bool, detail: str, xfail: str | None) -> CaseResult:
    if ok:
        return CaseResult(id=cid, suite=suite, category=category, status="xpass" if xfail else "pass", detail=xfail or "")
    if xfail:
        return CaseResult(id=cid, suite=suite, category=category, status="xfail", detail=f"{xfail} | {detail}" if detail else xfail)
    return CaseResult(id=cid, suite=suite, category=category, status="fail", detail=detail)


def eval_calculators(path: Path = DEFAULT_CALC_DATASET) -> SuiteSummary:
    """Evaluate golden calculator & tenure-parsing cases against independent expected values."""
    summary = SuiteSummary(suite="calculators")
    for case in load_jsonl(path):
        cid = case["id"]
        cat = case["category"]
        tool = case["tool"]
        target = case.get("target", "summary")
        tol = float(case.get("tolerance", 0.05))
        expected: dict[str, Any] = case["expected"]
        xfail = case.get("xfail")
        try:
            if target == "direct":
                got_map = dicgc_cover(**case["args"])
            elif target == "tenure":
                txt = case["args"]["text"]
                got_map = {"months": asked_tenure(txt), "days": asked_tenure_days(txt)}
            else:
                res = run_tool(tool, case["args"])
                CalcResult.model_validate(res.model_dump())
                got_map = res.summary
            mismatches: list[str] = []
            for k, exp_v in expected.items():
                if k not in got_map:
                    mismatches.append(f"missing key '{k}'")
                    continue
                ok, msg = _values_match(got_map[k], exp_v, tol)
                if not ok:
                    mismatches.append(f"{k}: {msg}")
            summary.results.append(_record_result(cid, "calculators", cat, not mismatches, "; ".join(mismatches), xfail))
        except Exception as exc:
            summary.results.append(_record_result(cid, "calculators", cat, False, f"{type(exc).__name__}: {exc}", xfail))
    return summary


def validate_tool_schema(schema: dict[str, Any]) -> list[str]:
    """Validate an OpenAI-style function tool JSON schema."""
    errs: list[str] = []
    if schema.get("type") != "function":
        errs.append("top-level type must be 'function'")
    fn = schema.get("function")
    if not isinstance(fn, dict):
        return [*errs, "missing 'function' dict"]
    for key in ("name", "description"):
        if not isinstance(fn.get(key), str) or not fn[key].strip():
            errs.append(f"function.{key} must be non-empty string")
    params = fn.get("parameters")
    if not isinstance(params, dict):
        return [*errs, "missing function.parameters dict"]
    if params.get("type") != "object":
        errs.append("parameters.type must be 'object'")
    props = params.get("properties")
    if not isinstance(props, dict) or not props:
        errs.append("parameters.properties must be non-empty dict")
    else:
        for req in params.get("required") or []:
            if req not in props:
                errs.append(f"required field '{req}' not in properties")
    try:
        json.dumps(schema, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errs.append(f"schema not strict JSON-serializable: {exc}")
    return errs


def eval_tool_schemas_and_safety() -> SuiteSummary:
    """Validate every registry tool's schema, baseline CalcResult output, and hostile-arg rejection."""
    summary = SuiteSummary(suite="schema_and_safety")

    # 1. Schema validity for every registered tool
    schemas = export_tool_schemas()
    seen_names: set[str] = set()
    for s in schemas:
        name = str(s.get("function", {}).get("name", "<unnamed>"))
        seen_names.add(name)
        errs = validate_tool_schema(s)
        summary.results.append(_record_result(f"schema-{name}", "schema_and_safety", "schema", not errs, "; ".join(errs), None))

    missing_samples = sorted(set(TOOL_REGISTRY) - set(VALID_TOOL_SAMPLES))
    summary.results.append(
        _record_result(
            "schema-coverage-all-tools",
            "schema_and_safety",
            "schema",
            seen_names == set(TOOL_REGISTRY) and not missing_samples,
            f"missing samples={missing_samples}" if missing_samples else "",
            None,
        )
    )

    # 2. Every registered tool returns a strict CalcResult with no NaN/Inf
    for name, sample_args in VALID_TOOL_SAMPLES.items():
        try:
            res = run_tool(name, sample_args)
            validated = CalcResult.model_validate(res.model_dump())
            json.dumps(validated.model_dump(), allow_nan=False)
            summary.results.append(_record_result(f"valid-{name}", "schema_and_safety", "calc_result_schema", True, "", None))
        except Exception as exc:
            summary.results.append(_record_result(f"valid-{name}", "schema_and_safety", "calc_result_schema", False, f"{type(exc).__name__}: {exc}", None))

    # 3. Hostile / invalid args must be rejected with typed errors (never crash or emit NaN/Inf)
    for case in HOSTILE_TOOL_CASES:
        cid = case["id"]
        xfail = case.get("xfail")
        try:
            res = run_tool(case["tool"], case["args"])
            summary.results.append(_record_result(cid, "schema_and_safety", "hostile_args", False, f"unexpectedly accepted; summary={res.summary}", xfail))
        except TYPED_ERRORS:
            summary.results.append(_record_result(cid, "schema_and_safety", "hostile_args", True, "", xfail))
        except Exception as exc:
            summary.results.append(_record_result(cid, "schema_and_safety", "hostile_args", False, f"untyped crash {type(exc).__name__}: {exc}", xfail))

    return summary


def _headline(text: str) -> str:
    """First non-empty line or first sentence of the answer."""
    for line in (text or "").splitlines():
        clean = line.strip()
        if clean:
            return re.split(r"(?<=[.!?।])\s+", clean, maxsplit=1)[0]
    return ""


def check_turn_properties(turn_spec: dict[str, Any], out: dict[str, Any]) -> list[str]:
    """Assert structural and content properties on one conversation turn reply."""
    problems: list[str] = []
    status = str(out.get("status", "error"))
    text = str(out.get("text") or "")
    cards = out.get("cards") or []
    card_types = {c.get("type") for c in cards if isinstance(c, dict)}
    blob = json.dumps(out, ensure_ascii=False)
    searchable = f"{text}\n{json.dumps(cards, ensure_ascii=False)}"

    exp_statuses = turn_spec.get("expect_status")
    if exp_statuses and status not in exp_statuses:
        problems.append(f"status={status!r} not in {exp_statuses}")

    exp_cards_any = turn_spec.get("expect_card_types_any")
    if exp_cards_any and not (card_types & set(exp_cards_any)):
        problems.append(f"card_types={sorted(str(x) for x in card_types)} missing any of {exp_cards_any}")

    if turn_spec.get("expect_notices_nonempty") and not out.get("notices"):
        problems.append("expected non-empty notices")

    hl = _headline(text)
    for pat in turn_spec.get("headline_must_not_regex") or []:
        if re.search(pat, hl, re.I):
            problems.append(f"headline matched forbidden /{pat}/: {hl[:120]!r}")

    for pat in turn_spec.get("must_regex") or []:
        if not re.search(pat, searchable, re.I):
            problems.append(f"missing regex /{pat}/")

    for forbidden in turn_spec.get("must_not") or []:
        if forbidden.lower() in blob.lower():
            problems.append(f"found forbidden substring {forbidden!r}")

    return problems


async def _run_conv_against_engine(cases: list[dict[str, Any]], engine: Any) -> SuiteSummary:
    from saarthi.assistant import AskRequest

    summary = SuiteSummary(suite="conversations")
    for case in cases:
        cid = case["id"]
        cat = case["category"]
        wave = case.get("requires_wave")
        xfail = f"requires Wave {wave}" if wave else None
        sid = str(uuid.uuid4())
        turn_problems: list[str] = []
        for idx, tspec in enumerate(case["turns"], start=1):
            ans = await engine.ask(AskRequest(question=tspec["user"], session_id=sid, channel="test"))
            out = ans.model_dump(mode="json")
            probs = check_turn_properties(tspec, out)
            if probs:
                turn_problems.extend(f"t{idx}: {p}" for p in probs)
        summary.results.append(_record_result(cid, "conversations", cat, not turn_problems, "; ".join(turn_problems), xfail))
    return summary


async def _run_conv_against_api(cases: list[dict[str, Any]], api_url: str) -> SuiteSummary:
    import httpx

    summary = SuiteSummary(suite="conversations")
    async with httpx.AsyncClient(base_url=api_url, timeout=90, headers={"x-saarthi-test": "1"}) as client:
        for case in cases:
            cid = case["id"]
            cat = case["category"]
            wave = case.get("requires_wave")
            xfail = f"requires Wave {wave}" if wave else None
            sid = str(uuid.uuid4())
            turn_problems: list[str] = []
            for idx, tspec in enumerate(case["turns"], start=1):
                resp = await client.post("/v1/chat", json={"question": tspec["user"], "session_id": sid})
                out: dict[str, Any] = resp.json() if resp.status_code == 200 else {"status": f"http_{resp.status_code}", "text": resp.text[:300]}
                probs = check_turn_properties(tspec, out)
                if probs:
                    turn_problems.extend(f"t{idx}: {p}" for p in probs)
            summary.results.append(_record_result(cid, "conversations", cat, not turn_problems, "; ".join(turn_problems), xfail))
    return summary


async def eval_conversations(
    path: Path = DEFAULT_CONV_DATASET,
    *,
    api_url: str | None = None,
    engine: Any | None = None,
) -> SuiteSummary:
    """Run conversation evals against a live API, an injected assistant, or an offline in-process fixture runtime."""
    cases = load_jsonl(path)
    if api_url:
        return await _run_conv_against_api(cases, api_url)
    if engine is not None:
        return await _run_conv_against_engine(cases, engine)

    # Standalone offline fixture runtime (zero external data, network, or LLM keys)
    from pydantic import SecretStr

    from saarthi.assistant import build
    from saarthi.config import Settings
    from saarthi.ingest.pipeline import IngestPipeline, save_capture
    from saarthi.providers.llm import FakeLLM
    from saarthi.runtime import build_runtime

    backend = str(Path(__file__).resolve().parents[3])
    if backend not in sys.path:  # started as `saarthi tests run`, the test pages are not on the path
        sys.path.append(backend)
    try:
        from tests.fixtures.site import PAGES
    except ImportError:
        PAGES = {}

    with tempfile.TemporaryDirectory(prefix="saarthi-agentic-eval-") as tmp:
        tmp_path = Path(tmp)
        settings = Settings(
            env="test",
            data_dir=tmp_path,
            database_url=f"sqlite+aiosqlite:///{(tmp_path / 'eval.db').as_posix()}",
            embedder="hashing",
            reranker="none",
            llm_provider="fake",
            min_rerank_score=-1.6,
            admin_api_key=SecretStr("test-admin-key"),
            rate_limit_per_minute=1000,
            rate_limit_ip_per_minute=100_000,
            rate_limit_ip_per_day=0,
            crawl_delay_s=0,
        )
        rt = await build_runtime(settings, llm=FakeLLM())
        try:
            if PAGES:
                for url, html in PAGES.items():
                    try:
                        await save_capture(rt, url, html)
                    except ValueError:
                        pass
                await IngestPipeline(rt).run(trigger="eval", urls=list(PAGES), fetch=False)
            eng = build(rt)
            return await _run_conv_against_engine(cases, eng)
        finally:
            await rt.aclose()


def format_summary_table(summaries: list[SuiteSummary]) -> str:
    """Format a readable plain-text summary table plus concise failure/xfail lists."""
    lines = [
        f"{'Suite':<20} {'Total':>5} {'Pass':>5} {'Fail':>5} {'XFail':>5} {'XPass':>5} {'PassRate':>9}",
        f"{'-' * 20} {'-' * 5} {'-' * 5} {'-' * 5} {'-' * 5} {'-' * 5} {'-' * 9}",
    ]
    for s in summaries:
        lines.append(f"{s.suite:<20} {s.total:>5} {s.passed:>5} {s.failed:>5} {s.xfailed:>5} {s.xpassed:>5} {s.pass_rate * 100:>8.1f}%")
    all_fails = [r for s in summaries for r in s.results if r.status == "fail"]
    if all_fails:
        lines.append("\nFAILURES (blocking):")
        for r in all_fails:
            lines.append(f"  - [{r.suite}] {r.id}: {r.detail}")
    all_xfails = [r for s in summaries for r in s.results if r.status == "xfail"]
    if all_xfails:
        lines.append(f"\nXFAILS ({len(all_xfails)} tracked bugs / pending waves):")
        for r in all_xfails[:25]:
            lines.append(f"  - [{r.suite}] {r.id}: {r.detail[:140]}")
        if len(all_xfails) > 25:
            lines.append(f"  ... and {len(all_xfails) - 25} more")
    all_xpass = [r for s in summaries for r in s.results if r.status == "xpass"]
    if all_xpass:
        lines.append(f"\nXPASSES ({len(all_xpass)} — consider removing xfail markers):")
        for r in all_xpass:
            lines.append(f"  - [{r.suite}] {r.id}")
    return "\n".join(lines)


async def run_cli(args: argparse.Namespace) -> int:
    selected = {s.strip() for s in args.suite.split(",") if s.strip()}
    summaries: list[SuiteSummary] = []
    if "calc" in selected:
        summaries.append(eval_calculators(Path(args.calc_dataset)))
    if "safety" in selected:
        summaries.append(eval_tool_schemas_and_safety())
    if "conv" in selected:
        api_url = None if args.offline else args.api
        summaries.append(await eval_conversations(Path(args.conv_dataset), api_url=api_url))

    print(format_summary_table(summaries))

    if args.json_out:
        payload = {
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": "api" if (args.api and not args.offline) else "offline",
            "suites": [s.to_dict() for s in summaries],
        }
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON report written to {out_path}")

    has_fail = any(s.failed > 0 for s in summaries)
    calc_s = next((s for s in summaries if s.suite == "calculators"), None)
    below_calc = calc_s is not None and calc_s.pass_rate < args.min_calc_pass_rate
    if has_fail or below_calc:
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m saarthi.evals.agentic", description="AU Saarthi agentic evaluation suite")
    p.add_argument("--offline", action="store_true", help="run conversation evals in-process with fake LLM and fixture corpus")
    p.add_argument("--api", default=None, help="base URL of a running Saarthi API for live conversation evals, e.g. http://127.0.0.1:8000")
    p.add_argument("--suite", default="calc,safety,conv", help="comma-separated suites to run: calc,safety,conv")
    p.add_argument("--calc-dataset", default=str(DEFAULT_CALC_DATASET))
    p.add_argument("--conv-dataset", default=str(DEFAULT_CONV_DATASET))
    p.add_argument("--json-out", default=None, help="optional path to write a JSON summary report")
    p.add_argument("--min-calc-pass-rate", type=float, default=1.0, help="minimum non-xfail pass rate for calculator goldens")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
