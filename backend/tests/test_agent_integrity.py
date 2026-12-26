"""Honest figures from the agent: every rate comes from AU's table, and every number in a sum can be traced to a source."""

from __future__ import annotations

import ast
import json
import operator
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from saarthi.agent import (
    AgentRunner,
    EvidenceLedger,
    build_tool_guard,
    execute_agent_tool,
    should_run_agent,
)
from saarthi.agent.loop import _render_tool_fallback
from saarthi.agent.tools import ToolContext
from saarthi.calculators.deposits import calc_fd
from saarthi.calculators.registry import TOOL_REGISTRY, ToolSpec
from saarthi.calculators.schemas import CalcResult
from saarthi.domain import Lang
from saarthi.ops.config_store import default_config
from saarthi.providers.llm import FakeLLM, LLMResult, ToolCall
from saarthi.rag.engine import Engine
from saarthi.rag.verify import calc_result_numbers, verify_answer


class _FakeCalculateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    expression: str = Field(..., min_length=1, max_length=300)
    variables: dict[str, float] = Field(default_factory=dict)
    label: str = Field(default="")
    round_to: int = Field(default=2, ge=0, le=6)


_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.Pow: operator.pow,
}


def _safe_eval_contract(expression: str, variables: dict[str, float] | None = None, label: str = "", round_to: int = 2) -> CalcResult:
    """Minimal contract-matching stand-in used only before Wave 3A registers the real `calculate` tool."""
    env = {k: Decimal(str(v)) for k, v in (variables or {}).items()}
    tree = ast.parse(expression, mode="eval")

    def _eval(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -_eval(node.operand)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
            return +_eval(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
        raise ValueError(f"Unsupported expression node: {type(node).__name__}")

    val = round(float(_eval(tree)), round_to)
    return CalcResult(
        calculator="expression",
        title=label or "Calculated result",
        inputs={"expression": expression, "variables": dict(variables or {}), "label": label, "round_to": round_to},
        summary={"result": val, "expression": expression, "label": label, "steps": [f"{expression} = {val}"]},
        disclaimer="Illustration only.",
    )


@pytest.fixture
def ensure_calculate_tool(monkeypatch: pytest.MonkeyPatch) -> bool:
    """Ensure `calculate` exists in TOOL_REGISTRY; returns True if using Wave 3A's real implementation."""
    if "calculate" in TOOL_REGISTRY:
        return True
    monkeypatch.setitem(
        TOOL_REGISTRY,
        "calculate",
        ToolSpec(
            name="calculate",
            description="Safe Decimal expression evaluator for derived calculations.",
            input_model=_FakeCalculateInput,
            fn=_safe_eval_contract,
        ),
    )
    return False


# ------------------------------------------------------------------ 1. Deposit rate provenance gate
async def test_deposit_rate_gate_blocks_invented_rate_then_recovers(indexed: Any) -> None:
    fd = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    mat = round(fd.summary["maturity"])
    interest = round(fd.summary["total_interest"])

    script: list[LLMResult | dict[str, Any]] = [
        # 1. Invented rate -> must be rejected by rate gate
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(
                    id="c_bad",
                    name="calc_fd",
                    arguments={"principal": 500_000, "rate_pct": 7.1, "months": 24, "category": "senior"},
                )
            ],
        ),
        # 2. Recovers by calling lookup_rate
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(
                    id="c_rate",
                    name="lookup_rate",
                    arguments={"product": "fd", "tenure_months": 24, "category": "senior"},
                )
            ],
        ),
        # 3. Calls calc_fd with the real rate from lookup_rate
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(
                    id="c_ok",
                    name="calc_fd",
                    arguments={"principal": 500_000, "rate_pct": 7.50, "months": 24, "compounding": 4, "category": "senior"},
                )
            ],
        ),
        # 4. Final answer citing T2 and T3
        LLMResult(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": (
                        "AU's 24-month senior citizen FD rate is **7.50% p.a.** [T2]. "
                        f"On **₹5,00,000**, maturity is **₹{mat:,.0f}** with **₹{interest:,.0f}** in interest [T3]."
                    ),
                    "followups": [],
                }
            ),
            model="fake",
            finish_reason="stop",
        ),
    ]

    engine = Engine(indexed)
    runner = AgentRunner(FakeLLM(tool_script=script), engine.pages, engine.retriever, max_steps=6)
    ledger = EvidenceLedger()
    outcome = await runner.run(
        question="Calculate maturity for a ₹5 lakh senior citizen FD for 24 months",
        search_query="senior citizen FD 5 lakh 24 months",
        lang=Lang.EN,
        model="fake",
        cfg=default_config(),
        ledger=ledger,
        trusted_link=indexed.rules.is_trusted_link,
    )

    assert not outcome.fell_back
    assert outcome.answer is not None and outcome.answer.verified is True
    assert outcome.tool_trace[0]["error"] == "rate_not_grounded"
    assert "7.1%" in ledger.tools["T1"].summary
    assert "lookup_rate" in ledger.tools["T1"].summary
    assert outcome.tool_trace[1]["tool"] == "lookup_rate" and not outcome.tool_trace[1]["error"]
    assert outcome.tool_trace[2]["tool"] == "calc_fd" and not outcome.tool_trace[2]["error"]


