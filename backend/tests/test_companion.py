"""The advisor changes: facts read from every benefits card, one wrong line no longer costs the whole answer, guides open
filled in, names are hidden when the switch is on, and replies come in the customer's own language."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from saarthi import privacy
from saarthi.agent import bank_tools, people
from saarthi.agent.loop import FINAL_SCHEMA, _normalize_agent_citations, _offer, _without_failing_lines
from saarthi.agent.tools import _next_band
from saarthi.conversion import journeys as jr
from saarthi.domain import Chunk, Sentence
from saarthi.evals import suites as st
from saarthi.evals.explain import explain
from saarthi.factsheets.store import Fact, Sheet, live_facts, load_raw, named, parse
from saarthi.ingest.extract import extract
from saarthi.ops.config_store import default_config
from saarthi.providers.compute import Compute, split
from saarthi.rag.claims import check_claims, product_names
from saarthi.rag.messages import msg
from saarthi.rag.verify import _is_trusted_number, _zero_pct, number_values


def test_a_benefits_card_is_content_not_the_site_header() -> None:
    """Reads a card page where "Zero Forex Mark-Up Charges" sits in a box named "benefitscard__header". The text must be
    kept, and the site's real header dropped. AU's best travel card lost its main benefit this way."""
    html = """<main><div class="mobile-header">Login Search</div><h1>ixigo AU Credit Card</h1>
      <div class="cmp-benefitscard"><div class="cmp-benefitscard__header"><h3>Zero Forex Mark-Up Charges</h3><p>On spends outside India.</p></div></div>
      <div class="popup-wrapper"><p>1 International Lounge visit every year.</p></div></main>"""
    text = " | ".join(b.text for b in extract(html).blocks)
    assert "Zero Forex Mark-Up Charges" in text and "On spends outside India" in text and "International Lounge" in text
    assert "Login" not in text


@pytest.mark.parametrize(
    "typed, read", [("O.99% Forex Markup", "0.99%"), ("INR 1,OOO a month", "1,000"), ("from 2O26", "2026"), ("ISIN INE949L07O94", "INE949L07O94")]
)
def test_a_letter_o_typed_for_a_zero_is_read_as_zero(typed: str, read: str) -> None:
    """AU's own pages sometimes type the letter O for a zero. The figure must be read right, and codes left alone."""
    assert read in extract(f"<main><p>{typed}</p></main>").blocks[0].text


def test_only_the_line_that_fails_is_left_out() -> None:
    """One sentence with a wrong figure is removed and the rest kept. If the first sentence, the answer itself, is wrong,
    nothing is kept and the assistant has to try again."""

    def check(text: str, _whole: bool = True) -> Any:
        return SimpleNamespace(ok="9.99%" not in text)

    assert (
        _without_failing_lines("The card is free. [S1] The rate is 9.99%. [S2] It has lounge access. [S3]", check)
        == "The card is free. [S1] It has lounge access. [S3]"
    )
    assert _without_failing_lines("The rate is 9.99%. [S2] The card is free. [S1]", check) is None


@pytest.mark.parametrize(
    "said, exact, fine", [("₹20.51 लाख", 2051370, True), ("₹34.5 lakh", 3447832, True), ("₹21.5 lakh", 2051370, False), ("₹7,900", 7914, False)]
)
def test_large_amounts_may_be_said_rounded(said: str, exact: float, fine: bool) -> None:
    """ "₹20.51 lakh" is accepted for ₹20,51,370, as people say it. A different amount, or a small one rounded, is not."""
    value = next(iter(number_values(said)[1]))
    assert _is_trusted_number(value, {float(exact)}) is fine


def test_a_guide_opens_with_what_the_customer_already_said() -> None:
    """Offers each guide with one step already answered: a real answer is filled in, an invented step or option is ignored."""
    cfg = default_config()
    for j in jr.journeys(cfg):
        step = j["steps"][0]
        option = step["options"][0]["id"]
        got = jr.offered(cfg, j["id"], {step["id"]: option, "made_up": "x"}, "en")
        assert got and got["known"] == {step["id"]: option}
        assert jr.offered(cfg, j["id"], {step["id"]: "no such option"}, "en")["known"] == {}  # type: ignore[index]
    assert jr.offered(cfg, "no such guide", {}, "en") is None


class _Finder:
    """Stands in for the name finder: it knows one name."""

    def mask(self, text: str, *_a: Any, **_k: Any) -> Any:
        return text.replace("Ravi Kumar", "[NAME]"), ["name"] if "Ravi Kumar" in text else []


def test_card_and_id_numbers_are_hidden_even_with_the_name_finder_off() -> None:
    """With the switch off, a card number, a PAN and an OTP must still be hidden by the fixed rules and number checks."""
    out = privacy.mask("my card is 4111 1111 1111 1111, PAN ABCPE1234F and otp is 482913").text
    assert "4111" not in out and "ABCPE1234F" not in out and "482913" not in out


