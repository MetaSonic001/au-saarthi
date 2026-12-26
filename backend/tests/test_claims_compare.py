"""Comparison questions are searched per product; wording claims must match the sentence they cite."""

from __future__ import annotations

from typing import Any

from saarthi.rag.claims import check_claims, product_names, subject
from saarthi.rag.compare import facets
from saarthi.rag.verify import verify_answer

ROYALE = "https://www.au.bank.in/premium-banking/savings-account/au-royale"
DIGITAL = "https://www.au.bank.in/personal-banking/savings-account/digital-savings-account"
SRC = {
    "S1": "AU Royale Savings Account offers a VISA Signature debit card and priority banking.",
    "S2": "Demat account Zero annual maintenance charges 50% discount on locker rental",
    "S3": "A digital savings bank account is an instant account you can open with video KYC.",
}
CTX = {
    "S1": f"AU Royale Savings Account FAQs {ROYALE}",
    "S2": f"AU Royale Savings Account Things to know {ROYALE}",
    "S3": f"AU Digital Savings Account {DIGITAL}",
}
Q = "Compare AU Royale savings account and AU Digital savings account"


def _check(answer: str, card=None, q: str = Q, lang: str = "en") -> list[str]:  # type: ignore[no-untyped-def]
    return check_claims(answer, card=card, sources=SRC, context=CTX, neighbours={}, question=q, lang=lang)


def test_facets_split_comparisons_only() -> None:
    assert facets(Q) == ["AU Royale savings account", "AU Digital savings account"]
    assert facets("Royale vs Digital savings account") == ["Royale savings account", "Digital savings account"]
    assert facets("difference between FD and RD?") == ["fixed deposit FD", "recurring deposit RD"]
    assert facets("Compare AU Ivy, Royale and Digital savings accounts")[0] == "AU Ivy savings accounts"
    for q in ("senior citizen FD rate and RD rate", "What is AU Royale and how to open?", "FD rates"):
        assert facets(q) == []


def test_names_and_subjects() -> None:
    assert product_names("AU Royale Savings Account and AU Digital Savings Account") == {"royale", "digital"}
    assert subject(SRC["S2"]) == "demat account"
    assert subject(SRC["S1"]) == "savings account"


def test_correct_claims_pass() -> None:
    assert _check("AU Royale comes with a VISA Signature debit card [S1]. AU Digital opens instantly with video KYC [S3].") == []


def test_product_claim_citing_another_products_page_fails() -> None:
    probs = _check("AU Digital Savings Account gives priority banking [S1].")
    assert probs and "digital" in probs[0]


def test_claim_borrowed_from_a_demat_sentence_fails() -> None:
    card = {
        "type": "comparison",
        "columns": ["Feature", "AU Royale", "AU Digital"],
        "rows": [{"label": "Annual charges", "cells": [{"text": "Zero annual maintenance charges", "cite": "S2"}, {"text": "Instant opening", "cite": "S3"}]}],
    }
    probs = _check("Here is how they compare [S1].", card=card)
    assert len(probs) == 1 and "demat account" in probs[0]
    # Asked about the demat account itself: the same sentence is the right source.
    assert _check("AU Royale includes a demat account with zero annual maintenance charges [S2].", q="Does AU Royale come with a demat account?") == []


def test_invented_wording_fails_in_every_language() -> None:
    assert _check("AU Royale gives free airport lounge passes [S1].")
    # Hinglish / Hindi: the Latin-script terms (product and feature names) must come from the cited source
    assert _check("AU Royale ke saath free airport lounge access milta hai [S1].", lang="hinglish")
    assert _check("AU Royale ke saath VISA Signature debit card aur priority banking milti hai [S1].", lang="hinglish") == []
    assert _check("AU Royale में मुफ़्त airport lounge pass मिलता है [S1].", lang="hi")
    assert _check("AU Royale में VISA Signature debit card मिलता है [S1].", lang="hi") == []


def test_verifier_reports_claim_problems() -> None:
    res = verify_answer(
        "AU Digital Savings Account gives priority banking [S1].",
        extra_texts=[],
        sources=SRC,
        neighbours={},
        question=Q,
        trusted_link=lambda u: True,
        context=CTX,
    )
    assert not res.ok and any("never mentions" in p for p in res.problems)


FD_URL = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
REG = [
    ("7 Days to 1 Month 15 Days", "3.50%"),
    ("6 Months 1 Day to 12 Months", "6.35%"),
    ("18 months 1 days to 24 months", "7.00%"),
    ("30 Months 1 Day to 36 Months", "7.40%"),
    ("60 Months to 120 Months", "6.75%"),
]
SEN = [(t, f"{float(r[:-1]) + 0.5:.2f}%") for t, r in REG]


