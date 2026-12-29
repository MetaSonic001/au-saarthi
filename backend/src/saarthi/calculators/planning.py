"""Planning calculators: how much to borrow, what a purchase needs, a gold or study loan, a monthly investment.

Pure arithmetic. Rates come from the caller (AU's published table or the customer), never from here. What no AU page
states (the share of income kept for EMIs, the down payment) is an explicit, labelled assumption in every result.
"""

from __future__ import annotations

import math
from typing import Any

from saarthi.calculators.deposits import _inr_fmt, _r2
from saarthi.calculators.loans import _emi_amount
from saarthi.calculators.schemas import CalcResult, CitationRef

COMFORT_SHARE = 40.0  # % of take-home income for all EMIs: planning assumption, not AU policy
UPPER_SHARE = 50.0
DOWN_PAYMENT = 20.0  # % of the price: planning assumption
RETIRE_AGE = 65
DEFAULT_YEARS = {"home": 20, "personal": 5, "car": 5, "two_wheeler": 3, "gold": 1, "business": 5, "education": 7, "lap": 10}
MAX_YEARS = {"home": 30, "personal": 5, "car": 7, "two_wheeler": 5, "gold": 3, "business": 15, "education": 15, "lap": 20}
LOAN_NAME = {
    "home": "Home loan",
    "personal": "Personal loan",
    "car": "Vehicle loan",
    "two_wheeler": "Two-wheeler loan",
    "gold": "Gold loan",
    "business": "Business loan",
    "education": "Education loan",
    "lap": "Loan against property",
}
_NOT_APPROVAL = "A planning estimate, not an approval. AU decides the amount and rate after checking your income, credit history and documents."


def _label(en: str, hi: str, hinglish: str) -> dict[str, str]:
    return {"en": en, "hi": hi, "hinglish": hinglish}


L_LOAN = _label("Comfortable loan", "आरामदायक लोन", "Comfortable loan")
L_UPPER = _label("Upper limit", "अधिकतम सीमा", "Upper limit")
L_EMI = _label("Monthly EMI", "मासिक EMI", "Monthly EMI")
L_NEED = _label("Loan needed", "ज़रूरी लोन", "Loan chahiye")
L_INCOME = _label("Income to plan for", "ज़रूरी मासिक आय", "Income chahiye")
L_INTEREST = _label("Total interest", "कुल ब्याज", "Total interest")
L_BUDGET = _label("Price you can plan for", "अनुमानित कीमत", "Price budget")


def tidy(v: float) -> float:
    """An estimate in round figures (₹27,60,000, not ₹27,59,843.41): more digits would claim a precision it lacks."""
    step = 10_000 if v >= 1_000_000 else 1_000 if v >= 100_000 else 100 if v >= 10_000 else 1
    return float(round(v / step) * step)


def _kpi(label: dict[str, str], value: float, suffix: str = "") -> dict[str, Any]:
    return {"label": label, "value": _inr_fmt(value) + suffix}


def principal_for(emi: float, rate_pct: float, months: int) -> float:
    if emi <= 0:
        return 0.0
    if rate_pct == 0:
        return emi * months
    i = rate_pct / 1200.0
    p = (1.0 + i) ** months
    return emi * (p - 1.0) / (i * p)


def _rate_note(rate_note: str, rate_pct: float) -> str:
    return rate_note or f"Uses {rate_pct:.2f}% p.a.; your own rate is set when the loan is approved."


def _result(kind: str, title: str, inputs: dict[str, Any], rate: float | None, summary: dict[str, Any], kpis: list[dict[str, Any]],
            assumptions: list[str], alternatives: list[dict[str, Any]], citation: CitationRef | None, interactive: dict[str, Any] | None = None,
            disclaimer: str = _NOT_APPROVAL) -> CalcResult:  # fmt: skip
    return CalcResult(
        calculator=kind,  # type: ignore[arg-type]
        title=title,
        inputs=inputs,
        rate_used={"value": rate, "text": f"{rate:.2f}% p.a.", "tenure_band": "", "compounding": 12, "source": citation} if rate is not None else None,
        summary=summary,
        kpis=kpis,
        alternatives=alternatives,
        assumptions=assumptions,
        disclaimer=disclaimer,
        citations=[citation] if citation else [],
        interactive=interactive,
    )