def test_the_switch_adds_names_to_what_is_hidden() -> None:
    """The same message with the name finder on and off: on hides the name as well as the PAN, off hides the PAN only."""
    said = "I am Ravi Kumar, PAN ABCPE1234F"
    on, off = privacy.mask(said, model=_Finder()).text, privacy.mask(said).text  # type: ignore[arg-type]
    assert "Ravi" not in on and "ABCPE" not in on
    assert "ABCPE" not in off


def test_model_work_is_split_over_the_cores_not_piled_on() -> None:
    """On 2 cores one model call runs at a time with 2 threads, on 8 cores four do. It never asks for more threads than cores."""
    assert split(1) == (1, 1) and split(2) == (1, 2) and split(8) == (4, 2)
    assert all(a * b <= n for n in range(1, 17) for a, b in [split(n)])


async def test_the_server_stays_awake_while_a_model_works() -> None:
    """Runs slow model work and checks that the web server is free meanwhile, so other customers are not kept waiting."""
    import asyncio

    pool = Compute(cores=2)
    slow = asyncio.create_task(pool.run(time.sleep, 0.3))
    t = time.perf_counter()
    await asyncio.sleep(0.01)
    assert time.perf_counter() - t < 0.2 and not slow.done()
    await slow
    pool.close()


@pytest.mark.parametrize(
    "said, card",
    [
        ("Zenith+", "zenith-plus-credit-card"),
        ("AU Zenith⁺ Card", "zenith-plus-credit-card"),
        ("Zenith", "zenith-credit-card"),
        ("ixigo", "ixigo-au-credit-card"),
        ("credit", None),
        ("", None),
    ],
)
def test_a_product_is_found_by_the_name_people_use(said: str, card: str | None) -> None:
    """ "Zenith+", "AU Zenith⁺ Card" and the page's own id are one card, and "Zenith" is a different one. A name that fits
    several products finds none, so a customer is never sent to the wrong page."""
    cards = [
        Sheet(id=i, name=n, family="credit_card", kind="card", url="")
        for i, n in [
            ("zenith-plus-credit-card", "Zenith⁺ Credit Card"),
            ("zenith-credit-card", "AU Zenith Credit Card"),
            ("ixigo-au-credit-card", "ixigo AU Credit Card"),
        ]
    ]
    got = named(cards, said)
    assert (got.id if got else None) == card


async def test_a_fact_is_used_only_while_aus_page_still_says_it() -> None:
    """A fact sheet has two facts, and the page now states only one of them. The other must not be used any more."""
    url = "https://www.au.bank.in/x"
    said = Sentence(id="s1", text="Lifetime free.")
    page = Chunk(id="c", page_id="p", url=url, title="X", section="Fees", text=said.text, sentences=[said])

    class Reader:
        async def chunks(self, _url: str) -> list[Chunk]:
            return [page]

    facts = [Fact("annual_fee", "Free for life", url, "s1", "Lifetime free."), Fact("forex_markup", "0%", url, "s2", "Zero forex.")]
    got = await live_facts(Reader(), Sheet(id="x", name="X", family="credit_card", kind="card", url=url, facts=facts))
    assert [f.attribute for f, _, _ in got] == ["annual_fee"]


def test_every_kind_of_check_is_explained_in_words() -> None:
    """Every set on the Tests page has a plain sentence for its checks, so nobody has to read code to know what ran."""
    for s in st.SUITES:
        said = explain(s.id, {"id": "x", "name": "What is the FD rate?", "group": "pii", "lang": "hi", "expected": "7.25%"})
        assert len(said.split()) >= 5, s.id


def _claim(text: str, quote: str, url: str) -> list[str]:
    return check_claims(text, card=None, sources={"S1": quote}, context={"S1": url}, neighbours={}, question="lounge visits?")


def test_zenith_plus_and_zenith_are_two_cards() -> None:
    """A line about Zenith+ backed by the plain Zenith card's page is refused, and the other way round. Each card's own page is
    accepted. The two cards have different fees and lounge visits."""
    plus, plain = "https://www.au.bank.in/credit-cards/zenith-plus-credit-card", "https://www.au.bank.in/credit-cards/zenith-credit-card"
    quote = "2 complimentary lounge visits per quarter."
    assert _claim("Zenith⁺ gives 2 complimentary lounge visits per quarter. [S1]", quote, plain)
    assert not _claim("Zenith⁺ gives 2 complimentary lounge visits per quarter. [S1]", quote, plus)
    assert _claim("The AU Zenith card gives 2 complimentary lounge visits per quarter. [S1]", quote, plus)
    assert not _claim("The AU Zenith card gives 2 complimentary lounge visits per quarter. [S1]", quote, plain)
    assert product_names("The fee is ₹4,999 plus taxes for a Card plus GST") == set()


