"""The agent's general calculator works out safe arithmetic only and refuses anything else."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from saarthi.calculators import CalcResult, calculate, run_tool
from saarthi.calculators.expression import evaluate_expression

# --------------------------------------------------------------------------------------------- Valid arithmetic (40+)


@pytest.mark.parametrize(
    ("expr", "variables", "round_to", "expected"),
    [
        # Exact Decimal precision (no binary float artifacts!)
        ("0.1 + 0.2", {}, 6, 0.3),
        ("0.1 + 0.2", {}, 2, 0.3),
        ("0.1 + 0.2 - 0.3", {}, 6, 0.0),
        ("1.005 * 100", {}, 2, 100.5),
        ("19.99 * 3", {}, 2, 59.97),
        ("1100000 * 6.35 / 100", {}, 2, 69850.0),
        ("100000 * (1 + 6.35 / 400) ** 4", {}, 2, 106502.82),
        # Indian-amount differences & sums
        ("82179 - 71531", {}, 2, 10648.0),
        ("1182179.29 - 1171530.98", {}, 2, 10648.31),
        ("1171530.98 - 1100000", {}, 2, 71530.98),
        ("106502.82 - 100000", {}, 2, 6502.82),
        ("6502.82 / 12", {}, 2, 541.9),
        ("71530.98 - 37000", {}, 2, 34530.98),
        # Core binary operators & precedence
        ("2 + 3 * 4", {}, 2, 14.0),
        ("(2 + 3) * 4", {}, 2, 20.0),
        ("100 / 3", {}, 4, 33.3333),
        ("100 // 3", {}, 0, 33.0),
        ("100 % 3", {}, 0, 1.0),
        ("2 ** 10", {}, 0, 1024.0),
        ("16 ** 0.5", {}, 2, 4.0),
        ("10 ** -2", {}, 4, 0.01),
        # Unary operators
        ("-500 + 1200", {}, 2, 700.0),
        ("+42.5 - -7.5", {}, 2, 50.0),
        ("-(100 - 40)", {}, 2, -60.0),
        # Round half-up
        ("round(2.345, 2)", {}, 2, 2.35),
        ("round(123.456, 1)", {}, 2, 123.5),
        ("round(123.5)", {}, 2, 124.0),
        ("round(0.005, 2)", {}, 2, 0.01),
        # Functions: abs, sqrt, pct, pct_of
        ("abs(-10648)", {}, 2, 10648.0),
        ("abs(71531 - 82179)", {}, 2, 10648.0),
        ("sqrt(144)", {}, 2, 12.0),
        ("sqrt(2)", {}, 4, 1.4142),
        ("pct(10648, 71531)", {}, 2, 14.89),
        ("pct(34530.98, 37000)", {}, 2, 93.33),
        ("pct_of(10, 65028.16)", {}, 2, 6502.82),
        ("pct_of(31.2, 71530.98)", {}, 2, 22317.67),
        # Functions: min, max, sum (with list/tuple literals and multiple args)
        ("min(100, 200, 50)", {}, 2, 50.0),
        ("max(100, 200, 50)", {}, 2, 200.0),
        ("min([12.5, 7.25, 9.0])", {}, 2, 7.25),
        ("max((12.5, 7.25, 9.0))", {}, 2, 12.5),
        ("sum([100000, 200000, 300000])", {}, 2, 600000.0),
        ("sum((0.1, 0.2, 0.3))", {}, 6, 0.6),
        ("sum([100, 200], 50)", {}, 2, 350.0),
        # Variables passed from earlier tool outputs
        ("fd_int - sav_int", {"fd_int": 71530.98, "sav_int": 37000.0}, 2, 34530.98),
        ("pct(fd_366d - fd_12m, fd_12m)", {"fd_366d": 82179.29, "fd_12m": 71530.98}, 2, 14.89),
        ("total_int / months", {"total_int": 24405.69, "months": 18}, 2, 1355.87),
        ("sum([r1, r2, r3])", {"r1": 100000, "r2": 150000, "r3": 250000}, 2, 500000.0),
        ("min(fd_a, fd_b)", {"fd_a": 6.35, "fd_b": 7.25}, 2, 6.35),
        ("max(_a1, b_2)", {"_a1": 5.25, "b_2": 7.75}, 2, 7.75),
        # Rounding modes 0..6
        ("1 / 7", {}, 0, 0.0),
        ("1 / 7", {}, 6, 0.142857),
    ],
)
def test_calculate_valid_expressions(expr: str, variables: dict[str, float], round_to: int, expected: float) -> None:
    res = run_tool("calculate", {"expression": expr, "variables": variables, "round_to": round_to, "label": "test"})
    assert isinstance(res, CalcResult)
    assert res.calculator == "expression"
    assert res.title == "test"
    assert res.summary["result"] == expected
    assert isinstance(res.summary["expression"], str) and res.summary["expression"]
    assert res.summary["label"] == "test"
    assert isinstance(res.summary["steps"], list) and len(res.summary["steps"]) <= 12
    assert res.schedule == []
    assert f"rounded to {round_to} dp" in res.assumptions[0]
    json.dumps(res.model_dump(), allow_nan=False)


def test_decimal_exactness_direct() -> None:
    rounded, normalised, steps = evaluate_expression("0.1 + 0.2", round_to=6)
    assert rounded == Decimal("0.300000")
    assert normalised == "0.1 + 0.2"
    assert steps == ["0.1 + 0.2 = 0.300000"]


def test_calculate_step_trace_and_cap() -> None:
    res = calculate("1100000 * 6.35 / 100", label="simple annual interest")
    assert res.summary["result"] == 69850.0
    assert len(res.summary["steps"]) == 2
    assert "69850.00" in res.summary["steps"][-1]

    # Many chained additions -> steps capped at 12
    long_expr = " + ".join(["1"] * 20)
    res2 = calculate(long_expr)
    assert res2.summary["result"] == 20.0
    assert len(res2.summary["steps"]) == 12


def test_calculate_default_title_and_zero_vars() -> None:
    res = run_tool("calculate", {"expression": "10 + 5"})
    assert res.title == "Calculation"
    assert res.summary["result"] == 15.0
    assert res.inputs == {"expression": "10 + 5", "variables": {}}


def test_calculate_min_max_no_space_commas() -> None:
    assert run_tool("calculate", {"expression": "min(1,2)"}).summary["result"] == 1.0
    assert run_tool("calculate", {"expression": "max(10,200)"}).summary["result"] == 200.0
    assert run_tool("calculate", {"expression": "pct(10,200)"}).summary["result"] == 5.0


# --------------------------------------------------------------------------------------------- Hostile inputs (20+)


@pytest.mark.parametrize(
    ("expr", "variables"),
    [
        ("__import__('os')", {}),
        ("__import__('os').system('ls')", {}),
        ("().__class__", {}),
        ("().__class__.__base__.__subclasses__()", {}),
        ('open("x")', {}),
        ("eval('1+1')", {}),
        ("exec('x=1')", {}),
        ("a.b", {"a": 1.0}),
        ("x[0]", {"x": 1.0}),
        ("lambda: 1", {}),
        ("(lambda x: x)(5)", {}),
        ("9**9**9", {}),
        ("10**10000", {}),
        ("10**100", {}),  # result > 1e15
        ("(10**7)**2", {}),  # base > 1e6
        ("1/0", {}),
        ("10 % 0", {}),
        ("10 // 0", {}),
        ("pct(10, 0)", {}),
        ("sqrt(-4)", {}),
        ("(-2)**0.5", {}),
        ("0**(-1)", {}),
        ("sum(i for i in range(9))", {}),
        ("[i for i in range(5)]", {}),
        ("'hello'", {}),
        ("b'bytes'", {}),
        ("True", {}),
        ("False + 1", {}),
        ("None", {}),
        ("1j + 2", {}),
        ("unknown_var + 1", {}),
        ("11,00,000", {}),
        ("1,000 + 500", {}),
        ("11,00,000 * 6.35 / 100", {}),
        ("round(1.2345, ndigits=2)", {}),
        ("abs(x=-5)", {"x": 5.0}),
        ("1" * 301, {}),
        ("(" * 30 + "1" + ")" * 30, {}),
        ("1 + " * 45 + "1", {}),  # > 120 AST nodes? Let's verify nesting/node guard
        ("[1, 2, 3]", {}),
        ("(1, 2)", {}),
        ("1 + [2, 3]", {}),
        ("min()", {}),
        ("sum(1, 2)", {}),
        ("1 < 2", {}),
        ("1 if True else 2", {}),
        ("f'{1+1}'", {}),
        ("", {}),
    ],
)
def test_calculate_rejects_hostile_expressions(expr: str, variables: dict[str, float]) -> None:
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": expr, "variables": variables})


def test_calculate_rejects_comma_with_helpful_message() -> None:
    with pytest.raises(ValueError, match="1100000"):
        calculate("11,00,000 * 6.35 / 100")
    with pytest.raises(ValueError, match="1100000"):
        calculate("1,000 + 500")


def test_calculate_rejects_too_many_or_bad_variables() -> None:
    # > 20 keys
    too_many = {f"v{i}": float(i) for i in range(21)}
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "v0 + v1", "variables": too_many})

    # Uppercase / invalid key
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "A + 1", "variables": {"A": 1.0}})
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "a + 1", "variables": {"1abc": 1.0}})

    # Bool / NaN / Inf / oversized value
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "x + 1", "variables": {"x": True}})
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "x + 1", "variables": {"x": float("nan")}})
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "x + 1", "variables": {"x": float("inf")}})
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calculate", {"expression": "x + 1", "variables": {"x": 1e14}})

    # Deeply nested parentheses (explicit depth check)
    deep = "1"
    for _ in range(28):
        deep = f"({deep} + 1)"
    with pytest.raises(ValueError, match="deep"):
        calculate(deep)

    # Extra key rejected by _ToolInput
    with pytest.raises(ValidationError):
        run_tool("calculate", {"expression": "1 + 1", "hack": "yes"})

    # round_to out of range or bool
    with pytest.raises(ValidationError):
        run_tool("calculate", {"expression": "1 + 1", "round_to": 7})
    with pytest.raises(ValidationError):
        run_tool("calculate", {"expression": "1 + 1", "round_to": True})
