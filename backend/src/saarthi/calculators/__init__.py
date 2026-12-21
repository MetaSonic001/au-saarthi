"""Deterministic financial calculator suite for AU Saarthi (pure Python, no LLM dependency)."""

from saarthi.calculators.compare import compare_fd_vs_rd, compare_savings_vs_fd, plan_goal
from saarthi.calculators.deposits import (
    DEFAULT_DISCLAIMER,
    DICGC_LIMIT,
    RETAIL_FD_MAX_EXCLUSIVE,
    TDS_THRESHOLD_REGULAR,
    TDS_THRESHOLD_SENIOR,
    calc_fd,
    calc_fd_ladder,
    calc_fd_payout,
    calc_maturity_date,
    calc_premature_withdrawal,
    calc_rd,
    calc_savings_interest,
    calc_tds,
    dicgc_cover,
    discounted_monthly_rate,
    rd_monthly_for_goal,
)
from saarthi.calculators.expression import calculate
from saarthi.calculators.interest import calc_effective_yield, calc_simple_compound
from saarthi.calculators.loans import calc_emi, calc_loan_eligibility, calc_loan_prepayment
from saarthi.calculators.registry import TOOL_REGISTRY, ToolSpec, export_tool_schemas, get_tool, run_tool
from saarthi.calculators.schemas import CalcResult, CalculatorKind, CitationRef, ScheduleRow
from saarthi.calculators.tax import calc_post_tax_return, calc_real_return

__all__ = [
    "DEFAULT_DISCLAIMER",
    "DICGC_LIMIT",
    "RETAIL_FD_MAX_EXCLUSIVE",
    "TDS_THRESHOLD_REGULAR",
    "TDS_THRESHOLD_SENIOR",
    "TOOL_REGISTRY",
    "CalcResult",
    "CalculatorKind",
    "CitationRef",
    "ScheduleRow",
    "ToolSpec",
    "calc_effective_yield",
    "calc_emi",
    "calc_fd",
    "calc_fd_ladder",
    "calc_fd_payout",
    "calc_loan_eligibility",
    "calc_loan_prepayment",
    "calc_maturity_date",
    "calc_post_tax_return",
    "calc_premature_withdrawal",
    "calc_rd",
    "calc_real_return",
    "calc_savings_interest",
    "calc_simple_compound",
    "calc_tds",
    "calculate",
    "compare_fd_vs_rd",
    "compare_savings_vs_fd",
    "dicgc_cover",
    "discounted_monthly_rate",
    "export_tool_schemas",
    "get_tool",
    "plan_goal",
    "rd_monthly_for_goal",
    "run_tool",
]