def loan_months(loan_type: str, years: float | None, age: int | None) -> tuple[int, list[str]]:
    """Tenure in months with the reasons for it: what was asked, else a usual tenure, ending by the retirement age."""
    notes: list[str] = []
    if years:
        months = round(min(years, MAX_YEARS.get(loan_type, 30)) * 12)
        if months < round(years * 12):
            notes.append(f"Worked out for {months / 12:g} years, the longest usual tenure for this loan, not the {years:g} years asked for.")
    else:
        months = DEFAULT_YEARS.get(loan_type, 5) * 12
        notes.append(f"Assumes a {months // 12}-year loan; a longer tenure lowers the EMI and raises the total interest.")
    if age and age < RETIRE_AGE and months > (left := (RETIRE_AGE - age) * 12):
        months = max(12, left)
        notes.append(f"Tenure kept to {months // 12} years so the loan ends by age {RETIRE_AGE} (assumption).")
    return max(1, months), notes


def _gap(
    wanted: float, loan_type: str, income: float, existing: float, rate_pct: float, months: int, age: int | None, emi_up: float, loan_up: float, low_rate: float
) -> dict[str, Any]:
    """What stands between the loan they want and the one their income supports, and each way to close it, worked out."""
    emi = float(round(_emi_amount(wanted, rate_pct, months)))
    out: dict[str, Any] = {"wanted_loan": wanted, "wanted_emi": emi, "within_upper_limit": loan_up >= wanted}
    if income:
        out["all_emis_pct_of_income"] = float(round((emi + existing) / income * 100))
    if loan_up >= wanted:
        return out
    need = tidy((emi + existing) / (UPPER_SHARE / 100))
    out |= {"short_by": tidy(wanted - loan_up), "income_needed_for_wanted": need, "co_applicant_income_needed": tidy(max(0.0, need - income))}
    longest = MAX_YEARS.get(loan_type, 30) if not age else max(1, min(MAX_YEARS.get(loan_type, 30), RETIRE_AGE - age))
    if longest * 12 > months:
        out |= {"longest_years": longest, "upper_loan_longest": tidy(principal_for(emi_up, rate_pct, longest * 12))}
    if low_rate < rate_pct:
        out |= {"lowest_rate_pct": low_rate, "upper_loan_at_lowest_rate": tidy(principal_for(emi_up, low_rate, months)),
                "upper_loan_longest_at_lowest_rate": tidy(principal_for(emi_up, low_rate, longest * 12))}  # fmt: skip
    return out


