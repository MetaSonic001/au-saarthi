"""Deterministic post-tax return and inflation-adjusted (Fisher) real-return calculators."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

from saarthi.calculators.deposits import _rate_used_obj
from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult, CitationRef

DECIMAL_PREC = 50
VALID_TAX_SLABS = (0, 5, 10, 15, 20, 25, 30)
TaxSlab = Literal[0, 5, 10, 15, 20, 25, 30]


def _dec(v: int | float) -> Decimal:
    return Decimal(str(v))


def _r2_dec(v: Decimal) -> float:
    return float(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _pow_frac(base: Decimal, exp: Decimal) -> Decimal:
    """Compute base**exp accurately for positive Decimal base using localcontext precision."""
    if base <= 0:
        return Decimal(0)
    if exp == 0:
        return Decimal(1)
    if exp == exp.to_integral_value():
        return base ** int(exp)
    return (exp * base.ln()).exp()


def calc_post_tax_return(
    interest: float,
    principal: float,
    months: float,
    tax_slab_pct: TaxSlab,
    surcharge_cess_pct: float = 4.0,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Compute post-tax interest and annualised effective yield for deposit/investment interest.

    Summary keys:
      - `gross_interest`: gross interest before tax (INR)
      - `tax`: slab tax plus surcharge/cess on tax (INR)
      - `net_interest`: gross interest minus tax (INR)
      - `pre_tax_yield_pct`: annualised effective pre-tax yield (%)
      - `post_tax_yield_pct`: annualised effective post-tax yield (%)
      - `effective_tax_rate_pct`: slab * (1 + surcharge_cess_pct / 100) (%)
      - `principal`: principal amount (INR)
      - `months`: tenure in months
    """
    if interest < 0:
        raise ValueError("Interest cannot be negative.")
    if principal <= 0:
        raise ValueError("Principal must be greater than ₹0.")
    if months <= 0 or months > 360:
        raise ValueError("Tenure months must be between 0 (exclusive) and 360.")
    if tax_slab_pct not in VALID_TAX_SLABS:
        raise ValueError(f"tax_slab_pct must be one of {list(VALID_TAX_SLABS)}.")
    if surcharge_cess_pct < 0 or surcharge_cess_pct > 50:
        raise ValueError("surcharge_cess_pct must be between 0 and 50.")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        gross_d = _dec(interest)
        prin_d = _dec(principal)
        years_d = _dec(months) / Decimal(12)
        slab_d = _dec(tax_slab_pct)
        cess_d = _dec(surcharge_cess_pct)

        eff_tax_rate_pct_d = slab_d * (Decimal(1) + cess_d / Decimal(100))
        tax_d = gross_d * (eff_tax_rate_pct_d / Decimal(100))
        net_d = gross_d - tax_d

        pre_tax_factor = Decimal(1) + gross_d / prin_d
        post_tax_factor = Decimal(1) + net_d / prin_d
        inv_years = Decimal(1) / years_d

        pre_yield_d = (_pow_frac(pre_tax_factor, inv_years) - Decimal(1)) * Decimal(100) if gross_d > 0 else Decimal(0)
        post_yield_d = (_pow_frac(post_tax_factor, inv_years) - Decimal(1)) * Decimal(100) if net_d > 0 else Decimal(0)

    eff_tax_rate_pct = _r2_dec(eff_tax_rate_pct_d)
    assumptions = [
        "TDS is not final tax: banks deduct TDS under Section 194A only as an advance tax credit; final liability depends on your total taxable income and chosen tax regime.",
        f"Applies income-tax slab rate of {tax_slab_pct}% plus {surcharge_cess_pct:g}% surcharge/cess on tax (effective tax rate {eff_tax_rate_pct:.2f}%).",
        "Annualised effective yields use compound annualisation ((1 + interest / principal)^(12 / months) - 1).",
        "Excludes deductions such as Section 80TTB (up to ₹50,000 for resident senior citizens under old regime) and Section 80TTA.",
    ]

    return CalcResult(
        calculator="post_tax_return",
        title=f"Post-Tax Return ({tax_slab_pct}% slab + {surcharge_cess_pct:g}% cess)",
        inputs={
            "interest": _r2_dec(gross_d),
            "principal": _r2_dec(prin_d),
            "months": months,
            "tax_slab_pct": tax_slab_pct,
            "surcharge_cess_pct": surcharge_cess_pct,
        },
        rate_used=_rate_used_obj(
            _r2_dec(post_yield_d),
            tenure_band=f"{months:g} months",
            compounding=1,
            source=citation,
            text=f"{_r2_dec(post_yield_d):.2f}% post-tax eff. p.a.",
        ),
        summary={
            "gross_interest": _r2_dec(gross_d),
            "tax": _r2_dec(tax_d),
            "net_interest": _r2_dec(net_d),
            "pre_tax_yield_pct": _r2_dec(pre_yield_d),
            "post_tax_yield_pct": _r2_dec(post_yield_d),
            "effective_tax_rate_pct": eff_tax_rate_pct,
            "principal": _r2_dec(prin_d),
            "months": months,
        },
        schedule=[],
        tax_and_safety={
            "note": "TDS is not final tax. Confirm final tax liability under the applicable Income Tax Act regime.",
        },
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "post_tax_return",
            "amount": _r2_dec(prin_d),
            "interest": _r2_dec(gross_d),
            "months": round(months),
            "tax_slab_pct": tax_slab_pct,
            "surcharge_cess_pct": surcharge_cess_pct,
        },
    )


