"""Comparison and goal-planning calculators: FD vs RD, goal planner, and savings vs FD."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

from saarthi.calculators.deposits import (
    DAYS_PER_MONTH,
    DEFAULT_AU_SAVINGS_SLABS,
    RETAIL_FD_MAX_EXCLUSIVE,
    _fd_maturity_exact,
    _inr_fmt,
    _r2,
    _rd_factor,
    _tax_safety_block,
    calc_fd,
    calc_rd,
    calc_savings_interest,
    dicgc_cover,
)
from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult, CitationRef, ScheduleRow
from saarthi.rag.tenure import row_band_days, tenure_to_days


def compare_fd_vs_rd(
    total_outlay: float,
    months: int,
    fd_rate_pct: float,
    rd_rate_pct: float,
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    citation: CitationRef | None = None,
) -> CalcResult:
    """Compare investing the same total outlay `S` as a lump-sum FD vs equal monthly RD instalments over `N` months."""
    if total_outlay < 1_200:
        raise ValueError("Total outlay must be at least ₹1,200.")
    if total_outlay >= RETAIL_FD_MAX_EXCLUSIVE:
        raise ValueError("Retail deposit comparison applies only below ₹3 crore.")
    if not isinstance(months, int) or months < 3 or months > 120:
        raise ValueError("Tenure must be a whole number of months between 3 and 120.")

    monthly_rd = total_outlay / months
    fd_res = calc_fd(principal=total_outlay, rate_pct=fd_rate_pct, months=months, compounding=compounding, category=category, citation=citation)
    rd_res = calc_rd(monthly_deposit=monthly_rd, months=months, rate_pct=rd_rate_pct, compounding=compounding, category=category, citation=citation)

    fd_mat = fd_res.summary["maturity"]
    fd_int = fd_res.summary["total_interest"]
    rd_mat = rd_res.summary["maturity"]
    rd_int = rd_res.summary["total_interest"]
    delta = fd_int - rd_int

    schedule = [
        ScheduleRow(
            period="FD",
            label=f"Lump sum {_inr_fmt(total_outlay)} on day 1",
            principal=_r2(total_outlay),
            interest=_r2(fd_int),
            closing=_r2(fd_mat),
            rate_pct=round(fd_rate_pct, 2),
            note="Full principal compounds from day 1",
        ),
        ScheduleRow(
            period="RD",
            label=f"{_inr_fmt(monthly_rd)}/mo × {months} months",
            deposit_or_emi=_r2(monthly_rd),
            principal=_r2(total_outlay),
            interest=_r2(rd_int),
            closing=_r2(rd_mat),
            rate_pct=round(rd_rate_pct, 2),
            note="Average deposit stays invested ~half the tenure",
        ),
    ]

    alternatives = [
        {
            "label": "Interest difference (FD minus RD)",
            "detail": (
                f"FD earns {_inr_fmt(delta)} more than RD on the same total principal because the entire "
                f"{_inr_fmt(total_outlay)} compounds from day 1, whereas RD instalments are deposited gradually."
            ),
            "gain": _r2(delta),
        }
    ]

    return CalcResult(
        calculator="fd_vs_rd",
        title=f"FD vs RD Comparison ({_inr_fmt(total_outlay)} over {months} months)",
        inputs={
            "total_outlay": _r2(total_outlay),
            "months": months,
            "monthly_rd_instalment": _r2(monthly_rd),
            "fd_rate_pct": round(fd_rate_pct, 4),
            "rd_rate_pct": round(rd_rate_pct, 4),
            "category": category,
        },
        rate_used={
            "value": round(fd_rate_pct, 4),
            "text": f"FD {fd_rate_pct:.2f}% / RD {rd_rate_pct:.2f}% p.a.",
            "tenure_band": f"{months} months",
            "compounding": compounding,
            "source": citation.model_dump() if citation else None,
        },
        summary={
            "total_outlay": _r2(total_outlay),
            "fd_maturity": _r2(fd_mat),
            "fd_interest": _r2(fd_int),
            "fd_effective_yield_pct": fd_res.summary["effective_yield_pct"],
            "rd_monthly_deposit": _r2(monthly_rd),
            "rd_maturity": _r2(rd_mat),
            "rd_interest": _r2(rd_int),
            "interest_delta_fd_minus_rd": _r2(delta),
        },
        schedule=schedule,
        tax_and_safety=fd_res.tax_and_safety,
        alternatives=alternatives,
        assumptions=[
            "Both FD and RD assume quarterly compounding (IBA standard for RD).",
            "FD requires the full outlay upfront; RD spreads the same total outlay evenly across monthly instalments.",
            "Pre-tax illustration comparing cashflows neutrally — not a recommendation.",
        ],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "fd_vs_rd",
            "total_outlay": _r2(total_outlay),
            "months": months,
            "category": category,
        },
    )


def plan_goal(
    target: float,
    months: int,
    fd_rate_pct: float,
    rd_rate_pct: float,
    lump_sum: float = 0.0,
    compounding: int = 4,
    category: Literal["regular", "senior"] = "regular",
    citation: CitationRef | None = None,
) -> CalcResult:
    """Plan how to reach a target corpus `T` in `N` months using optional FD lump sum + monthly RD."""
    if target < 1_000:
        raise ValueError("Target amount must be at least ₹1,000.")
    if not isinstance(months, int) or months < 3 or months > 120:
        raise ValueError("Goal horizon must be a whole number of months between 3 and 120.")
    if lump_sum < 0 or lump_sum > target:
        raise ValueError("Starting lump sum must be between ₹0 and the target amount.")
    if lump_sum >= RETAIL_FD_MAX_EXCLUSIVE:
        raise ValueError("Retail FD goal planner applies only to lump sums below ₹3 crore.")

    years = months / 12.0
    fd_unit = _fd_maturity_exact(1.0, fd_rate_pct, years, compounding)
    lump_sum_fv = lump_sum * fd_unit
    gap = max(0.0, target - lump_sum_fv)
    surplus = max(0.0, lump_sum_fv - target)

    rd_fac = _rd_factor(rd_rate_pct, months, compounding)
    monthly_needed = (gap / rd_fac) if gap > 0 else 0.0
    rd_total_paid = monthly_needed * months
    fd_only_needed = target / fd_unit

    total_outlay = lump_sum + rd_total_paid
    total_interest = (target + surplus) - total_outlay

    schedule: list[ScheduleRow] = []
    if lump_sum > 0:
        schedule.append(
            ScheduleRow(
                period="FD",
                label="Starting lump sum grown via FD",
                principal=_r2(lump_sum),
                interest=_r2(lump_sum_fv - lump_sum),
                closing=_r2(lump_sum_fv),
                rate_pct=round(fd_rate_pct, 2),
            )
        )
    if gap > 0:
        schedule.append(
            ScheduleRow(
                period="RD",
                label=f"Monthly RD × {months} months to cover gap",
                deposit_or_emi=_r2(monthly_needed),
                principal=_r2(rd_total_paid),
                interest=_r2(gap - rd_total_paid),
                closing=_r2(gap),
                rate_pct=round(rd_rate_pct, 2),
            )
        )

    alternatives = [
        {
            "label": "Lump-sum FD only",
            "detail": f"Invest {_inr_fmt(fd_only_needed)} today @ {fd_rate_pct:.2f}% p.a. to reach {_inr_fmt(target)} in {months} months with no monthly RD.",
            "lump_sum_needed": _r2(fd_only_needed),
            "gain": _r2(total_outlay - fd_only_needed),  # lower total cash outlaid via lump sum
        }
    ]

    assumptions = [
        "Lump sum grows via cumulative FD (quarterly compounding); remaining gap is funded via monthly RD (IBA quarterly compounding).",
        "Pre-tax illustration; actual returns depend on applicable AU rates at booking and TDS.",
    ]
    if surplus > 0:
        assumptions.append(f"The starting lump sum alone exceeds your target by {_inr_fmt(surplus)}; no monthly RD is needed.")

    return CalcResult(
        calculator="goal_planner",
        title=f"Goal Plan for {_inr_fmt(target)} in {months} months",
        inputs={
            "target": _r2(target),
            "months": months,
            "lump_sum": _r2(lump_sum),
            "fd_rate_pct": round(fd_rate_pct, 4),
            "rd_rate_pct": round(rd_rate_pct, 4),
            "category": category,
        },
        rate_used={
            "value": round(fd_rate_pct, 4),
            "text": f"FD {fd_rate_pct:.2f}% / RD {rd_rate_pct:.2f}% p.a.",
            "tenure_band": f"{months} months",
            "compounding": compounding,
            "source": citation.model_dump() if citation else None,
        },
        summary={
            "target": _r2(target),
            "lump_sum": _r2(lump_sum),
            "lump_sum_fv": _r2(lump_sum_fv),
            "gap": _r2(gap),
            "surplus": _r2(surplus),
            "monthly_rd_needed": _r2(monthly_needed),
            "fd_only_needed": _r2(fd_only_needed),
            "total_principal": _r2(total_outlay),
            "total_interest": _r2(total_interest),
        },
        schedule=schedule,
        tax_and_safety=dicgc_cover(target + surplus),
        alternatives=alternatives,
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "goal_planner",
            "target": _r2(target),
            "months": months,
            "lump_sum": _r2(lump_sum),
            "category": category,
        },
    )


def _normalise_fd_band_row(row: Any, default_compounding: int = 4) -> dict[str, Any] | None:
    """Accept dict rows, RateRow objects, or sentence-bearing objects and return normalised band info."""
    if isinstance(row, dict):
        rate = float(row["rate"])
        tenure = str(row.get("tenure", ""))
        lo_days = row.get("lo_days")
        hi_days = row.get("hi_days")
        if lo_days is None or hi_days is None:
            if row.get("quote"):
                db = row_band_days(str(row["quote"]))
                if db:
                    lo_days, hi_days = db
            elif tenure:
                db = row_band_days(f"Tenure: {tenure} | Rate: {rate}%")
                if db:
                    lo_days, hi_days = db
        if lo_days is None and row.get("lo_months") is not None:
            lo_days = tenure_to_days(float(row["lo_months"]))
        if hi_days is None and row.get("hi_months") is not None:
            hi_days = tenure_to_days(float(row["hi_months"]))
        if lo_days is None or hi_days is None:
            return None
        return {
            "lo_days": int(lo_days),
            "hi_days": int(hi_days),
            "rate": rate,
            "tenure": tenure or f"{lo_days}–{hi_days} days",
            "compounding": int(row.get("compounding", default_compounding)),
            "quote": str(row.get("quote", "")),
            "sentence_id": str(row.get("sentence_id", "")),
        }

    # RateRow from saarthi.conversion.journeys / saarthi.rag.rate_tables
    sent = getattr(row, "sentence", None)
    text = getattr(sent, "text", "") if sent else ""
    db = row_band_days(text) if text else None
    if db is None and hasattr(row, "band"):
        b = row.band
        db = (tenure_to_days(b[0]), tenure_to_days(b[1]))
    if db is None:
        return None
    return {
        "lo_days": db[0],
        "hi_days": db[1],
        "rate": float(row.rate),
        "tenure": str(getattr(row, "tenure", f"{db[0]}–{db[1]} days")),
        "compounding": default_compounding,
        "quote": text,
        "sentence_id": str(getattr(sent, "id", "")) if sent else "",
    }


def _extract_fd_rows(fd_rate_rows: Any, default_compounding: int = 4) -> list[dict[str, Any]]:
    """Extract normalised band rows from a RateTable or a sequence of row dicts/RateRows."""
    if fd_rate_rows is None:
        return []
    # Support passing a RateTable directly
    if hasattr(fd_rate_rows, "rows") and hasattr(fd_rate_rows, "compounding"):
        out: list[dict[str, Any]] = []
        for r in fd_rate_rows.rows:
            norm = _normalise_fd_band_row(r, default_compounding=fd_rate_rows.compounding(r))
            if norm:
                out.append(norm)
        return sorted(out, key=lambda x: (x["lo_days"], x["hi_days"]))
    out = []
    for r in fd_rate_rows:
        norm = _normalise_fd_band_row(r, default_compounding=default_compounding)
        if norm:
            out.append(norm)
    return sorted(out, key=lambda x: (x["lo_days"], x["hi_days"]))


def _format_extra_period(extra_days: int) -> str:
    if extra_days == 1:
        return "1 extra day"
    if extra_days < 31:
        return f"{extra_days} extra days"
    mo = round(extra_days / DAYS_PER_MONTH)
    return f"~{mo} extra month{'s' if mo != 1 else ''}"


def compare_savings_vs_fd(
    balance: float,
    months: float = 12.0,
    savings_slabs: Sequence[Any] | None = None,
    fd_rate_rows: Any = None,
    senior: bool = False,
    fd_compounding: int = 4,
    savings_citation: CitationRef | None = None,
    fd_citation: CitationRef | None = None,
) -> CalcResult:
    """Compare keeping `balance` in an AU savings account vs placing it in an FD for `months`.

    Automatically inspects slightly longer FD tenure bands (within +12 months) and adds an
    `alternatives` insight whenever a slightly longer band pays a higher rate — e.g. 12 months
    at 6.35% vs 12 months 1 day (366 days) at 7.25%.
    """
    if balance < 0:
        raise ValueError("Balance cannot be negative.")
    if balance >= RETAIL_FD_MAX_EXCLUSIVE:
        raise ValueError(
            "Retail FD comparison applies only to balances below ₹3 crore. "
            "For ₹3 crore and above, please refer to AU's Bulk Fixed Deposit interest rates."
        )
    if months < 1 or months > 120:
        raise ValueError("Comparison horizon must be between 1 and 120 months.")

    category: Literal["regular", "senior"] = "senior" if senior else "regular"
    sav_res = calc_savings_interest(
        balance=balance,
        slabs=DEFAULT_AU_SAVINGS_SLABS if savings_slabs is None else savings_slabs,
        category=category,
        citation=savings_citation,
    )
    years = months / 12.0
    sav_interest_period = sav_res.summary["annual_interest"] * years
    sav_maturity = balance + sav_interest_period

    norm_rows = _extract_fd_rows(fd_rate_rows, default_compounding=fd_compounding)
    if not norm_rows:
        raise ValueError("Provide `fd_rate_rows` (list of band rows or a RateTable) to compare savings vs FD.")

    want_days = tenure_to_days(months)
    matched = next((r for r in norm_rows if r["lo_days"] <= want_days <= r["hi_days"]), None)
    if matched is None:
        raise ValueError(f"No FD rate band covers {months:g} months ({want_days} days).")

    fd_rate = matched["rate"]
    fd_comp = matched["compounding"]
    fd_mat_exact = _fd_maturity_exact(balance, fd_rate, years, fd_comp)
    fd_interest = fd_mat_exact - balance

    # Find better slightly-longer bands (within +365 days) that pay strictly more than `matched`.
    alternatives: list[dict[str, Any]] = []
    seen_rates: set[float] = {fd_rate}
    # Sort by start day ascending so the closest step-up (e.g. "12 Months 1 Day") appears first.
    longer = [
        r
        for r in norm_rows
        if r["lo_days"] > want_days and r["lo_days"] <= want_days + 365 and r["rate"] > fd_rate + 1e-6
    ]
    longer.sort(key=lambda r: (r["lo_days"], -r["rate"]))
    for cand in longer:
        if cand["rate"] in seen_rates:
            continue
        seen_rates.add(cand["rate"])
        extra_days = cand["lo_days"] - want_days
        cand_years = cand["lo_days"] / 365.0
        cand_mat = _fd_maturity_exact(balance, cand["rate"], cand_years, cand["compounding"])
        cand_int = cand_mat - balance
        gain = cand_int - fd_interest
        period_note = _format_extra_period(extra_days)
        alternatives.append(
            {
                "label": f"{cand['tenure']} @ {cand['rate']:.2f}% p.a. ({period_note})",
                "detail": (
                    f"Locking for {period_note} ({cand['lo_days']} days) lifts the rate from {fd_rate:.2f}% to "
                    f"{cand['rate']:.2f}% p.a. → interest {_inr_fmt(cand_int)} (maturity {_inr_fmt(cand_mat)}), "
                    f"about {_inr_fmt(gain)} more than {months:g} months."
                ),
                "gain": _r2(gain),
                "tenure_band": cand["tenure"],
                "rate_pct": cand["rate"],
                "days": cand["lo_days"],
                "extra_days": extra_days,
                "interest": _r2(cand_int),
                "maturity": _r2(cand_mat),
            }
        )
        if len(alternatives) >= 2:
            break

    # Compare FD vs Savings at exact requested horizon
    fd_vs_savings_delta = fd_interest - sav_interest_period
    fy_fd_int = fd_interest / years if years > 1.0 else fd_interest
    tax_safety = _tax_safety_block(fy_fd_int, max(fd_mat_exact, sav_maturity), category)

    schedule = [
        ScheduleRow(
            period="Savings",
            label=f"AU Savings Account ({sav_res.summary['effective_rate_pct']:.2f}% eff.)",
            opening=_r2(balance),
            principal=_r2(balance),
            interest=_r2(sav_interest_period),
            closing=_r2(sav_maturity),
            rate_pct=round(sav_res.summary["effective_rate_pct"], 2),
            note="Full liquidity; daily balance, monthly credit (incremental slabs)",
        ),
        ScheduleRow(
            period="FD",
            label=f"AU FD — {matched['tenure']} ({fd_rate:.2f}% p.a.)",
            opening=_r2(balance),
            principal=_r2(balance),
            interest=_r2(fd_interest),
            closing=_r2(fd_mat_exact),
            rate_pct=round(fd_rate, 2),
            note="Quarterly compounding; 1% premature-withdrawal penalty (0% within 7 days)",
        ),
    ]

    citations = [c for c in (savings_citation, fd_citation) if c is not None]
    assumptions = [
        "Savings interest uses AU's incremental slab calculation (actual/365 simple basis; monthly credit adds slight compounding).",
        f"FD interest assumes quarterly compounding on the '{matched['tenure']}' band ({fd_rate:.2f}% p.a.)"
        + (" with simple interest for any broken period." if fd_comp > 0 else " (simple interest)."),
        "Liquidity trade-off: savings funds are withdrawable anytime with no penalty; premature FD closure incurs a 1% penalty (no interest within 7 days).",
        "Neutral side-by-side comparison — not financial or tax advice.",
    ]
    if senior:
        assumptions.append("Senior-citizen FD rates (+0.50% p.a. where applicable) apply only to resident Indian citizens aged 60+.")

    return CalcResult(
        calculator="savings_vs_fd",
        title=f"Savings vs FD ({_inr_fmt(balance)} for {months:g} months, {category.title()})",
        inputs={
            "balance": _r2(balance),
            "months": months,
            "senior": senior,
            "category": category,
        },
        rate_used={
            "value": round(fd_rate, 4),
            "text": f"Savings {sav_res.summary['effective_rate_pct']:.2f}% eff. vs FD {fd_rate:.2f}% p.a.",
            "tenure_band": matched["tenure"],
            "compounding": fd_comp,
            "source": fd_citation.model_dump() if fd_citation else None,
        },
        summary={
            "balance": _r2(balance),
            "months": months,
            "savings_interest": _r2(sav_interest_period),
            "savings_maturity": _r2(sav_maturity),
            "savings_effective_rate_pct": sav_res.summary["effective_rate_pct"],
            "savings_annual_interest": sav_res.summary["annual_interest"],
            "fd_rate_pct": fd_rate,
            "fd_tenure_band": matched["tenure"],
            "fd_interest": _r2(fd_interest),
            "fd_maturity": _r2(fd_mat_exact),
            "fd_minus_savings_interest": _r2(fd_vs_savings_delta),
            "savings_slab_breakdown": [row.model_dump() for row in sav_res.schedule],
        },
        schedule=schedule,
        tax_and_safety=tax_safety,
        alternatives=alternatives,
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=citations,
        interactive={
            "kind": "savings_vs_fd",
            "amount": _r2(balance),
            "months": math.ceil(months),
            "category": category,
            "max_amount": RETAIL_FD_MAX_EXCLUSIVE - 1_000,
        },
    )
