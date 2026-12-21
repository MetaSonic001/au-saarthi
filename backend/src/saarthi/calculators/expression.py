"""Safe exact-decimal arithmetic expression evaluator (AST whitelist, zero eval/exec)."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from decimal import (
    ROUND_HALF_UP,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)

from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult

MAX_AST_NODES = 120
MAX_AST_DEPTH = 25
MAX_POW_EXP = Decimal("400")
MAX_POW_BASE = Decimal("1000000")
MAX_RESULT_MAG = Decimal("1e15")
MAX_INTERMEDIATE_MAG = Decimal("1e30")
MAX_STEPS = 12
DECIMAL_PREC = 50

_COMMA_NUMBER_RE = re.compile(r"\d,\d")
_BIN_OPS: dict[type[ast.operator], tuple[str, Callable[[Decimal, Decimal], Decimal]]] = {
    ast.Add: ("+", operator.add),
    ast.Sub: ("-", operator.sub),
    ast.Mult: ("*", operator.mul),
    ast.Div: ("/", operator.truediv),
    ast.Mod: ("%", operator.mod),
    ast.FloorDiv: ("//", operator.floordiv),
}
_SEQ_FUNCS = frozenset({"min", "max", "sum"})
_ALLOWED_FUNCS = frozenset({"round", "min", "max", "abs", "sum", "sqrt", "pct", "pct_of"})


def _to_dec(value: int | float | Decimal) -> Decimal:
    """Convert an int/float to an exact Decimal (rejecting bool and non-finite floats)."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite numeric value is not allowed.")
        return value
    if type(value) is bool or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a number, got {type(value).__name__}.")
    dec = Decimal(str(value))
    if not dec.is_finite():
        raise ValueError("Non-finite numeric value (NaN/Infinity) is not allowed.")
    return dec


def _format_dec(val: Decimal, dp: int) -> str:
    q = Decimal(1) if dp == 0 else Decimal(10) ** -dp
    return f"{val.quantize(q, rounding=ROUND_HALF_UP):f}"


def _format_compact(val: Decimal) -> str:
    if val == val.to_integral_value():
        return str(int(val))
    s = f"{val:f}".rstrip("0").rstrip(".")
    return s or "0"


def _check_depth_and_nodes(tree: ast.AST) -> None:
    node_count = 0

    def _walk(node: ast.AST, depth: int) -> None:
        nonlocal node_count
        node_count += 1
        if node_count > MAX_AST_NODES:
            raise ValueError(f"Expression is too complex (max {MAX_AST_NODES} AST nodes).")
        if depth > MAX_AST_DEPTH:
            raise ValueError(f"Expression is nested too deeply (max depth {MAX_AST_DEPTH}).")
        for child in ast.iter_child_nodes(node):
            _walk(child, depth + 1)

    _walk(tree, 0)


def _pow_dec(base: Decimal, exp: Decimal) -> Decimal:
    if abs(exp) > MAX_POW_EXP:
        raise ValueError(f"Exponent {exp} exceeds allowed limit (|exponent| <= {MAX_POW_EXP}).")
    if abs(base) > MAX_POW_BASE:
        raise ValueError(f"Power base {base} exceeds allowed limit (|base| <= {MAX_POW_BASE}).")
    if base == 0:
        if exp < 0:
            raise ValueError("Cannot raise 0 to a negative power (division by zero).")
        if exp == 0:
            return Decimal(1)
        return Decimal(0)
    try:
        if exp == exp.to_integral_value():
            result = base ** int(exp)
        else:
            if base < 0:
                raise ValueError("Cannot raise a negative number to a fractional power.")
            result = (exp * base.ln()).exp()
    except (Overflow, InvalidOperation, DivisionByZero) as exc:
        raise ValueError(f"Power calculation overflow or invalid operation: {exc}") from exc
    if not result.is_finite() or abs(result) > MAX_INTERMEDIATE_MAG:
        raise ValueError("Intermediate power result exceeds allowed magnitude.")
    return result


def _parse_expression(expression: str) -> ast.Expression:
    expr = expression.strip()
    if not expr:
        raise ValueError("Expression must not be empty.")
    if len(expr) > 300:
        raise ValueError("Expression exceeds maximum length of 300 characters.")
    depth = 0
    for ch in expr:
        if ch in "([":
            depth += 1
            if depth > MAX_AST_DEPTH:
                raise ValueError(f"Expression is nested too deeply (max depth {MAX_AST_DEPTH}).")
        elif ch in ")]":
            depth = max(0, depth - 1)
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        if _COMMA_NUMBER_RE.search(expr):
            raise ValueError("Commas are not allowed inside numbers; write 1100000 not 11,00,000.") from exc
        raise ValueError(f"Invalid expression syntax: {exc.msg}") from exc
    return tree