async def test_deposit_rate_gate_retry_not_poisoned_by_dedupe(indexed: Any) -> None:
    engine = Engine(indexed)
    guard = build_tool_guard()
    ledger = EvidenceLedger()
    ctx = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=default_config(),
        ledger=ledger,
        question="Calculate maturity for ₹5 lakh senior citizen FD for 24 months",
    )

    # First attempt before lookup_rate -> blocked
    e1 = await execute_agent_tool("calc_fd", {"principal": 500_000, "rate_pct": 7.50, "months": 24, "category": "senior"}, ctx, guard)
    assert e1.error == "rate_not_grounded"

    # Now fetch published rate
    e2 = await execute_agent_tool("lookup_rate", {"product": "fd", "tenure_months": 24, "category": "senior"}, ctx, guard)
    assert not e2.error

    # Exact same calc_fd call must now succeed (not hit cached error!)
    e3 = await execute_agent_tool("calc_fd", {"principal": 500_000, "rate_pct": 7.50, "months": 24, "category": "senior"}, ctx, guard)
    assert not e3.error and not e3.deduped
    assert e3.calc_result is not None


async def test_deposit_rate_gate_ladder_premature_and_maturity_date(indexed: Any) -> None:
    engine = Engine(indexed)
    guard = build_tool_guard()
    ledger = EvidenceLedger(sources=[{"id": "S1", "text": "FD rates: 12 months 6.35% p.a., 24 months 7.25% p.a."}])
    ctx = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=default_config(),
        ledger=ledger,
        question="Check FD ladder and premature withdrawal",
    )

    # Ladder with one grounded rate (6.35%) and one invented rate (9.99%) fails naming 9.99%
    bad_ladder = await execute_agent_tool(
        "calc_fd_ladder",
        {"total_principal": 300_000, "rung_tenures_months": [12, 24], "rung_rates_pct": [6.35, 9.99]},
        ctx,
        guard,
    )
    assert bad_ladder.error == "rate_not_grounded"
    assert "9.99%" in bad_ladder.summary

    # Premature withdrawal checks both booked (7.25% grounded) and card rate (8.88% invented)
    bad_prem = await execute_agent_tool(
        "calc_premature_withdrawal",
        {"principal": 200_000, "booked_rate_pct": 7.25, "card_rate_for_elapsed_pct": 8.88, "elapsed_months": 6},
        ctx,
        guard,
    )
    assert bad_prem.error == "rate_not_grounded"
    assert "8.88%" in bad_prem.summary

    # Maturity date without rate bypasses rate gate
    ok_md = await execute_agent_tool("calc_maturity_date", {"start_date": "2026-12-21", "months": 12}, ctx, guard)
    assert not ok_md.error

    # Maturity date WITH ungrounded rate fails rate gate
    bad_md = await execute_agent_tool("calc_maturity_date", {"start_date": "2026-12-21", "months": 12, "principal": 100_000, "rate_pct": 8.4}, ctx, guard)
    assert bad_md.error == "rate_not_grounded"


