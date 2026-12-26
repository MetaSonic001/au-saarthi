"""The console's figures: product interest, answer quality, questions a day in Indian time."""

from saarthi.api.admin import _by_day, _pct, _product_interest, _quality


def test_product_interest_reads_url_strings_and_dicts():
    rows = [
        ("answered", 1, True, None, ["https://www.au.bank.in/term-deposits-faq"]),
        ("answered", 1, True, None, ["https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"]),
        ("answered", 1, True, None, [{"url": "https://www.au.bank.in/personal-banking/savings-account/x"}]),
        ("answered", 1, True, None, ["https://www.au.bank.in/blogs/fd-premature-closure"]),
        ("answered", 1, True, None, ["https://www.au.bank.in/pdfs/some-form.pdf"]),
        ("answered", 1, True, None, ["https://www.au.bank.in/notice-board-language/rates/English.pdf"]),
    ]
    areas = {x["area"]: x["count"] for x in _product_interest(rows)}
    assert areas == {"Fixed Deposit": 2, "Savings Account": 1, "Blog Articles": 1, "Notices and documents": 2}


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


def test_questions_a_day_in_indian_time_with_quiet_days():
    from datetime import UTC, datetime

    now = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    rows = [
        (datetime(2026, 12, 23, 19, 0), "answered"),  # 00:30 on the 24th in India
        (datetime(2026, 12, 24, 9, 0, tzinfo=UTC), "not_found"),
        (datetime(2026, 12, 22, 9, 0, tzinfo=UTC), "redirected"),
        (datetime(2026, 11, 1, 9, 0, tzinfo=UTC), "answered"),
    ]
    got = _by_day(rows, 3, now)
    assert [d["day"] for d in got] == ["2026-12-22", "2026-12-23", "2026-12-24"]
    assert got[0]["team"] == 1 and sum(got[1][k] for k in ("answered", "team", "missed")) == 0
    assert got[2] == {"day": "2026-12-24", "answered": 1, "team": 0, "missed": 1}
