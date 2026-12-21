"""Deterministic effective-yield and generic simple/compound interest calculators."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, Overflow, localcontext
from typing import Literal

from saarthi.calculators.deposits import _inr_fmt, _rate_used_obj
from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult, CitationRef, ScheduleRow

DECIMAL_PREC = 50
MAX_MATURITY_MAG = Decimal("1e18")
VALID_COMPOUNDING = (0, 1, 2, 4, 12)
CompoundingFreq = Literal[0, 1, 2, 4, 12]

_COMP_LABELS: dict[int, str] = {
    0: "Simple interest",
    1: "Annual compounding",
    2: "Half-yearly compounding",
    4: "Quarterly compounding",
    12: "Monthly compounding",
}


def _dec(v: int | float) -> Decimal:
    return Decimal(str(v))


def _r2_dec(v: Decimal) -> float:
    return float(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _pow_dec(base: Decimal, exp: Decimal) -> Decimal:
    if base <= 0:
        return Decimal(0)
    if exp == 0:
        return Decimal(1)
    try:
        if exp == exp.to_integral_value():
            return base ** int(exp)
        return (exp * base.ln()).exp()
    except Overflow as exc:
        raise ValueError("Calculation overflowed allowed numeric range.") from exc


def calc_effective_yield(
    rate_pct: float,
    compounding: CompoundingFreq = 4,
    months: float = 12.0,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Convert a nominal interest rate and compounding frequency into effective yield and total return.

    Summary keys:
      - `annualised_effective_yield_pct`: effective annualised yield (%)
      - `total_return_pct`: cumulative percentage return over `months` (%)
      - `nominal_rate_pct`: input nominal annual rate (%)
      - `compounding`: compounding periods per year (0 = simple)
      - `months`: tenure in months

    Convention:
      - Compounding in {1, 2, 4, 12}: annualised yield = ((1 + r/n)^n - 1)*100 (matches AU published
        pairs: 6.35% quarterly -> 6.50%, 7.25% quarterly -> 7.45%, 5.25% quarterly -> 5.35%).
        Total return = ((1 + r/n)^(n*years) - 1)*100.
      - Simple interest (0): total return = r*years*100; annualised yield = ((1 + r*years)^(1/years) - 1)*100.
    """
    if rate_pct < 0 or rate_pct > 40:
        raise ValueError("rate_pct must be between 0 and 40.")
    if compounding not in VALID_COMPOUNDING:
        raise ValueError(f"compounding must be one of {list(VALID_COMPOUNDING)}.")
    if months <= 0 or months > 360:
        raise ValueError("months must be between 0 (exclusive) and 360.")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        r_d = _dec(rate_pct) / Decimal(100)
        years_d = _dec(months) / Decimal(12)

        if compounding == 0:
            total_factor = Decimal(1) + r_d * years_d
            total_return_d = r_d * years_d * Decimal(100)
            ann_yield_d = (_pow_dec(total_factor, Decimal(1) / years_d) - Decimal(1)) * Decimal(100) if rate_pct > 0 else Decimal(0)
        else:
            n_d = Decimal(compounding)
            per_period = Decimal(1) + r_d / n_d
            ann_yield_d = (_pow_dec(per_period, n_d) - Decimal(1)) * Decimal(100)
            total_return_d = (_pow_dec(per_period, n_d * years_d) - Decimal(1)) * Decimal(100)

    comp_label = _COMP_LABELS[compounding]
    assumptions = [
        f"Based on {comp_label.lower()} at {rate_pct:.2f}% p.a. over {months:g} months.",
        (
            "Total return uses continuous fractional compounding for non-whole compounding periods: (1 + r/n)^(n×years) - 1."
            if compounding > 0
            else "Simple interest total return = r × years; annualised effective yield is the CAGR equivalent."
        ),
        "Pre-tax illustration.",
    ]

    return CalcResult(
        calculator="effective_yield",
        title=f"Effective Yield ({rate_pct:.2f}% p.a., {comp_label})",
        inputs={
            "rate_pct": rate_pct,
            "compounding": compounding,
            "months": months,
        },
        rate_used=_rate_used_obj(
            _r2_dec(ann_yield_d),
            tenure_band=f"{months:g} months",
            compounding=compounding,
            source=citation,
            text=f"{_r2_dec(ann_yield_d):.2f}% eff. annual yield",
        ),
        summary={
            "annualised_effective_yield_pct": _r2_dec(ann_yield_d),
            "total_return_pct": _r2_dec(total_return_d),
            "nominal_rate_pct": _r2_dec(_dec(rate_pct)),
            "compounding": compounding,
            "months": months,
        },
        schedule=[],
        tax_and_safety={},
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "effective_yield",
            "rate": rate_pct,
            "compounding": compounding,
            "months": round(months),
        },
    )


