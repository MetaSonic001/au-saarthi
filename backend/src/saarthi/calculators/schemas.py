"""Unified Pydantic v2 result models shared by every calculator, tool fast path, and the widget."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_DISCLAIMER = "Illustration only, not financial or tax advice; actual figures per AU Small Finance Bank at booking."

CalculatorKind = Literal[
    "fd_cumulative",
    "fd_payout",
    "rd",
    "rd_goal",
    "emi",
    "loan_eligibility",
    "savings_interest",
    "savings_vs_fd",
    "goal_planner",
    "fd_vs_rd",
    "maturity_date",
    "fd_ladder",
    "premature_withdrawal",
    "tds",
    "expression",
    "loan_prepayment",
    "post_tax_return",
    "effective_yield",
    "real_return",
    "simple_compound",
    "loan_budget",
    "purchase_plan",
    "loan_options",
    "gold_loan",
    "study_loan",
    "sip",
]


class CitationRef(BaseModel):
    n: int
    url: str
    title: str
    section: str = ""
    quote: str
    effective: str | None = None
    highlight_url: str = ""


class ScheduleRow(BaseModel):
    period: int | str  # e.g. 1, "Q1", "Year 1", "Month 1", "Slab 1"
    label: str = ""  # e.g. "Months 1–12", "₹5L – ₹10L"
    opening: float | None = None
    deposit_or_emi: float | None = None
    principal: float | None = None
    interest: float
    closing: float | None = None
    rate_pct: float | None = None
    note: str = ""


class CalcResult(BaseModel):
    calculator: CalculatorKind
    title: str
    inputs: dict[str, Any]
    rate_used: dict[str, Any] | None = None  # {value, text, tenure_band, compounding, source: CitationRef | None}
    summary: dict[str, Any]
    kpis: list[dict[str, Any]] = Field(default_factory=list)  # headline figures: {label: {en, hi, hinglish}, value}
    schedule: list[ScheduleRow] = Field(default_factory=list)
    tax_and_safety: dict[str, Any] = Field(default_factory=dict)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    disclaimer: str = DEFAULT_DISCLAIMER
    citations: list[CitationRef] = Field(default_factory=list)
    interactive: dict[str, Any] | None = None