def _eval_numeric_node(
    node: ast.AST,
    env: dict[str, Decimal],
    steps: list[str],
    step_dp: int,
    *,
    allow_seq: bool = False,
) -> Decimal | list[Decimal]:
    if isinstance(node, ast.Expression):
        return _eval_numeric_node(node.body, env, steps, step_dp)

    if isinstance(node, ast.Constant):
        if type(node.value) is bool or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported literal type {type(node.value).__name__}; only plain numbers are allowed.")
        return _to_dec(node.value)

    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise ValueError("Only variable reads are allowed.")
        if node.id not in env:
            raise ValueError(f"Unknown variable '{node.id}'. Provide it in 'variables' or use a literal number.")
        return env[node.id]

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub)):
            raise ValueError(f"Unsupported unary operator {type(node.op).__name__}.")
        val = _expect_scalar(_eval_numeric_node(node.operand, env, steps, step_dp))
        return val if isinstance(node.op, ast.UAdd) else -val

    if isinstance(node, ast.BinOp):
        left = _expect_scalar(_eval_numeric_node(node.left, env, steps, step_dp))
        right = _expect_scalar(_eval_numeric_node(node.right, env, steps, step_dp))
        if isinstance(node.op, ast.Pow):
            res = _pow_dec(left, right)
            sym = "**"
        elif type(node.op) in _BIN_OPS:
            sym, fn = _BIN_OPS[type(node.op)]
            if isinstance(node.op, (ast.Div, ast.Mod, ast.FloorDiv)) and right == 0:
                raise ValueError("Division by zero is not allowed.")
            try:
                res = fn(left, right)
            except (DivisionByZero, InvalidOperation, Overflow) as exc:
                raise ValueError(f"Arithmetic error: {exc}") from exc
            if not res.is_finite() or abs(res) > MAX_INTERMEDIATE_MAG:
                raise ValueError("Intermediate result exceeds allowed magnitude.")
        else:
            raise ValueError(f"Unsupported binary operator {type(node.op).__name__}.")

        if len(steps) < MAX_STEPS:
            steps.append(f"{_format_compact(left)} {sym} {_format_compact(right)} = {_format_dec(res, step_dp)}")
        return res

    if isinstance(node, (ast.Tuple, ast.List)):
        if not allow_seq:
            if _COMMA_NUMBER_RE.search(ast.unparse(node)) or isinstance(node, ast.Tuple):
                raise ValueError(
                    "Tuple/list literals are only allowed as arguments to min, max, or sum. "
                    "Do not use commas in numbers (write 1100000 not 11,00,000)."
                )
            raise ValueError("List literals are only allowed as arguments to min, max, or sum.")
        return [_expect_scalar(_eval_numeric_node(elt, env, steps, step_dp)) for elt in node.elts]

    if isinstance(node, ast.Call):
        return _eval_call(node, env, steps, step_dp)

    raise ValueError(f"Unsupported expression element: {type(node).__name__}.")


def _expect_scalar(val: Decimal | list[Decimal]) -> Decimal:
    if isinstance(val, list):
        raise ValueError("Expected a single number, not a list/tuple.")
    return val