def plan_loan_budget(
    loan_type: str,
    monthly_income: float | None = None,
    rate_pct: float = 0.0,
    existing_emis: float = 0.0,
    years: float | None = None,
    age: int | None = None,
    own_savings: float = 0.0,
    other_rates_pct: list[float] | None = None,
    max_loan: float | None = None,
    rate_note: str = "",
    citation: CitationRef | None = None,
    monthly_emi: float | None = None,
    wanted_loan: float | None = None,
) -> CalcResult:
    """How much someone can plan to borrow from their income (a comfortable amount and an upper limit), or from the EMI they can pay."""
    if not (monthly_emi or monthly_income):
        raise ValueError("Needs a monthly income or the EMI they can pay.")
    months, notes = loan_months(loan_type, years, age)
    income = monthly_income or 0.0
    emi_ok = monthly_emi or max(0.0, income * COMFORT_SHARE / 100 - existing_emis)
    emi_up = monthly_emi or max(0.0, income * UPPER_SHARE / 100 - existing_emis)
    loan_ok, loan_up = tidy(principal_for(emi_ok, rate_pct, months)), tidy(principal_for(emi_up, rate_pct, months))
    if max_loan and loan_up > max_loan:
        notes.append(f"AU's published maximum for this loan is {_inr_fmt(max_loan)}, so the estimate stops there.")
        loan_ok, loan_up = min(loan_ok, max_loan), min(loan_up, max_loan)
        emi_ok, emi_up = (_emi_amount(x, rate_pct, months) if x else 0.0 for x in (loan_ok, loan_up))
    shares = {} if monthly_emi else {"comfort_share_pct": COMFORT_SHARE, "upper_share_pct": UPPER_SHARE}
    summary: dict[str, Any] = {
        "comfortable_loan": _r2(loan_ok),
        "upper_loan": _r2(loan_up),
        "emi": _r2(emi_ok),
        "upper_emi": _r2(emi_up),
        "months": months,
        "years": round(months / 12, 1),
        "down_payment_pct": DOWN_PAYMENT,
        **shares,
    }
    kpis = [_kpi(L_LOAN, loan_ok), _kpi(L_EMI, emi_ok), _kpi(L_UPPER, loan_up)]
    if loan_type == "home" and loan_ok > 0:
        # The price is held down by both the loan and the money available for the down payment.
        price = tidy(loan_ok + own_savings if own_savings else loan_ok / (1 - DOWN_PAYMENT / 100))
        summary["price_budget"] = _r2(price)
        kpis[2] = _kpi(L_BUDGET, price)
        notes.append(
            f"Price budget = loan + your savings of {_inr_fmt(own_savings)}." if own_savings else f"Price budget assumes you pay {DOWN_PAYMENT:.0f}% yourself."
        )
    if wanted_loan:
        summary |= _gap(wanted_loan, loan_type, income, existing_emis, rate_pct, months, age, emi_up, loan_up, min(other_rates_pct or [rate_pct]))
    if emi_ok <= 0:
        notes.append("Your present EMIs already use the share of income planned for loans.")
    alts = []
    for r in dict.fromkeys(other_rates_pct or []):
        loan = tidy(principal_for(emi_ok, r, months))
        loan = min(loan, max_loan) if max_loan else loan
        alts.append({"label": f"At {r:.2f}% p.a.", "detail": f"Loan {_inr_fmt(loan)} for the same EMI", "loan": _r2(loan), "rate_pct": r})
    return _result(
        "loan_budget",
        f"What {_inr_fmt(monthly_emi or income)} a month can support",
        {
            "loan_type": loan_type,
            "monthly_emi" if monthly_emi else "monthly_income": monthly_emi or income,
            "existing_emis": existing_emis,
            "months": months,
            "own_savings": own_savings,
        },
        rate_pct,
        summary,
        kpis,
        [
            "Works back from the EMI you can pay."
            if monthly_emi
            else f"Keeps all EMIs within {COMFORT_SHARE:.0f}% of take-home income (upper limit {UPPER_SHARE:.0f}%). This is a planning assumption, not AU's rule.",
            _rate_note(rate_note, rate_pct),
            *notes,
        ],
        alts,
        citation,
        {"kind": "emi", "amount": _r2(loan_ok), "rate": round(rate_pct, 2), "months": months} if loan_ok >= 10_000 else None,
    )


def plan_purchase(
    loan_type: str,
    price: float,
    rate_pct: float,
    own_funds: float | None = None,
    years: float | None = None,
    age: int | None = None,
    monthly_income: float | None = None,
    existing_emis: float = 0.0,
    other_rates_pct: list[float] | None = None,
    rate_note: str = "",
    citation: CitationRef | None = None,
) -> CalcResult:
    """What buying something at a known price needs: the loan, its EMI, and the income that carries it."""
    months, notes = loan_months(loan_type, years, age)
    own = own_funds if own_funds is not None else price * DOWN_PAYMENT / 100
    if own_funds is None:
        notes.insert(0, f"Assumes you pay {DOWN_PAYMENT:.0f}% ({_inr_fmt(own)}) yourself; tell me your own savings to change it.")
    loan = max(0.0, price - own)
    if loan <= 0:
        raise ValueError("Own funds already cover the price: no loan is needed.")
    emi = float(round(_emi_amount(loan, rate_pct, months)))
    need = tidy((emi + existing_emis) / (COMFORT_SHARE / 100))
    summary: dict[str, Any] = {
        "loan_needed": _r2(loan),
        "own_funds": _r2(own),
        "emi": _r2(emi),
        "total_interest": tidy(emi * months - loan),
        "income_needed": _r2(need),
        "months": months,
        "years": round(months / 12, 1),
        "comfort_share_pct": COMFORT_SHARE,
        "down_payment_pct": DOWN_PAYMENT,
    }
    if monthly_income:
        share = (emi + existing_emis) / monthly_income * 100
        summary["emi_share_pct"] = round(share, 1)
        if need > (monthly_income or 0) > 0:
            summary["income_short_by"] = _r2(need - (monthly_income or 0))
        notes.append(f"All EMIs would take {share:.1f}% of your monthly income; planning assumes up to {COMFORT_SHARE:.0f}%.")
        fits = tidy(principal_for(max(0.0, monthly_income * COMFORT_SHARE / 100 - existing_emis), rate_pct, months))
        summary["loan_within_income"] = _r2(fits)
        summary["shortfall"] = _r2(max(0.0, loan - fits))
    alts = [
        {"label": f"At {r:.2f}% p.a.", "detail": f"EMI {_inr_fmt(e)}/month", "emi": _r2(e), "rate_pct": r}
        for r in dict.fromkeys(other_rates_pct or [])
        for e in [float(round(_emi_amount(loan, r, months)))]
    ]
    return _result(
        "purchase_plan",
        f"Plan for a {_inr_fmt(price)} purchase",
        {"loan_type": loan_type, "price": price, "own_funds": own, "months": months},
        rate_pct,
        summary,
        [_kpi(L_NEED, loan), _kpi(L_EMI, emi), _kpi(L_INCOME, need, "/mo")],
        [
            _rate_note(rate_note, rate_pct),
            f"Income figure keeps EMIs within {COMFORT_SHARE:.0f}% of take-home pay (planning assumption, not AU's rule).",
            *notes,
        ],
        alts,
        citation,
        {"kind": "emi", "amount": _r2(loan), "rate": round(rate_pct, 2), "months": months},
    )


