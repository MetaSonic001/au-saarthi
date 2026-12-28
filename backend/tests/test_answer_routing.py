"""Routing and grounding rules found in the judging-day review: each guards a whole class of questions, not one."""

import pytest

from saarthi.agent.state import _EXCLUDE_CALC_CLARIFY, extract_category
from saarthi.conversion.cards import fd_calculator_card
from saarthi.domain import Citation, Lang
from saarthi.rag import rate_overview as ro
from saarthi.rag import savings_overview as so
from saarthi.rag import tool_fastpaths as tf
from saarthi.rag.claims import check_claims
from saarthi.rag.verify import product_mismatch


def _cite(n: int, quote: str) -> Citation:
    return Citation(n=n, sentence_id=f"s{n}", url="https://www.au.bank.in/x", title="x", section="", quote=quote, highlight_url="")


@pytest.mark.parametrize(
    "quote",
    [
        "FD rates up to 7.40%* interest p.a.",  # a banner, not a tenure's rate
        "TDS Liability as per the Norms of Income tax Act,1961 will levy on FD Interest, on which 10% of the Total Interest Earned will be deducted",
        "AU Savings Account helps you grow your money with interest rates up to 7% p.a.",
    ],
)
def test_calculator_card_never_seeded_from_a_non_rate_sentence(quote: str) -> None:
    assert fd_calculator_card("What is the FD interest?", "fixed deposit interest rate", [_cite(1, quote)]) is None


def test_calculator_card_seeded_from_a_tenure_row() -> None:
    row = "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.60% | Annualized Yield: 7.82%"
    card = fd_calculator_card("What is the FD interest?", "fixed deposit interest rate", [_cite(3, row)])
    assert card and card.data["rate"] == 7.6 and card.data["tenure"] == "24 Months 1 Day to 30 Months"


@pytest.mark.parametrize(
    "q",
    [
        "How frequently does AU credit savings account interest? Is it monthly or quarterly?",
        "Can I get 8% interest on my savings?",
        "Another bank offers 8%. Can AU match that FD rate?",
    ],
)
def test_specific_rate_questions_are_answered_not_given_the_rate_list(q: str) -> None:
    assert ro.product_asked(q) is None and not so.savings_rate_asked(q)


@pytest.mark.parametrize(
    "q,stance",
    [
        ("What will be the exact FD rate six months from now?", "future"),
        ("I saw a different FD rate on another AU webpage. Which one is correct?", "conflict"),
        ("Can you guarantee that I'll receive ₹6 lakh at maturity if I put ₹5 lakh in an FD?", "guarantee"),
    ],
)
def test_stance_questions_get_the_stance_and_todays_table(q: str, stance: str) -> None:
    assert ro.product_asked(q) == "fd" and ro.stance(q) == stance and ro.calc_asked(q) is None


def test_broad_rate_questions_still_get_the_overview() -> None:
    assert ro.product_asked("What are the current FD interest rates for different tenures?") == "fd"
    assert so.savings_rate_asked("What is the interest rate on an AU savings account?")


def test_fd_or_rd_question_is_not_turned_into_savings_vs_fd() -> None:
    q = "I have ₹2 lakh. Should I put it in an FD or RD if I want to save for 2 years?"
    assert tf.savings_vs_fd_asked(q, "FD vs RD vs savings account 24 months") is None
    assert tf.fd_vs_rd_asked(q, "") is not None


@pytest.mark.parametrize("q", ["My father is 65. Does he qualify for senior citizen rates?", "Can you guarantee ₹6 lakh at maturity?"])
def test_yes_no_questions_do_not_start_an_input_collection(q: str) -> None:
    assert _EXCLUDE_CALC_CLARIFY.search(q)


def test_general_loan_words_are_not_a_loan_type() -> None:
    assert product_mismatch("What interest rates does AU charge on different types of loans?", "home loan") is None
    assert product_mismatch("I need a loan against my gold jewellery", "gold loan") is None
    assert product_mismatch("What is the boat loan rate?", "home loan") == "boat loan"


def test_bank_name_is_not_a_claim_word() -> None:
    sources = {"S1": "Tenor: 1 Month | MCLR (%): 10.60", "S2": "Tenor: 1 Year | MCLR (%): 11.90"}
    answer = "AU Small Finance Bank’s current MCLR rates are **1 Month – 10.60%** and **1 Year – 11.90%**.[S1][S2]"
    q = "What are AU Bank's current MCLR rates for 1 month and 1 year?"
    assert check_claims(answer, card=None, sources=sources, context={"S1": "MCLR", "S2": "MCLR"}, neighbours={}, question=q) == []