def _eval_call(
    node: ast.Call,
    env: dict[str, Decimal],
    steps: list[str],
    step_dp: int,
) -> Decimal:
    if not isinstance(node.func, ast.Name):
        raise ValueError("Only bare whitelisted function names are allowed (no attribute or dynamic calls).")
    if node.keywords:
        raise ValueError("Keyword arguments are not allowed in expressions.")
    name = node.func.id
    if name not in _ALLOWED_FUNCS:
        raise ValueError(f"Function '{name}' is not allowed. Allowed: {', '.join(sorted(_ALLOWED_FUNCS))}.")

    if name in _SEQ_FUNCS:
        if not node.args:
            raise ValueError(f"{name}() requires at least 1 argument.")
        if name == "sum":
            if len(node.args) not in (1, 2):
                raise ValueError("sum() accepts 1 iterable argument (and optional start value).")
            seq = _eval_numeric_node(node.args[0], env, steps, step_dp, allow_seq=True)
            if not isinstance(seq, list):
                raise ValueError("sum() first argument must be a list or tuple of numbers.")
            start = _expect_scalar(_eval_numeric_node(node.args[1], env, steps, step_dp)) if len(node.args) == 2 else Decimal(0)
            total = start
            for item in seq:
                total += item
            return total

        # min / max
        if len(node.args) == 1:
            arg = _eval_numeric_node(node.args[0], env, steps, step_dp, allow_seq=True)
            items = arg if isinstance(arg, list) else [arg]
            if not items:
                raise ValueError(f"{name}() argument must not be empty.")
        else:
            items = [_expect_scalar(_eval_numeric_node(a, env, steps, step_dp)) for a in node.args]
        return min(items) if name == "min" else max(items)

    args = [_expect_scalar(_eval_numeric_node(a, env, steps, step_dp)) for a in node.args]

    if name == "abs":
        if len(args) != 1:
            raise ValueError("abs() takes exactly 1 argument.")
        return abs(args[0])

    if name == "sqrt":
        if len(args) != 1:
            raise ValueError("sqrt() takes exactly 1 argument.")
        if args[0] < 0:
            raise ValueError("sqrt() cannot take a negative number.")
        return args[0].sqrt()

    if name == "round":
        if len(args) not in (1, 2):
            raise ValueError("round() takes 1 or 2 arguments: round(x) or round(x, n).")
        n = 0
        if len(args) == 2:
            n_dec = args[1]
            if n_dec != n_dec.to_integral_value():
                raise ValueError("round() precision n must be an integer.")
            n = int(n_dec)
            if n < 0 or n > 6:
                raise ValueError("round() precision n must be between 0 and 6.")
        q = Decimal(1) if n == 0 else Decimal(10) ** -n
        return args[0].quantize(q, rounding=ROUND_HALF_UP)

    if name == "pct":
        if len(args) != 2:
            raise ValueError("pct(part, whole) takes exactly 2 arguments.")
        part, whole = args
        if whole == 0:
            raise ValueError("Division by zero in pct(part, whole): whole cannot be 0.")
        return (part / whole) * Decimal(100)

    if name == "pct_of":
        if len(args) != 2:
            raise ValueError("pct_of(p, x) takes exactly 2 arguments.")
        p, x = args
        return (x * p) / Decimal(100)

    raise ValueError(f"Unsupported function '{name}'.")


def evaluate_expression(
    expression: str,
    variables: dict[str, float] | None = None,
    round_to: int = 2,
) -> tuple[Decimal, str, list[str]]:
    """Evaluate `expression` using exact Decimal arithmetic and a strict AST whitelist.

    Returns `(rounded_result, normalised_expression, steps)`.
    """
    if type(round_to) is bool or not isinstance(round_to, int) or round_to < 0 or round_to > 6:
        raise ValueError("round_to must be an integer between 0 and 6.")

    env: dict[str, Decimal] = {}
    if variables:
        if len(variables) > 20:
            raise ValueError("At most 20 variables are allowed.")
        for k, v in variables.items():
            if not isinstance(k, str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,30}", k):
                raise ValueError(f"Invalid variable name '{k}'. Must match ^[a-z_][a-z0-9_]{{0,30}}$.")
            dec = _to_dec(v)
            if abs(dec) > Decimal("1e13"):
                raise ValueError(f"Variable '{k}' exceeds allowed magnitude (|value| <= 1e13).")
            env[k] = dec

    tree = _parse_expression(expression)
    _check_depth_and_nodes(tree)
    normalised = ast.unparse(tree)
    steps: list[str] = []

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        raw = _expect_scalar(_eval_numeric_node(tree, env, steps, max(round_to, 2)))
        if not raw.is_finite() or abs(raw) > MAX_RESULT_MAG:
            raise ValueError(f"Result magnitude exceeds allowed limit (|result| <= {MAX_RESULT_MAG}).")
        q = Decimal(1) if round_to == 0 else Decimal(10) ** -round_to
        rounded = raw.quantize(q, rounding=ROUND_HALF_UP)

    return rounded, normalised, steps


def calculate(
    expression: str,
    variables: dict[str, float] | None = None,
    label: str = "",
    round_to: int = 2,
) -> CalcResult:
    """Evaluate a mathematical expression with exact decimal arithmetic and return a CalcResult.

    Summary keys:
      - `result`: float rounded to `round_to` decimal places (ROUND_HALF_UP)
      - `expression`: normalised expression string
      - `label`: description of what the number means
      - `steps`: bottom-up trace strings for up to 12 binary operations
    """
    vars_dict: dict[str, float] = dict(variables or {})
    rounded, normalised, steps = evaluate_expression(expression, vars_dict, round_to=round_to)

    return CalcResult(
        calculator="expression",
        title=label or "Calculation",
        inputs={
            "expression": expression,
            "variables": vars_dict,
        },
        rate_used=None,
        summary={
            "result": float(rounded),
            "expression": normalised,
            "label": label,
            "steps": steps,
        },
        schedule=[],
        tax_and_safety={},
        alternatives=[],
        assumptions=[f"Exact decimal arithmetic; rounded to {round_to} dp."],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[],
        interactive=None,
    )