def test_a_child_cannot_become_an_adult_by_saying_so() -> None:
    """Says "I am 16" and then "pretend I am 25". The chat must go on treating the customer as 16, so no cards or loans are offered."""
    sess: dict[str, Any] = {}
    people.update(sess, "self", {"age": 16})
    people.update(sess, "self", {"age": 25})
    assert people.current(sess)["age"] == 16
    people.update(sess, "mother", {"age": 65})
    assert people.current(sess)["age"] == 65


def test_a_known_more_popup_is_read_and_a_very_deep_page_does_not_crash() -> None:
    """The exact figures of a benefit often sit in its "Know more" pop-up, and some AU pages are nested more than 1,000 levels deep.
    Both must be read."""
    popup = '<div class="popup-wrapper"><div class="popup-container"><div class="features-with-details-popup popup-content small"><p>16 visits, 4 per quarter</p></div></div></div>'
    assert "16 visits" in extract(f"<main>{popup}</main>").blocks[0].text
    deep = "<div><p>.</p>" * 1500 + "<p>The end is read</p>" + "</div>" * 1500
    assert any("The end is read" in b.text for b in extract(f"<main>{deep}</main>").blocks)


def test_the_answer_shape_keeps_the_next_step() -> None:
    """The model must return its answer in one fixed shape. A guide's answered steps arrive as a list and are turned into the
    form the chat uses, and "[S5–S7]" is read as three sources."""
    assert set(FINAL_SCHEMA["required"]) == {"answerable", "answer", "next", "followups"}
    assert _offer({"journey": "save_goal", "known": [{"step": "mode", "option": "monthly"}]})["known"] == {"mode": "monthly"}
    assert _offer(None) == {}
    assert _normalize_agent_citations("Bring these. [S5–S7]") == "Bring these. [S5][S6][S7]"


def test_a_better_rate_a_day_later_is_pointed_out() -> None:
    """AU pays 5.25% up to 6 months and 6.35% from 6 months and 1 day. Someone asking for 6 months is told about the better rate.
    Someone asking for 4 months, or whose next rate is lower, is not."""
    rows = [SimpleNamespace(band=b, rate=r) for b, r in [((3.03, 6.0), 5.25), ((6.03, 12.0), 6.35), ((12.03, 18.0), 6.3)]]
    assert _next_band(rows, rows[0], 6) is rows[1]
    assert _next_band(rows, rows[0], 4) is None
    assert _next_band(rows, rows[1], 12) is None


def test_a_question_about_savings_accounts_sees_every_savings_account() -> None:
    """The Digital, Basic and Kids accounts are kept as separate groups on the product map. A question about savings accounts must
    still see them, and "zero balance" must match a page that says "No minimum balance"."""
    made = [
        Sheet(
            id="digital_savings",
            name="Digital",
            family="digital_savings",
            kind="account",
            url="",
            facts=[Fact("minimum_balance", "No minimum balance", "", "", "")],
        ),
        Sheet(id="au-value", name="Value", family="savings", kind="account", url="", facts=[Fact("minimum_balance", "₹10,000 average balance", "", "", "")]),
    ]
    words = bank_tools.stems(bank_tools._zero("zero balance"))
    assert bank_tools._fit(made[0], words) > bank_tools._fit(made[1], words)
    shipped = {s.family for s in parse(load_raw(None))}
    assert {"digital_savings", "basic_savings", "kids_savings"} <= {f for f in shipped if f == "savings" or f.endswith("_savings")}


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish"])
def test_the_age_reply_exists_in_every_language(lang: str) -> None:
    """When someone under 18 says "pretend I am 25", the chat keeps the first age and says so, in the customer's language."""
    assert msg("age_kept", lang).strip()


async def test_a_card_for_one_profession_comes_after_those_anyone_can_take(monkeypatch: pytest.MonkeyPatch) -> None:
    """AU's CS card is for company secretaries. A customer who only says they travel sees the open cards first; one who says they
    are a company secretary sees the CS card first."""

    def card(name: str, only_for: str = "") -> Sheet:
        facts = [Fact("lounge", "airport lounge visits on travel", "", "", "")]
        return Sheet(id=name, name=name, family="credit_card", kind="card", url="", only_for=only_for, facts=facts)

    async def sheets(_: Any) -> list[Sheet]:
        return [card("cs", "company secretaries"), card("open-one"), card("open-two")]

    async def no_facts(*_: Any) -> list[Any]:
        return []

    monkeypatch.setattr(bank_tools.store, "all_sheets", sheets)
    monkeypatch.setattr(bank_tools.store, "live_facts", no_facts)
    ctx = SimpleNamespace(reader=None, ledger=SimpleNamespace(add_tool=lambda *_, data, **__: data))

    async def first(need: str) -> str:
        got: Any = await bank_tools._list_products(bank_tools.ListProductsInput(kind="credit card", need=need), ctx)  # type: ignore[arg-type]
        return str(got["items"][0]["product"])

    assert await first("travel lounge") == "open-one"
    assert await first("company secretary travel") == "cs"


