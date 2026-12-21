"""Tests for upgraded rate_tables.py: RD compounding default, yield keying, payout split, savings slabs, bulk FD."""

from __future__ import annotations

from saarthi.domain import Chunk, Sentence
from saarthi.rag import rate_tables as rtab


def _make_chunk(section: str, texts: list[str], url: str = "https://www.au.bank.in/test", title: str = "Rates", pos: int = 0) -> Chunk:
    sents = [Sentence(id=f"{pos}:{i}", text=t) for i, t in enumerate(texts)]
    return Chunk(id=f"c{pos}", page_id="p1", url=url, title=title, section=section, text=" ".join(texts), sentences=sents, position=pos)


def test_rd_compounding_defaults_to_4() -> None:
    rd = _make_chunk(
        "Recurring Deposit Interest Rates",
        [
            "For Resident Individuals / NRO / NRE* / Corporate Recurring Deposits: 3 Months | ROI p.a.: 4.75% | Senior Citizen ROI p.a.*: 5.25%",
            "For Resident Individuals / NRO / NRE* / Corporate Recurring Deposits: 7 Months to 12 Months | ROI p.a.: 6.35% | Senior Citizen ROI p.a.*: 6.85%",
        ],
        url="https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates",
        title="Check highest RD Interest Rates",
    )
    tables = rtab.discover([rd])
    reg = rtab.pick(tables, "rd", "regular")
    sen = rtab.pick(tables, "rd", "senior")
    assert reg is not None and sen is not None
    assert reg.compounding(reg.rows[0]) == 4
    assert sen.compounding(sen.rows[1]) == 4


def test_yields_keyed_by_sentence_and_category_no_overwrite() -> None:
    c = _make_chunk(
        "Fixed Deposit Interest Rates",
        [
            "Tenures: 12 Months 1 Day to 15 Months | ROI p.a.: 7.25% | Annualized Yield: 7.45% | Senior Citizen ROI p.a.: 7.75% | Senior Citizen Annualized Yield: 7.98%",
            "Tenures: 15 Months 1 Day to 18 Months | ROI p.a.: 7.25% | Annualized Yield: 7.45% | Senior Citizen ROI p.a.: 7.75% | Senior Citizen Annualized Yield: 7.98%",
        ],
        url="https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates",
        title="FD Rates",
    )
    tables = rtab.discover([c])
    reg = rtab.pick(tables, "fd", "regular")
    sen = rtab.pick(tables, "fd", "senior")
    assert reg is not None and sen is not None
    assert reg.yields[reg.rows[0].sentence.id] == 7.45
    assert sen.yields[sen.rows[0].sentence.id] == 7.98


def test_monthly_and_quarterly_payout_variants_split() -> None:
    cm = _make_chunk(
        "Fixed Deposit Monthly Payout Rates",
        [
            "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (Monthly Payout): 7.21%",
            "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (Monthly Payout): 7.55%",
        ],
        url="https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates",
        title="FD Rates",
        pos=0,
    )
    cq = _make_chunk(
        "Fixed Deposit Quarterly Payout Rates",
        [
            "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (Quarterly Payout): 7.25%",
            "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (Quarterly Payout): 7.60%",
        ],
        url="https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates",
        title="FD Rates",
        pos=1,
    )
    tables = rtab.discover([cm, cq])
    assert rtab.pick(tables, "fd", "regular", "monthly") is not None
    assert rtab.pick(tables, "fd", "regular", "quarterly") is not None
    assert rtab.parse_table_id("fd_quarterly_senior") == ("fd", "quarterly", "senior")
    assert rtab.parse_table_id("fd_monthly_regular") == ("fd", "monthly", "regular")


