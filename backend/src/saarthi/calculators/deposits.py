"""Deterministic Indian banking deposit, savings, TDS, DICGC, maturity-date, premature, and ladder calculators."""

from __future__ import annotations

import calendar
import math
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult, CitationRef, ScheduleRow

RETAIL_FD_MAX_EXCLUSIVE = 30_000_000.0  # ₹3 Crore
DICGC_LIMIT = 500_000.0  # ₹5 lakh per depositor per bank (principal + interest combined)
TDS_THRESHOLD_REGULAR = 50_000.0  # Finance Act 2025 (Sec 194A)
TDS_THRESHOLD_SENIOR = 100_000.0  # Finance Act 2025 (Sec 194A)
TAX_SAVER_MONTHS = 60
TAX_SAVER_80C_CAP = 150_000.0
DAYS_PER_MONTH = 365.0 / 12.0

# Fallback AU savings slabs (used only when caller doesn't supply parsed slabs from discover_savings_slabs).
DEFAULT_AU_SAVINGS_SLABS: tuple[dict[str, Any], ...] = (
    {"lo": 0.0, "hi": 100_000.0, "rate": 2.50, "label": "Less than INR 1 Lakh", "rule": "incremental"},
    {"lo": 100_000.0, "hi": 300_000.0, "rate": 2.50, "label": "INR 1 Lakh to less than INR 3 Lakhs", "rule": "incremental"},
    {"lo": 300_000.0, "hi": 500_000.0, "rate": 2.75, "label": "INR 3 Lakhs to less than INR 5 Lakhs", "rule": "incremental"},
    {"lo": 500_000.0, "hi": 1_000_000.0, "rate": 3.50, "label": "INR 5 Lakhs to less than INR 10 Lakhs", "rule": "incremental"},
    {"lo": 1_000_000.0, "hi": 250_000_000.0, "rate": 6.50, "label": "INR 10 Lakhs to less than INR 25 Crores", "rule": "incremental"},
    {"lo": 250_000_000.0, "hi": 1_000_000_000.0, "rate": 6.75, "label": "INR 25 Crores to less than INR 100 Crores", "rule": "incremental"},
    {"lo": 1_000_000_000.0, "hi": 7_500_000_000.0, "rate": 7.00, "label": "INR 100 Crores to less than INR 750 Crores", "rule": "flat_above_1l"},
    {"lo": 7_500_000_000.0, "hi": None, "rate": 4.00, "label": "INR 750 Crores & above", "rule": "flat_above_750cr"},
)