# ------------------------------------------------------------------ 2. Loan rate provenance gate
async def test_loan_rate_gate_user_given_passes_invented_fails(indexed: Any) -> None:
    engine = Engine(indexed)
    guard = build_tool_guard()
    cfg = default_config()

    # User explicitly supplied 9.5% -> passes gate
    ctx_ok = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=cfg,
        ledger=EvidenceLedger(),
        question="EMI for ₹10 lakh loan for 5 years at 9.5%?",
    )
    ok_emi = await execute_agent_tool("calc_emi", {"principal": 1_000_000, "annual_rate_pct": 9.5, "months": 60}, ctx_ok, guard)
    assert not ok_emi.error and ok_emi.calc_result is not None

    # Invented 8.3% not in question/search_au/sources -> rejected
    ctx_bad = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=cfg,
        ledger=EvidenceLedger(),
        question="EMI for ₹10 lakh loan for 5 years?",
    )
    bad_emi = await execute_agent_tool("calc_emi", {"principal": 1_000_000, "annual_rate_pct": 8.3, "months": 60}, ctx_bad, guard)
    assert bad_emi.error == "rate_not_grounded"
    assert "8.3%" in bad_emi.summary

    # Loan rate appearing in a source sentence passes gate
    ctx_src = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=cfg,
        ledger=EvidenceLedger(sources=[{"id": "S1", "text": "Indicative car loan rate starts at 9.25% p.a."}]),
        question="EMI for ₹5 lakh car loan for 3 years?",
    )
    ok_src = await execute_agent_tool("calc_emi", {"principal": 500_000, "annual_rate_pct": 9.25, "months": 36}, ctx_src, guard)
    assert not ok_src.error


