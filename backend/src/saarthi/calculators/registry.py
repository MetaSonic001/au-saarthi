"""Tool metadata registry with Pydantic v2 validation and JSON-schema export for LLM function calling."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from saarthi.calculators.compare import compare_fd_vs_rd, compare_savings_vs_fd, plan_goal
from saarthi.calculators.deposits import (
    calc_fd,
    calc_fd_ladder,
    calc_fd_payout,
    calc_maturity_date,
    calc_premature_withdrawal,
    calc_rd,
    calc_savings_interest,
    calc_tds,
    rd_monthly_for_goal,
)
from saarthi.calculators.expression import calculate
from saarthi.calculators.interest import calc_effective_yield, calc_simple_compound
from saarthi.calculators.loans import calc_emi, calc_loan_eligibility, calc_loan_prepayment
from saarthi.calculators.schemas import CalcResult
from saarthi.calculators.tax import calc_post_tax_return, calc_real_return

_VAR_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,30}$")
_TaxSlab = Literal[0, 5, 10, 15, 20, 25, 30]
_Freq = Literal[0, 1, 2, 4, 12]

_Rate = Annotated[float, Field(ge=0, le=25)]
_LoanRate = Annotated[float, Field(ge=0, le=40)]
_Compounding = Annotated[int, Field(ge=0, le=12, description="Compounding periods per year (4 = quarterly, 0 = simple).")]


class _ToolInput(BaseModel):
    """Strict base for LLM-supplied tool arguments: no unknown keys, no NaN/Inf, no bools posing as numbers."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _reject_bool_numbers(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for name, field in cls.model_fields.items():
                value = data.get(name)
                if isinstance(value, bool) and field.annotation is not bool:
                    raise ValueError(f"{name} must be a number, not a boolean")
        return data


class CalcFdInput(_ToolInput):
    principal: float = Field(..., gt=0, le=1e10, description="Deposit amount in INR (₹1,000 to < ₹3 crore for retail FD).")
    rate_pct: float | None = Field(
        default=None, ge=0, le=25, description="Leave out to use AU's published rate for this tenure and category. Only a rate the customer named goes here."
    )
    months: float | None = Field(
        default=None, gt=0, le=120, description="Tenure in months, up to 120. If the money stays longer, use 120 (AU's longest) and say so."
    )
    days: int | None = Field(default=None, ge=1, le=3650, description="Exact tenure in days (7 to 3650).")
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular", description="Customer category.")
    tenure_band: str = Field(default="", description="Matched AU tenure band label.")
    tax_saver: bool = Field(default=False, description="True for 5-year (60-month) Tax-Saver FD.")
    nri: bool = Field(default=False, description="True for NRE/NRO deposits (senior bonus is resident-only).")

    @model_validator(mode="after")
    def _one_tenure(self) -> CalcFdInput:
        if (self.months is None) == (self.days is None):
            raise ValueError("give exactly one of months or days")
        return self


class CalcFdPayoutInput(_ToolInput):
    principal: float = Field(..., gt=0, le=1e10, description="Deposit amount in INR (₹1,000 to < ₹3 crore).")
    months: float = Field(..., gt=0, le=120, description="Tenure in months (> 3 for monthly payout).")
    quarterly_rate_pct: float | None = Field(default=None, ge=0, le=25, description="Leave out: AU's published rate for this tenure and category is used.")
    payout: Literal["monthly", "quarterly", "half_yearly", "annual"] = Field(default="monthly")
    monthly_rate_pct: float | None = Field(default=None, ge=0, le=25, description="Leave out: AU's published monthly-payout rate is used.")
    category: Literal["regular", "senior"] = Field(default="regular")
    tenure_band: str = Field(default="")
    nri: bool = Field(default=False)


class CalcRdInput(_ToolInput):
    monthly_deposit: float = Field(..., ge=100, le=500_000, description="Monthly instalment in INR.")
    months: int = Field(
        ...,
        ge=3,
        le=120,
        description="Whole number of months, 3 to 120. If they save for longer, use 120 (AU's longest) and say it is what they have after 10 years.",
    )
    rate_pct: float | None = Field(
        default=None, ge=0, le=25, description="Leave out to use AU's published rate for this tenure and category. Only a rate the customer named goes here."
    )
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular")
    tenure_band: str = Field(default="")
    nri: bool = Field(default=False)