def test_discover_savings_slabs_real_au_format() -> None:
    # Exact format observed in backend/var/saarthi.db (with polluted merged Methodology cell).
    methodology = (
        "Interest will be calculated on an incremental slab basis for balances of less than ₹100 Crores. "
        "For e.g. : A/c Balance of ₹30 Crores Less than ₹3 Lakhs (2.50%),next ₹2 Lakhs (2.75%), "
        "next ₹5 Lakhs (3.50%), next ₹24.90 Crores (6.50%),next ₹5 Crores (6.75%)"
    )
    rows = [
        f"Balance Slab: Less than INR 1 Lakh | Rate of Interest applicable (per annum): 2.50% | Interest Calculation Methodology: {methodology}",
        f"Balance Slab: INR 1 Lakh to less than INR 3 Lakhs | Rate of Interest applicable (per annum): 2.50% | Interest Calculation Methodology: {methodology}",
        f"Balance Slab: INR 3 Lakhs to less than INR 5 Lakhs | Rate of Interest applicable (per annum): 2.75% | Interest Calculation Methodology: {methodology}",
        f"Balance Slab: INR 5 Lakhs to less than INR 10 Lakhs | Rate of Interest applicable (per annum): 3.50% | Interest Calculation Methodology: {methodology}",
        f"Balance Slab: INR 10 Lakhs to less than INR 25 Crores | Rate of Interest applicable (per annum): 6.50% | Interest Calculation Methodology: {methodology}",
        f"Balance Slab: INR 25 Crores to less than INR 100 Crores | Rate of Interest applicable (per annum): 6.75% | Interest Calculation Methodology: {methodology}",
        "Balance Slab: INR 100 Crores to less than INR 750 Crores | Rate of Interest applicable (per annum): 7.00%* | Interest Calculation Methodology: - For balances below ₹1 Lakh, an interest rate of 2.50% p.a. will be applicable.",
        "Balance Slab: INR 750 Crores & above | Rate of Interest applicable (per annum): 4.00%^ | Interest Calculation Methodology: - For balances from ₹750 Crores and above, flat rate of 4.00% will be applied.",
    ]
    c = _make_chunk(
        "Savings Account Interest Rates",
        ["Savings Account Interest Rates w.e.f. 16th December, 2026", *rows],
        url="https://www.au.bank.in/interest-rates/savings-account-interest-rates",
        title="Savings Account Interest Rates",
    )
    slabs = rtab.discover_savings_slabs([c])
    assert len(slabs) == 8
    assert [(s.lo, s.hi, s.rate, s.rule) for s in slabs] == [
        (0.0, 100_000.0, 2.50, "incremental"),
        (100_000.0, 300_000.0, 2.50, "incremental"),
        (300_000.0, 500_000.0, 2.75, "incremental"),
        (500_000.0, 1_000_000.0, 3.50, "incremental"),
        (1_000_000.0, 250_000_000.0, 6.50, "incremental"),
        (250_000_000.0, 1_000_000_000.0, 6.75, "incremental"),
        (1_000_000_000.0, 7_500_000_000.0, 7.00, "flat_above_1l"),
        (7_500_000_000.0, None, 4.00, "flat_above_750cr"),
    ]
    assert slabs[6].rate_text == "7.00%*"
    assert slabs[7].rate_text == "4.00%^"
    assert slabs[0].effective == "16 December 2026"
    # Verify feed into calc_savings_interest produces exact ₹37,000 for ₹11 lakh
    from saarthi.calculators import calc_savings_interest

    res = calc_savings_interest(balance=1_100_000, slabs=slabs)
    assert res.summary["annual_interest"] == 37_000.0


def test_parse_amount_slab_and_discover_bulk_fd() -> None:
    assert rtab.parse_amount_slab("Less than INR 1 Lakh") == (0.0, 100_000.0)
    assert rtab.parse_amount_slab("INR 1 Lakh to less than INR 3 Lakhs") == (100_000.0, 300_000.0)
    assert rtab.parse_amount_slab("3 Cr to <=5 Cr") == (30_000_000.0, 50_000_000.0)
    assert rtab.parse_amount_slab(">5 Cr to <=10 Cr") == (50_000_000.0, 100_000_000.0)
    assert rtab.parse_amount_slab("200.00 Cr and Above") == (2_000_000_000.0, None)

    c = _make_chunk(
        "Bulk Fixed Deposit Interest Rates",
        [
            "Tenure: 3 months 1 day to 4 months | 3 Cr to <=5 Cr: 5.75% | >5 Cr to <=10 Cr: 7.7% | 200.00 Cr and Above: 7.9%",
            "Tenure: 13 months 1 day to 15 months | 3 Cr to <=5 Cr: 7.21% | >5 Cr to <=10 Cr: 8.05% | 200.00 Cr and Above: 8.05%",
        ],
        url="https://www.au.bank.in/interest-rates/bulk-fixed-deposit-interest-rates",
        title="Fixed Deposit Rates for Bulk Investments",
    )
    bulk = rtab.discover_bulk_fd([c])
    assert len(bulk) == 1
    assert len(bulk[0].slabs) == 3
    assert len(bulk[0].rows) == 2
    assert bulk[0].rows[0]["rates"][(30_000_000.0, 50_000_000.0)] == 5.75


def test_rate_table_at_dead_zone_days() -> None:
    c = _make_chunk(
        "Fixed Deposit Interest Rates",
        [
            "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 3.50%",
            "Tenures: 1 Month 16 Days to 3 Months | Interest Rates (per annum): 4.75%",
            "Tenures: 3 Months 1 Day to 6 Months | Interest Rates (per annum): 5.25%",
            "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35%",
            "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.25%",
        ],
        url="https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates",
        title="FD Rates",
    )
    fd = rtab.pick(rtab.discover([c]), "fd", "regular")
    assert fd is not None
    assert fd.at_days(46).rate == 4.75  # type: ignore[union-attr]
    assert fd.at_days(92).rate == 5.25  # type: ignore[union-attr]
    assert fd.at_days(183).rate == 6.35  # type: ignore[union-attr]
    assert fd.at(1.5).rate == 3.50  # type: ignore[union-attr]
    assert fd.at(12).rate == 6.35  # type: ignore[union-attr]
    assert fd.at_days(366).rate == 7.25  # type: ignore[union-attr]