def calc_real_return(
    nominal_rate_pct: float,
    inflation_pct: float,
    tax_slab_pct: TaxSlab | None = None,
    surcharge_cess_pct: float = 4.0,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Compute inflation-adjusted real return using the Fisher equation: ((1 + n) / (1 + i)) - 1.

    Summary keys:
      - `real_rate_pct`: pre-tax real annual return (%)
      - `nominal_rate_pct`: input nominal annual rate (%)
      - `inflation_pct`: input annual inflation rate (%)
      - `post_tax_real_rate_pct`: post-tax real return (%) — included when `tax_slab_pct` is provided
      - `post_tax_nominal_rate_pct`: post-tax nominal rate (%) — included when `tax_slab_pct` is provided
    """
    if nominal_rate_pct < 0 or nominal_rate_pct > 40:
        raise ValueError("nominal_rate_pct must be between 0 and 40.")
    if inflation_pct < 0 or inflation_pct > 20:
        raise ValueError("inflation_pct must be between 0 and 20.")
    if tax_slab_pct is not None and tax_slab_pct not in VALID_TAX_SLABS:
        raise ValueError(f"tax_slab_pct must be one of {list(VALID_TAX_SLABS)}.")
    if surcharge_cess_pct < 0 or surcharge_cess_pct > 50:
        raise ValueError("surcharge_cess_pct must be between 0 and 50.")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        n_d = _dec(nominal_rate_pct) / Decimal(100)
        i_d = _dec(inflation_pct) / Decimal(100)
        real_d = ((Decimal(1) + n_d) / (Decimal(1) + i_d) - Decimal(1)) * Decimal(100)

        summary: dict[str, float] = {
            "real_rate_pct": _r2_dec(real_d),
            "nominal_rate_pct": _r2_dec(_dec(nominal_rate_pct)),
            "inflation_pct": _r2_dec(_dec(inflation_pct)),
        }

        assumptions = [
            "Uses the exact Fisher equation: real_rate = ((1 + nominal) / (1 + inflation)) - 1.",
            "A negative real return means purchasing power decreases over time even though nominal balance grows.",
        ]

        if tax_slab_pct is not None:
            eff_tax_d = (_dec(tax_slab_pct) / Decimal(100)) * (Decimal(1) + _dec(surcharge_cess_pct) / Decimal(100))
            post_nom_d = n_d * (Decimal(1) - eff_tax_d)
            post_real_d = ((Decimal(1) + post_nom_d) / (Decimal(1) + i_d) - Decimal(1)) * Decimal(100)
            summary["post_tax_nominal_rate_pct"] = _r2_dec(post_nom_d * Decimal(100))
            summary["post_tax_real_rate_pct"] = _r2_dec(post_real_d)
            assumptions.append(
                f"Post-tax real return applies {tax_slab_pct}% slab plus {surcharge_cess_pct:g}% surcharge/cess on tax "
                f"(TDS is not final tax; effective tax rate {_r2_dec(eff_tax_d * Decimal(100)):.2f}%)."
            )

    return CalcResult(
        calculator="real_return",
        title=(
            f"Real Return ({nominal_rate_pct:.2f}% vs {inflation_pct:.2f}% inflation"
            + (f", {tax_slab_pct}% tax)" if tax_slab_pct is not None else ")")
        ),
        inputs={
            "nominal_rate_pct": nominal_rate_pct,
            "inflation_pct": inflation_pct,
            "tax_slab_pct": tax_slab_pct,
            "surcharge_cess_pct": surcharge_cess_pct,
        },
        rate_used=_rate_used_obj(
            summary["post_tax_real_rate_pct"] if tax_slab_pct is not None else summary["real_rate_pct"],
            tenure_band="Annual",
            compounding=1,
            source=citation,
            text=(
                f"{summary['post_tax_real_rate_pct']:.2f}% post-tax real p.a."
                if tax_slab_pct is not None
                else f"{summary['real_rate_pct']:.2f}% real p.a."
            ),
        ),
        summary=summary,
        schedule=[],
        tax_and_safety=(
            {"note": "TDS is not final tax; actual post-tax return depends on total taxable income and deductions."}
            if tax_slab_pct is not None
            else {}
        ),
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "real_return",
            "nominal_rate_pct": nominal_rate_pct,
            "inflation_pct": inflation_pct,
            "tax_slab_pct": tax_slab_pct,
        },
    )