class RdGoalInput(_ToolInput):
    target: float = Field(..., ge=1_000, le=1e10, description="Target maturity amount in INR.")
    months: int = Field(..., ge=3, le=120, description="Whole number of months (3 to 120).")
    rate_pct: float | None = Field(default=None, ge=0, le=25, description="Annual RD interest rate. Leave out for AU's published rate.")
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular")
    tenure_band: str = Field(default="")


class CalcSavingsInput(_ToolInput):
    balance: float = Field(..., ge=0, le=1e11, description="Account balance in INR.")
    days_in_month: int = Field(default=30, ge=28, le=31, description="Days in month for monthly credit estimate.")
    category: Literal["regular", "senior"] = Field(default="regular")


class CalcPrematureInput(_ToolInput):
    principal: float = Field(..., gt=0, le=1e10, description="Original FD principal in INR.")
    booked_rate_pct: float | None = Field(
        default=None, ge=0, le=25, description="Rate it was booked at, only if they said it; otherwise AU's published rate is used."
    )
    card_rate_for_elapsed_pct: float | None = Field(default=None, ge=0, le=25, description="Leave out: AU's published rate for the time held is used.")
    elapsed_days: int | None = Field(default=None, ge=0)
    elapsed_months: float | None = Field(default=None, ge=0)
    original_days: int | None = Field(default=None, gt=0)
    original_months: float | None = Field(default=None, gt=0, le=120, description="The full tenure it was booked for.")
    category: Literal["regular", "senior"] = Field(default="regular")
    penalty_pct: float = Field(default=1.0, ge=0, le=5)
    compounding: _Compounding = 4
    tax_saver: bool = Field(default=False)


class CalcTdsInput(_ToolInput):
    annual_interest: float = Field(..., ge=0, le=1e10, description="Total aggregate FY deposit interest across AU in INR.")
    category: Literal["regular", "senior"] = Field(default="regular")
    pan_operative: bool = Field(default=True, description="False if PAN is missing or not linked to Aadhaar.")
    form_15gh_submitted: bool = Field(default=False, description="True if eligible Form 15G/15H (Form 121) submitted.")


class CalcMaturityDateInput(_ToolInput):
    start_date: str = Field(..., description="Booking date in ISO format YYYY-MM-DD.")
    months: int = Field(default=0, ge=0, le=120)
    days: int = Field(default=0, ge=0, le=3650)
    principal: float | None = Field(default=None, gt=0)
    rate_pct: float | None = Field(default=None, ge=0, le=25)
    compounding: _Compounding = 4


class CalcFdLadderInput(_ToolInput):
    total_principal: float = Field(..., gt=0, le=1e10, description="Total amount in INR split across 2–5 rungs.")
    rung_tenures_months: list[int] = Field(..., min_length=2, max_length=5)
    rung_rates_pct: list[_Rate] = Field(..., min_length=2, max_length=5)
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular")
    single_fd_rate_pct: float | None = Field(default=None, ge=0, le=25)


class CalcEmiInput(_ToolInput):
    principal: float = Field(..., ge=10_000, le=100_000_000, description="Loan principal in INR.")
    annual_rate_pct: float = Field(..., ge=0, le=40, description="Annual reducing-balance interest rate p.a.")
    months: int = Field(..., ge=1, le=360, description="Loan tenure in whole months.")
    sensitivity_rates_pct: list[_LoanRate] | None = Field(default=None, max_length=6, description="Optional comparison rates p.a.")


class CalcLoanEligibilityInput(_ToolInput):
    monthly_income: float = Field(..., gt=0, le=1e9, description="Net monthly income in INR.")
    existing_emis: float = Field(default=0.0, ge=0, le=1e9, description="Existing monthly EMI obligations in INR.")
    annual_rate_pct: float = Field(..., ge=0, le=40, description="Expected loan interest rate p.a.")
    months: int = Field(..., ge=1, le=360, description="Loan tenure in whole months.")
    foir: float = Field(default=0.50, ge=0.20, le=0.70, description="Fixed Obligation to Income Ratio (default 0.50).")


class CompareFdVsRdInput(_ToolInput):
    total_outlay: float = Field(..., ge=1_200, le=1e10, description="Total cash outlay in INR over the tenure.")
    months: int = Field(..., ge=3, le=120)
    fd_rate_pct: float = Field(..., ge=0, le=25)
    rd_rate_pct: float = Field(..., ge=0, le=25)
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular")


class PlanGoalInput(_ToolInput):
    target: float = Field(..., ge=1_000, le=1e10, description="Target corpus in INR.")
    months: int = Field(..., ge=3, le=120)
    fd_rate_pct: float = Field(..., ge=0, le=25)
    rd_rate_pct: float = Field(..., ge=0, le=25)
    lump_sum: float = Field(default=0.0, ge=0, le=1e10, description="Optional starting FD lump sum in INR.")
    compounding: _Compounding = 4
    category: Literal["regular", "senior"] = Field(default="regular")


