"""Several FDs or RDs in one question, and numbers written the way people write them."""

import asyncio

import pytest

from saarthi.domain import Chunk, Lang
from saarthi.ops.config_store import default_config
from saarthi.rag import deposit_sums as ds
from saarthi.rag import tool_fastpaths as tf
from tests.test_answer_blocks import _chunk


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("fd of 245355 for three years", "fd of ₹245355 for 3 years"),
        ("teen saal ki FD 50000 ki", "3 saal ki FD ₹50000 ki"),
        ("दो साल की एफडी 200000", "2 साल की एफडी ₹200000"),
        ("dedh saal ki FD", "18 months ki FD"),
        ("one for three years", "one for 3 years"),
        # not money, or no money asked about
        ("FD branch near pincode 302001", "FD branch near pincode 302001"),
        ("FD rates in 2026", "FD rates in 2026"),
        ("FD of ₹245355", "FD of ₹245355"),
        ("FD 1,00,000 for 400 days", "FD 1,00,000 for 400 days"),
        ("FD helpline number 18001200", "FD helpline number 18001200"),
        ("what is 245355", "what is 245355"),
    ],
)
def test_numbers_are_read_as_people_write_them(said: str, read: str) -> None:
    assert ds.plain(said) == read
    assert ds.plain(read) == read


@pytest.mark.parametrize(
    ("question", "want"),
    [
        ("how miuch return will i get for fd of 245355 for 3 months and one for three years", ("fd", [(245355, 3), (245355, 36)])),
        ("245355 ki FD 3 mahine aur 3 saal ke liye kitna milega?", ("fd", [(245355, 3), (245355, 36)])),
        ("2 लाख की एफडी 1 साल और 5 साल में कितना मिलेगा?", ("fd", [(200000, 12), (200000, 60)])),
        ("FD of 1 lakh for 1 year, 2 years and 3 years, how much each?", ("fd", [(100000, 12), (100000, 24), (100000, 36)])),
        ("FD maturity for 1 lakh and 5 lakh for 2 years", ("fd", [(100000, 24), (500000, 24)])),
        ("FD of 2 lakh for 1 year and 3 lakh for 3 years, what will I get?", ("fd", [(200000, 12), (300000, 36)])),
        ("RD of 5000 for 1 year and 3 years", ("rd", [(5000, 12), (5000, 36)])),
        ("RD 5000 per month for 1 year and 2 years", ("rd", [(5000, 12), (5000, 24)])),
        # one deposit, or something else is asked
        ("FD of 2 lakh for 2 years", None),
        ("I have 10 lakh, put 2 lakh in FD for 2 years", None),
        ("I have 10 lakh, FD of 2 lakh for 1 year and 3 years", None),
        ("5 lakh FD for 5 years, what if I break it after 2 years?", None),
        ("which is better, FD of 2 lakh for 1 year or 3 years?", None),
        ("FD or RD for 5000 for 1 year and 3 years", None),
        ("monthly income from FD of 5 lakh for 1 year and 3 years", None),
        ("FD of 4 crore for 1 year and 2 years", None),
        ("loan against FD of 2 lakh for 1 year and 2 years", None),
        ("FD of 2 lakh for 1 year 6 months", None),
        ("What are the FD rates for 1 year and 2 years?", None),
    ],
)
def test_which_deposits_are_asked_about(question: str, want: object) -> None:
    assert ds.asked(question) == want


@pytest.mark.parametrize(
    ("question", "yes"),
    [
        ("FD of 245355 for three years", True),
        ("2 lakh ki FD 1 saal ke liye", True),
        ("FD of 2 lakh for 1 year, is it insured?", False),
        ("documents for FD of 2 lakh for 1 year", False),
        ("FD for 1 year", False),
    ],
)
def test_a_bare_deposit_asks_what_it_earns(question: str, yes: bool) -> None:
    assert ds.just_a_deposit(question) is yes


def test_the_same_deposits_for_a_senior_citizen() -> None:
    last = {"product": "fd", "pairs": [[245355, 3], [245355, 36]]}
    assert ds.again("and for a senior citizen?", last, "senior") == ("fd", [(245355, 3), (245355, 36)])
    assert ds.again("and for 5 years for a senior citizen?", last, "senior") is None
    assert ds.again("what documents does a senior citizen need?", last, "senior") is None
    assert ds.again("thanks", last, None) is None


FD = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
RD = "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates"


def _build(ask: tuple[str, list[tuple[float, float]]], lang: Lang = Lang.EN):  # type: ignore[no-untyped-def]
    rows = {
        FD: ["Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35%", "Tenures: 30 Months 1 Day to 36 Months | Interest Rates (per annum): 7.25%"],
        RD: ["Tenures: 6 Months to 12 Months | Interest Rates (per annum): 6.35%", "Tenures: 31 Months to 36 Months | Interest Rates (per annum): 7.25%"],
    }

    class Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return [_chunk(0, rows[url], "Rates › Regular", url, "Rates")] if url in rows else []

    return asyncio.run(ds.build(Reader(), default_config(), ask, lang, None))  # type: ignore[arg-type]


def test_each_deposit_is_worked_out_at_its_own_rate() -> None:
    fd = _build(("fd", [(245355.0, 12.0), (245355.0, 36.0)]))
    assert fd and "6.35%" in fd.text and "7.25%" in fd.text and "₹3,04,374" in fd.text and "[1]" in fd.text and "[2]" in fd.text
    rd = _build(("rd", [(5000.0, 12.0), (5000.0, 36.0)]))
    assert rd and "₹1,80,000" in rd.text and "₹2,01,474" in rd.text


def test_a_tenure_outside_the_table_is_not_guessed() -> None:
    assert _build(("fd", [(200000.0, 12.0), (200000.0, 200.0)])) is None


def test_the_emi_table_uses_the_tenures_asked() -> None:
    ask = tf.loan_table_asked("EMI on 10 lakh at 9% for 5 years and 10 years")
    assert ask
    ans = asyncio.run(tf.build_loan_table(default_config(), ask, "EMI on 10 lakh at 9% for 5 years and 10 years", Lang.EN))
    assert "over 10 years" in ans.text and "30 years" not in ans.text