def _fd_chunks() -> list[Any]:
    from saarthi.domain import Chunk, Sentence

    def chunk(i: int, section: str, texts: list[str]) -> Chunk:
        return Chunk(
            id=f"c{i}",
            page_id="p",
            url=FD_URL,
            title="FD rates",
            section=section,
            text=" ".join(texts),
            sentences=[Sentence(id=f"c{i}:{j}", text=t) for j, t in enumerate(texts)],
            position=i,
        )

    top = "Fixed Deposit Interest Rate for amounts lesser than ₹3 Crores › "
    return [
        chunk(
            0,
            top + "1.a) Domestic Retail Fixed Deposit Interest Rates (for amounts less than INR 3 Crore)",
            [f"Tenures: {t} | Interest Rates (per annum): {r}" for t, r in REG],
        ),
        chunk(
            1,
            top + "1.b) Non-callable rates for Retail Fixed Deposits of INR >= 1 Crore 1 Thousand to < 3 Crores",
            [
                "Tenures: 30 Months 1 Day to 36 Months | Interest Rates (per annum): 7.50%",
                "Tenures: 60 Months to 120 Months | Interest Rates (per annum): 6.90%",
            ],
        ),
        chunk(
            2,
            top + "2. Senior Citizen Fixed Deposit Interest Rates (for amounts less than INR 3 Crore)*",
            [f"Tenures: {t} | Interest Rates (Per annum): {r}" for t, r in SEN],
        ),
        chunk(
            3,
            top + "Terms and Conditions",
            [
                "Only resident Indian individual Senior Citizen (of 60 years of age and above) are eligible for the Senior Citizen Interest rate specified.",
                "The applicable interest rates will be offered based on the date and time of receipt of the funds by the Bank.",
                "The interest rate applicable on premature closure of Fixed Deposits (all amounts) will be lower of:",
            ],
        ),
    ]


class _Reader:
    async def chunks(self, url: str) -> list[Any]:
        return _fd_chunks()


def test_broad_rate_questions_are_detected_and_narrow_ones_are_not() -> None:
    from saarthi.rag.rate_overview import product_asked

    assert product_asked("What are the FD interest rates?") == "fd"
    assert product_asked("senior citizen fd rates") == "fd"
    assert product_asked("RD interest rate kitna hai") == "rd"
    for q in ["FD rate for 2 years", "FD vs RD rates", "non-callable FD rates", "FD premature closure rate", "How to open an FD", "FD rate for ₹5 lakh"]:
        assert product_asked(q) is None, q


def test_rate_overview_is_complete_grounded_and_separates_tables() -> None:
    import asyncio

    from saarthi.domain import Lang
    from saarthi.ops.config_store import default_config
    from saarthi.rag.rate_overview import build

    cfg = default_config()
    a = asyncio.run(build(_Reader(), cfg, "fd", Lang.EN))  # type: ignore[arg-type]
    assert a is not None and a.verified
    first = a.text.split("\n")[0]
    # highest and lowest, regular and senior, scoped to the retail table; never the non-callable 7.50% row
    assert "**7.40%**" in first and "**7.90%** for senior citizens" in first and "30 months 1 day to 36 months" in first
    assert "**3.50%**" in first and "**4.00%**" in first and "under ₹3 crore" in first
    assert "7.50%" not in a.text.split("Monthly")[0]
    table = next(c for c in a.cards if c.type == "comparison")
    # the complete published table: every retail band in order, the senior rate beside it, the highest row marked
    labels = [r["label"] for r in table.data["rows"]]
    assert len(labels) == 5 and labels[0].lower().startswith("7 days")
    hl = [r for r in table.data["rows"] if r.get("highlight")]
    assert len(hl) == 1 and "30 months 1 day to 36 months" in hl[0]["label"].lower()
    assert [c["text"] for c in hl[0]["cells"]] == ["7.40%", "7.90%"]
    assert table.data["first_column"] == "Tenure"
    assert all(c["cite"] for r in table.data["rows"] for c in r["cells"])
    # every [n] in the text and every cell cite points at a real quoted row; terms are cited too
    import re

    ns = {int(n) for n in re.findall(r"\[(\d+)\]", a.text)}
    assert ns <= {c.n for c in a.citations} and "\n" not in a.text  # lead only; details in the cards
    good = next(c for c in a.cards if c.type == "checklist")
    # the page's own terms, the real tenure range and its other tables by name: all cited, collapsed by default
    assert all(i["cite"] for i in good.data["items"]) and good.data["collapsed"]
    assert any("Non-callable" in i["text"] for i in good.data["items"])
    assert any("7 days to 10 years" in i["text"] for i in good.data["items"])
    assert [c.type for c in a.cards] == ["comparison", "checklist", "fd_calculator"]
    # the calculator carries the whole table (regular and senior) so the browser can look up any tenure
    calc0 = a.cards[2].data
    assert len(calc0["table"]) == 5 and len(calc0["table_senior"]) == 5
    quotes = {c.n: c.quote for c in a.citations}
    for r in table.data["rows"]:
        for c in r["cells"]:
            assert c["text"] in quotes[c["cite"]]
    calc = next(c for c in a.cards if c.type == "fd_calculator")
    assert calc.data["rate"] == 7.4 and calc.data["years"] == 3
    hi = asyncio.run(build(_Reader(), cfg, "fd", Lang.HI))  # type: ignore[arg-type]
    assert hi is not None and "सबसे ऊँची" in hi.text
    # a senior question leads with the senior rate
    sen = asyncio.run(build(_Reader(), cfg, "fd", Lang.EN, "senior"))  # type: ignore[arg-type]
    assert sen is not None and sen.text.startswith("AU's highest FD rate for senior citizens") and "**7.90%**" in sen.text.split(".")[0] + sen.text


