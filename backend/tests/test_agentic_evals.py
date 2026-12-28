"""Agentic evaluation suite tests: calculator goldens, tool schema & safety, and offline multi-turn conversations."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from saarthi.assist.service import Assistant
from saarthi.calculators import CalcResult, dicgc_cover, export_tool_schemas, run_tool
from saarthi.calculators.registry import TOOL_REGISTRY
from saarthi.evals.agentic import (
    DEFAULT_CALC_DATASET,
    DEFAULT_CONV_DATASET,
    HOSTILE_TOOL_CASES,
    TYPED_ERRORS,
    VALID_TOOL_SAMPLES,
    _values_match,
    build_parser,
    check_turn_properties,
    eval_calculators,
    eval_conversations,
    eval_tool_schemas_and_safety,
    format_summary_table,
    load_jsonl,
    run_cli,
    validate_tool_schema,
)
from saarthi.rag.tenure import asked_tenure, asked_tenure_days

CALC_CASES = load_jsonl(DEFAULT_CALC_DATASET)
CONV_CASES = load_jsonl(DEFAULT_CONV_DATASET)


def test_golden_dataset_size_and_coverage() -> None:
    assert len(CALC_CASES) >= 60
    cats = {c["category"] for c in CALC_CASES}
    expected = {
        "fd_cumulative",
        "fd_payout",
        "rd",
        "rd_goal",
        "savings_interest",
        "emi",
        "loan_eligibility",
        "tds",
        "dicgc",
        "premature_withdrawal",
        "fd_ladder",
        "fd_vs_rd",
        "goal_planner",
        "savings_vs_fd",
        "maturity_date",
        "tenure_parse",
    }
    assert expected.issubset(cats)


def _calc_param(case: dict[str, Any]) -> Any:
    marks = [pytest.mark.xfail(strict=False, reason=case["xfail"])] if case.get("xfail") else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_calc_param(c) for c in CALC_CASES])
def test_calculator_golden_case(case: dict[str, Any]) -> None:
    target = case.get("target", "summary")
    tol = float(case.get("tolerance", 0.05))
    if target == "direct":
        got_map = dicgc_cover(**case["args"])
    elif target == "tenure":
        txt = case["args"]["text"]
        got_map = {"months": asked_tenure(txt), "days": asked_tenure_days(txt)}
    else:
        res = run_tool(case["tool"], case["args"])
        CalcResult.model_validate(res.model_dump())
        got_map = res.summary

    for key, exp_val in case["expected"].items():
        assert key in got_map, f"{case['id']}: missing summary key {key!r}"
        ok, msg = _values_match(got_map[key], exp_val, tol)
        assert ok, f"{case['id']}.{key}: {msg}"


def test_all_registry_tool_schemas_valid() -> None:
    schemas = export_tool_schemas()
    names = {s["function"]["name"] for s in schemas}
    assert names == set(TOOL_REGISTRY)
    assert set(VALID_TOOL_SAMPLES) == set(TOOL_REGISTRY)
    for schema in schemas:
        assert validate_tool_schema(schema) == []


@pytest.mark.parametrize("tool_name", sorted(VALID_TOOL_SAMPLES))
def test_every_tool_returns_strict_calc_result(tool_name: str) -> None:
    res = run_tool(tool_name, VALID_TOOL_SAMPLES[tool_name])
    validated = CalcResult.model_validate(res.model_dump())
    # Must serialize strictly with no NaN/Infinity values
    json.dumps(validated.model_dump(), allow_nan=False)


def _hostile_param(case: dict[str, Any]) -> Any:
    marks = [pytest.mark.xfail(strict=False, reason=case["xfail"])] if case.get("xfail") else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_hostile_param(c) for c in HOSTILE_TOOL_CASES])
def test_hostile_tool_args_rejected_with_typed_error(case: dict[str, Any]) -> None:
    try:
        res = run_tool(case["tool"], case["args"])
    except TYPED_ERRORS:
        return
    except Exception as exc:
        pytest.fail(f"{case['id']}: raised untyped {type(exc).__name__}: {exc}")
    # Fail explicitly if hostile args were accepted (even if a numeric NaN slipped through)
    has_nonfinite = any(isinstance(v, float) and (math.isnan(v) or math.isinf(v)) for v in res.summary.values())
    pytest.fail(f"{case['id']}: unexpectedly accepted (nonfinite={has_nonfinite}) summary={res.summary}")


def _conv_param(case: dict[str, Any]) -> Any:
    wave = case.get("requires_wave")
    marks = [pytest.mark.xfail(strict=False, reason=f"requires Wave {wave}")] if wave else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_conv_param(c) for c in CONV_CASES])
async def test_agentic_conversation_offline(case: dict[str, Any], indexed: Any) -> None:
    from saarthi.assistant import AskRequest

    engine = Assistant(indexed)
    sid = f"eval-{case['id']}"
    problems: list[str] = []
    for idx, tspec in enumerate(case["turns"], start=1):
        ans = await engine.ask(AskRequest(question=tspec["user"], session_id=sid, channel="test"))
        probs = check_turn_properties(tspec, ans.model_dump(mode="json"))
        problems.extend(f"t{idx}: {p}" for p in probs)
    assert not problems, "; ".join(problems)


async def test_agentic_cli_summary_and_nonzero_on_failure(tmp_path: Path, indexed: Any, capsys: pytest.CaptureFixture[str]) -> None:
    calc_s = eval_calculators()
    safe_s = eval_tool_schemas_and_safety()
    conv_s = await eval_conversations(engine=Assistant(indexed))
    table = format_summary_table([calc_s, safe_s, conv_s])
    assert "calculators" in table and "schema_and_safety" in table and "conversations" in table
    assert calc_s.failed == 0 and safe_s.failed == 0 and conv_s.failed == 0

    # Force a failing golden dataset and verify CLI exits non-zero (1)
    bad = tmp_path / "bad_calc.jsonl"
    bad.write_text(
        json.dumps(
            {
                "id": "forced-fail",
                "category": "fd_cumulative",
                "tool": "calc_fd",
                "args": {"principal": 100_000, "rate_pct": 6.35, "months": 12},
                "expected": {"maturity": 999_999.0},
                "tolerance": 0.05,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc = await run_cli(build_parser().parse_args(["--suite", "calc", "--calc-dataset", str(bad)]))
    assert rc == 1
    out = capsys.readouterr().out
    assert "FAILURES" in out and "forced-fail" in out