class CompareSavingsVsFdInput(_ToolInput):
    balance: float = Field(..., ge=0, le=1e11, description="Amount in INR to compare between savings and FD.")
    months: float = Field(default=12.0, ge=1, le=120)
    fd_rate_rows: list[dict[str, Any]] = Field(..., min_length=1, description="FD rate band rows ({lo_days, hi_days, rate, tenure, compounding}).")
    savings_slabs: list[dict[str, Any]] | None = Field(default=None, description="Optional AU savings slabs; defaults to AU schedule.")
    senior: bool = Field(default=False)
    fd_compounding: _Compounding = 4


class CalculateInput(_ToolInput):
    expression: str = Field(
        ...,
        min_length=1,
        max_length=300,
        description="Arithmetic expression using plain numbers (no commas), operators (+,-,*,/,**,%,//), variables, and safe functions (round, min, max, abs, sum, sqrt, pct, pct_of).",
    )
    variables: dict[str, float] = Field(
        default_factory=dict,
        description="Optional named numeric inputs from earlier tool outputs (max 20 keys, matching ^[a-z_][a-z0-9_]{0,30}$, finite, |value| <= 1e13).",
    )
    label: str = Field(default="", max_length=80, description="Short description of what the number means (e.g. 'extra interest from 1 extra day').")
    round_to: int = Field(default=2, ge=0, le=6, description="Decimal places for ROUND_HALF_UP rounding (0..6).")

    @field_validator("variables", mode="before")
    @classmethod
    def _validate_variables(cls, value: Any) -> Any:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("variables must be a dict mapping variable names to finite numbers")
        if len(value) > 20:
            raise ValueError("variables may contain at most 20 keys")
        for k, v in value.items():
            if not isinstance(k, str) or not _VAR_NAME_RE.fullmatch(k):
                raise ValueError(f"invalid variable name {k!r}; must match ^[a-z_][a-z0-9_]{{0,30}}$")
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError(f"variable {k!r} must be a number, not {type(v).__name__}")
            if not math.isfinite(float(v)):
                raise ValueError(f"variable {k!r} must be finite (no NaN/Infinity)")
            if abs(float(v)) > 1e13:
                raise ValueError(f"variable {k!r} exceeds allowed magnitude (|value| <= 1e13)")
        return value


class CalcLoanPrepaymentInput(_ToolInput):
    principal: float = Field(..., ge=10_000, le=100_000_000, description="Original loan principal in INR.")
    annual_rate_pct: float = Field(..., ge=0, le=40, description="Annual reducing-balance interest rate p.a.")
    months: int = Field(..., ge=1, le=360, description="Original loan tenure in whole months (1..360; >=2 required for prepayment).")
    prepayment_amount: float = Field(..., gt=0, le=100_000_000, description="One-time part-prepayment amount in INR.")
    prepayment_after_month: int = Field(..., ge=1, le=359, description="Month index (1..months-1) after whose EMI the prepayment is applied.")
    mode: Literal["reduce_tenure", "reduce_emi", "both"] = Field(default="both", description="Whether to reduce tenure, reduce EMI, or compute both options.")
    prepayment_charge_pct: float = Field(default=0.0, ge=0, le=5, description="Prepayment fee as % of effective prepayment (0..5).")

    @model_validator(mode="after")
    def _check_prepay_bounds(self) -> CalcLoanPrepaymentInput:
        if self.months < 2:
            raise ValueError("months must be at least 2 for a loan prepayment")
        if self.prepayment_after_month >= self.months:
            raise ValueError(f"prepayment_after_month must be between 1 and {self.months - 1}")
        if self.prepayment_amount > self.principal:
            raise ValueError("prepayment_amount cannot exceed loan principal")
        return self


class CalcPostTaxReturnInput(_ToolInput):
    interest: float = Field(..., ge=0, le=1e12, description="Gross interest earned in INR.")
    principal: float = Field(..., gt=0, le=1e12, description="Principal amount in INR.")
    months: float = Field(..., gt=0, le=360, description="Tenure in months.")
    tax_slab_pct: _TaxSlab = Field(..., description="Income-tax slab percentage (0, 5, 10, 15, 20, 25, or 30).")
    surcharge_cess_pct: float = Field(default=4.0, ge=0, le=50, description="Surcharge/cess percentage applied on tax (default 4% health & education cess).")