def loan_emi_options(
    loan_type: str,
    amount: float,
    rate_pct: float,
    years: float | None = None,
    other_rates_pct: list[float] | None = None,
    rate_note: str = "",
    citation: CitationRef | None = None,
) -> CalcResult:
    """The EMI for an amount over a few tenures, and at AU's lowest and highest charged rates."""
    months, notes = loan_months(loan_type, years, None)
    emi = float(round(_emi_amount(amount, rate_pct, months)))
    top = MAX_YEARS.get(loan_type, 30) * 12
    interest, income = tidy(emi * months - amount), tidy(emi / (COMFORT_SHARE / 100))
    alts: list[dict[str, Any]] = []
    for m in sorted({max(12, round(months / 24) * 12), min(top, round(months * 1.5 / 12) * 12)} - {months}):
        e = float(round(_emi_amount(amount, rate_pct, m)))
        paid = tidy(e * m - amount)
        alts.append(
            {"label": f"{m / 12:g} years", "detail": f"EMI {_inr_fmt(e)}/month · interest {_inr_fmt(paid)}", "emi": e, "total_interest": paid, "years": m / 12}
        )
    for r in dict.fromkeys(other_rates_pct or []):
        e = float(round(_emi_amount(amount, r, months)))
        alts.append({"label": f"At {r:.2f}% p.a.", "detail": f"EMI {_inr_fmt(e)}/month", "emi": _r2(e), "rate_pct": r})
    return _result(
        "loan_options",
        f"{LOAN_NAME.get(loan_type, 'Loan')}: EMI for {_inr_fmt(amount)}",
        {"loan_type": loan_type, "amount": amount, "months": months},
        rate_pct,
        {"emi": _r2(emi), "total_interest": interest, "total_payable": amount + interest, "months": months, "years": round(months / 12, 1),
         "income_needed": income, "comfort_share_pct": COMFORT_SHARE},
        [_kpi(L_EMI, emi), _kpi(L_INTEREST, interest), _kpi(L_INCOME, income, "/mo")],
        [_rate_note(rate_note, rate_pct), "Processing fee, GST and insurance are not included.", *notes],
        alts,
        citation,
        {"kind": "emi", "amount": _r2(amount), "rate": round(rate_pct, 2), "months": months},
    )  # fmt: skip


