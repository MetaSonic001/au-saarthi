"""Tests for new banking calculators: prepayment, post-tax return, effective yield, real return, simple/compound."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from saarthi.calculators import (
    CalcResult,
    calc_effective_yield,
    calc_loan_prepayment,
    calc_post_tax_return,
    calc_real_return,
    calc_simple_compound,
    run_tool,
)


def _brute_force_prepayment(
    principal: float,
    annual_rate_pct: float,
    months: int,
    prepayment_amount: float,
    prepayment_after_month: int,
    charge_pct: float = 0.0,
) -> dict[str, float]:
    """Independent month-by-month float simulation oracle (does not call production code)."""
    i = annual_rate_pct / 1200.0
    orig_emi = principal / months if i == 0 else principal * i * (1 + i) ** months / ((1 + i) ** months - 1)

    bal = principal
    orig_total_int = 0.0
    bal_after_m = 0.0
    int_so_far = 0.0
    for m in range(1, months + 1):
        im = bal * i
        orig_total_int += im
        if m == months:
            bal = 0.0
        else:
            bal -= orig_emi - im
        if m == prepayment_after_month:
            bal_after_m = bal
            int_so_far = orig_total_int

    eff_prepay = min(prepayment_amount, bal_after_m)
    charge = eff_prepay * charge_pct / 100.0
    new_bal = bal_after_m - eff_prepay

    # Option 1: reduce tenure
    b_rt = new_bal
    int_rt = int_so_far
    m_rt = prepayment_after_month
    while b_rt > 1e-6:
        m_rt += 1
        im = b_rt * i
        int_rt += im
        if b_rt + im <= orig_emi:
            b_rt = 0.0
            break
        b_rt -= orig_emi - im

    # Option 2: reduce EMI
    rem = months - prepayment_after_month
    new_emi = new_bal / rem if i == 0 else new_bal * i * (1 + i) ** rem / ((1 + i) ** rem - 1)
    b_re = new_bal
    int_re = int_so_far
    for k in range(1, rem + 1):
        im = b_re * i
        int_re += im
        if k == rem:
            b_re = 0.0
        else:
            b_re -= new_emi - im

    return {
        "original_emi": orig_emi,
        "original_total_interest": orig_total_int,
        "charge_amount": charge,
        "rt_months": float(m_rt),
        "rt_interest_saved": orig_total_int - int_rt,
        "rt_net_saving": orig_total_int - int_rt - charge,
        "re_emi": new_emi,
        "re_interest_saved": orig_total_int - int_re,
        "re_net_saving": orig_total_int - int_re - charge,
    }


# --------------------------------------------------------------------------------------------- Loan Prepayment


@pytest.mark.parametrize(
    ("principal", "rate", "months", "prepay", "after_m", "charge_pct"),
    [
        (1_000_000, 9.0, 120, 200_000, 24, 0.0),
        (5_000_000, 8.5, 240, 500_000, 36, 2.0),
        (500_000, 12.0, 36, 100_000, 12, 1.0),
        (300_000, 0.0, 24, 60_000, 6, 0.0),
    ],
)
def test_loan_prepayment_matches_brute_force(
    principal: float,
    rate: float,
    months: int,
    prepay: float,
    after_m: int,
    charge_pct: float,
) -> None:
    oracle = _brute_force_prepayment(principal, rate, months, prepay, after_m, charge_pct)

    res_both = run_tool(
        "calc_loan_prepayment",
        {
            "principal": principal,
            "annual_rate_pct": rate,
            "months": months,
            "prepayment_amount": prepay,
            "prepayment_after_month": after_m,
            "mode": "both",
            "prepayment_charge_pct": charge_pct,
        },
    )
    assert isinstance(res_both, CalcResult)
    assert res_both.calculator == "loan_prepayment"
    json.dumps(res_both.model_dump(), allow_nan=False)

    s = res_both.summary
    assert s["original_emi"] == pytest.approx(oracle["original_emi"], abs=0.05)
    assert s["original_total_interest"] == pytest.approx(oracle["original_total_interest"], abs=0.10)
    assert s["charge_amount"] == pytest.approx(oracle["charge_amount"], abs=0.02)
    assert s["new_months"] == int(oracle["rt_months"])
    assert s["interest_saved"] == pytest.approx(oracle["rt_interest_saved"], abs=0.10)
    assert s["net_saving"] == pytest.approx(oracle["rt_net_saving"], abs=0.10)

    assert s["reduce_emi"]["new_emi"] == pytest.approx(oracle["re_emi"], abs=0.05)
    assert s["reduce_emi"]["interest_saved"] == pytest.approx(oracle["re_interest_saved"], abs=0.10)
    assert s["reduce_emi"]["net_saving"] == pytest.approx(oracle["re_net_saving"], abs=0.10)

    # Reduce EMI mode puts reduce_emi numbers in primary summary
    res_emi = calc_loan_prepayment(principal, rate, months, prepay, after_m, mode="reduce_emi", prepayment_charge_pct=charge_pct)
    assert res_emi.summary["new_emi"] == pytest.approx(oracle["re_emi"], abs=0.05)
    assert res_emi.summary["new_months"] == months
    assert "reduce_tenure" not in res_emi.summary


def test_loan_prepayment_full_closure_clamp_and_guards() -> None:
    res = calc_loan_prepayment(principal=200_000, annual_rate_pct=10.0, months=24, prepayment_amount=190_000, prepayment_after_month=12)
    assert res.summary["new_months"] == 12
    assert res.summary["new_emi"] == 0.0
    assert any("clamped" in a.lower() for a in res.assumptions)

    with pytest.raises((ValueError, ValidationError)):
        run_tool(
            "calc_loan_prepayment",
            {"principal": 100_000, "annual_rate_pct": 9.0, "months": 12, "prepayment_amount": 10_000, "prepayment_after_month": 12},
        )
    with pytest.raises((ValueError, ValidationError)):
        run_tool(
            "calc_loan_prepayment",
            {"principal": 100_000, "annual_rate_pct": 9.0, "months": 1, "prepayment_amount": 10_000, "prepayment_after_month": 1},
        )
    with pytest.raises((ValueError, ValidationError)):
        run_tool(
            "calc_loan_prepayment",
            {"principal": 100_000, "annual_rate_pct": 9.0, "months": 12, "prepayment_amount": 200_000, "prepayment_after_month": 6},
        )


# --------------------------------------------------------------------------------------------- Post-Tax Return


@pytest.mark.parametrize(
    ("interest", "principal", "months", "slab", "cess", "exp_tax", "exp_net", "exp_pre_y", "exp_post_y"),
    [
        (71530.98, 1_100_000, 12, 30, 4.0, 22317.67, 49213.31, 6.50, 4.47),
        (6502.82, 100_000, 12, 20, 4.0, 1352.59, 5150.23, 6.50, 5.15),
        (24405.69, 200_000, 18, 10, 4.0, 2538.19, 21867.50, 7.98, 7.16),
        (10000.0, 100_000, 12, 0, 4.0, 0.0, 10000.0, 10.00, 10.00),
        (50000.0, 500_000, 24, 15, 0.0, 7500.0, 42500.0, 4.88, 4.16),
        (0.0, 100_000, 12, 30, 4.0, 0.0, 0.0, 0.0, 0.0),
    ],
)
def test_post_tax_return(
    interest: float,
    principal: float,
    months: float,
    slab: int,
    cess: float,
    exp_tax: float,
    exp_net: float,
    exp_pre_y: float,
    exp_post_y: float,
) -> None:
    res = run_tool(
        "calc_post_tax_return",
        {
            "interest": interest,
            "principal": principal,
            "months": months,
            "tax_slab_pct": slab,
            "surcharge_cess_pct": cess,
        },
    )
    assert res.calculator == "post_tax_return"
    assert res.summary["gross_interest"] == pytest.approx(interest, abs=0.01)
    assert res.summary["tax"] == pytest.approx(exp_tax, abs=0.01)
    assert res.summary["net_interest"] == pytest.approx(exp_net, abs=0.01)
    assert res.summary["pre_tax_yield_pct"] == pytest.approx(exp_pre_y, abs=0.01)
    assert res.summary["post_tax_yield_pct"] == pytest.approx(exp_post_y, abs=0.01)
    assert any("tds is not final tax" in a.lower() for a in res.assumptions)


def test_post_tax_rejects_invalid_slab() -> None:
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calc_post_tax_return", {"interest": 1000, "principal": 10000, "months": 12, "tax_slab_pct": 12})
    with pytest.raises((ValueError, ValidationError)):
        calc_post_tax_return(1000, 10000, 12, 33)  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------- Effective Yield


@pytest.mark.parametrize(
    ("rate_pct", "compounding", "months", "exp_ann", "exp_tot"),
    [
        # AU published pairs!
        (6.35, 4, 12, 6.50, 6.50),
        (7.25, 4, 12, 7.45, 7.45),
        (5.25, 4, 12, 5.35, 5.35),
        # Multi-year & other frequencies
        (7.25, 4, 24, 7.45, 15.45),
        (8.0, 12, 12, 8.30, 8.30),
        (8.0, 2, 12, 8.16, 8.16),
        (8.0, 1, 24, 8.00, 16.64),
        # Simple interest
        (6.0, 0, 6, 6.09, 3.00),
        (6.0, 0, 12, 6.00, 6.00),
        (6.0, 0, 24, 5.83, 12.00),
    ],
)
def test_effective_yield_including_au_pairs(
    rate_pct: float,
    compounding: int,
    months: float,
    exp_ann: float,
    exp_tot: float,
) -> None:
    res = run_tool("calc_effective_yield", {"rate_pct": rate_pct, "compounding": compounding, "months": months})
    assert res.calculator == "effective_yield"
    assert res.summary["annualised_effective_yield_pct"] == pytest.approx(exp_ann, abs=0.01)
    assert res.summary["total_return_pct"] == pytest.approx(exp_tot, abs=0.01)


def test_effective_yield_invalid_compounding() -> None:
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calc_effective_yield", {"rate_pct": 7.0, "compounding": 3, "months": 12})
    with pytest.raises((ValueError, ValidationError)):
        calc_effective_yield(7.0, 6, 12)  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------------- Real Return


def test_real_return_fisher_and_post_tax() -> None:
    r1 = run_tool("calc_real_return", {"nominal_rate_pct": 7.25, "inflation_pct": 5.0})
    assert r1.calculator == "real_return"
    assert r1.summary["real_rate_pct"] == 2.14
    assert "post_tax_real_rate_pct" not in r1.summary

    r2 = run_tool("calc_real_return", {"nominal_rate_pct": 7.25, "inflation_pct": 5.0, "tax_slab_pct": 30})
    assert r2.summary["real_rate_pct"] == 2.14
    assert r2.summary["post_tax_nominal_rate_pct"] == 4.99
    assert r2.summary["post_tax_real_rate_pct"] == -0.01

    r3 = calc_real_return(6.0, 7.0)
    assert r3.summary["real_rate_pct"] == -0.93

    r4 = calc_real_return(6.5, 4.5, tax_slab_pct=20)
    assert r4.summary["real_rate_pct"] == 1.91
    assert r4.summary["post_tax_real_rate_pct"] == 0.62


# --------------------------------------------------------------------------------------------- Simple / Compound


@pytest.mark.parametrize(
    ("kwargs", "exp_maturity", "exp_interest"),
    [
        (dict(principal=10000, rate_pct=10, years=3, compounding=1), 13310.00, 3310.00),
        (dict(principal=10000, rate_pct=10, years=3, compounding=0), 13000.00, 3000.00),
        (dict(principal=50000, rate_pct=8, years=2, compounding=4), 58582.97, 8582.97),
        (dict(principal=100000, rate_pct=12, months=18, compounding=12), 119614.75, 19614.75),
        (dict(principal=25000, rate_pct=6, years=5, compounding=2), 33597.91, 8597.91),
    ],
)
def test_simple_compound(kwargs: dict, exp_maturity: float, exp_interest: float) -> None:
    res = run_tool("calc_simple_compound", kwargs)
    assert res.calculator == "simple_compound"
    assert res.summary["maturity"] == pytest.approx(exp_maturity, abs=0.01)
    assert res.summary["interest"] == pytest.approx(exp_interest, abs=0.01)
    assert res.schedule


def test_simple_compound_requires_exactly_one_tenure() -> None:
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calc_simple_compound", {"principal": 10000, "rate_pct": 8, "years": 2, "months": 24})
    with pytest.raises((ValueError, ValidationError)):
        run_tool("calc_simple_compound", {"principal": 10000, "rate_pct": 8})
    with pytest.raises((ValueError, ValidationError)):
        calc_simple_compound(10000, 8, years=2, months=24)