def test_calculation_questions_use_the_row_for_that_tenure() -> None:
    import asyncio

    from saarthi.domain import Lang
    from saarthi.ops.config_store import default_config
    from saarthi.rag.rate_overview import calc_asked, calculate, inr

    assert calc_asked("how much amount will i get if i invest 1500rs for 4 months tenure as fd") == ("fd", 1500.0, 4.0)
    assert calc_asked("5 lakh 2 saal ke liye FD mein kitna milega") == ("fd", 500000.0, 24.0)
    assert calc_asked("What are the FD rates?") is None
    assert calc_asked("How much will I get on a non-callable FD of 2 crore for 3 years") is None
    assert inr(577269.77) == "₹5,77,270" and inr(1526.25) == "₹1,526"
    cfg = default_config()
    a = asyncio.run(calculate(_Reader(), cfg, ("fd", 500000.0, 24.0), Lang.EN, None))  # type: ignore[arg-type]
    assert a is not None and "**7.00%**" in a.text and "18 months 1 day to 24 months" in a.text
    sen = asyncio.run(calculate(_Reader(), cfg, ("fd", 500000.0, 24.0), Lang.EN, "senior"))  # type: ignore[arg-type]
    assert sen is not None and "**7.50%**" in sen.text
    # no row covers 200 months: nothing is guessed, the model path answers
    assert asyncio.run(calculate(_Reader(), cfg, ("fd", 500000.0, 200.0), Lang.EN, None)) is None  # type: ignore[arg-type]


def test_card_cells_count_as_citations_and_are_checked() -> None:
    from saarthi.rag.engine import _card_fully_cited, _card_text

    card = {
        "type": "comparison",
        "columns": ["Feature", "AU Royale", "AU Digital"],
        "rows": [{"label": "Opening", "cells": [{"text": "VISA Signature debit card", "cite": "S1"}, {"text": "Opens with video KYC", "cite": "S3"}]}],
    }
    assert _card_fully_cited(card)
    ok = verify_answer(
        "Here is how they compare, from AU's pages:",
        extra_texts=[_card_text(card)],
        sources=SRC,
        neighbours={},
        question=Q,
        trusted_link=lambda u: True,
        context=CTX,
        card=card,
    )
    assert ok.ok, ok.problems
    card["rows"][0]["cells"][1] = {"text": "Free airport lounge passes", "cite": "S1"}  # Digital claim citing a Royale sentence
    bad = verify_answer(
        "Here is how they compare, from AU's pages:",
        extra_texts=[_card_text(card)],
        sources=SRC,
        neighbours={},
        question=Q,
        trusted_link=lambda u: True,
        context=CTX,
        card=card,
    )
    assert not bad.ok