# ------------------------------------------------------------------ 3. `calculate` traceability
async def test_calculate_traceability_blocks_laundered_and_allows_traceable(indexed: Any, ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    engine = Engine(indexed)
    guard = build_tool_guard()
    ledger = EvidenceLedger()
    ctx = ToolContext(
        reader=engine.pages,
        retriever=engine.retriever,
        cfg=default_config(),
        ledger=ledger,
        question="If I invest ₹5 lakh for 24 months as a senior citizen, how much more than principal do I earn?",
    )

    # Laundered literal inside expression -> rejected
    bad_lit = await execute_agent_tool(
        "calculate",
        {"expression": "p + 12345", "variables": {"p": 500_000}, "label": "Fake total"},
        ctx,
        guard,
    )
    assert bad_lit.error == "untraceable_number"
    assert "12345" in bad_lit.summary

    # Laundered value inside variables -> rejected
    bad_var = await execute_agent_tool(
        "calculate",
        {"expression": "a - b", "variables": {"a": 500_000, "b": 43210}, "label": "Fake diff"},
        ctx,
        guard,
    )
    assert bad_var.error == "untraceable_number"
    assert "43210" in bad_var.summary

    # Traceable workflow: lookup_rate -> calc_fd -> calculate using tool output variables
    lr = await execute_agent_tool("lookup_rate", {"product": "fd", "tenure_months": 24, "category": "senior"}, ctx, guard)
    assert not lr.error
    fd_ev = await execute_agent_tool("calc_fd", {"principal": 500_000, "rate_pct": 7.50, "months": 24, "category": "senior"}, ctx, guard)
    assert not fd_ev.error and fd_ev.calc_result is not None
    mat = round(fd_ev.calc_result.summary["maturity"])

    calc_ev = await execute_agent_tool(
        "calculate",
        {"expression": "(mat - principal) / 12", "variables": {"mat": mat, "principal": 500_000}, "label": "Avg interest per month"},
        ctx,
        guard,
    )
    assert not calc_ev.error and calc_ev.calc_result is not None
    per_month = calc_ev.calc_result.summary["result"]

    ans_txt = f"Maturity is **₹{mat:,.0f}** [{fd_ev.tid}]. That averages **₹{per_month:,.2f}** per month [{calc_ev.tid}]."
    vres = verify_answer(
        ans_txt,
        extra_texts=[],
        sources=ledger.sources_text_map(),
        neighbours={},
        question=ctx.question,
        trusted_link=lambda _u: True,
        tool_numbers=ledger.tool_numbers_map(),
    )
    assert vres.ok, vres.problems


# ------------------------------------------------------------------ 4. Verifier: mental-math & derived numbers
def test_verifier_detects_derived_difference_and_pct_spread() -> None:
    t1 = {"total_interest": 37_000.0}
    t2 = {"total_interest": 71_543.0}
    tool_nums = {
        "T1": calc_result_numbers({"summary": t1}),
        "T2": calc_result_numbers({"summary": t2}),
    }

    ans = "Savings earns ₹37,000 [T1] and FD earns ₹71,543 [T2]. That is ₹34,543 more with FD [T2]."
    vres = verify_answer(
        ans,
        extra_texts=[],
        sources={},
        neighbours={},
        question="Should I keep ₹11 lakh in savings or FD?",
        trusted_link=lambda _u: True,
        tool_numbers=tool_nums,
    )
    assert not vres.ok
    assert any("derived number 34,543 not computed by a tool (use calculate)" in p for p in vres.problems), vres.problems

    # Rate spread mental math: 7.50% - 7.00% = 0.5%
    sources = {"S1": "Regular rate is 7.00% p.a. Senior citizen rate is 7.50% p.a."}
    ans_pct = "Senior citizens get 7.50% vs 7.00% regular [S1]. That is 0.5% extra [S1]."
    vres_pct = verify_answer(
        ans_pct,
        extra_texts=[],
        sources=sources,
        neighbours={},
        question="Senior vs regular rate difference",
        trusted_link=lambda _u: True,
        tool_numbers={},
    )
    assert not vres_pct.ok
    assert any("derived number 0.5% not computed by a tool (use calculate)" in p for p in vres_pct.problems), vres_pct.problems


def test_verifier_agent_mode_rejects_ungrounded_inr_and_pct() -> None:
    fd = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    tool_nums = {"T1": calc_result_numbers(fd)}

    res = verify_answer(
        "Your FD earns ₹99,999 at 8.15% p.a. [T1].",
        extra_texts=[],
        sources={},
        neighbours={},
        question="5 lakh senior FD for 24 months",
        trusted_link=lambda _u: True,
        tool_numbers=tool_nums,
    )
    assert not res.ok
    assert "8.15%" in res.unsupported_numbers
    assert any("99,999" in x for x in res.unsupported_numbers)


# ------------------------------------------------------------------ 5. Self-repair loop
async def test_repair_loop_calls_calculate_and_passes(indexed: Any, ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    fd_reg = calc_fd(principal=500_000, rate_pct=7.00, months=24, compounding=4, category="regular")
    fd_sen = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    reg_mat = round(fd_reg.summary["maturity"])
    sen_mat = round(fd_sen.summary["maturity"])
    diff = sen_mat - reg_mat

    script: list[LLMResult | dict[str, Any]] = [
        # Step 1: lookup_rate (senior table includes regular/senior rows)
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[ToolCall(id="c1", name="lookup_rate", arguments={"product": "fd", "tenure_months": 24, "category": "senior"})],
        ),
        # Step 2: calculate both regular & senior FD (using source-grounded rates)
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(id="c2", name="calc_fd", arguments={"principal": 500_000, "rate_pct": 7.00, "months": 24, "compounding": 4, "category": "regular"}),
                ToolCall(id="c3", name="calc_fd", arguments={"principal": 500_000, "rate_pct": 7.50, "months": 24, "compounding": 4, "category": "senior"}),
            ],
        ),
        # Step 3: draft answer computes diff MENTALLY -> verifier rejects & triggers repair!
        LLMResult(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": (
                        f"Regular maturity is **₹{reg_mat:,.0f}** [T2] and senior maturity is **₹{sen_mat:,.0f}** [T3]. "
                        f"Senior citizens earn **₹{diff:,.0f}** more [T3]."
                    ),
                    "followups": [],
                }
            ),
            model="fake",
            finish_reason="stop",
        ),
        # Step 4: after repair message, model calls `calculate`
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(
                    id="c4",
                    name="calculate",
                    arguments={"expression": "sen - reg", "variables": {"sen": sen_mat, "reg": reg_mat}, "label": "Extra for senior citizen"},
                )
            ],
        ),
        # Step 5: final answer cites [T4] for the diff -> PASSES!
        LLMResult(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": (
                        f"Regular maturity is **₹{reg_mat:,.0f}** [T2] and senior maturity is **₹{sen_mat:,.0f}** [T3]. "
                        f"Senior citizens earn **₹{diff:,.0f}** more [T4]."
                    ),
                    "followups": [],
                }
            ),
            model="fake",
            finish_reason="stop",
        ),
    ]

    engine = Engine(indexed)
    llm = FakeLLM(tool_script=script)
    runner = AgentRunner(llm, engine.pages, engine.retriever, max_steps=6)
    ledger = EvidenceLedger(sources=[{"id": "S1", "text": "24 month FD: regular 7.00%, senior citizen 7.50%."}])
    outcome = await runner.run(
        question="Compare ₹5 lakh FD for 24 months regular vs senior citizen — how much extra does senior earn?",
        search_query="compare FD regular vs senior 24 months 5 lakh",
        lang=Lang.EN,
        model="fake",
        cfg=default_config(),
        ledger=ledger,
        trusted_link=indexed.rules.is_trusted_link,
    )

    assert not outcome.fell_back
    assert outcome.repairs == 1
    assert outcome.answer is not None and outcome.answer.verified is True
    assert any(t["tool"] == "calculate" and not t["error"] for t in outcome.tool_trace)
    # Confirm the repair prompt actually mentioned derived number + calculate
    repair_msgs = [
        m["content"] for call in llm.calls for m in call["messages"] if m.get("role") == "user" and "failed verification" in str(m.get("content", ""))
    ]
    assert repair_msgs
    assert "derived number" in repair_msgs[0]
    assert "calculate" in repair_msgs[0]