class CalcEffectiveYieldInput(_ToolInput):
    rate_pct: float = Field(..., ge=0, le=40, description="Nominal annual interest rate in percent.")
    compounding: _Freq = Field(default=4, description="Compounding periods per year (1, 2, 4, 12; 0 = simple).")
    months: float = Field(default=12.0, gt=0, le=360, description="Tenure in months.")


class CalcRealReturnInput(_ToolInput):
    nominal_rate_pct: float = Field(..., ge=0, le=40, description="Nominal annual return rate in percent.")
    inflation_pct: float = Field(..., ge=0, le=20, description="Annual inflation rate in percent (0..20).")
    tax_slab_pct: _TaxSlab | None = Field(default=None, description="Optional income-tax slab percentage (0, 5, 10, 15, 20, 25, or 30).")
    surcharge_cess_pct: float = Field(
        default=4.0, ge=0, le=50, description="Surcharge/cess percentage applied on tax when tax_slab_pct is provided (default 4%)."
    )


class CalcSimpleCompoundInput(_ToolInput):
    principal: float = Field(..., gt=0, le=1e12, description="Starting principal amount.")
    rate_pct: float = Field(..., ge=0, le=100, description="Annual interest rate in percent.")
    years: float | None = Field(default=None, gt=0, le=100, description="Tenure in years (provide exactly one of years or months).")
    months: float | None = Field(default=None, gt=0, le=1200, description="Tenure in months (provide exactly one of years or months).")
    compounding: _Freq = Field(default=1, description="Compounding periods per year (0=simple, 1=annual, 2=half-yearly, 4=quarterly, 12=monthly).")

    @model_validator(mode="after")
    def _one_tenure(self) -> CalcSimpleCompoundInput:
        if (self.years is None) == (self.months is None):
            raise ValueError("give exactly one of years or months")
        return self


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    fn: Callable[..., CalcResult]

    def to_json_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_model.model_json_schema(),
            },
        }