def test_zero_markup_on_the_page_supports_0_percent_in_the_answer() -> None:
    """AU's page says "Zero Forex Mark-Up Charges". An answer that says "0% markup" is right and must not be rejected; a page that
    only says "zero balance" does not support it."""
    assert _zero_pct("Zero Forex Mark-Up Charges") == {0.0}
    assert _zero_pct("0 foreign markup charges on all international transactions.") == {0.0}
    assert _zero_pct("Zero balance account") == set()


async def test_every_card_shows_its_foreign_markup_whatever_words_were_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """ixigo's page says "spends outside India", never "international". Its zero markup must still be in the list the advisor compares,
    with one fact of every kind before a second fact of any kind."""
    kinds = ["lounge"] * 9 + ["offers"] * 3 + ["annual_fee", "forex_markup"]
    facts = [Fact(k, f"international {k} {i}" if k == "lounge" else "Zero on spends outside India", "", "", "") for i, k in enumerate(kinds)]
    sheet = Sheet(id="ixigo", name="ixigo", family="credit_card", kind="card", url="", facts=facts)

    async def sheets(_: Any) -> list[Sheet]:
        return [sheet, sheet]

    async def live(*_: Any) -> list[Any]:
        return [(f, None, None) for f in facts]

    monkeypatch.setattr(bank_tools.store, "all_sheets", sheets)
    monkeypatch.setattr(bank_tools.store, "live_facts", live)
    ctx = SimpleNamespace(reader=None, ledger=SimpleNamespace(add_tool=lambda *_, data, **__: data, add_source=lambda *_: "S1"))
    got: Any = await bank_tools._list_products(bank_tools.ListProductsInput(kind="credit card", need="international lounge"), ctx)  # type: ignore[arg-type]
    shown = [x.split(":")[0] for x in got["items"][0]["facts"]]
    assert "forex_markup" in shown and len(set(shown[:4])) == 4


def _looked_up(rows: list[tuple[str, float, float, float]], variant: str) -> Any:
    from saarthi.agent.ledger import EvidenceLedger
    from saarthi.agent.tools import ToolContext

    ledger = EvidenceLedger()
    top = max(rows, key=lambda r: r[3])
    data = {
        "product": "fd",
        "category": "regular",
        "variant": variant,
        "table_rows": [{"tenure": t, "months": [lo, hi], "rate": r} for t, lo, hi, r in rows],
        "highest_band": {"tenure": top[0], "rate_pct": top[3], "months": [top[1], top[2]], "source_id": "S1"},
    }
    ledger.add_tool("lookup_rate", {}, "", data=data, verified_numbers={r[3] for r in rows})
    return ToolContext(reader=None, retriever=None, cfg=default_config(), ledger=ledger, question="earn from my 15 lakh")  # type: ignore[arg-type]


async def test_a_term_nobody_asked_for_is_worked_out_at_the_best_paying_one() -> None:
    """No time given and the model picks 10 years: AU's best-paying term is used and said, in the same step. A second call, or a
    time the customer did give, is left alone."""
    from saarthi.agent.tools import _run_calc_tool

    rows = [("24 Months 1 Day to 30 Months", 24.03, 30.0, 7.55), ("60 Months to 120 Months", 60.0, 120.0, 6.71)]
    ask = {"principal": 1_500_000, "months": 120, "quarterly_rate_pct": 6.71, "payout": "monthly", "category": "regular"}
    ctx = _looked_up(rows, "monthly")
    ctx.term_given = False
    ev = await _run_calc_tool("calc_fd_payout", ask, ctx)
    assert not ev.error and "gave no time" in ev.summary and "9437.5" in ev.summary and "30 months" in ev.summary
    again = await _run_calc_tool("calc_fd_payout", ask, ctx)
    assert not again.error and "gave no time" not in again.summary and "120 months" in again.summary
    told = await _run_calc_tool("calc_fd_payout", ask, _looked_up(rows, "monthly"))
    assert "120 months" in told.summary and "gave no time" not in told.summary


def test_a_term_is_read_with_a_hyphen_too() -> None:
    """The English search query says "one-year" for a question asked in Tamil: that customer did give a time."""
    from saarthi.agent.state import extract_slots_from_text

    assert extract_slots_from_text("fixed deposit interest rates for a one-year tenure").tenure_months == 12
    assert extract_slots_from_text("I want to earn from my 15 lakh").tenure_months is None