def _r2(val: float) -> float:
    """Round half-up to 2 decimal places (paise-safe display boundary)."""
    return float(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _inr_fmt(val: float) -> str:
    """Format INR with Indian digit grouping rounded to nearest rupee for prose/notes."""
    n = round(val)
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.append(head[-2:])
            head = head[:-2]
        if head:
            parts.append(head)
        s = ",".join(reversed(parts)) + "," + tail
    return f"{sign}₹{s}"


def _fd_maturity_exact(principal: float, rate_pct: float, years: float, compounding: int) -> float:
    if years <= 0:
        return principal
    if compounding <= 0:
        return principal * (1.0 + rate_pct / 100.0 * years)
    n = compounding
    whole = math.floor(years * n + 1e-9)
    val = principal * (1.0 + rate_pct / 100.0 / n) ** whole
    rest = years - whole / n
    if rest > 1e-12:
        val *= 1.0 + rate_pct / 100.0 * rest
    return val


def discounted_monthly_rate(quarterly_rate_pct: float) -> float:
    """Exact discounted monthly payout rate equivalent to a quarterly-compounded rate: 12*((1+r_q/400)^(1/3)-1)."""
    return 1200.0 * ((1.0 + quarterly_rate_pct / 400.0) ** (1.0 / 3.0) - 1.0)


def _rd_factor(rate_pct: float, months: int, compounding: int = 4) -> float:
    """IBA recurring deposit maturity factor for `months` monthly instalments deposited at month start."""
    if months <= 0:
        return 0.0
    if rate_pct == 0:
        return float(months)
    if compounding <= 0:
        # Simple interest fallback: k-th from end earns k/12 year
        return sum(1.0 + (rate_pct / 100.0) * (k / 12.0) for k in range(1, months + 1))
    i = rate_pct / 100.0 / compounding
    per_month_exp = compounding / 12.0
    return sum((1.0 + i) ** (k * per_month_exp) for k in range(1, months + 1))


def _validate_retail_fd_amount(principal: float) -> None:
    if principal < 1_000:
        raise ValueError("Minimum FD amount is ₹1,000.")
    if principal >= RETAIL_FD_MAX_EXCLUSIVE:
        raise ValueError(
            "Retail FD calculator applies only to deposits below ₹3 crore. For ₹3 crore and above, please refer to AU's Bulk Fixed Deposit interest rates."
        )


def _tenure_years(months: float | None, days: int | None) -> tuple[float, float, int | None]:
    """Return (years, months_equiv, days_or_none) with range validation (7d..120m)."""
    if days is not None:
        if days < 7:
            raise ValueError("Minimum FD tenure is 7 days.")
        if days > 3650:
            raise ValueError("Maximum retail FD tenure is 10 years (3,650 days).")
        return days / 365.0, days / DAYS_PER_MONTH, days
    if months is None:
        raise ValueError("Provide either `months` or `days`.")
    if months < 7.0 / DAYS_PER_MONTH - 1e-6:
        raise ValueError("Minimum FD tenure is 7 days.")
    if months > 120.0 + 1e-6:
        raise ValueError("Maximum retail FD tenure is 120 months (10 years).")
    return months / 12.0, months, None


def _rate_used_obj(
    rate_pct: float,
    tenure_band: str = "",
    compounding: int = 4,
    source: CitationRef | None = None,
    text: str = "",
) -> dict[str, Any]:
    return {
        "value": round(rate_pct, 4),
        "text": text or f"{rate_pct:.2f}% p.a.",
        "tenure_band": tenure_band,
        "compounding": compounding,
        "source": source.model_dump() if source else None,
    }


def _tax_safety_block(
    annual_interest: float,
    total_with_interest: float,
    category: str,
    pan_operative: bool = True,
    form_15gh_submitted: bool = False,
) -> dict[str, Any]:
    tds_res = calc_tds(
        annual_interest=annual_interest,
        category="senior" if category == "senior" else "regular",
        pan_operative=pan_operative,
        form_15gh_submitted=form_15gh_submitted,
    )
    safety = dicgc_cover(total_with_interest)
    return {
        "estimated_tds": tds_res.summary["estimated_tds"],
        "tds_threshold": tds_res.summary["tds_threshold"],
        "tds_rate": tds_res.summary["tds_rate_pct"],
        "form_15gh_eligible_note": tds_res.tax_and_safety["form_15gh_eligible_note"],
        "dicgc_covered": safety["dicgc_covered"],
        "dicgc_excess": safety["dicgc_excess"],
        "note": (f"TDS applies if aggregate FY interest across AU deposits exceeds {_inr_fmt(tds_res.summary['tds_threshold'])}. {safety['note']}"),
    }


def dicgc_cover(total_deposit_with_interest: float) -> dict[str, Any]:
    """DICGC deposit insurance check: ₹5 lakh per depositor per bank (principal + interest combined)."""
    covered = min(max(total_deposit_with_interest, 0.0), DICGC_LIMIT)
    excess = max(0.0, total_deposit_with_interest - DICGC_LIMIT)
    note = (
        f"Within DICGC insurance cover of {_inr_fmt(DICGC_LIMIT)} per depositor per bank (principal + interest combined)."
        if excess <= 0
        else f"Exceeds DICGC cover of {_inr_fmt(DICGC_LIMIT)} per depositor per bank by {_inr_fmt(excess)} "
        "(limit covers all deposits + interest combined across the bank)."
    )
    return {
        "dicgc_limit": DICGC_LIMIT,
        "dicgc_covered": _r2(covered),
        "dicgc_excess": _r2(excess),
        "fully_insured": excess <= 0,
        "note": note,
    }


def calc_tds(
    annual_interest: float,
    category: Literal["regular", "senior"] = "regular",
    pan_operative: bool = True,
    form_15gh_submitted: bool = False,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Estimate annual TDS under Section 194A (Finance Act 2025 thresholds: ₹50k regular / ₹1L senior)."""
    if annual_interest < 0:
        raise ValueError("Annual interest cannot be negative.")
    if category not in ("regular", "senior"):
        raise ValueError("Category must be 'regular' or 'senior'.")

    threshold = TDS_THRESHOLD_SENIOR if category == "senior" else TDS_THRESHOLD_REGULAR
    form_name = "Form 15H (Form 121)" if category == "senior" else "Form 15G (Form 121)"

    if not pan_operative:
        form_note = (
            f"{form_name} is NOT valid when PAN is missing or inoperative (e.g. not linked to Aadhaar); "
            "higher TDS at 20% applies if interest exceeds the threshold."
        )
        effective_form = False
    else:
        form_note = f"Eligible depositors with nil total tax liability may submit {form_name} to avoid TDS (subject to Income Tax Act conditions)."
        effective_form = form_15gh_submitted

    above_threshold = annual_interest > threshold
    if effective_form:
        tds_rate = 0.0
        tds = 0.0
    elif above_threshold:
        tds_rate = 20.0 if not pan_operative else 10.0
        # Sec 194A TDS applies on the FULL FY interest once the threshold is crossed, not just the excess.
        tds = annual_interest * (tds_rate / 100.0)
    else:
        tds_rate = 0.0
        tds = 0.0

    assumptions = [
        "Thresholds reflect Finance Act 2025 (₹50,000 regular / ₹1,00,000 senior citizen per FY under Section 194A).",
        "TDS is calculated on the full FY interest across all AU deposits once aggregate interest exceeds the threshold.",
        "PAN inoperative (not linked to Aadhaar) or missing attracts 20% TDS.",
    ]
    if citation is None:
        assumptions.append("Source citation placeholder: attach AU's tax-on-deposits / term-deposits-faq page.")

    return CalcResult(
        calculator="tds",
        title="TDS Estimate on Deposit Interest (Section 194A)",
        inputs={
            "annual_interest": _r2(annual_interest),
            "category": category,
            "pan_operative": pan_operative,
            "form_15gh_submitted": form_15gh_submitted,
        },
        rate_used=_rate_used_obj(tds_rate, tenure_band="Annual FY", compounding=0, source=citation, text=f"{tds_rate:.0f}% TDS"),
        summary={
            "annual_interest": _r2(annual_interest),
            "tds_threshold": threshold,
            "above_threshold": above_threshold,
            "tds_rate_pct": tds_rate,
            "estimated_tds": _r2(tds),
            "net_interest_after_tds": _r2(annual_interest - tds),
        },
        schedule=[],
        tax_and_safety={
            "estimated_tds": _r2(tds),
            "tds_threshold": threshold,
            "tds_rate": tds_rate,
            "form_15gh_eligible_note": form_note,
            "dicgc_covered": None,
            "dicgc_excess": None,
            "note": form_note,
        },
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive=None,
    )


def fd_by_year(principal: float, rate_pct: float, years: float, compounding: int = 4) -> list[dict[str, float]]:
    """Each year of a deposit that pays at the end: what it stood at, the interest of that year, and what it grew to. The
    same compounding as the maturity value, so the years add up to it."""
    out: list[dict[str, float]] = []
    opening, year = principal, 1
    while opening and year - 1 < years - 1e-9:
        closing = _fd_maturity_exact(principal, rate_pct, min(float(year), years), compounding)
        out.append({"year": year, "opening": _r2(opening), "interest": _r2(closing - opening), "closing": _r2(closing)})
        opening, year = closing, year + 1
    return out


def calc_fd(
    principal: float,
    rate_pct: float,
    months: float | None = None,
    days: int | None = None,
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    tenure_band: str = "",
    tax_saver: bool = False,
    nri: bool = False,
    citation: CitationRef | None = None,
    alternatives: list[dict[str, Any]] | None = None,
) -> CalcResult:
    """Cumulative Fixed Deposit maturity calculator (quarterly compounding + broken-period simple interest)."""
    _validate_retail_fd_amount(principal)
    if rate_pct < 0 or rate_pct > 25:
        raise ValueError("FD interest rate must be between 0% and 25% p.a.")
    if category not in ("regular", "senior"):
        raise ValueError("Category must be 'regular' or 'senior'.")

    effective_category = "regular" if nri else category
    if tax_saver:
        if days is not None and days != 1825:
            raise ValueError("Tax-Saver FD has a fixed 5-year (60 months) lock-in tenure.")
        months = float(TAX_SAVER_MONTHS)
        days = None

    years, months_equiv, days_val = _tenure_years(months, days)
    maturity = _fd_maturity_exact(principal, rate_pct, years, compounding)
    interest = maturity - principal
    eff_yield = ((maturity / principal) ** (1.0 / years) - 1.0) * 100.0 if years > 0 else 0.0
    fy_interest = fd_by_year(principal, rate_pct, years, compounding)[0]["interest"]  # the first year's, never an average no year earns

    # Build schedule: quarterly for <= 24m, annual rollup for > 24m (or single row for simple/short tenure).
    schedule: list[ScheduleRow] = []
    if compounding <= 0 or years <= 0.25 + 1e-9:
        schedule.append(
            ScheduleRow(
                period=1,
                label=f"{days_val} days" if days_val is not None else f"{months_equiv:g} months",
                opening=_r2(principal),
                principal=_r2(principal),
                interest=_r2(interest),
                closing=_r2(maturity),
                rate_pct=round(rate_pct, 2),
                note="Simple interest" if compounding <= 0 else "Single compounding period",
            )
        )
    elif months_equiv <= 24 + 1e-6:
        total_q = math.floor(years * 4 + 1e-9)
        opening = principal
        for q in range(1, total_q + 1):
            closing = _fd_maturity_exact(principal, rate_pct, q / 4.0, compounding)
            schedule.append(
                ScheduleRow(
                    period=f"Q{q}",
                    label=f"Quarter {q}",
                    opening=_r2(opening),
                    principal=_r2(principal),
                    interest=_r2(closing - opening),
                    closing=_r2(closing),
                    rate_pct=round(rate_pct, 2),
                )
            )
            opening = closing
        if years - total_q / 4.0 > 1e-6:
            rem_days = round((years - total_q / 4.0) * 365)
            schedule.append(
                ScheduleRow(
                    period="Broken",
                    label=f"Remaining {rem_days} day(s)" if rem_days else "Broken period",
                    opening=_r2(opening),
                    principal=_r2(principal),
                    interest=_r2(maturity - opening),
                    closing=_r2(maturity),
                    rate_pct=round(rate_pct, 2),
                    note="Simple interest on broken period",
                )
            )
    else:
        full_years = math.floor(years + 1e-9)
        opening = principal
        for yr in range(1, full_years + 1):
            closing = _fd_maturity_exact(principal, rate_pct, float(yr), compounding)
            schedule.append(
                ScheduleRow(
                    period=f"Year {yr}",
                    label=f"Months {(yr - 1) * 12 + 1}–{yr * 12}",
                    opening=_r2(opening),
                    principal=_r2(principal),
                    interest=_r2(closing - opening),
                    closing=_r2(closing),
                    rate_pct=round(rate_pct, 2),
                )
            )
            opening = closing
        if years - full_years > 1e-6:
            schedule.append(
                ScheduleRow(
                    period="Final",
                    label="Remaining period",
                    opening=_r2(opening),
                    principal=_r2(principal),
                    interest=_r2(maturity - opening),
                    closing=_r2(maturity),
                    rate_pct=round(rate_pct, 2),
                    note="Simple interest after last full compounding period" if (years * compounding) % 1 > 1e-6 else "",
                )
            )

    tax_safety = _tax_safety_block(fy_interest, maturity, effective_category)

    assumptions = [
        (
            f"Interest compounded {'quarterly' if compounding == 4 else 'monthly' if compounding == 12 else 'half-yearly' if compounding == 2 else 'annually'} "
            "with simple interest for any broken period after the last full compounding period."
            if compounding > 0
            else "Simple interest applied (standard for short tenures / no compounding yield published)."
        ),
        "Pre-tax illustration; day-count basis 365 days/year.",
        "Resident Indian senior citizens receive +0.50% p.a. where applicable; actual rate confirmed at booking.",
    ]
    if nri and category == "senior":
        assumptions.append("Senior-citizen bonus is restricted to resident Indian citizens; regular rate applied for NRE/NRO.")
    if tax_saver:
        assumptions.append(
            f"Tax-Saver FD has a mandatory 5-year (60-month) lock-in with no premature withdrawal or loan. "
            f"Section 80C deduction is capped at {_inr_fmt(TAX_SAVER_80C_CAP)}/FY (old tax regime)."
        )
        if principal > TAX_SAVER_80C_CAP:
            assumptions.append(f"Amount exceeds the {_inr_fmt(TAX_SAVER_80C_CAP)}/FY Section 80C deduction cap.")

    tenure_label = f"{days_val} days" if days_val is not None else f"{months_equiv:g} months"
    return CalcResult(
        calculator="fd_cumulative",
        title=f"{'Tax-Saver ' if tax_saver else ''}FD Maturity ({tenure_label}, {effective_category.title()})",
        inputs={
            "principal": _r2(principal),
            "rate_pct": round(rate_pct, 4),
            "months": round(months_equiv, 3),
            "days": days_val,
            "compounding": compounding,
            "category": effective_category,
            "tax_saver": tax_saver,
            "nri": nri,
        },
        rate_used=_rate_used_obj(rate_pct, tenure_band=tenure_band, compounding=compounding, source=citation),
        summary={
            "principal": _r2(principal),
            "total_principal": _r2(principal),
            "total_interest": _r2(interest),
            "maturity": _r2(maturity),
            "effective_yield_pct": round(eff_yield, 2),
            "fy_interest_estimate": _r2(fy_interest),
        },
        schedule=schedule,
        tax_and_safety=tax_safety,
        alternatives=list(alternatives or []),
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "fd_cumulative",
            "amount": _r2(principal),
            "months": round(months_equiv),
            "category": effective_category,
            "max_amount": RETAIL_FD_MAX_EXCLUSIVE - 1_000,
        },
    )


def calc_fd_payout(
    principal: float,
    months: float,
    quarterly_rate_pct: float,
    payout: Literal["monthly", "quarterly", "half_yearly", "annual"] = "monthly",
    monthly_rate_pct: float | None = None,
    category: Literal["regular", "senior"] = "regular",
    tenure_band: str = "",
    nri: bool = False,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Non-cumulative FD payout calculator (monthly at AU's published discounted rate or exact formula, quarterly, half-yearly, annual)."""
    _validate_retail_fd_amount(principal)
    if payout not in ("monthly", "quarterly", "half_yearly", "annual"):
        raise ValueError("Payout must be 'monthly', 'quarterly', 'half_yearly', or 'annual'.")
    if payout == "monthly" and months <= 3:
        raise ValueError("Monthly payout FD requires a tenure strictly greater than 3 months.")
    if payout == "quarterly" and months < 3:
        raise ValueError("Quarterly payout FD requires a tenure of at least 3 months.")
    if payout == "half_yearly" and months < 6:
        raise ValueError("Half-yearly payout FD requires a tenure of at least 6 months.")
    if payout == "annual" and months < 12:
        raise ValueError("Annual payout FD requires a tenure of at least 12 months.")
    if months > 120:
        raise ValueError("Maximum retail FD tenure is 120 months (10 years).")

    effective_category = "regular" if nri else category
    used_formula_discount = False
    if payout == "monthly":
        if monthly_rate_pct is not None:
            applied_rate = monthly_rate_pct
        else:
            applied_rate = discounted_monthly_rate(quarterly_rate_pct)
            used_formula_discount = True
        periods_per_year = 12
        payout_label = "Monthly"
    elif payout == "quarterly":
        applied_rate = quarterly_rate_pct
        periods_per_year = 4
        payout_label = "Quarterly"
    elif payout == "half_yearly":
        applied_rate = quarterly_rate_pct
        periods_per_year = 2
        payout_label = "Half-yearly"
    else:
        applied_rate = quarterly_rate_pct
        periods_per_year = 1
        payout_label = "Annual"

    periodic_payout = principal * (applied_rate / 100.0) / periods_per_year
    annual_payout = periodic_payout * periods_per_year
    total_payouts = months * (periods_per_year / 12.0)
    total_interest = annual_payout * (months / 12.0)

    tax_safety = _tax_safety_block(annual_payout, principal + periodic_payout, effective_category)

    assumptions = [
        "Principal is returned at maturity; interest is paid out periodically without compounding.",
        (
            f"Monthly payout uses AU's published discounted rate ({applied_rate:.2f}% p.a.)."
            if payout == "monthly" and not used_formula_discount
            else f"Monthly payout uses discounted rate formula 12×((1+r_q/400)^(1/3)−1) = {applied_rate:.4f}% p.a. derived from {quarterly_rate_pct:.2f}% p.a."
            if payout == "monthly"
            else f"{payout_label} payout is calculated at {applied_rate:.2f}% p.a. on principal."
        ),
        "Pre-tax illustration; TDS is deducted per FY if aggregate interest crosses Section 194A thresholds.",
    ]
    if nri and category == "senior":
        assumptions.append("Senior-citizen bonus is restricted to resident Indian citizens; regular rate applied for NRE/NRO.")

    schedule = [
        ScheduleRow(
            period=f"Per {payout_label.lower().rstrip('ly') if payout_label != 'Monthly' else 'month'}",
            label=f"{total_payouts:g} payouts over {months:g} months",
            opening=_r2(principal),
            principal=_r2(principal),
            interest=_r2(periodic_payout),
            closing=_r2(principal),
            rate_pct=round(applied_rate, 4),
        )
    ]

    return CalcResult(
        calculator="fd_payout",
        title=f"FD {payout_label} Payout ({months:g} months, {effective_category.title()})",
        inputs={
            "principal": _r2(principal),
            "months": months,
            "quarterly_rate_pct": round(quarterly_rate_pct, 4),
            "monthly_rate_pct": round(monthly_rate_pct, 4) if monthly_rate_pct is not None else None,
            "payout": payout,
            "category": effective_category,
            "nri": nri,
        },
        rate_used=_rate_used_obj(
            applied_rate,
            tenure_band=tenure_band,
            compounding=periods_per_year,
            source=citation,
            text=f"{applied_rate:.2f}% p.a. ({payout_label.lower()} payout)",
        ),
        summary={
            "principal": _r2(principal),
            "payout_frequency": payout,
            "periodic_payout": _r2(periodic_payout),
            "annual_payout": _r2(annual_payout),
            "total_interest": _r2(total_interest),
            "maturity_principal_returned": _r2(principal),
            "effective_rate_pct": round(applied_rate, 4),
        },
        schedule=schedule,
        tax_and_safety=tax_safety,
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "fd_payout",
            "amount": _r2(principal),
            "months": round(months),
            "payout": payout,
            "category": effective_category,
            "max_amount": RETAIL_FD_MAX_EXCLUSIVE - 1_000,
        },
    )


def calc_rd(
    monthly_deposit: float,
    months: int,
    rate_pct: float,
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    tenure_band: str = "",
    nri: bool = False,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Recurring Deposit maturity calculator (IBA quarterly compounding of monthly instalments)."""
    if monthly_deposit < 100 or monthly_deposit > 500_000:
        raise ValueError("Monthly RD instalment must be between ₹100 and ₹5,00,000.")
    if not isinstance(months, int) or months < 3 or months > 120:
        raise ValueError("RD tenure must be a whole number of months between 3 and 120.")
    if rate_pct < 0 or rate_pct > 25:
        raise ValueError("RD interest rate must be between 0% and 25% p.a.")

    effective_category = "regular" if nri else category
    factor = _rd_factor(rate_pct, months, compounding)
    maturity = monthly_deposit * factor
    total_principal = monthly_deposit * months
    interest = maturity - total_principal

    # Schedule: monthly when <= 12m, yearly rollup when > 12m
    schedule: list[ScheduleRow] = []
    if months <= 12:
        prev_mat = 0.0
        for m in range(1, months + 1):
            cum_prin = monthly_deposit * m
            cum_mat = monthly_deposit * _rd_factor(rate_pct, m, compounding)
            int_step = cum_mat - prev_mat - monthly_deposit
            schedule.append(
                ScheduleRow(
                    period=f"Month {m}",
                    label=f"Instalment {m}",
                    opening=_r2(prev_mat),
                    deposit_or_emi=_r2(monthly_deposit),
                    principal=_r2(cum_prin),
                    interest=_r2(int_step),
                    closing=_r2(cum_mat),
                    rate_pct=round(rate_pct, 2),
                )
            )
            prev_mat = cum_mat
    else:
        prev_mat = 0.0
        prev_m = 0
        for yr in range(1, math.ceil(months / 12) + 1):
            m_end = min(yr * 12, months)
            deposited = monthly_deposit * (m_end - prev_m)
            cum_mat = monthly_deposit * _rd_factor(rate_pct, m_end, compounding)
            schedule.append(
                ScheduleRow(
                    period=f"Year {yr}",
                    label=f"Months {prev_m + 1}–{m_end}",
                    opening=_r2(prev_mat),
                    deposit_or_emi=_r2(deposited),
                    principal=_r2(monthly_deposit * m_end),
                    interest=_r2(cum_mat - prev_mat - deposited),
                    closing=_r2(cum_mat),
                    rate_pct=round(rate_pct, 2),
                )
            )
            prev_mat = cum_mat
            prev_m = m_end

    years = months / 12.0
    fy_interest = interest / years if years > 1.0 else interest
    tax_safety = _tax_safety_block(fy_interest, maturity, effective_category)

    assumptions = [
        "Uses standard IBA quarterly-compounding formula assuming monthly instalments paid at the start of each month.",
        "Pre-tax illustration; TDS applies to RD interest as well if aggregate FY deposit interest crosses Section 194A thresholds.",
    ]
    if nri and category == "senior":
        assumptions.append("Senior-citizen bonus is restricted to resident Indian citizens; regular rate applied for NRE/NRO.")

    return CalcResult(
        calculator="rd",
        title=f"RD Maturity ({_inr_fmt(monthly_deposit)}/mo for {months} months, {effective_category.title()})",
        inputs={
            "monthly_deposit": _r2(monthly_deposit),
            "months": months,
            "rate_pct": round(rate_pct, 4),
            "compounding": compounding,
            "category": effective_category,
            "nri": nri,
        },
        rate_used=_rate_used_obj(rate_pct, tenure_band=tenure_band, compounding=compounding, source=citation),
        summary={
            "monthly_deposit": _r2(monthly_deposit),
            "total_principal": _r2(total_principal),
            "total_interest": _r2(interest),
            "maturity": _r2(maturity),
            "fy_interest_estimate": _r2(fy_interest),
        },
        schedule=schedule,
        tax_and_safety=tax_safety,
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "rd",
            "amount": _r2(monthly_deposit),
            "months": months,
            "category": effective_category,
        },
    )


def rd_monthly_for_goal(
    target: float,
    months: int,
    rate_pct: float,
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    tenure_band: str = "",
    citation: CitationRef | None = None,
) -> CalcResult:
    """Compute the monthly RD instalment required to reach a target maturity corpus."""
    if target < 1_000:
        raise ValueError("Target amount must be at least ₹1,000.")
    if not isinstance(months, int) or months < 3 or months > 120:
        raise ValueError("RD tenure must be a whole number of months between 3 and 120.")
    if rate_pct < 0 or rate_pct > 25:
        raise ValueError("RD interest rate must be between 0% and 25% p.a.")

    factor = _rd_factor(rate_pct, months, compounding)
    monthly_needed = target / factor
    total_paid = monthly_needed * months
    interest = target - total_paid
    years = months / 12.0
    fy_interest = interest / years if years > 1.0 else interest
    tax_safety = _tax_safety_block(fy_interest, target, category)

    return CalcResult(
        calculator="rd_goal",
        title=f"Monthly RD Needed for {_inr_fmt(target)} in {months} months",
        inputs={
            "target": _r2(target),
            "months": months,
            "rate_pct": round(rate_pct, 4),
            "compounding": compounding,
            "category": category,
        },
        rate_used=_rate_used_obj(rate_pct, tenure_band=tenure_band, compounding=compounding, source=citation),
        summary={
            "target": _r2(target),
            "monthly_deposit": _r2(monthly_needed),
            "total_principal": _r2(total_paid),
            "total_interest": _r2(interest),
            "maturity": _r2(target),
        },
        schedule=[],
        tax_and_safety=tax_safety,
        alternatives=[],
        assumptions=[
            "Uses standard IBA quarterly-compounding formula assuming monthly instalments paid at the start of each month.",
            "Pre-tax illustration; actual RD instalments are rounded per AU booking rules.",
        ],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "rd_goal",
            "target": _r2(target),
            "months": months,
            "category": category,
        },
    )


def _normalise_slab(slab: Any) -> dict[str, Any]:
    if isinstance(slab, dict):
        return {
            "lo": float(slab["lo"]),
            "hi": float(slab["hi"]) if slab.get("hi") is not None else None,
            "rate": float(slab["rate"]),
            "label": str(slab.get("label", "")),
            "rule": str(slab.get("rule", "incremental")),
            "sentence_id": slab.get("sentence_id", ""),
        }
    # Supports saarthi.rag.rate_tables.SavingsSlab objects without circular import
    return {
        "lo": float(slab.lo),
        "hi": float(slab.hi) if slab.hi is not None else None,
        "rate": float(slab.rate),
        "label": str(getattr(slab, "label", "")),
        "rule": str(getattr(slab, "rule", "incremental")),
        "sentence_id": str(getattr(slab, "sentence_id", "")),
    }


def _rate_for_bounds(slabs: list[dict[str, Any]], lo_target: float, fallback: float) -> float:
    for s in slabs:
        if abs(s["lo"] - lo_target) < 1.0:
            return s["rate"]
    return fallback


def calc_savings_interest(
    balance: float,
    slabs: Sequence[Any] | None = None,
    days_in_month: int = 30,
    category: Literal["regular", "senior"] = "regular",
    citation: CitationRef | None = None,
) -> CalcResult:
    """Compute AU savings account interest using AU's exact slab rules:

    * Balance < ₹100 Cr: incremental slabs (each portion earns only its own slab's rate).
    * ₹100 Cr <= Balance < ₹750 Cr: <₹1L at 2.50% (first slab rate); flat 7.00% on the entire balance ≥ ₹1L.
    * Balance >= ₹750 Cr: <₹1L at 2.50%; ₹1L to <₹750 Cr (₹749.99 Cr) at 7.00%; amount ≥ ₹750 Cr at 4.00%.
    """
    if balance < 0:
        raise ValueError("Savings balance cannot be negative.")
    if days_in_month < 28 or days_in_month > 31:
        raise ValueError("days_in_month must be between 28 and 31.")

    using_default_slabs = slabs is None
    raw_slabs = list(DEFAULT_AU_SAVINGS_SLABS if slabs is None else slabs)
    norm_slabs = sorted((_normalise_slab(s) for s in raw_slabs), key=lambda s: s["lo"])
    if not norm_slabs:
        raise ValueError("At least one savings slab is required.")

    schedule: list[ScheduleRow] = []
    annual_interest = 0.0
    one_lakh = 100_000.0
    hundred_cr = 1_000_000_000.0
    seven_fifty_cr = 7_500_000_000.0

    if balance == 0:
        methodology = "zero_balance"
        tier_note = "Zero balance earns no interest."
    elif balance < hundred_cr:
        methodology = "incremental"
        tier_note = "Uses AU's incremental slab rule for balances below ₹100 crore (each portion earns only its slab's rate — the top rate does NOT apply to the full balance)."
        idx = 1
        for s in norm_slabs:
            if s["lo"] >= hundred_cr:
                break
            upper = s["hi"] if s["hi"] is not None else float("inf")
            portion = max(0.0, min(balance, upper) - s["lo"])
            if portion <= 0:
                continue
            part_int = portion * (s["rate"] / 100.0)
            annual_interest += part_int
            schedule.append(
                ScheduleRow(
                    period=f"Slab {idx}",
                    label=s["label"] or f"{_inr_fmt(s['lo'])} – {_inr_fmt(upper) if math.isfinite(upper) else 'above'}",
                    principal=_r2(portion),
                    interest=_r2(part_int),
                    rate_pct=s["rate"],
                    note="Incremental portion",
                )
            )
            idx += 1
    elif balance < seven_fifty_cr:
        methodology = "flat_above_1l"
        base_rate = _rate_for_bounds(norm_slabs, 0.0, 2.50)
        flat_rate = _rate_for_bounds(norm_slabs, hundred_cr, 7.00)
        p1 = min(balance, one_lakh)
        p2 = max(0.0, balance - one_lakh)
        i1 = p1 * (base_rate / 100.0)
        i2 = p2 * (flat_rate / 100.0)
        annual_interest = i1 + i2
        tier_note = f"For ₹100 crore to < ₹750 crore, AU pays {base_rate:.2f}% on < ₹1 lakh and a flat {flat_rate:.2f}% on the remaining balance ≥ ₹1 lakh."
        schedule = [
            ScheduleRow(
                period="Slab 1",
                label="Less than INR 1 Lakh",
                principal=_r2(p1),
                interest=_r2(i1),
                rate_pct=base_rate,
                note="Base tier",
            ),
            ScheduleRow(
                period="Slab 2",
                label="INR 1 Lakh to less than INR 750 Crores",
                principal=_r2(p2),
                interest=_r2(i2),
                rate_pct=flat_rate,
                note="Flat rate on entire balance ≥ ₹1 Lakh",
            ),
        ]
    else:
        methodology = "flat_above_750cr"
        base_rate = _rate_for_bounds(norm_slabs, 0.0, 2.50)
        mid_rate = _rate_for_bounds(norm_slabs, hundred_cr, 7.00)
        top_rate = _rate_for_bounds(norm_slabs, seven_fifty_cr, 4.00)
        p1 = one_lakh
        p2 = seven_fifty_cr - one_lakh
        p3 = balance - seven_fifty_cr
        i1 = p1 * (base_rate / 100.0)
        i2 = p2 * (mid_rate / 100.0)
        i3 = p3 * (top_rate / 100.0)
        annual_interest = i1 + i2 + i3
        tier_note = (
            f"For ₹750 crore & above, AU pays {base_rate:.2f}% on < ₹1 lakh, {mid_rate:.2f}% on "
            f"₹1 lakh to < ₹750 crore, and {top_rate:.2f}% on the balance ≥ ₹750 crore."
        )
        schedule = [
            ScheduleRow(
                period="Slab 1",
                label="Less than INR 1 Lakh",
                principal=_r2(p1),
                interest=_r2(i1),
                rate_pct=base_rate,
                note="Base tier",
            ),
            ScheduleRow(
                period="Slab 2",
                label="INR 1 Lakh to less than INR 750 Crores",
                principal=_r2(p2),
                interest=_r2(i2),
                rate_pct=mid_rate,
                note="Flat rate on ₹1 Lakh to < ₹750 Crore",
            ),
            ScheduleRow(
                period="Slab 3",
                label="INR 750 Crores & above",
                principal=_r2(p3),
                interest=_r2(i3),
                rate_pct=top_rate,
                note="Flat rate on amount ≥ ₹750 Crore",
            ),
        ]

    effective_rate = (annual_interest / balance * 100.0) if balance > 0 else 0.0
    daily_interest = annual_interest / 365.0
    monthly_interest = annual_interest * (days_in_month / 365.0)
    # Informational monthly-compounded annual growth (if interest stays untouched in the account)
    annual_with_monthly_credit = balance * ((1.0 + (effective_rate / 100.0) / 12.0) ** 12 - 1.0) if balance > 0 else 0.0

    safety = dicgc_cover(balance + annual_interest)
    deduction_label = "Section 80TTB (₹50,000 for seniors, old regime)" if category == "senior" else "Section 80TTA (₹10,000, old regime)"
    tax_safety = {
        "estimated_tds": 0.0,
        "tds_threshold": None,
        "tds_rate": 0.0,
        "form_15gh_eligible_note": f"No TDS on domestic savings account interest under Sec 194A. Eligible deduction: {deduction_label}.",
        "dicgc_covered": safety["dicgc_covered"],
        "dicgc_excess": safety["dicgc_excess"],
        "note": f"Savings account interest is taxable at slab rate; {deduction_label} may apply. {safety['note']}",
    }

    assumptions = [
        "Calculated daily on end-of-day balance (actual/365 basis) and credited monthly.",
        tier_note,
        f"Monthly figure shown assumes a constant daily balance for {days_in_month} days ({days_in_month}/365 of annual simple interest).",
    ]
    if using_default_slabs:
        assumptions.append("Slab rates defaulted to AU's published retail savings schedule; pass discovered slabs for live citation grounding.")

    return CalcResult(
        calculator="savings_interest",
        title=f"Savings Account Interest ({_inr_fmt(balance)})",
        inputs={
            "balance": _r2(balance),
            "days_in_month": days_in_month,
            "category": category,
            "methodology": methodology,
        },
        rate_used=_rate_used_obj(
            effective_rate,
            tenure_band="Daily balance, monthly credit",
            compounding=12,
            source=citation,
            text=f"{effective_rate:.2f}% p.a. effective",
        ),
        summary={
            "balance": _r2(balance),
            "annual_interest": _r2(annual_interest),
            "annual_interest_with_monthly_credit": _r2(annual_with_monthly_credit),
            "monthly_interest": _r2(monthly_interest),
            "daily_interest": _r2(daily_interest),
            "effective_rate_pct": round(effective_rate, 4),
            "methodology": methodology,
        },
        schedule=schedule,
        tax_and_safety=tax_safety,
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "savings_interest",
            "balance": _r2(balance),
        },
    )


def calc_premature_withdrawal(
    principal: float,
    booked_rate_pct: float | None,
    card_rate_for_elapsed_pct: float | None,
    elapsed_days: int | None = None,
    elapsed_months: float | None = None,
    original_days: int | None = None,
    penalty_pct: float = 1.0,
    compounding: int = 4,
    tax_saver: bool = False,
    citation: CitationRef | None = None,
    original_months: float | None = None,
    category: Literal["regular", "senior"] = "regular",
) -> CalcResult:
    """Premature FD withdrawal estimate: min(booked, card rate for period held) − penalty%. Zero interest within 7 days."""
    if booked_rate_pct is None or card_rate_for_elapsed_pct is None:
        raise ValueError("Give the tenure it was booked for and the time held, so that AU's rates for both can be looked up.")
    if original_days is None and original_months:
        original_days = round(original_months * DAYS_PER_MONTH)
    _validate_retail_fd_amount(principal)
    if tax_saver:
        raise ValueError("Tax-Saver FD cannot be prematurely withdrawn during its 5-year lock-in (except death or court order).")
    if penalty_pct < 0 or penalty_pct > 5:
        raise ValueError("Penalty percentage must be between 0% and 5%.")
    if elapsed_days is None and elapsed_months is None:
        raise ValueError("Provide either `elapsed_days` or `elapsed_months`.")
    if elapsed_days is not None and elapsed_days < 0:
        raise ValueError("elapsed_days cannot be negative.")
    if elapsed_months is not None and elapsed_months < 0:
        raise ValueError("elapsed_months cannot be negative.")

    if elapsed_days is not None:
        if original_days is not None and elapsed_days >= original_days:
            raise ValueError("elapsed_days must be less than original_days for premature withdrawal.")
        eff_days = float(elapsed_days)
        years = eff_days / 365.0
        months_equiv = eff_days / DAYS_PER_MONTH
    else:
        assert elapsed_months is not None
        months_equiv = float(elapsed_months)
        years = months_equiv / 12.0
        eff_days = months_equiv * DAYS_PER_MONTH
        if original_days is not None and eff_days >= original_days:
            raise ValueError("elapsed_months must be shorter than original tenure for premature withdrawal.")

    base_rate = min(booked_rate_pct, card_rate_for_elapsed_pct)
    if eff_days < 7:
        eff_rate = 0.0
        payout = principal
        interest = 0.0
        no_penalty_payout = principal
        penalty_cost = 0.0
        note = "No interest is payable on domestic FDs closed within 7 days of booking."
    else:
        eff_rate = max(0.0, base_rate - penalty_pct)
        payout = _fd_maturity_exact(principal, eff_rate, years, compounding)
        interest = payout - principal
        no_penalty_payout = _fd_maturity_exact(principal, base_rate, years, compounding)
        penalty_cost = max(0.0, no_penalty_payout - payout)
        note = f"Effective rate = min({booked_rate_pct:.2f}%, {card_rate_for_elapsed_pct:.2f}%) − {penalty_pct:.2f}% = {eff_rate:.2f}% p.a."

    return CalcResult(
        calculator="premature_withdrawal",
        title=f"Premature FD Withdrawal ({round(eff_days)} days held)",
        inputs={
            "principal": _r2(principal),
            "booked_rate_pct": round(booked_rate_pct, 4),
            "card_rate_for_elapsed_pct": round(card_rate_for_elapsed_pct, 4),
            "elapsed_days": elapsed_days,
            "elapsed_months": elapsed_months,
            "penalty_pct": penalty_pct,
            "compounding": compounding,
        },
        rate_used=_rate_used_obj(eff_rate, tenure_band=f"{months_equiv:.1f} months held", compounding=compounding, source=citation),
        summary={
            "principal": _r2(principal),
            "effective_rate_pct": round(eff_rate, 4),
            "payout": _r2(payout),
            "interest_earned": _r2(interest),
            "payout_without_penalty": _r2(no_penalty_payout),
            "penalty_cost": _r2(penalty_cost),
        },
        schedule=[
            ScheduleRow(
                period=1,
                label="With penalty",
                principal=_r2(principal),
                interest=_r2(interest),
                closing=_r2(payout),
                rate_pct=round(eff_rate, 2),
                note=note,
            ),
            ScheduleRow(
                period=2,
                label="Without penalty (comparison)",
                principal=_r2(principal),
                interest=_r2(no_penalty_payout - principal),
                closing=_r2(no_penalty_payout),
                rate_pct=round(base_rate, 2),
            ),
        ],
        tax_and_safety=dicgc_cover(payout),
        alternatives=[],
        assumptions=[
            "Uses current card rate for the elapsed period if historical booking-date card rate is not supplied.",
            "Standard AU premature closure penalty is 1% p.a. on retail FDs and RDs; 0% interest if closed within 7 days.",
            "Pre-tax illustration; actual premature payout is computed by AU on exact day count.",
        ],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive=None,
    )


def add_calendar_months(start: date, months: int) -> date:
    """Add calendar months to a date with month-end clamping (31 Jan + 1m → 28/29 Feb)."""
    total_m = (start.month - 1) + months
    year = start.year + total_m // 12
    month = total_m % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))


def calc_maturity_date(
    start_date: str | date,
    months: int = 0,
    days: int = 0,
    principal: float | None = None,
    rate_pct: float | None = None,
    compounding: int = 4,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Calendar maturity date calculation (with leap-year & month-end clamping)."""
    d0 = date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
    if months < 0 or days < 0:
        raise ValueError("Tenure months and days cannot be negative.")
    if months == 0 and days == 0:
        raise ValueError("Provide a positive tenure in months and/or days.")
    if months > 120:
        raise ValueError("Maximum retail FD tenure is 120 months.")

    from datetime import timedelta

    mat_date = add_calendar_months(d0, months) + timedelta(days=days)
    total_days = (mat_date - d0).days
    if total_days < 7:
        raise ValueError("Minimum FD tenure is 7 days.")
    if total_days > 3660:
        raise ValueError("Maximum retail FD tenure is 10 years.")

    is_weekend = mat_date.weekday() >= 5
    summary: dict[str, Any] = {
        "start_date": d0.isoformat(),
        "maturity_date": mat_date.isoformat(),
        "total_days": total_days,
        "maturity_weekday": mat_date.strftime("%A"),
        "falls_on_weekend": is_weekend,
    }
    if principal is not None and rate_pct is not None:
        fd_res = calc_fd(principal=principal, rate_pct=rate_pct, days=total_days, compounding=compounding, citation=citation)
        summary["maturity"] = fd_res.summary["maturity"]
        summary["total_interest"] = fd_res.summary["total_interest"]

    assumptions = [
        "Calendar months are added first with month-end clamping (e.g. 31 Jan + 1 month → 28/29 Feb), then any extra days.",
        "If the maturity date falls on a weekend or bank holiday, actual payout occurs on the next working day.",
    ]

    return CalcResult(
        calculator="maturity_date",
        title=f"Maturity Date from {d0.isoformat()}",
        inputs={"start_date": d0.isoformat(), "months": months, "days": days},
        rate_used=_rate_used_obj(rate_pct, tenure_band=f"{total_days} days", compounding=compounding, source=citation) if rate_pct is not None else None,
        summary=summary,
        schedule=[],
        tax_and_safety=dicgc_cover(summary["maturity"]) if "maturity" in summary else {},
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive=None,
    )


def calc_fd_ladder(
    total_principal: float,
    rung_tenures_months: Sequence[int],
    rung_rates_pct: Sequence[float],
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    single_fd_rate_pct: float | None = None,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Split principal across K FD rungs (remainder rupee placed in last rung so sum equals total_principal exactly)."""
    k = len(rung_tenures_months)
    if k < 2 or k > 5:
        raise ValueError("FD ladder must have between 2 and 5 rungs.")
    if len(rung_rates_pct) != k:
        raise ValueError("rung_rates_pct must have the same length as rung_tenures_months.")
    if total_principal < k * 1_000:
        raise ValueError(f"Minimum total amount for a {k}-rung ladder is {_inr_fmt(k * 1_000)}.")
    if total_principal >= RETAIL_FD_MAX_EXCLUSIVE:
        raise ValueError("Retail FD ladder applies only below ₹3 crore.")

    base_rung = math.floor(total_principal / k)
    amounts = [float(base_rung)] * (k - 1) + [float(total_principal - base_rung * (k - 1))]

    schedule: list[ScheduleRow] = []
    total_maturity = 0.0
    total_interest = 0.0
    weighted_rate_sum = 0.0

    for idx, (amt, mo, rate) in enumerate(zip(amounts, rung_tenures_months, rung_rates_pct, strict=True), start=1):
        if mo < 1 or mo > 120:
            raise ValueError("Each rung tenure must be between 1 and 120 months.")
        mat = _fd_maturity_exact(amt, rate, mo / 12.0, compounding)
        intr = mat - amt
        total_maturity += mat
        total_interest += intr
        weighted_rate_sum += amt * rate
        schedule.append(
            ScheduleRow(
                period=f"Rung {idx}",
                label=f"{mo} months",
                opening=_r2(amt),
                principal=_r2(amt),
                interest=_r2(intr),
                closing=_r2(mat),
                rate_pct=round(rate, 2),
            )
        )

    avg_rate = weighted_rate_sum / total_principal
    max_tenure = max(rung_tenures_months)
    compare_rate = single_fd_rate_pct if single_fd_rate_pct is not None else rung_rates_pct[rung_tenures_months.index(max_tenure)]
    single_mat = _fd_maturity_exact(total_principal, compare_rate, max_tenure / 12.0, compounding)
    single_int = single_mat - total_principal

    alternatives = [
        {
            "label": f"Single {max_tenure}-month FD @ {compare_rate:.2f}%",
            "detail": f"Maturity {_inr_fmt(single_mat)} (interest {_inr_fmt(single_int)}). Less liquidity than staggered rungs.",
            "gain": _r2(single_int - total_interest),
        }
    ]

    return CalcResult(
        calculator="fd_ladder",
        title=f"{k}-Rung FD Ladder ({_inr_fmt(total_principal)})",
        inputs={
            "total_principal": _r2(total_principal),
            "rung_tenures_months": list(rung_tenures_months),
            "rung_rates_pct": [round(r, 4) for r in rung_rates_pct],
            "category": category,
        },
        rate_used=_rate_used_obj(
            avg_rate,
            tenure_band=f"{min(rung_tenures_months)}–{max_tenure} months",
            compounding=compounding,
            source=citation,
            text=f"{avg_rate:.2f}% weighted avg p.a.",
        ),
        summary={
            "total_principal": _r2(total_principal),
            "total_interest": _r2(total_interest),
            "total_maturity": _r2(total_maturity),
            "weighted_avg_rate_pct": round(avg_rate, 2),
            "single_fd_interest": _r2(single_int),
            "liquidity_events": k,
        },
        schedule=schedule,
        tax_and_safety=dicgc_cover(total_maturity),
        alternatives=alternatives,
        assumptions=[
            "Remainder rupee(s) are assigned to the last rung so the rungs sum to the exact total principal.",
            "Each rung earns its own tenure-band rate; reinvesting matured rungs depends on prevailing rates at maturity.",
        ],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive=None,
    )
