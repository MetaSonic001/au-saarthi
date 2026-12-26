"""Every calculator (EMI, FD, RD, tax, eligibility) against values worked out separately."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from saarthi.calculators import (
    CalcResult,
    CitationRef,
    calc_emi,
    calc_fd,
    calc_fd_ladder,
    calc_fd_payout,
    calc_loan_eligibility,
    calc_maturity_date,
    calc_premature_withdrawal,
    calc_rd,
    calc_savings_interest,
    calc_tds,
    compare_fd_vs_rd,
    compare_savings_vs_fd,
    dicgc_cover,
    discounted_monthly_rate,
    export_tool_schemas,
    plan_goal,
    rd_monthly_for_goal,
    run_tool,
)

TOL = 0.02


def _cit(n: int = 1, url: str = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates") -> CitationRef:
    return CitationRef(n=n, url=url, title="AU Rates", quote="6.35%", effective="16 December 2026")


# ---------------------------------------------------------------------------------------------------- FD Cumulative


@pytest.mark.parametrize(
    ("kwargs", "exp_maturity", "exp_interest"),
    [
        # Trace A (Senior 18m @ 7.75%, n=4)
        (dict(principal=200_000, rate_pct=7.75, months=18, compounding=4, category="senior"), 224_405.69, 24_405.69),
        # Regular 18m @ 7.25%, n=4
        (dict(principal=200_000, rate_pct=7.25, months=18, compounding=4, category="regular"), 222_759.69, 22_759.69),
        # Senior 30m (peak band) @ 8.10%, n=4
        (dict(principal=200_000, rate_pct=8.10, months=30, compounding=4, category="senior"), 244_397.09, 44_397.09),
        # Regular 12m @ 6.35%, n=4
        (dict(principal=100_000, rate_pct=6.35, months=12, compounding=4, category="regular"), 106_502.82, 6_502.82),
        # Broken quarter 20m (6q + 2m) @ 7.25%, n=4
        (dict(principal=100_000, rate_pct=7.25, months=20, compounding=4, category="regular"), 112_725.68, 12_725.68),
        # Broken quarter 10m (3q + 1m) @ 6.35%, n=4
        (dict(principal=100_000, rate_pct=6.35, months=10, compounding=4, category="regular"), 105_393.28, 5_393.28),
        # Tax-saver 80C max (reg) @ 6.75%, n=4
        (dict(principal=150_000, rate_pct=6.75, months=60, compounding=4, category="regular", tax_saver=True), 209_624.80, 59_624.80),
        # Tax-saver 80C max (sen) @ 7.25%, n=4
        (dict(principal=150_000, rate_pct=7.25, months=60, compounding=4, category="senior", tax_saver=True), 214_839.08, 64_839.08),
        # Short-term simple (4m, n=0) @ 5.25%
        (dict(principal=1_500, rate_pct=5.25, months=4, compounding=0, category="regular"), 1_526.25, 26.25),
        # Very short 30d simple @ 3.50%
        (dict(principal=100_000, rate_pct=3.50, days=30, compounding=0, category="regular"), 100_287.67, 287.67),
        # Very short 7d simple @ 3.50%
        (dict(principal=100_000, rate_pct=3.50, days=7, compounding=0, category="regular"), 100_067.12, 67.12),
        # TDS trigger (reg 10L, 12m) @ 6.35%, n=4
        (dict(principal=1_000_000, rate_pct=6.35, months=12, compounding=4, category="regular"), 1_065_028.16, 65_028.16),
        # TDS trigger (sen 15L, 12m) @ 6.85%, n=4
        (dict(principal=1_500_000, rate_pct=6.85, months=12, compounding=4, category="senior"), 1_605_419.65, 105_419.65),
    ],
)
def test_calc_fd_vectors(kwargs: dict, exp_maturity: float, exp_interest: float) -> None:
    res = calc_fd(**kwargs, citation=_cit())
    assert isinstance(res, CalcResult)
    assert res.calculator == "fd_cumulative"
    assert res.summary["maturity"] == pytest.approx(exp_maturity, abs=TOL)
    assert res.summary["total_interest"] == pytest.approx(exp_interest, abs=TOL)
    assert res.rate_used is not None and res.rate_used["source"] is not None
    assert "illustration" in res.disclaimer.lower()
    assert res.interactive is not None


def test_calc_fd_tds_and_dicgc_and_nri_and_bulk_guard() -> None:
    reg = calc_fd(principal=1_000_000, rate_pct=6.35, months=12, compounding=4, category="regular")
    assert reg.tax_and_safety["estimated_tds"] == pytest.approx(6_502.82, abs=TOL)
    assert reg.tax_and_safety["tds_threshold"] == 50_000.0
    assert reg.tax_and_safety["dicgc_covered"] == 500_000.0
    assert reg.tax_and_safety["dicgc_excess"] == pytest.approx(565_028.16, abs=TOL)

    sen = calc_fd(principal=1_500_000, rate_pct=6.85, months=12, compounding=4, category="senior")
    assert sen.tax_and_safety["estimated_tds"] == pytest.approx(10_541.97, abs=TOL)
    assert sen.tax_and_safety["tds_threshold"] == 100_000.0

    # NRE/NRO forces regular category
    nri = calc_fd(principal=200_000, rate_pct=7.25, months=18, category="senior", nri=True)
    assert nri.inputs["category"] == "regular"
    assert any("resident Indian" in a for a in nri.assumptions)

    # Tax-saver enforces 60m lock-in
    ts = calc_fd(principal=200_000, rate_pct=6.75, months=24, tax_saver=True)
    assert ts.inputs["months"] == 60.0
    assert any("1,50,000" in a for a in ts.assumptions)

    # Bulk boundary >= ₹3 Cr rejected for retail FD
    with pytest.raises(ValueError, match="3 crore"):
        calc_fd(principal=30_000_000, rate_pct=7.0, months=12)

    with pytest.raises(ValueError, match="1,000"):
        calc_fd(principal=500, rate_pct=6.0, months=12)

    with pytest.raises(ValueError, match="7 days"):
        calc_fd(principal=10_000, rate_pct=3.5, days=5)


# ---------------------------------------------------------------------------------------------------- FD Payout


def test_calc_fd_payout_vectors() -> None:
    m_pub = calc_fd_payout(principal=500_000, months=30, quarterly_rate_pct=7.60, payout="monthly", monthly_rate_pct=7.55)
    assert m_pub.summary["periodic_payout"] == pytest.approx(3_145.83, abs=TOL)
    assert m_pub.summary["annual_payout"] == pytest.approx(37_750.00, abs=TOL)

    assert discounted_monthly_rate(7.60) == pytest.approx(7.5524, abs=0.001)
    m_disc = calc_fd_payout(principal=500_000, months=30, quarterly_rate_pct=7.60, payout="monthly")
    assert m_disc.summary["effective_rate_pct"] == pytest.approx(7.5524, abs=0.001)
    assert m_disc.summary["periodic_payout"] == pytest.approx(3_146.82, abs=TOL)

    qtr = calc_fd_payout(principal=500_000, months=30, quarterly_rate_pct=7.60, payout="quarterly")
    assert qtr.summary["periodic_payout"] == pytest.approx(9_500.00, abs=TOL)
    assert qtr.summary["annual_payout"] == pytest.approx(38_000.00, abs=TOL)

    with pytest.raises(ValueError, match="strictly greater than 3 months"):
        calc_fd_payout(principal=100_000, months=3, quarterly_rate_pct=4.75, payout="monthly")


# ---------------------------------------------------------------------------------------------------- RD & RD Goal


@pytest.mark.parametrize(
    ("monthly", "months", "rate", "exp_maturity", "exp_interest"),
    [
        (5_000, 12, 6.35, 62_093.07, 2_093.07),
        (5_000, 24, 7.25, 129_437.11, 9_437.11),
        (5_000, 24, 7.75, 130_116.33, 10_116.33),
        (5_000, 18, 7.25, 95_313.74, 5_313.74),
        (10_000, 36, 7.25, 402_948.08, 42_948.08),
        (2_000, 60, 6.75, 142_919.90, 22_919.90),
        (5_000, 3, 4.75, 15_118.59, 118.59),
    ],
)
def test_calc_rd_vectors(monthly: float, months: int, rate: float, exp_maturity: float, exp_interest: float) -> None:
    res = calc_rd(monthly_deposit=monthly, months=months, rate_pct=rate)
    assert res.calculator == "rd"
    assert res.summary["maturity"] == pytest.approx(exp_maturity, abs=TOL)
    assert res.summary["total_interest"] == pytest.approx(exp_interest, abs=TOL)


def test_rd_monthly_for_goal_vector() -> None:
    res = rd_monthly_for_goal(target=300_000, months=24, rate_pct=7.00)
    assert res.calculator == "rd_goal"
    assert res.summary["monthly_deposit"] == pytest.approx(11_619.00, abs=0.50)
    assert res.summary["total_principal"] == pytest.approx(278_856.00, abs=12.0)


# ---------------------------------------------------------------------------------------------------- EMI & Eligibility


@pytest.mark.parametrize(
    ("principal", "rate", "months", "exp_emi", "exp_total", "exp_interest"),
    [
        (1_000_000, 18.0, 36, 36_152.40, 1_301_486.24, 301_486.24),
        (1_000_000, 11.0, 36, 32_738.72, 1_178_593.82, 178_593.82),
        (1_000_000, 26.0, 36, 40_290.62, 1_450_462.34, 450_462.34),
        (5_000_000, 9.0, 240, 44_986.30, 10_796_711.47, 5_796_711.47),
        (800_000, 9.5, 60, 16_801.49, 1_008_089.34, 208_089.34),
        (120_000, 0.0, 12, 10_000.00, 120_000.00, 0.00),
    ],
)
def test_calc_emi_vectors(principal: float, rate: float, months: int, exp_emi: float, exp_total: float, exp_interest: float) -> None:
    res = calc_emi(principal=principal, annual_rate_pct=rate, months=months, sensitivity_rates_pct=[11.0, 18.0, 26.0])
    assert res.calculator == "emi"
    assert res.summary["emi"] == pytest.approx(exp_emi, abs=TOL)
    assert res.summary["total_payable"] == pytest.approx(exp_total, abs=0.10)
    assert res.summary["total_interest"] == pytest.approx(exp_interest, abs=0.10)
    # Yearly rollup when > 24 months, monthly when <= 24 months
    if months > 24:
        assert len(res.schedule) == (months + 11) // 12
        assert str(res.schedule[0].period).startswith("Year ")
    else:
        assert len(res.schedule) == months
    assert res.schedule[-1].closing == 0.0
    assert len(res.alternatives) == 3


@pytest.mark.parametrize(
    ("income", "existing", "foir", "rate", "months", "exp_emi", "exp_loan"),
    [
        (100_000, 0, 0.50, 11.0, 36, 50_000.00, 1_527_243.72),
        (100_000, 15_000, 0.50, 18.0, 36, 35_000.00, 968_123.95),
        (150_000, 20_000, 0.50, 9.0, 240, 55_000.00, 6_112_972.47),
        (50_000, 30_000, 0.50, 12.0, 36, 0.00, 0.00),
    ],
)
def test_calc_loan_eligibility_vectors(income: float, existing: float, foir: float, rate: float, months: int, exp_emi: float, exp_loan: float) -> None:
    res = calc_loan_eligibility(monthly_income=income, existing_emis=existing, foir=foir, annual_rate_pct=rate, months=months)
    assert res.calculator == "loan_eligibility"
    assert res.summary["max_emi"] == pytest.approx(exp_emi, abs=TOL)
    assert res.summary["max_loan"] == pytest.approx(exp_loan, abs=0.10)


# ---------------------------------------------------------------------------------------------------- Savings Slabs


@pytest.mark.parametrize(
    ("balance", "exp_annual", "exp_monthly", "exp_eff_pct"),
    [
        (100_000, 2_500.00, 205.48, 2.5000),
        (300_000, 7_500.00, 616.44, 2.5000),
        (500_000, 13_000.00, 1_068.49, 2.6000),
        (1_000_000, 30_500.00, 2_506.85, 3.0500),
        (1_100_000, 37_000.00, 3_041.10, 3.3636),  # U2 exact acceptance vector!
        (1_200_000, 43_500.00, 3_575.34, 3.6250),
        (2_500_000, 128_000.00, 10_520.55, 5.1200),
    ],
)
def test_calc_savings_interest_incremental_vectors(balance: float, exp_annual: float, exp_monthly: float, exp_eff_pct: float) -> None:
    res = calc_savings_interest(balance=balance)
    assert res.calculator == "savings_interest"
    assert res.summary["methodology"] == "incremental"
    assert res.summary["annual_interest"] == pytest.approx(exp_annual, abs=TOL)
    assert res.summary["monthly_interest"] == pytest.approx(exp_monthly, abs=TOL)
    assert res.summary["effective_rate_pct"] == pytest.approx(exp_eff_pct, abs=0.001)


def test_calc_savings_interest_flat_high_balance_rules() -> None:
    # AU example: ₹200 Cr -> <1L @ 2.50% (2,500) + 199.99 Cr @ 7.00% (13,99,93,000) = 13,99,95,500
    r200 = calc_savings_interest(balance=2_000_000_000)
    assert r200.summary["methodology"] == "flat_above_1l"
    assert r200.summary["annual_interest"] == pytest.approx(2_500.0 + 1_999_900_000 * 0.07, abs=0.10)

    # AU example: ₹800 Cr -> <1L @ 2.50% (2,500) + 749.99 Cr @ 7.00% + 50 Cr @ 4.00%
    r800 = calc_savings_interest(balance=8_000_000_000)
    assert r800.summary["methodology"] == "flat_above_750cr"
    exp_800 = 100_000 * 0.025 + 7_499_900_000 * 0.07 + 500_000_000 * 0.04
    assert r800.summary["annual_interest"] == pytest.approx(exp_800, abs=0.10)


# ---------------------------------------------------------------------------------------------------- Premature, Ladder, TDS, DICGC, Date


def test_calc_premature_withdrawal_vectors() -> None:
    early = calc_premature_withdrawal(principal=200_000, booked_rate_pct=7.25, card_rate_for_elapsed_pct=3.50, elapsed_days=5)
    assert early.summary["payout"] == 200_000.00
    assert early.summary["interest_earned"] == 0.00

    p10 = calc_premature_withdrawal(
        principal=200_000,
        booked_rate_pct=7.25,
        card_rate_for_elapsed_pct=6.35,
        elapsed_months=10,
        penalty_pct=1.0,
        compounding=4,
    )
    assert p10.summary["effective_rate_pct"] == pytest.approx(5.35, abs=1e-4)
    assert p10.summary["payout"] == pytest.approx(209_060.74, abs=TOL)
    assert p10.summary["interest_earned"] == pytest.approx(9_060.74, abs=TOL)
    assert p10.summary["payout_without_penalty"] == pytest.approx(210_786.55, abs=TOL)
    assert p10.summary["penalty_cost"] == pytest.approx(1_725.81, abs=TOL)

    with pytest.raises(ValueError, match="Tax-Saver"):
        calc_premature_withdrawal(principal=150_000, booked_rate_pct=6.75, card_rate_for_elapsed_pct=6.35, elapsed_months=12, tax_saver=True)


def test_calc_fd_ladder_vector_and_remainder() -> None:
    res = calc_fd_ladder(total_principal=300_000, rung_tenures_months=[12, 24, 36], rung_rates_pct=[6.35, 7.25, 7.25])
    assert res.calculator == "fd_ladder"
    assert res.schedule[0].closing == pytest.approx(106_502.82, abs=TOL)
    assert res.schedule[1].closing == pytest.approx(115_453.95, abs=TOL)
    assert res.schedule[2].closing == pytest.approx(124_054.70, abs=TOL)
    assert res.summary["total_interest"] == pytest.approx(46_011.47, abs=0.05)

    # Remainder rupee placed in last rung so sum equals total exactly
    rem = calc_fd_ladder(total_principal=10_000, rung_tenures_months=[12, 24, 36], rung_rates_pct=[6.35, 7.25, 7.25])
    assert sum(r.principal or 0 for r in rem.schedule) == 10_000.0
    assert rem.schedule[-1].principal == 3_334.0


def test_calc_tds_and_dicgc() -> None:
    below = calc_tds(annual_interest=50_000, category="regular")
    assert below.summary["estimated_tds"] == 0.0

    above_reg = calc_tds(annual_interest=60_000, category="regular", pan_operative=True)
    assert above_reg.summary["estimated_tds"] == 6_000.0
    assert above_reg.summary["tds_rate_pct"] == 10.0

    inop_pan = calc_tds(annual_interest=60_000, category="regular", pan_operative=False, form_15gh_submitted=True)
    assert inop_pan.summary["estimated_tds"] == 12_000.0
    assert inop_pan.summary["tds_rate_pct"] == 20.0
    assert "NOT valid" in inop_pan.tax_and_safety["form_15gh_eligible_note"]

    valid_15h = calc_tds(annual_interest=120_000, category="senior", pan_operative=True, form_15gh_submitted=True)
    assert valid_15h.summary["estimated_tds"] == 0.0

    assert dicgc_cover(450_000)["fully_insured"] is True
    over = dicgc_cover(1_171_530.98)
    assert over["dicgc_covered"] == 500_000.0
    assert over["dicgc_excess"] == pytest.approx(671_530.98, abs=TOL)


def test_calc_maturity_date_leap_year_and_clamp() -> None:
    jan31 = calc_maturity_date("2024-01-31", months=1)
    assert jan31.summary["maturity_date"] == "2024-02-29"  # leap year clamp

    jan31_nonleap = calc_maturity_date("2025-01-31", months=1)
    assert jan31_nonleap.summary["maturity_date"] == "2025-02-28"

    with_fd = calc_maturity_date("2026-12-21", months=12, days=1, principal=1_100_000, rate_pct=7.25)
    assert with_fd.summary["maturity_date"] == "2027-12-22"
    assert with_fd.summary["total_days"] == 366


# ---------------------------------------------------------------------------------------------------- Compare & Goal Planner


def test_compare_fd_vs_rd_and_plan_goal() -> None:
    cmp = compare_fd_vs_rd(total_outlay=120_000, months=12, fd_rate_pct=6.35, rd_rate_pct=6.35)
    assert cmp.calculator == "fd_vs_rd"
    assert cmp.summary["fd_interest"] > cmp.summary["rd_interest"]
    assert cmp.summary["interest_delta_fd_minus_rd"] == pytest.approx(cmp.summary["fd_interest"] - cmp.summary["rd_interest"], abs=TOL)

    goal = plan_goal(target=300_000, months=24, fd_rate_pct=7.25, rd_rate_pct=7.00, lump_sum=50_000)
    assert goal.calculator == "goal_planner"
    assert goal.summary["lump_sum_fv"] == pytest.approx(57_726.98, abs=TOL)
    assert goal.summary["monthly_rd_needed"] > 0

    surplus = plan_goal(target=100_000, months=24, fd_rate_pct=7.25, rd_rate_pct=7.00, lump_sum=100_000)
    assert surplus.summary["monthly_rd_needed"] == 0.0
    assert surplus.summary["surplus"] > 0


def test_compare_savings_vs_fd_11_lakh_12_months() -> None:
    fd_rows = [
        {
            "tenure": "6 Months 1 Day to 12 Months",
            "quote": "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35%",
            "rate": 6.35,
            "compounding": 4,
        },
        {
            "tenure": "12 Months 1 Day to 15 Months",
            "quote": "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.25%",
            "rate": 7.25,
            "compounding": 4,
        },
        {
            "tenure": "15 Months 1 Day to 18 Months",
            "quote": "Tenures: 15 Months 1 Day to 18 Months | Interest Rates (per annum): 7.25%",
            "rate": 7.25,
            "compounding": 4,
        },
        {
            "tenure": "24 Months 1 Day to 30 Months",
            "quote": "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.60%",
            "rate": 7.60,
            "compounding": 4,
        },
    ]
    res = compare_savings_vs_fd(balance=1_100_000, months=12, fd_rate_rows=fd_rows, senior=False)
    assert res.calculator == "savings_vs_fd"
    assert res.summary["savings_interest"] == pytest.approx(37_000.00, abs=TOL)
    assert res.summary["savings_effective_rate_pct"] == pytest.approx(3.3636, abs=0.001)
    assert res.summary["fd_rate_pct"] == 6.35
    # Exact quarterly-compounded FD on ₹11L for 12m @ 6.35%: 1,100,000 * ((1+0.0635/4)^4 - 1) = 71,530.98
    assert res.summary["fd_interest"] == pytest.approx(71_530.98, abs=TOL)
    assert res.summary["fd_maturity"] == pytest.approx(1_171_530.98, abs=TOL)

    # Smart insight: 12 months 1 day (366 days) @ 7.25% earns 82,179.29 (+10,648.31 over 12m!)
    assert len(res.alternatives) >= 1
    best_step = res.alternatives[0]
    assert "12 Months 1 Day" in best_step["label"]
    assert best_step["extra_days"] == 1
    assert best_step["rate_pct"] == 7.25
    assert best_step["interest"] == pytest.approx(82_179.29, abs=TOL)
    assert best_step["gain"] == pytest.approx(10_648.31, abs=TOL)

    # TDS & DICGC included
    assert res.tax_and_safety["estimated_tds"] == pytest.approx(7_153.10, abs=TOL)
    assert res.tax_and_safety["dicgc_excess"] > 0


# ---------------------------------------------------------------------------------------------------- Registry


def test_registry_schema_export_and_run_tool() -> None:
    schemas = export_tool_schemas()
    names = {s["function"]["name"] for s in schemas}
    assert {
        "calc_fd",
        "calc_fd_payout",
        "calc_rd",
        "rd_monthly_for_goal",
        "calc_savings_interest",
        "calc_emi",
        "calc_loan_eligibility",
        "compare_savings_vs_fd",
    }.issubset(names)
    for s in schemas:
        assert s["type"] == "function"
        assert "properties" in s["function"]["parameters"]

    res = run_tool("calc_emi", {"principal": 1_000_000, "annual_rate_pct": 18.0, "months": 36})
    assert res.summary["emi"] == pytest.approx(36_152.40, abs=TOL)

    with pytest.raises(ValidationError):
        run_tool("calc_fd", {"principal": -100, "rate_pct": 7.0, "months": 12})

    with pytest.raises(KeyError):
        run_tool("does_not_exist", {})