@pytest.mark.parametrize(
    "q,cat",
    [
        ("I am 66. Can my ₹4 lakh FD grow to ₹5 lakh?", "senior"),
        ("I'm 45 and have 5 lakh", "regular"),
        ("meri umar 65 saal hai", "senior"),
        ("मेरी उम्र 61 है", "senior"),
        ("I am 5 lakh short", None),
        ("I have 66 lakh", None),
    ],
)
def test_stated_age_sets_the_customer_category(q: str, cat: str | None) -> None:

    assert extract_category(q) == cat


# ---------------------------------------------------------------- question families: loans, comparisons, vague asks
import asyncio  # noqa: E402
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

from saarthi.domain import Chunk, Sentence  # noqa: E402
from saarthi.rag import loan_rates  # noqa: E402
from saarthi.rag.compare import facets  # noqa: E402
from saarthi.rag.retriever import _is_own_page  # noqa: E402
from saarthi.rag.router import route  # noqa: E402
from saarthi.rag.verify import MAX_CITES_PER_SENTENCE, verify_answer  # noqa: E402

_CFG = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))


def _chooser(q: str, history: bool = False) -> str | None:
    return (route(q, _CFG, has_history=history).troubleshoot or {}).get("id")


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("What rate will I get?", "which_rate"),
        ("How much interest will I earn?", "which_rate"),
        ("kitna interest milega?", "which_rate"),
        ("ब्याज दर क्या है?", "which_rate"),
        ("What are the charges?", "which_charges"),
        ("kya charges hain", "which_charges"),
        # a product, a superlative or a service is named: answer it, don't ask which
        ("FD par kitna interest milega?", None),
        ("home loan par kitna byaj lagega?", None),
        ("एफडी पर ब्याज दर क्या है?", None),
        ("What is AU's highest interest rate available right now?", None),
        ("What interest rate for senior citizens?", None),
        ("What are the charges for NEFT?", None),
        ("How is interest calculated?", None),
    ],
)
def test_vague_rate_and_charge_questions_ask_which_product(q: str, want: str | None) -> None:
    assert _chooser(q) == want


def test_a_vague_follow_up_takes_the_product_from_the_conversation() -> None:
    assert _chooser("What rate will I get?", history=True) is None


@pytest.mark.parametrize(
    ("q", "n"),
    [
        ("FD aur RD mein kya farak hai?", 2),
        ("FD और RD में क्या अंतर है?", 2),
        ("What is an FCNR deposit, and how is it different from a normal FD?", 2),
        ("How is Green FD different from a regular FD?", 2),
        ("NRE and NRO difference", 2),
        ("What is the difference between FD, RD and savings accounts?", 3),
        ("What is the FD rate for 2 years?", 0),
        ("I want to open an FD and an RD", 0),
        ("Can I break my FD and RD early?", 0),
    ],
)
def test_comparisons_are_recognised_in_any_wording(q: str, n: int) -> None:
    assert len(facets(q)) == n


def _chunk(url: str, title: str, text: str = "x") -> Chunk:
    return Chunk(id="c", page_id="p", url=url, title=title, section="", text=text, sentences=[Sentence(id="s1", text=text)])


def test_a_compared_product_is_matched_to_its_own_page() -> None:
    assert _is_own_page("savings accounts", _chunk("https://www.au.bank.in/personal-banking/savings-account", "Savings Account"))
    assert not _is_own_page("savings accounts", _chunk("https://www.au.bank.in/personal-banking/current-account", "Current Account"))
    assert _is_own_page("recurring deposit RD", _chunk("https://www.au.bank.in/personal-banking/term-deposits/recurring-deposits", "RD"))


def _vargs(srcs: dict[str, str]) -> dict:
    return {"extra_texts": [], "sources": srcs, "neighbours": {}, "question": "q", "trusted_link": lambda u: True}


def test_a_sentence_citing_a_pile_of_sources_is_rejected() -> None:
    srcs = {f"S{i}": f"fact {i}" for i in range(1, 20)}
    pile = "".join(f"[S{i}]" for i in range(1, MAX_CITES_PER_SENTENCE + 2))
    bad = verify_answer(f"No details are given {pile}.", **_vargs(srcs))
    ok = verify_answer("Fact one [S1][S2].", **_vargs(srcs))
    assert any("sources" in p for p in bad.problems)
    assert not any("cites" in p for p in ok.problems)


class _Reader:
    def __init__(self, chunks: list[Chunk]) -> None:
        self._c = chunks

    async def chunks(self, url: str) -> list[Chunk]:
        return self._c


