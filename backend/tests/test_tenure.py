from saarthi.rag.tenure import asked_tenure, matching_rows, row_band

ROWS = {
    "S1": "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.85% | Annualized Yield: 7.03%",
    "S2": "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.60% | Annualized Yield: 7.82%",
    "S3": "Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50% | Annualized Yield: 7.71%",
    "S4": "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.60%",
    "S5": "Tenures: 45 Months 1 Day to less than 60 Months | Interest Rates (per annum): 7.25%",
    "S6": "Tenures: 60 Months to 120 Months | Interest Rates (per annum): 7.25%",
    "S7": "Senior citizens get an additional 0.50% on deposits.",
}


def test_round_tenures_pick_the_band_that_ends_there() -> None:
    assert matching_rows("senior citizen FD rate for 1 year?", "", ROWS) == ["S1"]
    assert matching_rows("FD rate kitna hai 2 saal ke liye?", "", ROWS) == ["S3"]
    assert matching_rows("What is the rate for 365 days?", "", ROWS) == ["S1"]
    assert matching_rows("rate for 5 years", "", ROWS) == ["S6"]
    assert matching_rows("rate for 25 months", "", ROWS) == ["S4"]


def test_hindi_and_rewrite() -> None:
    assert matching_rows("सीनियर सिटीजन FD 2 साल", "", ROWS) == ["S3"]
    assert matching_rows("दो साल की FD", "senior citizen FD rate 2 years", ROWS) == ["S3"]


def test_no_or_ambiguous_tenure() -> None:
    assert asked_tenure("What is the FD rate?") is None
    assert asked_tenure("compare 1 year and 3 years") is None
    assert matching_rows("What is the FD rate?", "", ROWS) == []


def test_row_band_ignores_non_tenure_rows() -> None:
    assert row_band(ROWS["S7"]) is None
    assert row_band("Amount: 3 Cr to 5 Cr | Rate: 6%") is None
    assert row_band(ROWS["S5"])[1] < 60


def test_loan_product_mismatch() -> None:
    from saarthi.rag.verify import product_mismatch

    two_wheeler = "Charges & Fees - Two Wheeler Loan. Rate of interest: 26.49%"
    assert product_mismatch("boat loan interest rate", two_wheeler) == "boat loan"
    assert product_mismatch("boat loan ka interest rate kya hai", "Gold Loan LTV 75%") == "boat loan"
    assert product_mismatch("two wheeler loan interest rate", two_wheeler) is None
    assert product_mismatch("bike loan rate", two_wheeler) is None
    assert product_mismatch("home loan interest rate", "AU Housing Loan rates start at 9%") is None
    assert product_mismatch("How much loan can I get against my FD?", "Overdraft against FD up to 80%") is None
    assert product_mismatch("what is the interest rate on a personal loan", "Personal Loan interest 12%") is None
    assert product_mismatch("Can I prepay my loan?", "Prepayment charges 4%") is None


def test_numbers_in_cited_heading_are_supported() -> None:
    from saarthi.rag.verify import verify_answer

    row = "Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50%"
    kw = dict(extra_texts=[], sources={"S1": row}, neighbours={}, question="senior FD rate 2 years", trusted_link=lambda u: True)
    ans = "For deposits below ₹3\u202fcrore the rate is **7.50%** per annum.[S1]"
    assert not verify_answer(ans, **kw).ok  # ₹3 crore is not in the row itself
    head = {"S1": "Check Current FD Interest Rates 2026 Senior Citizen Fixed Deposit Interest Rates (for amounts less than INR 3 Crore) https://x.in/2030000"}
    assert verify_answer(ans, **kw, context=head).ok
    bad = "For deposits below ₹5\u202fcrore the rate is **7.50%** per annum.[S1]"
    assert not verify_answer(bad, **kw, context=head).ok


def test_off_band_row_rejected_even_without_matching_rows() -> None:
    from saarthi.rag.verify import verify_answer

    row = "Tenures: 36 Months 1 Day to 45 Months | Interest Rates (per annum): 7.00% | Annualized Yield: 7.19%"
    kw = dict(extra_texts=[], sources={"S1": row}, neighbours={}, question="FD rate for 3 years", trusted_link=lambda u: True)
    ans = "The rate for 3 years is **7.00%** per annum.[S1]"
    assert verify_answer(ans, **kw).ok  # no tenure information given: not checked
    assert not verify_answer(ans, **kw, tenure_rows=[], asked_months=36.0).ok  # 36 is not in (36m1d, 45m]
    assert verify_answer(ans, **kw, tenure_rows=[], asked_months=40.0).ok