async def test_repair_loop_happens_at_most_once(indexed: Any) -> None:
    fd = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    bad_ans = json.dumps({"answerable": True, "answer": "You earn **₹9,99,999** [T2].", "followups": []})
    script: list[LLMResult | dict[str, Any]] = [
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[ToolCall(id="c1", name="lookup_rate", arguments={"product": "fd", "tenure_months": 24, "category": "senior"})],
        ),
        LLMResult(
            text="",
            model="fake",
            finish_reason="tool_calls",
            tool_calls=[ToolCall(id="c2", name="calc_fd", arguments={"principal": 500_000, "rate_pct": 7.50, "months": 24, "category": "senior"})],
        ),
        LLMResult(text=bad_ans, model="fake", finish_reason="stop"),
        # Second bad answer after the single repair -> must NOT repair a second time!
        LLMResult(text=bad_ans, model="fake", finish_reason="stop"),
    ]

    engine = Engine(indexed)
    runner = AgentRunner(FakeLLM(tool_script=script), engine.pages, engine.retriever, max_steps=6)
    outcome = await runner.run(
        question="Calculate ₹5 lakh senior citizen FD for 24 months",
        search_query="senior FD 5 lakh 24 months",
        lang=Lang.EN,
        model="fake",
        cfg=default_config(),
        ledger=EvidenceLedger(),
    )

    assert outcome.repairs == 1
    assert outcome.reason == "verify_failed_tool_fallback"
    assert outcome.answer is not None and outcome.answer.verified is True
    assert "5,80,111" in outcome.answer.text
    assert round(fd.summary["maturity"]) == 580_111


# ------------------------------------------------------------------ 6. Hindi / Indian grouping
def test_hindi_indian_grouping_and_devanagari_verify() -> None:
    fd = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    mat = round(fd.summary["maturity"])
    interest = round(fd.summary["total_interest"])
    tool_nums = {"T1": calc_result_numbers(fd)}

    # Indian grouping in Latin digits with Devanagari prose + danda
    ans_hi = f"₹5,00,000 की सीनियर सिटीजन FD पर मैच्योरिटी राशि **₹{mat:,.0f}** और ब्याज **₹{interest:,.0f}** है [T1]।"
    res_hi = verify_answer(
        ans_hi,
        extra_texts=[],
        sources={},
        neighbours={},
        question="₹5 लाख की सीनियर सिटीजन FD 24 महीने के लिए",
        trusted_link=lambda _u: True,
        lang="hi",
        tool_numbers=tool_nums,
    )
    assert res_hi.ok, res_hi.problems

    # Indian grouping with ₹11,00,000 and Devanagari digits
    savings_nums = {"T1": {1_100_000.0, 37_000.0}}
    ans_deva = "₹११,००,००० के बैलेंस पर सालाना ब्याज **₹३७,०००** है [T1]।"
    res_deva = verify_answer(
        ans_deva,
        extra_texts=[],
        sources={},
        neighbours={},
        question="₹11 लाख पर सेविंग्स ब्याज कितना है?",
        trusted_link=lambda _u: True,
        lang="hi",
        tool_numbers=savings_nums,
    )
    assert res_deva.ok, res_deva.problems