TOOL_REGISTRY: dict[str, ToolSpec] = {
    "calc_fd": ToolSpec(
        name="calc_fd",
        description="Fixed Deposit paid out at the end: maturity value, total interest and the interest of each year, at AU's published rate. One call is enough. "
        "Several people or deposits: one call each, together, each with its own amount, tenure and category ('senior' only for a depositor aged 60 or more).",
        input_model=CalcFdInput,
        fn=calc_fd,
    ),
    "calc_fd_payout": ToolSpec(
        name="calc_fd_payout",
        description='What a fixed deposit pays out every month, quarter, half-year or year. Also for "how much interest a month on ₹X?" when they name no account.',
        input_model=CalcFdPayoutInput,
        fn=calc_fd_payout,
    ),
    "calc_rd": ToolSpec(
        name="calc_rd",
        description="Calculate Recurring Deposit maturity value and interest using IBA quarterly compounding.",
        input_model=CalcRdInput,
        fn=calc_rd,
    ),
    "rd_monthly_for_goal": ToolSpec(
        name="rd_monthly_for_goal",
        description="Calculate the monthly RD instalment required to reach a target corpus in a given tenure.",
        input_model=RdGoalInput,
        fn=rd_monthly_for_goal,
    ),
    "calc_savings_interest": ToolSpec(
        name="calc_savings_interest",
        description="Interest on a balance in an AU savings account. Only when they say that the money is or would be in a savings account.",
        input_model=CalcSavingsInput,
        fn=calc_savings_interest,
    ),
    "calc_premature_withdrawal": ToolSpec(
        name="calc_premature_withdrawal",
        description="What an FD pays when it is closed early, after AU's penalty. Give the amount, the tenure it was booked for and the time held; the rates are looked up.",
        input_model=CalcPrematureInput,
        fn=calc_premature_withdrawal,
    ),
    "calc_tds": ToolSpec(
        name="calc_tds",
        description="Estimate Section 194A TDS on annual deposit interest (₹50k regular / ₹1L senior, 10% or 20% if PAN inoperative).",
        input_model=CalcTdsInput,
        fn=calc_tds,
    ),
    "calc_maturity_date": ToolSpec(
        name="calc_maturity_date",
        description="Compute calendar maturity date with month-end clamping and leap-year handling.",
        input_model=CalcMaturityDateInput,
        fn=calc_maturity_date,
    ),
    "calc_fd_ladder": ToolSpec(
        name="calc_fd_ladder",
        description="Split principal across 2–5 staggered FD rungs and compare weighted yield/liquidity vs a single FD.",
        input_model=CalcFdLadderInput,
        fn=calc_fd_ladder,
    ),
    "calc_emi": ToolSpec(
        name="calc_emi",
        description="Calculate reducing-balance loan EMI, amortisation schedule (yearly rollup > 24 months), and rate sensitivity.",
        input_model=CalcEmiInput,
        fn=calc_emi,
    ),
    "calc_loan_eligibility": ToolSpec(
        name="calc_loan_eligibility",
        description="Estimate maximum eligible loan and EMI using Fixed Obligation to Income Ratio (FOIR).",
        input_model=CalcLoanEligibilityInput,
        fn=calc_loan_eligibility,
    ),
    "compare_fd_vs_rd": ToolSpec(
        name="compare_fd_vs_rd",
        description="Compare lump-sum FD vs equal monthly RD instalments for the same total outlay over the same tenure.",
        input_model=CompareFdVsRdInput,
        fn=compare_fd_vs_rd,
    ),
    "plan_goal": ToolSpec(
        name="plan_goal",
        description="Plan how to reach a target corpus using an optional starting FD lump sum plus monthly RD instalments.",
        input_model=PlanGoalInput,
        fn=plan_goal,
    ),
    "compare_savings_vs_fd": ToolSpec(
        name="compare_savings_vs_fd",
        description="Compare keeping a balance in an AU Savings Account vs placing it in an FD, highlighting higher-rate neighbouring tenures.",
        input_model=CompareSavingsVsFdInput,
        fn=compare_savings_vs_fd,
    ),
    "calculate": ToolSpec(
        name="calculate",
        description="Exact decimal arithmetic for ANY derived number (differences, sums, percentages, totals, per-month/per-year splits, ratios). Use this instead of mental math. Variables let you pass earlier tool outputs by name.",
        input_model=CalculateInput,
        fn=calculate,
    ),
    "calc_loan_prepayment": ToolSpec(
        name="calc_loan_prepayment",
        description="Calculate impact of a one-time loan part-prepayment: tenure reduction, EMI reduction, or both, with interest saved and prepayment charges.",
        input_model=CalcLoanPrepaymentInput,
        fn=calc_loan_prepayment,
    ),
    "calc_post_tax_return": ToolSpec(
        name="calc_post_tax_return",
        description="Calculate post-tax interest and annualised effective pre-tax/post-tax yield for a given income-tax slab and cess (TDS is not final tax).",
        input_model=CalcPostTaxReturnInput,
        fn=calc_post_tax_return,
    ),
    "calc_effective_yield": ToolSpec(
        name="calc_effective_yield",
        description="Convert a nominal annual rate and compounding frequency (simple, annual, half-yearly, quarterly, monthly) into annualised effective yield and total return.",
        input_model=CalcEffectiveYieldInput,
        fn=calc_effective_yield,
    ),
    "calc_real_return": ToolSpec(
        name="calc_real_return",
        description="Calculate inflation-adjusted real annual return using the Fisher equation ((1+n)/(1+i)-1), optionally after tax.",
        input_model=CalcRealReturnInput,
        fn=calc_real_return,
    ),
    "calc_simple_compound": ToolSpec(
        name="calc_simple_compound",
        description="Generic simple or compound interest calculator for non-AU or general interest questions (0=simple, 1/2/4/12 compounding).",
        input_model=CalcSimpleCompoundInput,
        fn=calc_simple_compound,
    ),
}


def get_tool(name: str) -> ToolSpec:
    if name not in TOOL_REGISTRY:
        raise KeyError(f"Unknown calculator tool: {name!r}. Available: {sorted(TOOL_REGISTRY)}")
    return TOOL_REGISTRY[name]


def export_tool_schemas(names: list[str] | None = None) -> list[dict[str, Any]]:
    """Export OpenAI-style JSON tool schemas for LLM function calling."""
    keys = names if names is not None else list(TOOL_REGISTRY.keys())
    return [get_tool(k).to_json_schema() for k in keys]


def run_tool(name: str, arguments: dict[str, Any]) -> CalcResult:
    """Validate `arguments` against the tool's Pydantic model and execute the deterministic calculator."""
    spec = get_tool(name)
    validated = spec.input_model.model_validate(arguments)
    given = validated.model_dump()
    if name in ("calc_fd", "calc_rd", "rd_monthly_for_goal") and given["rate_pct"] is None:
        raise ValueError("rate_pct is needed: AU's published rate for this tenure and category")
    return spec.fn(**given)
