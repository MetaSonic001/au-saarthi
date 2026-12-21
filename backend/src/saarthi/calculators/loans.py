"""Deterministic loan calculators: EMI with amortisation & rate sensitivity, and FOIR loan eligibility."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, Literal

from saarthi.calculators.deposits import _inr_fmt, _r2, _rate_used_obj
from saarthi.calculators.schemas import DEFAULT_DISCLAIMER, CalcResult, CitationRef, ScheduleRow

DECIMAL_PREC = 50


def _r2_dec(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _emi_decimal(principal: Decimal, annual_rate_pct: Decimal, months: int) -> Decimal:
    if annual_rate_pct == 0:
        return principal / Decimal(months)
    i = annual_rate_pct / Decimal(1200)
    pow_n = (Decimal(1) + i) ** months
    return principal * i * pow_n / (pow_n - Decimal(1))


def _emi_amount(principal: float, annual_rate_pct: float, months: int) -> float:
    if annual_rate_pct == 0:
        return principal / months
    i = annual_rate_pct / 1200.0
    pow_n = (1.0 + i) ** months
    return principal * i * pow_n / (pow_n - 1.0)


def calc_emi(
    principal: float,
    annual_rate_pct: float,
    months: int,
    sensitivity_rates_pct: Sequence[float] | None = None,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Reducing-balance EMI calculator with amortisation schedule (yearly rollup when > 24 months) and rate sensitivity."""
    if principal < 10_000 or principal > 100_000_000:
        raise ValueError("Loan amount must be between ₹10,000 and ₹10,00,00,000 (₹10 crore).")
    if annual_rate_pct < 0 or annual_rate_pct > 40:
        raise ValueError("Annual interest rate must be between 0% and 40% p.a.")
    if not isinstance(months, int) or months < 1 or months > 360:
        raise ValueError("Loan tenure must be a whole number of months between 1 and 360.")

    emi = _emi_amount(principal, annual_rate_pct, months)
    i = annual_rate_pct / 1200.0

    # Full month-by-month amortisation; final month absorbs rounding so closing balance is exactly 0.
    monthly_rows: list[ScheduleRow] = []
    bal = principal
    total_interest_exact = 0.0
    for m in range(1, months + 1):
        interest_m = bal * i if annual_rate_pct > 0 else 0.0
        if m == months:
            prin_m = bal
            pay_m = prin_m + interest_m
            closing = 0.0
        else:
            prin_m = emi - interest_m
            pay_m = emi
            closing = max(0.0, bal - prin_m)
        total_interest_exact += interest_m
        monthly_rows.append(
            ScheduleRow(
                period=m,
                label=f"Month {m}",
                opening=_r2(bal),
                deposit_or_emi=_r2(pay_m),
                principal=_r2(prin_m),
                interest=_r2(interest_m),
                closing=_r2(closing),
                rate_pct=round(annual_rate_pct, 2),
            )
        )
        bal = closing

    # Roll up to yearly rows when tenure > 24 months.
    if months > 24:
        schedule: list[ScheduleRow] = []
        for yr in range(1, math.ceil(months / 12) + 1):
            chunk = monthly_rows[(yr - 1) * 12 : yr * 12]
            start_m = (yr - 1) * 12 + 1
            end_m = start_m + len(chunk) - 1
            schedule.append(
                ScheduleRow(
                    period=f"Year {yr}",
                    label=f"Months {start_m}–{end_m}",
                    opening=chunk[0].opening,
                    deposit_or_emi=_r2(sum(r.deposit_or_emi or 0.0 for r in chunk)),
                    principal=_r2(sum(r.principal or 0.0 for r in chunk)),
                    interest=_r2(sum(r.interest for r in chunk)),
                    closing=chunk[-1].closing,
                    rate_pct=round(annual_rate_pct, 2),
                )
            )
    else:
        schedule = monthly_rows

    total_payable = principal + total_interest_exact

    # Rate-sensitivity alternatives
    alt_rates: list[float] = (
        list(sensitivity_rates_pct)
        if sensitivity_rates_pct is not None
        else [r for r in (round(max(0.0, annual_rate_pct - 2.0), 2), round(min(40.0, annual_rate_pct + 2.0), 2)) if r != round(annual_rate_pct, 2)]
    )
    alternatives: list[dict[str, Any]] = []
    for alt_r in alt_rates:
        alt_emi = _emi_amount(principal, alt_r, months)
        alt_total = alt_emi * months
        alt_int = alt_total - principal
        alternatives.append(
            {
                "label": f"At {alt_r:.2f}% p.a.",
                "detail": f"EMI {_inr_fmt(alt_emi)}/mo · Total interest {_inr_fmt(alt_int)}",
                "emi": _r2(alt_emi),
                "total_interest": _r2(alt_int),
                "gain": _r2(total_interest_exact - alt_int),  # positive = saves interest vs base rate
            }
        )

    return CalcResult(
        calculator="emi",
        title=f"Loan EMI ({_inr_fmt(principal)} @ {annual_rate_pct:.2f}% for {months}m)",
        inputs={
            "principal": _r2(principal),
            "annual_rate_pct": round(annual_rate_pct, 4),
            "months": months,
        },
        rate_used=_rate_used_obj(annual_rate_pct, tenure_band=f"{months} months", compounding=12, source=citation, text=f"{annual_rate_pct:.2f}% p.a. (reducing balance)"),
        summary={
            "emi": _r2(emi),
            "principal": _r2(principal),
            "total_principal": _r2(principal),
            "total_interest": _r2(total_interest_exact),
            "total_payable": _r2(total_payable),
        },
        schedule=schedule,
        tax_and_safety={
            "note": "Processing fees, GST, stamp duty, insurance, and prepayment charges are excluded from EMI.",
        },
        alternatives=alternatives,
        assumptions=[
            "Monthly reducing-balance amortisation with equal monthly instalments.",
            "Final instalment adjusts for rounding so the closing balance reaches exactly ₹0.",
            "Excludes processing fee, GST, documentation/insurance charges, and any floating-rate resets.",
        ],
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "emi",
            "amount": _r2(principal),
            "rate": round(annual_rate_pct, 2),
            "months": months,
        },
    )