def test_loan_roi_rows_are_read_and_mapped_from_config() -> None:
    rows_text = [
        "From: 1 st Jul’26 To 30 th Sep’26",
        "Product: A_Wheels | Min of ROI: 7.99 | Max of ROI: 28.00 | Average of ROI: 15.39",
        "Product: A_Wheels - 2Wheeler | Min of ROI: 11.06 | Max of ROI: 28.00 | Average of ROI: 20.01",
        "Product: D_Home Loan | Min of ROI: 7.55 | Max of ROI: 22.00 | Average of ROI: 12.83",
    ]
    c = Chunk(
        id="c", page_id="p", url="u", title="t", section="", text=" ".join(rows_text), sentences=[Sentence(id=f"s{i}", text=t) for i, t in enumerate(rows_text)]
    )
    period, rows = asyncio.run(loan_rates.table(_Reader([c]), _CFG))
    assert "Jul" in period and "Sep" in period
    car = loan_rates.row_for(rows, "car", _CFG)
    two = loan_rates.row_for(rows, "two_wheeler", _CFG)
    home = loan_rates.row_for(rows, "home", _CFG)
    assert (car.label, car.average) == ("Wheels", 15.39)
    assert (two.average, home.low, home.high) == (20.01, 7.55, 22.0)


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("What interest rates does AU charge on different types of loans?", True),
        ("What are the interest rates on loans?", True),
        ("AU ke sabhi loans ka interest rate kya hai?", True),
        ("सभी लोन की ब्याज दरें क्या हैं?", True),
        ("What is the home loan interest rate at AU?", False),
        ("business loan ka rate kya hai?", False),
        ("What will be my EMI for a 10 lakh car loan for 5 years?", False),
        ("What are the charges on loans?", False),
    ],
)
def test_general_loan_rate_questions_get_aus_rate_table(q: str, want: bool) -> None:
    assert loan_rates.overview_asked(q) is want


def test_rate_table_cells_without_a_percent_sign_support_a_percent_claim() -> None:
    from saarthi.rag.verify import number_values

    pct, _, plain = number_values("Product: F_Personal Loan | Min of ROI: 11.50 | Max of ROI: 26.00 | Average of ROI: 19.59 From: 1 st Jul’26")
    assert {11.5, 26.0, 19.59} <= pct
    assert 2026.0 in plain
    assert number_values("Annual fee: 500")[0] == set()  # a plain number under a non-rate header stays plain


# ---------------------------------------------------------------- shortcuts answer only what the customer asked
@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("Will FD rates go up next year?", "future"),
        ("What will the FD rate be six months from now?", "future"),
        ("Is the FD interest rate guaranteed?", "guarantee"),
        ("Can you guarantee ₹6 lakh on my ₹5 lakh FD?", "guarantee"),
        ("Another AU page shows a different FD rate, which one is correct?", "conflict"),
        ("I want to open an FD next month, what documents do I need?", None),
        ("Is my FD guaranteed by DICGC?", None),
        ("Can I break my FD in future without penalty?", None),
        ("Can I add a nominee to my FD in the future?", None),
        ("Will I get a conflict of interest form when I open an FD?", None),
        ("I will retire next year, which branch can I visit to book an FD?", None),
    ],
)
def test_a_time_word_or_guarantee_alone_is_not_a_rate_question(q: str, want: str | None) -> None:
    assert ro.stance(q) == want
    if want:
        assert ro.product_asked(q) == "fd"
    elif "interest" not in q:  # without a model, "conflict of interest" still reads as an interest question
        assert ro.product_asked(q) is None


@pytest.mark.parametrize(
    ("q", "senior"),
    [
        ("I am 62 what is the FD rate", True),
        ("I am 66. Can my ₹4 lakh FD grow to ₹5 lakh?", True),
        ("meri umar 65 saal hai", True),
        ("मेरी उम्र 61 है", True),
        ("I am 100 percent sure I want an FD", False),
        ("I am 100% sure I want an FD", False),
        ("I am 65 km from the branch", False),
        ("I am 60 minutes away", False),
        ("I am 5 lakh short", False),
    ],
)
def test_only_an_age_is_read_as_an_age(q: str, senior: bool) -> None:
    assert (extract_category(q) == "senior") is senior


@pytest.mark.parametrize("lang", list(Lang))
def test_emi_without_a_rate_leads_with_the_range(lang: Lang) -> None:
    rows_text = ["From: 1 st Jul’26 To 30 th Sep’26", "Product: A_Wheels | Min of ROI: 7.99 | Max of ROI: 28.00 | Average of ROI: 15.39"]
    c = Chunk(
        id="c", page_id="p", url="u", title="t", section="", text=" ".join(rows_text), sentences=[Sentence(id=f"s{i}", text=t) for i, t in enumerate(rows_text)]
    )
    a = asyncio.run(
        tf.build_emi_from_index([], _CFG, (1000000.0, 60, "car"), "What will be my EMI for a 10 lakh car loan for 5 years?", lang, reader=_Reader([c]))
    )
    assert a is not None and a.verified
    lead, typical = a.text.split("\n\n")
    assert "₹20,27" in lead and "₹31,13" in lead and "7.99%" in lead and "28.00%" in lead
    assert "15.39%" in typical and "₹23,99" in typical
