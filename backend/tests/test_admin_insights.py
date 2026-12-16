from saarthi.api.admin import _pct, _product_interest, _quality


def test_product_interest_reads_url_strings_and_dicts():
    rows = [
        ("answered", 1, True, None, ["https://www.au.bank.in/term-deposits-faq"]),
        ("answered", 1, True, None, ["https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"]),
        ("answered", 1, True, None, [{"url": "https://www.au.bank.in/personal-banking/savings-account/x"}]),
        ("answered", 1, True, None, ["https://www.au.bank.in/blogs/fd-premature-closure"]),
    ]
    areas = {x["area"]: x["count"] for x in _product_interest(rows)}
    assert areas == {"term deposits faq": 1, "interest rates": 1, "savings account": 1, "fd premature closure": 1}


def test_quality_rates_and_percentiles():
    rows = [("answered", 300.0, True, 1.0, []), ("answered", 900.0, False, None, []), ("not_found", 100.0, False, None, [])]
    q = _quality(rows, cite_opens=1)
    assert q["verified_rate"] == 0.5 and q["judge_mean"] == 1.0 and q["citation_open_rate"] == 0.5
    assert q["latency_ms"]["p50"] == 300.0 and _pct([], 0.5) is None


def test_page_questions_from_the_page_itself():
    from types import SimpleNamespace as NS

    from saarthi.api.public import page_questions

    s = lambda t: NS(text=t)  # noqa: E731
    chunks = [
        NS(section="FAQs › Can I break my FD before maturity?", sentences=[s("Yes, a 1% penalty applies.")]),
        NS(section="FAQs", sentences=[s("What is a Tax Saving FD?"), s("Click here to login?"), s("Why?")]),
        NS(section="", sentences=[s("Can I break my FD before maturity?"), s("How is interest paid on a Pay-out FD?")]),
    ]
    assert page_questions(chunks) == ["Can I break my FD before maturity?", "What is a Tax Saving FD?", "How is interest paid on a Pay-out FD?"]