def calc_loan_eligibility(
    monthly_income: float,
    existing_emis: float,
    annual_rate_pct: float,
    months: int,
    foir: float = 0.50,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Maximum eligible loan estimate using Fixed Obligation to Income Ratio (FOIR)."""
    if monthly_income <= 0:
        raise ValueError("Monthly net income must be greater than ₹0.")
    if existing_emis < 0:
        raise ValueError("Existing monthly EMIs cannot be negative.")
    if foir < 0.20 or foir > 0.70:
        raise ValueError("FOIR must be between 0.20 (20%) and 0.70 (70%).")
    if annual_rate_pct < 0 or annual_rate_pct > 40:
        raise ValueError("Annual interest rate must be between 0% and 40% p.a.")
    if not isinstance(months, int) or months < 1 or months > 360:
        raise ValueError("Loan tenure must be a whole number of months between 1 and 360.")

    max_total_emi = monthly_income * foir
    available_emi = max(0.0, max_total_emi - existing_emis)
    if available_emi <= 0:
        max_loan = 0.0
    elif annual_rate_pct == 0:
        max_loan = available_emi * months
    else:
        i = annual_rate_pct / 1200.0
        pow_n = (1.0 + i) ** months
        max_loan = available_emi * (pow_n - 1.0) / (i * pow_n)

    total_interest = max(0.0, available_emi * months - max_loan)
    assumptions = [
        f"Uses FOIR of {foir * 100:.0f}% of net monthly income ({_inr_fmt(max_total_emi)} total EMI capacity minus {_inr_fmt(existing_emis)} existing EMIs).",
        "Actual eligibility depends on credit score, age at maturity, LTV ratio, employer profile, and AU Small Finance Bank's underwriting policy.",
    ]
    if available_emi <= 0:
        assumptions.append("Existing EMIs already meet or exceed the FOIR limit, leaving ₹0 EMI capacity for a new loan.")

    return CalcResult(
        calculator="loan_eligibility",
        title=f"Loan Eligibility Estimate (FOIR {foir * 100:.0f}%)",
        inputs={
            "monthly_income": _r2(monthly_income),
            "existing_emis": _r2(existing_emis),
            "annual_rate_pct": round(annual_rate_pct, 4),
            "months": months,
            "foir": foir,
        },
        rate_used=_rate_used_obj(annual_rate_pct, tenure_band=f"{months} months", compounding=12, source=citation, text=f"{annual_rate_pct:.2f}% p.a."),
        summary={
            "max_emi": _r2(available_emi),
            "max_loan": _r2(max_loan),
            "total_interest_at_max": _r2(total_interest),
            "foir_pct": round(foir * 100, 1),
        },
        schedule=[],
        tax_and_safety={
            "note": "Indicative only — not a loan sanction or pre-approval. Final eligibility is determined by AU underwriting.",
        },
        alternatives=[],
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "loan_eligibility",
            "monthly_income": _r2(monthly_income),
            "existing_emis": _r2(existing_emis),
            "rate": round(annual_rate_pct, 2),
            "months": months,
            "foir": foir,
        },
    )


def calc_loan_prepayment(
    principal: float,
    annual_rate_pct: float,
    months: int,
    prepayment_amount: float,
    prepayment_after_month: int,
    mode: Literal["reduce_tenure", "reduce_emi", "both"] = "both",
    prepayment_charge_pct: float = 0.0,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Reducing-balance loan part-prepayment calculator (exact Decimal arithmetic).

    Simulates month-by-month with last instalment adjusted so the closing balance hits ₹0.

    Summary keys:
      - `original_emi`: baseline monthly EMI (INR)
      - `original_total_interest`: baseline total interest over full tenure (INR)
      - `new_emi`: post-prepayment EMI (for `mode='both'`, shows `reduce_tenure` option)
      - `new_months`: total loan tenure in months after prepayment (for `mode='both'`, shows `reduce_tenure` option)
      - `interest_saved`: interest saved vs baseline (INR)
      - `charge_amount`: prepayment fee applied to effective prepayment (INR)
      - `net_saving`: interest_saved - charge_amount (INR)
      - `mode`: requested mode
      - `months_saved`: months shaved off original tenure
      - `balance_before_prepayment`: remaining principal right after `prepayment_after_month`
      - `effective_prepayment`: min(prepayment_amount, balance_before_prepayment)
      - `reduce_tenure` / `reduce_emi`: option sub-dicts (included when applicable)
    """
    if principal < 10_000 or principal > 100_000_000:
        raise ValueError("Loan amount must be between ₹10,000 and ₹10,00,00,000 (₹10 crore).")
    if annual_rate_pct < 0 or annual_rate_pct > 40:
        raise ValueError("Annual interest rate must be between 0% and 40% p.a.")
    if type(months) is bool or not isinstance(months, int) or months < 2 or months > 360:
        raise ValueError("Loan tenure must be a whole number of months between 2 and 360 for prepayment.")
    if prepayment_amount <= 0 or prepayment_amount > principal:
        raise ValueError("Prepayment amount must be greater than ₹0 and at most the loan principal.")
    if (
        type(prepayment_after_month) is bool
        or not isinstance(prepayment_after_month, int)
        or prepayment_after_month < 1
        or prepayment_after_month >= months
    ):
        raise ValueError(f"prepayment_after_month must be an integer between 1 and {months - 1}.")
    if mode not in ("reduce_tenure", "reduce_emi", "both"):
        raise ValueError("mode must be 'reduce_tenure', 'reduce_emi', or 'both'.")
    if prepayment_charge_pct < 0 or prepayment_charge_pct > 5:
        raise ValueError("prepayment_charge_pct must be between 0 and 5.")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        p_d = Decimal(str(principal))
        r_d = Decimal(str(annual_rate_pct))
        i_d = r_d / Decimal(1200)
        prepay_req_d = Decimal(str(prepayment_amount))
        charge_rate_d = Decimal(str(prepayment_charge_pct)) / Decimal(100)

        orig_emi_d = _emi_decimal(p_d, r_d, months)

        # Baseline full simulation
        bal = p_d
        orig_total_int_d = Decimal(0)
        bal_after_m_d = Decimal(0)
        int_so_far_d = Decimal(0)
        for m in range(1, months + 1):
            interest_m = bal * i_d if r_d > 0 else Decimal(0)
            if m == months:
                prin_m = bal
                closing = Decimal(0)
            else:
                prin_m = orig_emi_d - interest_m
                closing = max(Decimal(0), bal - prin_m)
            orig_total_int_d += interest_m
            bal = closing
            if m == prepayment_after_month:
                bal_after_m_d = bal
                int_so_far_d = orig_total_int_d

        clamped = prepay_req_d > bal_after_m_d
        eff_prepay_d = min(prepay_req_d, bal_after_m_d)
        charge_d = eff_prepay_d * charge_rate_d
        new_bal_d = bal_after_m_d - eff_prepay_d

        # Option A: Reduce tenure (keep EMI constant)
        def _sim_reduce_tenure() -> dict[str, Any]:
            if new_bal_d <= Decimal("1e-9"):
                int_saved = orig_total_int_d - int_so_far_d
                return {
                    "new_emi": 0.0,
                    "new_months": prepayment_after_month,
                    "months_saved": months - prepayment_after_month,
                    "total_interest": _r2_dec(int_so_far_d),
                    "interest_saved": _r2_dec(int_saved),
                    "charge_amount": _r2_dec(charge_d),
                    "net_saving": _r2_dec(int_saved - charge_d),
                }
            b = new_bal_d
            extra_int = Decimal(0)
            extra_m = 0
            for _ in range(months + 2):
                if b <= Decimal("1e-9"):
                    break
                extra_m += 1
                interest_m = b * i_d if r_d > 0 else Decimal(0)
                if b + interest_m <= orig_emi_d:
                    extra_int += interest_m
                    b = Decimal(0)
                    break
                prin_m = orig_emi_d - interest_m
                extra_int += interest_m
                b -= prin_m
            tot_int = int_so_far_d + extra_int
            int_saved = orig_total_int_d - tot_int
            new_m = prepayment_after_month + extra_m
            return {
                "new_emi": _r2_dec(orig_emi_d),
                "new_months": new_m,
                "months_saved": months - new_m,
                "total_interest": _r2_dec(tot_int),
                "interest_saved": _r2_dec(int_saved),
                "charge_amount": _r2_dec(charge_d),
                "net_saving": _r2_dec(int_saved - charge_d),
            }

        # Option B: Reduce EMI (keep remaining tenure constant)
        def _sim_reduce_emi() -> dict[str, Any]:
            rem_months = months - prepayment_after_month
            if new_bal_d <= Decimal("1e-9") or rem_months <= 0:
                int_saved = orig_total_int_d - int_so_far_d
                return {
                    "new_emi": 0.0,
                    "new_months": prepayment_after_month,
                    "months_saved": months - prepayment_after_month,
                    "total_interest": _r2_dec(int_so_far_d),
                    "interest_saved": _r2_dec(int_saved),
                    "charge_amount": _r2_dec(charge_d),
                    "net_saving": _r2_dec(int_saved - charge_d),
                }
            new_emi_d = _emi_decimal(new_bal_d, r_d, rem_months)
            b = new_bal_d
            extra_int = Decimal(0)
            for k in range(1, rem_months + 1):
                interest_m = b * i_d if r_d > 0 else Decimal(0)
                if k == rem_months:
                    extra_int += interest_m
                    b = Decimal(0)
                else:
                    prin_m = new_emi_d - interest_m
                    extra_int += interest_m
                    b = max(Decimal(0), b - prin_m)
            tot_int = int_so_far_d + extra_int
            int_saved = orig_total_int_d - tot_int
            return {
                "new_emi": _r2_dec(new_emi_d),
                "new_months": months,
                "months_saved": 0,
                "total_interest": _r2_dec(tot_int),
                "interest_saved": _r2_dec(int_saved),
                "charge_amount": _r2_dec(charge_d),
                "net_saving": _r2_dec(int_saved - charge_d),
            }

        rt_res = _sim_reduce_tenure() if mode in ("reduce_tenure", "both") else None
        re_res = _sim_reduce_emi() if mode in ("reduce_emi", "both") else None

    primary = re_res if mode == "reduce_emi" else rt_res
    assert primary is not None

    schedule: list[ScheduleRow] = [
        ScheduleRow(
            period="Original",
            label=f"{months} months @ EMI {_inr_fmt(_r2_dec(orig_emi_d))}",
            principal=_r2_dec(p_d),
            interest=_r2_dec(orig_total_int_d),
            closing=0.0,
            rate_pct=round(annual_rate_pct, 2),
        )
    ]
    if rt_res is not None:
        schedule.append(
            ScheduleRow(
                period="Reduce Tenure",
                label=f"{rt_res['new_months']} months @ EMI {_inr_fmt(rt_res['new_emi'])}",
                principal=_r2_dec(p_d),
                interest=rt_res["total_interest"],
                closing=0.0,
                rate_pct=round(annual_rate_pct, 2),
                note=f"Saves {rt_res['months_saved']} month(s), net saving {_inr_fmt(rt_res['net_saving'])}",
            )
        )
    if re_res is not None:
        schedule.append(
            ScheduleRow(
                period="Reduce EMI",
                label=f"{re_res['new_months']} months @ EMI {_inr_fmt(re_res['new_emi'])}",
                principal=_r2_dec(p_d),
                interest=re_res["total_interest"],
                closing=0.0,
                rate_pct=round(annual_rate_pct, 2),
                note=f"Net saving {_inr_fmt(re_res['net_saving'])}",
            )
        )

    alternatives: list[dict[str, Any]] = []
    if mode == "both" and rt_res is not None and re_res is not None:
        diff = round(rt_res["net_saving"] - re_res["net_saving"], 2)
        alternatives.append(
            {
                "label": "Reduce Tenure vs Reduce EMI",
                "detail": (
                    f"Reducing tenure saves {_inr_fmt(rt_res['net_saving'])} net and finishes {rt_res['months_saved']} month(s) early, "
                    f"vs {_inr_fmt(re_res['net_saving'])} net when keeping tenure and lowering EMI to {_inr_fmt(re_res['new_emi'])}/mo."
                ),
                "gain": diff,
            }
        )

    summary: dict[str, Any] = {
        "mode": mode,
        "original_emi": _r2_dec(orig_emi_d),
        "original_total_interest": _r2_dec(orig_total_int_d),
        "new_emi": primary["new_emi"],
        "new_months": primary["new_months"],
        "months_saved": primary["months_saved"],
        "interest_saved": primary["interest_saved"],
        "charge_amount": _r2_dec(charge_d),
        "net_saving": primary["net_saving"],
        "balance_before_prepayment": _r2_dec(bal_after_m_d),
        "effective_prepayment": _r2_dec(eff_prepay_d),
    }
    if rt_res is not None:
        summary["reduce_tenure"] = rt_res
    if re_res is not None:
        summary["reduce_emi"] = re_res

    assumptions = [
        "Reducing-balance monthly amortisation; exact decimal arithmetic with final instalment adjusted so balance reaches ₹0.",
        f"Prepayment of {_inr_fmt(_r2_dec(eff_prepay_d))} applied immediately after month {prepayment_after_month} EMI.",
        f"Prepayment charge applied at {prepayment_charge_pct:g}% of effective prepayment (floating-rate individual loans typically carry 0% charge under RBI rules).",
    ]
    if mode == "both":
        assumptions.append("Headline summary reflects the 'reduce_tenure' option; both options appear in the summary sub-dicts and schedule.")
    if clamped:
        assumptions.append(
            f"Requested prepayment ({_inr_fmt(prepayment_amount)}) exceeded remaining balance ({_inr_fmt(_r2_dec(bal_after_m_d))}); clamped to close the loan early."
        )

    return CalcResult(
        calculator="loan_prepayment",
        title=f"Loan Prepayment ({_inr_fmt(_r2_dec(eff_prepay_d))} after month {prepayment_after_month})",
        inputs={
            "principal": _r2_dec(p_d),
            "annual_rate_pct": round(annual_rate_pct, 4),
            "months": months,
            "prepayment_amount": _r2_dec(prepay_req_d),
            "prepayment_after_month": prepayment_after_month,
            "mode": mode,
            "prepayment_charge_pct": prepayment_charge_pct,
        },
        rate_used=_rate_used_obj(
            annual_rate_pct,
            tenure_band=f"{months} months",
            compounding=12,
            source=citation,
            text=f"{annual_rate_pct:.2f}% p.a. (reducing balance)",
        ),
        summary=summary,
        schedule=schedule,
        tax_and_safety={
            "note": "GST on prepayment charges (if applicable) is excluded. Verify bank-specific lock-in and part-prepayment rules.",
        },
        alternatives=alternatives,
        assumptions=assumptions,
        disclaimer=DEFAULT_DISCLAIMER,
        citations=[citation] if citation else [],
        interactive={
            "kind": "loan_prepayment",
            "amount": _r2_dec(p_d),
            "rate": round(annual_rate_pct, 2),
            "months": months,
            "prepayment_amount": _r2_dec(eff_prepay_d),
            "prepayment_after_month": prepayment_after_month,
            "mode": mode,
        },
    )