# ------------------------------------------------------------------ 7. `should_run_agent` triggers & fallback card
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is the total after tax on ₹5 lakh?", True),
        ("What is the difference on 10 lakh?", True),
        ("How long to double ₹1 lakh?", True),
        ("₹10 lakh par kitne saal lagenge?", True),
        ("₹5 lakh ka kitna milega?", True),
        ("₹2 lakh टैक्स के बाद?", True),
        ("₹50000 बचत कितनी?", True),
        ("Effective yield on 7.5% FD", True),
        ("Prepay ₹2 lakh on my home loan", True),
        ("What is inflation?", False),
        ("Tell me about AU Bank branches", False),
    ],
)
def test_should_run_agent_broadened_triggers(question: str, expected: bool) -> None:
    assert should_run_agent(question) is expected


def test_fallback_card_prefers_non_expression_and_includes_calculate_bullet(ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    ledger = EvidenceLedger()
    fd = calc_fd(principal=500_000, rate_pct=7.50, months=24, compounding=4, category="senior")
    ledger.add_tool("calc_fd", {"principal": 500_000, "rate_pct": 7.50, "months": 24}, fd.title, calc_result=fd)
    expr = TOOL_REGISTRY["calculate"].fn(expression="80111 - 37000", label="Extra over savings")
    ledger.add_tool("calculate", {"expression": "80111 - 37000", "label": "Extra over savings"}, expr.title, calc_result=expr)

    ans = _render_tool_fallback(ledger, Lang.EN, lambda _u: True)
    assert ans is not None
    assert ans.verified is True
    assert fd.title in ans.text
    assert "**Extra over savings:**" in ans.text
    assert "43,111" in ans.text


def test_should_run_agent_live_regression_queries() -> None:
    assert should_run_agent("I have ₹15 lakh and want monthly income.") is True
    assert should_run_agent("What is monthly income?") is False
    assert should_run_agent("What is my post-tax return on a ₹5 lakh 1-year FD if I am in the 30% tax slab?") is True
    assert should_run_agent("Calculate the effective annual yield on AU's 2-year FD") is True
    assert should_run_agent("What is the real return on AU's 2-year FD if inflation is 6%?") is True
    assert should_run_agent("If I prepay ₹2 lakh after 1 year on my ₹20 lakh home loan at 9% for 20 years, how much does my EMI drop?") is True


def test_missing_slots_for_excludes_advanced_calculators() -> None:
    from saarthi.agent.state import extract_slots_from_text, missing_slots_for

    for q in (
        "If I prepay ₹2 lakh after 1 year on my ₹20 lakh home loan at 9% for 20 years, how much does my EMI drop?",
        "Calculate the effective annual yield on AU's 2-year FD",
        "What is the real return on AU's 2-year FD if inflation is 6%?",
        "What is my post-tax return on a ₹5 lakh 1-year FD if I am in the 30% tax slab?",
    ):
        slots = extract_slots_from_text(q)
        assert missing_slots_for(q, slots, is_followup=False) == [], f"should not hijack: {q}"


def test_fastpaths_exclude_agent_only_math_and_tenure_singular() -> None:
    from types import SimpleNamespace

    from saarthi.rag import rate_overview as ro
    from saarthi.rag import tool_fastpaths as tf

    assert ro.tenure_rate_asked("What is the real return on AU's 2-year FD if inflation is 6%?") is None
    assert ro.tenure_rate_asked("Calculate the effective annual yield on AU's 2-year FD") is None
    assert ro.product_asked("What is my post-tax return on an FD?") is None
    assert ro.calc_asked("What is my post-tax return on a ₹5 lakh 1-year FD if I am in the 30% tax slab?") is None
    assert ro.compare_asked("Which FD gives the best post-tax return for ₹5 lakh?") is None
    assert tf.emi_asked("If I prepay ₹2 lakh after 1 year on my ₹20 lakh home loan at 9% for 20 years, how much does my EMI drop?") is None
    assert tf.emi_without_rate_asked("If I prepay ₹2 lakh on my ₹20 lakh home loan for 20 years, what happens to EMI?") is None
    assert ro._tenure(SimpleNamespace(tenure="18 Months 1 Days to 24 Months")) == "18 months 1 day to 24 months"  # type: ignore[arg-type]
    assert ro._tenure(SimpleNamespace(tenure="1 Months 1 Days to 3 Months")) == "1 month 1 day to 3 months"  # type: ignore[arg-type]


def test_verify_answer_accepts_inr_for_plain_question_amount() -> None:
    res = verify_answer(
        "Monthly instalment is **₹5,000** for 24 months. [T1]",
        extra_texts=[],
        sources={},
        neighbours={},
        question="RD of 5000 per month for 24 months maturity",
        trusted_link=lambda _u: True,
        tool_numbers={"T1": {24.0, 129437.11}},
        require_citation=True,
    )
    assert res.ok, f"expected ok, got {res.problems}"


def test_render_tool_fallback_formats_all_new_calculators(ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    from saarthi.calculators.interest import calc_effective_yield
    from saarthi.calculators.loans import calc_loan_prepayment
    from saarthi.calculators.tax import calc_post_tax_return, calc_real_return

    # Real return with tiny decimal expression output must show 1.90% and never ₹0.02.
    ledger_rr = EvidenceLedger()
    rr = calc_real_return(nominal_rate_pct=7.0, inflation_pct=5.0)
    ledger_rr.add_tool("calc_real_return", {"nominal_rate_pct": 7.0, "inflation_pct": 5.0}, rr.title, calc_result=rr)
    expr = TOOL_REGISTRY["calculate"].fn(expression="(1.07 / 1.05) - 1", label="inflation-adjusted real return")
    ledger_rr.add_tool("calculate", {"expression": "(1.07 / 1.05) - 1", "label": "inflation-adjusted real return"}, expr.title, calc_result=expr)
    ans_rr = _render_tool_fallback(ledger_rr, Lang.EN, lambda _u: True)
    assert ans_rr is not None
    assert "1.90%" in ans_rr.text
    assert "₹0.02" not in ans_rr.text

    # Prepayment fallback shows interest_saved and months_saved.
    ledger_pp = EvidenceLedger()
    pp = calc_loan_prepayment(principal=2_000_000, annual_rate_pct=9.0, months=240, prepayment_amount=200_000, prepayment_after_month=12, mode="both")
    ledger_pp.add_tool("calc_loan_prepayment", {}, pp.title, calc_result=pp)
    ans_pp = _render_tool_fallback(ledger_pp, Lang.EN, lambda _u: True)
    assert ans_pp is not None
    assert "Interest saved" in ans_pp.text
    assert "Months saved" in ans_pp.text
    assert "50 months" in ans_pp.text

    # Post-tax return fallback shows post-tax interest and yield.
    ledger_pt = EvidenceLedger()
    pt = calc_post_tax_return(interest=31_750, principal=500_000, months=12, tax_slab_pct=30)
    ledger_pt.add_tool("calc_post_tax_return", {}, pt.title, calc_result=pt)
    ans_pt = _render_tool_fallback(ledger_pt, Lang.EN, lambda _u: True)
    assert ans_pt is not None
    assert "Post-tax interest" in ans_pt.text
    assert "Post-tax yield" in ans_pt.text
    assert "%" in ans_pt.text

    # Effective yield fallback shows effective annual yield.
    ledger_ey = EvidenceLedger()
    ey = calc_effective_yield(rate_pct=7.25, compounding=4, months=12)
    ledger_ey.add_tool("calc_effective_yield", {}, ey.title, calc_result=ey)
    ans_ey = _render_tool_fallback(ledger_ey, Lang.EN, lambda _u: True)
    assert ans_ey is not None
    assert "7.45%" in ans_ey.text


def test_ledger_cards_filters_helper_expression_when_primary_exists(ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    from saarthi.domain import Card

    ledger = EvidenceLedger()
    expr = TOOL_REGISTRY["calculate"].fn(expression="100 + 50", label="Sum")
    ledger.add_tool(
        "calculate",
        {"expression": "100 + 50"},
        expr.title,
        calc_result=expr,
        card=Card(type="calc_result", title=expr.title, data={"calculator": "expression"}),
    )
    # Only expression card exists -> kept.
    assert [c.data["calculator"] for c in ledger.cards()] == ["expression"]

    fd = calc_fd(principal=500_000, rate_pct=7.25, months=24, compounding=4, category="regular")
    ledger.add_tool("calc_fd", {}, fd.title, calc_result=fd, card=Card(type="calc_result", title=fd.title, data={"calculator": "fd_cumulative"}))
    # Primary card exists -> helper expression card dropped; tools dict untouched.
    assert [c.data["calculator"] for c in ledger.cards()] == ["fd_cumulative"]
    assert len(ledger.tools) == 2


@pytest.mark.asyncio
async def test_calc_real_return_rate_gate(ensure_calculate_tool: bool) -> None:
    _ = ensure_calculate_tool
    guard = build_tool_guard()
    dummy_reader: Any = object()
    dummy_retriever: Any = object()

    # Ungrounded rate when not in question or lookup_rate -> rejected.
    ctx_bad = ToolContext(
        reader=dummy_reader,
        retriever=dummy_retriever,
        cfg={},
        ledger=EvidenceLedger(),
        question="What is the real return on AU's 2-year FD if inflation is 6%?",
    )
    ev_bad = await execute_agent_tool("calc_real_return", {"nominal_rate_pct": 7.25, "inflation_pct": 6.0}, ctx_bad, guard)
    assert ev_bad.error == "rate_not_grounded"

    # Explicit rate in user question ("7% ब्याज") -> allowed without lookup_rate.
    ctx_ok = ToolContext(
        reader=dummy_reader,
        retriever=dummy_retriever,
        cfg={},
        ledger=EvidenceLedger(),
        question="अगर मेरी FD पर 7% ब्याज मिलता है और महंगाई 5% है, तो असली रिटर्न कितना होगा?",
    )
    ev_ok = await execute_agent_tool("calc_real_return", {"nominal_rate_pct": 7.0, "inflation_pct": 5.0}, ctx_ok, guard)
    assert ev_ok.error is None
    assert ev_ok.calc_result is not None
    assert ev_ok.calc_result.summary["real_rate_pct"] == pytest.approx(1.90, abs=0.01)


def test_finalize_strips_generic_headings_and_bolds_custom_headings() -> None:
    dummy_reader: Any = object()
    dummy_retriever: Any = object()
    runner = AgentRunner(FakeLLM([]), dummy_reader, dummy_retriever)
    ledger = EvidenceLedger()
    ledger.add_tool("calc_effective_yield", {}, "Effective Yield", verified_numbers={7.25, 7.45})
    raw = "## Result\n\n### Summary breakdown\n- Effective yield is **7.45%** on **7.25%** nominal. [T1]"
    ans, probs = runner._finalize_with_problems(raw, ledger, "7.25% effective yield", Lang.EN, lambda _u: True)
    assert ans is not None, f"unexpected problems: {probs}"
    assert "##" not in ans.text
    assert "**Summary breakdown**" in ans.text
    assert "7.45%" in ans.text


async def test_monthly_payout_uses_aus_printed_rate_once(indexed: Any) -> None:
    """AU prints 7.55% for monthly payouts on a 30-month FD, already lowered from 7.60%. ₹15 lakh must pay ₹9,437.50 a month, also
    when the model passes 7.55% as if it were the full rate (it used to be lowered twice, to ₹9,379)."""
    from saarthi.agent.tools import _run_calc_tool

    ledger = EvidenceLedger()
    for variant, rate in (("retail", 7.60), ("monthly", 7.55)):
        rows = [{"tenure": "24 Months 1 Day to 30 Months", "rate": rate, "months": [24.03, 30.0]}]
        data = {"product": "fd", "category": "regular", "variant": variant, "rate_pct": rate, "table_rows": rows}
        ledger.add_tool("lookup_rate", {"payout": variant}, "", data=data, verified_numbers={rate})
    engine = Engine(indexed)
    ctx = ToolContext(reader=engine.pages, retriever=engine.retriever, cfg=default_config(), ledger=ledger, question="monthly income from 15 lakh")
    ev = await _run_calc_tool("calc_fd_payout", {"principal": 1_500_000, "months": 30, "quarterly_rate_pct": 7.55, "payout": "monthly"}, ctx)
    assert not ev.error and ev.calc_result is not None
    assert ev.calc_result.summary["periodic_payout"] == 9437.5