def calc_simple_compound(
    principal: float,
    rate_pct: float,
    years: float | None = None,
    months: float | None = None,
    compounding: CompoundingFreq = 1,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Generic simple or compound interest calculator (for general/non-AU interest questions).

    Summary keys:
      - `maturity`: final maturity amount (principal + interest)
      - `interest`: total interest earned
      - `principal`: starting principal
      - `effective_annual_yield_pct`: annualised effective yield (%)
    """
    if principal <= 0 or principal > 1e12:
        raise ValueError("principal must be greater than ₹0 and at most 1e12.")
    if rate_pct < 0 or rate_pct > 100:
        raise ValueError("rate_pct must be between 0 and 100.")
    if (years is None) == (months is None):
        raise ValueError("Give exactly one of years or months.")
    if compounding not in VALID_COMPOUNDING:
        raise ValueError(f"compounding must be one of {list(VALID_COMPOUNDING)}.")

    if years is not None:
        if years <= 0 or years > 100:
            raise ValueError("years must be between 0 (exclusive) and 100.")
        t_years = float(years)
    else:
        assert months is not None
        if months <= 0 or months > 1200:
            raise ValueError("months must be between 0 (exclusive) and 1200.")
        t_years = float(months) / 12.0

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        p_d = _dec(principal)
        r_d = _dec(rate_pct) / Decimal(100)
        t_d = _dec(years) if years is not None else (_dec(months) / Decimal(12) if months is not None else Decimal(0))

        def _val_at(yr_d: Decimal) -> Decimal:
            if compounding == 0:
                return p_d * (Decimal(1) + r_d * yr_d)
            n_d = Decimal(compounding)
            return p_d * _pow_dec(Decimal(1) + r_d / n_d, n_d * yr_d)

        mat_d = _val_at(t_d)
        if not mat_d.is_finite() or mat_d > MAX_MATURITY_MAG:
            raise ValueError("Maturity amount exceeds allowed numeric magnitude.")
        int_d = mat_d - p_d

        if rate_pct == 0:
            eff_yield_d = Decimal(0)
        elif compounding == 0:
            eff_yield_d = (_pow_dec(mat_d / p_d, Decimal(1) / t_d) - Decimal(1)) * Decimal(100)
        else:
            n_d = Decimal(compounding)
            eff_yield_d = (_pow_dec(Decimal(1) + r_d / n_d, n_d) - Decimal(1)) * Decimal(100)

        # Yearly schedule (up to 30 rows) when tenure >= 1 year.
        schedule: list[ScheduleRow] = []
        full_years = math.floor(t_years + 1e-12)
        if 1 <= full_years <= 30:
            opening = p_d
            for yr in range(1, full_years + 1):
                closing = _val_at(Decimal(yr))
                schedule.append(
                    ScheduleRow(
                        period=f"Year {yr}",
                        label=f"Year {yr}",
                        opening=_r2_dec(opening),
                        principal=_r2_dec(p_d),
                        interest=_r2_dec(closing - opening),
                        closing=_r2_dec(closing),
                        rate_pct=round(rate_pct, 2),
                    )
                )
                opening = closing
            if t_d - Decimal(full_years) > Decimal("1e-9"):
                schedule.append(
                    ScheduleRow(
                        period="Final",
                        label="Remaining period",
                        opening=_r2_dec(opening),
                        principal=_r2_dec(p_d),
                        interest=_r2_dec(mat_d - opening),
                        closing=_r2_dec(mat_d),
                        rate_pct=round(rate_pct, 2),
                    )
                )
        else:
            schedule.append(
                ScheduleRow(
                    period=1,
                    label=f"{years:g} year(s)" if years is not None else f"{months:g} months",
                    opening=_r2_dec(p_d),
                    principal=_r2_dec(p_d),
                    interest=_r2_dec(int_d),
                    closing=_r2_dec(mat_d),
                    rate_pct=round(rate_pct, 2),
                )
            )

    comp_label = _COMP_LABELS[compounding]
    tenure_lbl = f"{years:g} years" if years is not None else f"{months:g} months"
    assumptions = [
        f"Generic {comp_label.lower()} calculation at {rate_pct:.2f}% p.a. over {tenure_lbl}.",
        "Exact decimal arithmetic; rounded to 2 dp (ROUND_HALF_UP) only at the end.",
        "Does not apply AU-specific slab, broken-period, TDS, or DICGC rules.",
    ]

    return CalcResult(
        calculator="simple_compound",
        title=f"{comp_label} ({_inr_fmt(principal)} @ {rate_pct:.2f}% for {tenure_lbl})",
        inputs={
            "principal": _r2_dec(p_d),
            "rate_pct": rate_pct,
            "years": years,
            "months": months,
            "compounding": compounding,
        },
        rate_used=_rate_used_obj(
            rate_pct,
            tenure_band=tenure_lbl,
            compounding=compounding,
            source=citation,
            text=f"{rate_pct:.2f}% p.a. ({comp_label.lower()})",
        ),
        summary={
            "maturity": _r2_dec(mat_d),
            "interest": _r2_dec(int_d),
            "principal": _r2_dec(p_d),
            "effective_annual_yield_pct": _r2_dec(eff_yield_d),
        },
        schedule=schedule,
        tax_and_safety={},
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "simple_compound",
            "amount": _r2_dec(p_d),
            "rate": round(rate_pct, 2),
            "months": max(1, round(t_years * 12)),
            "compounding": compounding,
        },
    )