def test_round_tenures_are_answered_from_the_table_row() -> None:
    import asyncio

    from saarthi.domain import Lang
    from saarthi.ops.config_store import default_config
    from saarthi.rag.rate_overview import at_tenure, tenure_rate_asked

    assert tenure_rate_asked("FD rate for 1 year") == ("fd", 12.0)
    assert tenure_rate_asked("2 saal ki RD rate kya hai") == ("rd", 24.0)
    for q in ["non-callable FD rate for 3 years", "FD vs RD rate for 2 years", "What are the FD rates?", "FD rate for ₹5 lakh for 2 years"]:
        assert tenure_rate_asked(q) is None, q
    cfg = default_config()
    a = asyncio.run(at_tenure(_Reader(), cfg, ("fd", 12.0), Lang.EN, None))  # type: ignore[arg-type]
    # 12 months is the end of the "6 Months 1 Day to 12 Months" band, not the start of the next one
    assert a is not None and "**6.35%**" in a.text and "**6.85%** for senior citizens" in a.text
    r = asyncio.run(at_tenure(_Reader(), cfg, ("fd", 24.0), Lang.EN, "regular"))  # type: ignore[arg-type]
    assert r is not None and "**7.00%**" in r.text and "senior" not in r.text


def test_deposit_based_products_never_get_the_deposit_rate_table():
    from saarthi.rag import rate_overview as ro

    for q in [
        "FD ke against overdraft kitna milta hai",
        "What interest is charged on an oevrdraft aggainst FD?",
        "What is the FD sweep-in rate?",
        "FD के बदले ओवरड्राफ्ट की ब्याज दर",
    ]:
        assert ro.product_asked(q) is None and ro.tenure_rate_asked(q) is None and ro.calc_asked(q) is None, q
    assert ro.product_asked("What are the FD interest rates?") == "fd"


def test_fixed_tenure_variant_needs_a_deposit_question():
    import asyncio

    from saarthi.domain import Lang
    from saarthi.rag import rate_overview as ro

    # no FD in the question: never touches the rate tables (reader would raise if it were used)
    assert asyncio.run(ro.fixed_tenure_variant(None, {}, "How is interest on a kids savings account taxed?", "", Lang.EN, None)) is None  # type: ignore[arg-type]


def test_prompts_are_defined_once_with_the_current_rate_rule() -> None:
    """A duplicated prompt block once left the old 'never list a table' rule live while the new one sat in dead code."""
    import inspect

    from saarthi.rag import prompts

    src = inspect.getsource(prompts)
    assert src.count("\nANSWER_SYSTEM = ") == 1 and src.count("\nUNDERSTAND_SYSTEM = ") == 1
    assert "Never mix tables" in prompts.ANSWER_SYSTEM and "never list a whole table" not in prompts.ANSWER_SYSTEM


def test_tenure_rate_question_is_read_from_the_question_when_the_rewrite_drifts() -> None:
    from saarthi.rag import rate_overview as ro

    drift = "fixed deposit or savings account for a minor under 18 opened and operated by parent or guardian"
    assert ro.tenure_rate_asked("10 saal ke liye RD ka rate kitna hai", drift) == ("rd", 120.0)
    assert ro.tenure_rate_asked("10 saal ke liye FD ka interest rate kitna hai", drift) == ("fd", 120.0)
    assert ro.tenure_rate_asked("rate for 2 years", "fixed deposit interest rate for 2 years") == ("fd", 24.0)
    assert ro.tenure_rate_asked("main 16 saal ka hoon FD kholni hai", "") is None


def test_tenure_comparison_for_an_amount_uses_each_rows_own_rate() -> None:
    import asyncio

    from saarthi.domain import Lang
    from saarthi.ops.config_store import default_config
    from saarthi.rag.rate_overview import compare, compare_asked

    assert compare_asked("Which FD tenure gives me the best returns for ₹1 lakh?") == ("fd", 100000.0)
    assert compare_asked("1 lakh ki FD par sabse zyada kitna milega") == ("fd", 100000.0)
    assert compare_asked("best FD for 1 lakh for 2 years") is None  # a tenure: the calculation path answers
    assert compare_asked("what is the best FD rate") is None  # no amount: the overview answers
    cfg = default_config()
    a = asyncio.run(compare(_Reader(), cfg, ("fd", 100000.0), Lang.EN, None))  # type: ignore[arg-type]
    assert a is not None and a.verified and "₹1,00,000" in a.text
    cmp_card = next(c for c in a.cards if c.type == "comparison")
    by_label = {r["label"]: r["cells"][0]["text"] for r in cmp_card.data["rows"]}
    assert by_label["2 years"] == "7.00%"  # 18 months 1 day to 24 months, not the highest band
    assert any(c.type == "fd_calculator" and c.data["amount"] == 100000 for c in a.cards)
    assert all(r["cells"][0]["cite"] for r in cmp_card.data["rows"])


def test_plain_hinglish_advice_is_not_thrown_away() -> None:
    """A sentence of everyday Hindi in Roman letters shares no words with AU's English pages. It must not be rejected for that."""
    assert _check("AU Royale aapki beti ki padhai ke liye har mahine bachat karne ka seedha tareeka hai [S1].", lang="hinglish") == []