def gold_loan_value(
    grams: float | None, price_per_gram: float, ltv_pct: float, price_note: str = "", citation: CitationRef | None = None, *, wanted_loan: float | None = None
) -> CalcResult:
    """Loan against gold = net weight × price per gram × loan-to-value; with `wanted_loan`, the weight that loan needs."""
    if wanted_loan:
        grams = math.ceil(round(wanted_loan / (price_per_gram * ltv_pct / 100), 6) * 10) / 10  # rounded up: a little less gold would not do
    if not grams:
        raise ValueError("Give the grams or the loan wanted.")
    value = grams * price_per_gram
    loan = value * ltv_pct / 100
    return _result(
        "gold_loan",
        f"Gold needed for a loan of {_inr_fmt(wanted_loan)}" if wanted_loan else f"Loan on {grams:g} g of gold",
        {"wanted_loan": wanted_loan, "price_per_gram": price_per_gram, "ltv_pct": ltv_pct}
        if wanted_loan
        else {"grams": grams, "price_per_gram": price_per_gram, "ltv_pct": ltv_pct},
        None,
        {"loan": _r2(loan), "gold_value": _r2(value), "ltv_pct": ltv_pct, "price_per_gram": price_per_gram, "grams": grams},
        [
            *([{"label": _label("Net gold needed", "ज़रूरी शुद्ध सोना", "Net gold chahiye"), "value": f"{grams:g} g"}] if wanted_loan else []),
            _kpi(_label("Estimated loan", "अनुमानित लोन", "Estimated loan"), loan),
            _kpi(_label("Gold value", "सोने का मूल्य", "Gold value"), value),
            {"label": _label("Loan-to-value", "लोन-टू-वैल्यू", "Loan-to-value"), "value": f"{ltv_pct:g}%"},
        ],
        [
            price_note or "Uses the gold price you gave.",
            "Only the net gold weight counts: stones and other metals are excluded, and lower purity is valued lower.",
        ],
        [],
        citation,
    )


def study_loan_plan(
    total_cost: float,
    rate_pct: float,
    own_funds: float = 0.0,
    course_years: float = 2.0,
    grace_months: int = 6,
    repay_years: float = 7.0,
    citation: CitationRef | None = None,
) -> CalcResult:
    """Borrow the gap between cost and own funds; simple interest builds up during the course, then EMIs start."""
    loan = total_cost - own_funds
    if loan <= 0:
        raise ValueError("Own funds already cover the cost: no loan is needed.")
    wait = round(course_years * 12) + grace_months
    built = tidy(loan * rate_pct / 100 * wait / 12)
    months = round(repay_years * 12)
    emi = float(round(_emi_amount(loan + built, rate_pct, months)))
    income = tidy(emi / (COMFORT_SHARE / 100))
    return _result(
        "study_loan",
        f"Study loan plan for {_inr_fmt(total_cost)}",
        {"total_cost": total_cost, "own_funds": own_funds, "course_years": course_years, "grace_months": grace_months, "repay_years": repay_years},
        rate_pct,
        {"loan_needed": _r2(loan), "interest_during_study": _r2(built), "emi": _r2(emi), "income_needed": income, "months": months, "comfort_share_pct": COMFORT_SHARE},
        [_kpi(L_NEED, loan), _kpi(_label("EMI after studies", "पढ़ाई के बाद EMI", "Padhai ke baad EMI"), emi), _kpi(L_INCOME, income, "/mo")],
        [f"Uses the {rate_pct:.2f}% rate you gave.", f"Assumes the whole loan is taken at the start and EMIs begin {grace_months} months after a {course_years:g}-year course."],
        [],
        citation,
    )  # fmt: skip


def sip_projection(monthly: float, years: float, assumed_return_pct: float) -> CalcResult:
    """Growth of a monthly investment at a return the customer chose. Never a forecast."""
    n, i = round(years * 12), assumed_return_pct / 1200
    value = monthly * n if i == 0 else monthly * ((1 + i) ** n - 1) / i * (1 + i)
    paid, value = monthly * n, tidy(value)
    return _result(
        "sip",
        f"{_inr_fmt(monthly)} a month for {years:g} years",
        {"monthly": monthly, "years": years, "assumed_return_pct": assumed_return_pct},
        None,
        {"invested": _r2(paid), "projected_value": _r2(value), "growth": _r2(value - paid), "assumed_return_pct": assumed_return_pct},
        [
            _kpi(_label("You invest", "आपका निवेश", "Aap invest karenge"), paid),
            _kpi(_label("Projected value", "अनुमानित मूल्य", "Projected value"), value),
            _kpi(_label("Growth", "बढ़त", "Growth"), value - paid),
        ],
        [f"Uses the {assumed_return_pct:g}% yearly return you gave. Market returns are not fixed and can be negative."],
        [],
        None,
        disclaimer="Mutual fund investments are subject to market risks. This is arithmetic on your assumption, not a forecast or advice.",
    )
