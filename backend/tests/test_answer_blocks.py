"""Regression tests for selectively merged answer-quality framework pieces:
evidence.discover_tables, streamlined blocks.register/plan/cards (table + conditions only),
router._asks_beyond, tenure age exclusion, rate_overview instalment->RD + yes/no senior lead + full sorted table,
claims abbreviation-aware split, and lang.stem.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import yaml

from saarthi.domain import Chunk, Lang, Sentence
from saarthi.lang import content_terms, stem
from saarthi.ops.config_store import default_config
from saarthi.rag import blocks, evidence, rate_overview
from saarthi.rag.claims import _claims
from saarthi.rag.router import route
from saarthi.rag.tenure import asked_tenure

URL = "https://bank.example/rates"
SEC = "Rates › For Savings Accounts"
METHOD = "Interest Calculation Methodology: Interest is calculated on an incremental slab basis for balances below 100 Crores"
SLABS = [
    ("Less than INR 1 Lakh", "2.00%"),
    ("INR 1 Lakh to less than INR 5 Lakhs", "3.00%"),
    ("INR 5 Lakhs to less than INR 10 Crores", "5.00%"),
    ("INR 10 Crores & above", "4.00%*"),
]


def _chunk(i: int, texts: list[str], section: str = SEC, url: str = URL, title: str = "Savings rates") -> Chunk:
    return Chunk(
        id=f"c{i}",
        page_id="p",
        url=url,
        title=title,
        section=section,
        text=" ".join(texts),
        position=i,
        sentences=[Sentence(id=f"c{i}:{j}", text=t) for j, t in enumerate(texts)],
    )


def _slab_chunks() -> list[Chunk]:
    rows = [f"Balance Slab: {a} | Rate of Interest applicable (per annum): {r} | {METHOD}" for a, r in SLABS]
    return [
        _chunk(0, ["Applicable Interest Rates w.e.f. 1st Oct'2026", rows[0]]),
        _chunk(1, [rows[1], rows[2]]),
        _chunk(2, [rows[3], "*Flat rate applies on the entire balance for balances of 10 Crores and above."]),
    ]


def test_evidence_discover_tables_rebuilds_split_table() -> None:
    [t] = evidence.discover_tables(_slab_chunks())
    assert [r.cells[0] for r in t.rows] == [a for a, _ in SLABS]
    assert t.columns == ["Balance Slab", "Rate of Interest applicable (per annum)"]
    assert any("incremental" in m for m in t.moved_text)  # type: ignore[attr-defined]
    assert t.effective == "1 October 2026"
    assert any("Flat rate" in s.text for s, _ in t.notes)
    assert blocks.table_kind(t) == "amount_slabs"


def test_blocks_register_plan_and_cards_table_and_conditions() -> None:
    [t] = evidence.discover_tables(_slab_chunks())
    t.id = "T1"
    sid_map: dict[str, dict[str, Any]] = {}
    payload, sid_of = blocks.register([t], sid_map)
    assert len(payload) == 1 and payload[0]["kind"] == "amount_slabs"
    assert len(payload[0]["rows"]) == 4
    first_row_sid = payload[0]["rows"][0]["id"]
    note_sid = payload[0]["notes"][0]["id"]

    raw = [
        {"type": "table", "table": "T1", "highlight": [first_row_sid]},
        {"type": "conditions", "items": [{"text": f"Flat rate applies above 10 Crores [{note_sid}]", "cite": note_sid}]},
    ]
    p = blocks.plan(raw, [t], sid_of, sid_map)
    assert not p.problems
    assert [b["type"] for b in p.blocks] == ["table", "conditions"]
    assert p.verify_texts == [f"Flat rate applies above 10 Crores [{note_sid}]"]

    order = {s: i + 1 for i, s in enumerate(dict.fromkeys(p.sids))}
    built = blocks.cards(p, order, sid_of)
    assert [c.type for c in built] == ["table", "conditions"]
    tcard = built[0]
    assert len(tcard.data["rows"]) == 4
    assert tcard.data["rows"][0]["highlight"] is True
    assert all(isinstance(cell, dict) and "text" in cell for cell in tcard.data["rows"][0]["cells"])
    assert tcard.data["source"]["effective"] == "1 Oct 2026"
    assert tcard.data["source"]["cite"] is not None
    assert built[1].data["items"][0]["text"] == "Flat rate applies above 10 Crores"
    assert built[1].data["items"][0]["cite"] == order[note_sid]

    # Bad table id and condition without valid cite are reported as problems
    bad = blocks.plan(
        [{"type": "table", "table": "T9"}, {"type": "conditions", "items": [{"text": "Missing cite", "cite": "S999"}]}],
        [t],
        sid_of,
        sid_map,
    )
    assert len(bad.problems) == 2


def test_router_asks_beyond_journey_trigger() -> None:
    cfg = {"journeys": [{"id": "life_stage", "triggers": ["(i am|i'm) an? (nri|senior citizen)"]}]}
    assert route("I am a senior citizen", cfg).journey_only is True
    assert route("I am an NRI. What deposit options does the bank offer?", cfg).journey_only is False
    assert route("What if I am a senior citizen?", cfg).journey_only is False

    real_cfg = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))
    assert route("I am an NRI. What deposit options does AU offer?", real_cfg).journey_only is False


def test_tenure_age_exclusion_preserves_compound_parsing() -> None:
    assert asked_tenure("I am 62 years old and have ₹15 lakh") is None
    assert asked_tenure("aged 60 years") is None
    assert asked_tenure("age 62 years") is None
    assert asked_tenure("62 years of age") is None
    assert asked_tenure("62 saal ki umar") is None
    assert asked_tenure("62 वर्ष की उम्र") is None
    assert asked_tenure("FD rate kitna hai 2 saal ke liye?") == 24
    assert asked_tenure("I am 62 years old, FD rate for 1 year 6 months") == 18


def test_rate_overview_instalment_rd_and_yes_no_senior_lead() -> None:
    assert rate_overview.calc_asked("If I deposit ₹10,000 every month for 3 years, how much will I receive?") == ("rd", 10000.0, 36.0)
    assert rate_overview.calc_asked("I want monthly income from ₹15 lakh for 2 years, how much will I get?") is None
    assert rate_overview.calc_asked("How much will I get on ₹50,000 for 2 years?") is None
    assert rate_overview.calc_asked("How much interest will I earn on ₹8 lakh in savings for 1 year?") is None

    fd_url = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
    reg_rows = [
        "Applicable Interest Rates on Fixed Deposits less than INR 3 Crore w.e.f. 16th December, 2026",
        "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 3.50%",
        "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.50%",
        "Tenures: 12 Months 1 Day to 24 Months | Interest Rates (per annum): 7.40%",
    ]
    sen_rows = [
        "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 4.00%",
        "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 7.00%",
        "Tenures: 12 Months 1 Day to 24 Months | Interest Rates (per annum): 7.90%",
    ]

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return [
                _chunk(0, reg_rows, "FD › Regular", fd_url, "FD Rates"),
                _chunk(1, sen_rows, "FD › Senior Citizen", fd_url, "FD Rates"),
            ]

    cfg = default_config()
    ans = asyncio.run(
        rate_overview.build(_Reader(), cfg, "fd", Lang.EN, "senior", question="Do senior citizens get higher FD interest rates?")  # type: ignore[arg-type]
    )
    assert ans is not None
    assert ans.text.startswith("Yes: senior citizens get **0.50%** p.a. more than other customers")
    table = next(c for c in ans.cards if c.type == "comparison")
    assert table.data["first_column"] == "Tenure"
    assert len(table.data["rows"]) == 3
    hl = [r for r in table.data["rows"] if r.get("highlight")]
    assert len(hl) == 1 and "12 months 1 day to 24 months" in hl[0]["label"].lower()


def test_claims_abbreviation_split_and_lang_stem() -> None:
    assert len(_claims("Rates go from **2%** p.a. for lower balances to **5%** p.a. for higher balances [S1].", None)) == 1
    assert len(_claims("Min. balance is Rs. 2,000, e.g. for urban branches, approx. 5% No. 1 [S1].", None)) == 1
    assert stem("balances") == stem("balance")
    assert stem("charged") == stem("charges")
    assert content_terms("balances") == content_terms("balance")
    assert content_terms("charged") == content_terms("charges")


def test_calc_savings_interest_tool_uses_live_indexed_slabs() -> None:
    from saarthi.agent import EvidenceLedger, build_tool_guard, execute_agent_tool
    from saarthi.agent.tools import ToolContext

    sav_url = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"
    custom_slabs = [
        ("Less than INR 1 Lakh", "3.00%"),
        ("INR 1 Lakh to less than INR 10 Lakhs", "4.00%"),
        ("INR 10 Lakhs to less than INR 100 Crores", "6.00%"),
    ]
    rows = [f"Balance Slab: {a} | Rate of Interest applicable (per annum): {r} | {METHOD}" for a, r in custom_slabs]

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return [_chunk(0, rows, SEC, sav_url, "Savings Rates")] if url == sav_url else []

    ledger = EvidenceLedger()
    ctx = ToolContext(reader=_Reader(), retriever=object(), cfg=default_config(), ledger=ledger, question="Interest on 5 lakh savings")  # type: ignore[arg-type]
    ev = asyncio.run(execute_agent_tool("calc_savings_interest", {"balance": 500_000}, ctx, build_tool_guard()))
    assert ev.error is None
    assert ev.calc_result is not None
    # 1L * 3% + 4L * 4% = 3,000 + 16,000 = 19,000 (NOT default AU slabs 13,000!)
    assert ev.calc_result.summary["annual_interest"] == 19_000.0
    assert ev.source_ids


def test_claims_handles_space_before_cite_and_neutral_disclaimer() -> None:
    from saarthi.rag.claims import check_claims

    sources = {"S1": "AU Fixed Deposits offer cumulative and monthly payout options for tenures above 3 months."}
    probs = check_claims(
        "AU Fixed Deposits offer monthly payouts. [S1] This is an illustration only, not financial advice. [S1]",
        card=None,
        sources=sources,
        context={"S1": "Fixed Deposit Interest Rates"},
        neighbours={},
        question="What are my monthly income options?",
        lang="en",
    )
    assert probs == []


def test_rate_overview_rd_states_maturity_in_prose() -> None:
    rd_url = "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates"
    rd_rows = [
        "Tenures: 12 Months to 18 Months | Interest Rates (per annum): 6.35%",
        "Tenures: 31 Months to 36 Months | Interest Rates (per annum): 7.25%",
    ]

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return [_chunk(0, rd_rows, "RD › Regular", rd_url, "RD Rates")] if url == rd_url else []

    ans = asyncio.run(rate_overview.calculate(_Reader(), default_config(), ("rd", 10_000.0, 36.0), Lang.EN, None))  # type: ignore[arg-type]
    assert ans is not None
    assert "₹4,02,948" in ans.text
    assert "₹3,60,000" in ans.text
    assert "₹42,948" in ans.text
    rh = next(c for c in ans.cards if c.type == "rate_highlight")
    assert rh.data["value"] == "₹4,02,948" and rh.data["unit"] == "" and rh.data["other"] == "7.25% p.a."


def test_savings_overview_direct_balance_answers_and_dynamic_footnotes() -> None:
    from saarthi.rag import savings_overview as so

    sav_url = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"
    custom = [
        ("Less than INR 1 Lakh", "2.50%"),
        ("INR 1 Lakh to less than INR 3 Lakhs", "2.50%"),
        ("INR 3 Lakhs to less than INR 5 Lakhs", "2.75%"),
        ("INR 5 Lakhs to less than INR 10 Lakhs", "3.50%"),
        ("INR 10 Lakhs to less than INR 25 Crores", "6.50%"),
        ("INR 100 Crores to less than INR 750 Crores", "8.00%*"),
        ("INR 750 Crores & above", "4.50%^"),
    ]
    rows = [f"Balance Slab: {a} | Rate of Interest applicable (per annum): {r} | {METHOD}" for a, r in custom]

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return [_chunk(0, rows, SEC, sav_url, "Savings Rates")] if url == sav_url else []

    cfg = default_config()
    a12 = asyncio.run(
        so.build_savings_overview(_Reader(), cfg, "I have ₹12 lakh in my savings account. Will the entire amount earn 6.5%?", Lang.EN, balance=1_200_000.0)  # type: ignore[arg-type]
    )
    assert a12 is not None
    assert a12.text.startswith("**No**") and "₹43,500" in a12.text
    table_card = next(c for c in a12.cards if c.type == "table")
    notes_txt = " ".join(table_card.data["notes"])
    assert "8.00%" in notes_txt and "4.50%" in notes_txt and "up to 8%" in notes_txt

    a8 = asyncio.run(
        so.build_savings_overview(_Reader(), cfg, "I have ₹8 lakh in my savings account. What interest rate will I earn?", Lang.EN, balance=800_000.0)  # type: ignore[arg-type]
    )
    assert a8 is not None
    assert "₹23,500" in a8.text.split("\n\n")[0]


def test_m02_followup_persists_amount_without_flipping_to_senior() -> None:
    from saarthi.agent import BankingSlots, is_slot_followup, merge_slots
    from saarthi.agent.state import extract_slots_from_text
    from saarthi.rag.tenure import asked_category

    t1 = "I have ₹10 lakh. What FD options do I have?"
    t2 = "What about 18 months?"
    s1 = extract_slots_from_text(t1, "AU Bank FD options 10 lakh regular or senior citizen")
    assert s1.product == "fd" and s1.amount == 1_000_000.0 and s1.customer_category is None

    s2 = extract_slots_from_text(t2, "AU Bank FD interest rate 18 months senior citizen")
    # Guard matches engine.py: ignore search_query-injected "senior" when user turns never asked for senior.
    assert is_slot_followup(t2, s1, s2, None)
    merged = merge_slots(s1, s2)
    assert merged.amount == 1_000_000.0 and merged.tenure_months == 18.0
    assert asked_category(t2) is None and asked_category(t1) is None and BankingSlots().customer_category is None


def test_unslop_conciseness_and_sanitize_markdown() -> None:
    from saarthi.agent.loop import _sanitize_markdown
    from saarthi.rag import savings_overview as so
    from saarthi.rag import tool_fastpaths as tf

    assert _sanitize_markdown("### Summary\nHello **world\n``` ```") == "Hello world"
    assert _sanitize_markdown("### Key Point\nRate is **7.25%**") == "**Key Point**\nRate is **7.25%**"

    sav_url = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"
    fd_url = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
    sav_rows = [
        f"Balance Slab: {a} | Rate of Interest applicable (per annum): {r} | {METHOD}"
        for a, r in [
            ("Less than INR 1 Lakh", "2.50%"),
            ("INR 1 Lakh to less than INR 3 Lakhs", "2.50%"),
            ("INR 3 Lakhs to less than INR 5 Lakhs", "2.75%"),
            ("INR 5 Lakhs to less than INR 10 Lakhs", "3.50%"),
            ("INR 10 Lakhs to less than INR 25 Crores", "6.50%"),
            ("INR 100 Crores to less than INR 750 Crores", "7.00%*"),
            ("INR 750 Crores & above", "4.00%^"),
        ]
    ] + ["Interest is calculated daily and credited monthly."]
    fd_rows = [
        "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35% | Annualized Yield: 6.50%",
        "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.25% | Annualized Yield: 7.45%",
    ]

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            if url == sav_url:
                return [_chunk(0, sav_rows, SEC, sav_url, "Savings Rates")]
            if url == fd_url:
                return [_chunk(0, fd_rows, "Retail FD Rates less than INR 3 Crore", fd_url, "FD Rates")]
            return []

    cfg = default_config()
    s01 = asyncio.run(so.build_savings_overview(_Reader(), cfg, "What are savings account rates?", Lang.EN))  # type: ignore[arg-type]
    assert s01 is not None and len(s01.text) < 320
    assert s01.cards[0].type == "table" and s01.cards[1].type == "calc_result"

    s04 = asyncio.run(
        so.build_savings_overview(
            _Reader(), cfg, "I have ₹12 lakh in my savings account. Will the entire amount earn 6.5%?", Lang.EN, balance=1_200_000.0  # type: ignore[arg-type]
        )
    )
    assert s04 is not None and len(s04.text) < 320
    assert s04.cards[0].type == "calc_result" and s04.cards[1].type == "table"

    p02 = asyncio.run(
        tf.build_savings_vs_fd(
            _Reader(), cfg, (1_100_000.0, 12.0), "I have ₹11 lakh. Should I keep it in savings or put it in an FD for one year?", "savings vs fd", Lang.EN  # type: ignore[arg-type]
        )
    )
    assert p02 is not None and len(p02.text) < 520

    emi = asyncio.run(tf.build_emi(cfg, (1_000_000.0, 9.5, 60), "EMI for 10 lakh car loan at 9.5% for 5 years", Lang.EN))
    assert len(emi.text) < 260


# ---------------------------------------------------------------- monthly income and loan EMI tables (fast paths)

_FD_URL = "https://bank.example/fd-rates"
_FD_REG = [
    "Applicable Interest Rates on Fixed Deposits less than INR 3 Crore w.e.f. 16th December, 2026",
    "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 3.50%",
    "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.50%",
    "Tenures: 12 Months 1 Day to 24 Months | Interest Rates (per annum): 7.25%",
]
_FD_SEN = [
    "Tenures: 7 Days to 1 Month 15 Days | Interest Rates (per annum): 4.00%",
    "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 7.00%",
    "Tenures: 12 Months 1 Day to 24 Months | Interest Rates (per annum): 7.75%",
]


class _FdReader:
    async def chunks(self, url: str) -> list[Chunk]:
        return [_chunk(0, _FD_REG, "FD › Regular", _FD_URL, "FD Rates"), _chunk(1, _FD_SEN, "FD › Senior Citizen", _FD_URL, "FD Rates")]


def test_monthly_income_question_is_detected_and_not_confused_with_rd_or_loans() -> None:
    from saarthi.rag import tool_fastpaths as tf

    assert tf.monthly_income_asked("I have ₹15 lakh and want monthly income.") == (1_500_000.0, None)
    assert tf.monthly_income_asked("15 lakh se har mahine income chahiye") is not None
    assert tf.monthly_income_asked("i have 12lakh rupees and i want  to earn monthly") == (1_200_000.0, None)
    assert tf.monthly_income_asked("i want  to earn monthly and i have 12lakh rupees") == (1_200_000.0, None)
    assert tf.monthly_income_asked("If I deposit ₹10,000 every month for 3 years, how much will I get?") is None
    assert tf.monthly_income_asked("EMI on a ₹15 lakh loan at 9% monthly") is None
    assert tf.monthly_income_asked("What is the FD rate?") is None


def test_monthly_income_table_from_published_rates() -> None:
    from saarthi.calculators.deposits import discounted_monthly_rate
    from saarthi.rag import tool_fastpaths as tf

    cfg = default_config()
    q = "I have ₹15 lakh and want monthly income."
    ans = asyncio.run(tf.build_monthly_income(_FdReader(), cfg, tf.monthly_income_asked(q), q, "", Lang.EN, extra_urls=[_FD_URL]))  # type: ignore[arg-type]
    assert ans is not None
    table = next(c for c in ans.cards if c.type == "table")
    assert table.data["columns"] == ["FD tenure", "Regular customer", "Senior citizen"]
    # 7 days – 1.5 months is too short for monthly payout and is left out
    assert len(table.data["rows"]) == 2
    best = 1_500_000 * round(discounted_monthly_rate(7.25), 2) / 1200
    assert int(best + 0.5) == 9_013  # 7.25% card rate → 7.21% monthly rate, as AU publishes it
    hl = [r for r in table.data["rows"] if r["highlight"]]
    assert len(hl) == 1 and hl[0]["cells"][1] == "~₹9,013"
    assert ans.text.startswith("You can earn a regular monthly income by placing your **₹15,00,000**")
    assert "16 December 2026" in ans.text
    assert any(c.type == "calc_result" for c in ans.cards)
    assert ans.verified


def test_select_tables_excludes_bulk_table_for_regular_questions() -> None:
    from saarthi.domain import RetrievedChunk

    bulk_url = "https://www.au.bank.in/interest-rates/bulk-fixed-deposit-interest-rates"
    bulk = _chunk(
        0,
        [
            "Tenures: 12 Months 1 Day to 24 Months | 3 Cr to <=5 Cr: 7.15% | 5 Cr to <=10 Cr: 7.25%",
            "Tenures: 24 Months 1 Day to 36 Months | 3 Cr to <=5 Cr: 7.25% | 5 Cr to <=10 Cr: 7.50%",
        ],
        "Fixed Deposit Interest Rate for amount greater than or equal to ₹3 Crores",
        bulk_url,
        "Fixed Deposit Rates for Bulk Investments",
    )
    retail = _chunk(0, _FD_REG, "Applicable Interest Rates on Fixed Deposits less than INR 3 Crore", _FD_URL, "Fixed Deposit Rates")
    pages = {bulk_url: [bulk], _FD_URL: [retail]}

    class _Reader:
        async def chunks(self, url: str) -> list[Chunk]:
            return pages.get(url, [])

    touched = [RetrievedChunk(chunk=bulk, score=0.9), RetrievedChunk(chunk=retail, score=0.8)]
    tables = asyncio.run(evidence.select_tables(_Reader(), touched, "I have ₹15 lakh and want monthly income.", ""))  # type: ignore[arg-type]
    assert tables and all("Bulk" not in t.title for t in tables)
    assert any("less than INR 3 Crore" in t.section for t in tables)

    # A bulk question keeps the bulk table.
    tables2 = asyncio.run(evidence.select_tables(_Reader(), [RetrievedChunk(chunk=bulk, score=0.9)], "Bulk FD rates for 3 crores", ""))  # type: ignore[arg-type]
    assert [t.title for t in tables2] == ["Fixed Deposit Rates for Bulk Investments"]


def test_loan_amount_and_rate_give_emi_by_tenure_table() -> None:
    from saarthi.calculators.loans import _emi_amount
    from saarthi.rag import tool_fastpaths as tf

    q = "I have a ₹50 lakh home loan at 9%. How much interest will I pay?"
    ask = tf.loan_table_asked(q)
    assert ask == (5_000_000.0, 9.0, None, False)
    ans = asyncio.run(tf.build_loan_table(default_config(), ask, q, Lang.EN))
    table = next(c for c in ans.cards if c.type == "table")
    assert [r["cells"][0] for r in table.data["rows"]] == ["5 years", "10 years", "15 years", "20 years", "25 years", "30 years"]
    emi20 = _emi_amount(5_000_000, 9.0, 240)
    assert round(emi20) == 44_986
    assert table.data["rows"][3]["cells"][1] == f"₹{44_986:,}".replace("44,986", "44,986")
    assert ans.verified
    # a personal loan gets short tenures; an asked tenure is highlighted and leads the answer
    p = tf.loan_table_asked("Personal loan of ₹5 lakh at 12% for 3 years, what will I pay?")
    assert p is not None and p[3] is True and p[2] == 36
    pans = asyncio.run(tf.build_loan_table(default_config(), p, "Personal loan of ₹5 lakh at 12% for 3 years", Lang.EN))
    prow = next(c for c in pans.cards if c.type == "table").data["rows"]
    assert [r["cells"][0] for r in prow][:3] == ["1 years", "2 years", "3 years"] or [r["cells"][0] for r in prow][:3] == ["1 year", "2 years", "3 years"]
    assert [r["cells"][0] for r in prow if r["highlight"]] == ["3 years"]
    assert pans.text.startswith("Over **3 years**")
    # prepayment questions stay with the prepayment calculator
    assert tf.loan_table_asked("₹50 lakh home loan at 9% for 20 years, if I prepay ₹5 lakh after 24 EMIs?") is None


def test_not_a_senior_is_a_regular_customer() -> None:
    from saarthi.agent.state import extract_category

    for q in ["Since I am not a senior citizen, how much max can I earn?", "I'm not a senior", "main senior citizen nahi hoon", "non-senior rates"]:
        assert extract_category(q) == "regular", q
    assert extract_category("I am a senior citizen") == "senior"


def test_monthly_income_follow_up_uses_remembered_amount_and_category() -> None:
    from saarthi.rag import tool_fastpaths as tf

    q2 = "Since I am not a senior citizen, how much max can I earn?"
    assert tf.monthly_income_followup(q2, "", 1_500_000.0, "monthly") == (1_500_000.0, None)
    assert tf.monthly_income_followup("Can you calculate the income for a 2-year FD?", "", 1_500_000.0, "monthly") == (1_500_000.0, 24.0)
    assert tf.monthly_income_followup(q2, "", 1_500_000.0, None) is None  # not after a monthly-income answer
    assert tf.monthly_income_followup("What about ₹20 lakh?", "", 1_500_000.0, "monthly") is None  # a new amount starts afresh
    assert tf.monthly_income_followup("What if I am 65?", "", 1_500_000.0, "monthly") == (1_500_000.0, None)  # the senior rate
    assert tf.monthly_income_followup("I am 65, what documents are needed?", "", 1_500_000.0, "monthly") is None
    ans = asyncio.run(
        tf.build_monthly_income(_FdReader(), default_config(), (1_500_000.0, None), q2, "", Lang.EN, extra_urls=[_FD_URL], category="regular", followup=True)  # type: ignore[arg-type]
    )
    assert ans is not None
    assert ans.text.startswith("As a regular (non-senior) customer, the most you can earn on **₹15,00,000**")
    assert "~₹9,013/month" in ans.text and "12 Months 1 Day to 24 Months" in ans.text
    assert ans.verified


def test_round1_triggers_rd_monthly_saving_best_return_and_compared_items() -> None:
    from saarthi.rag.engine import compared_items

    assert rate_overview.calc_asked("I can save ₹10,000 monthly for 3 years. How much will I have in an RD?") == ("rd", 10000.0, 36.0)
    assert rate_overview.calc_asked("I have ₹11 lakh. Which FD tenure gives me the best return for 18 months?") == ("fd", 1100000.0, 18.0)
    assert rate_overview.calc_asked("I want monthly income from ₹15 lakh for 2 years, how much will I get?") is None
    assert compared_items("Compare AU Lite, Smart Saver and Shakti savings accounts.") == [
        "AU Lite savings accounts",
        "Smart Saver savings accounts",
        "Shakti savings accounts",
    ]
    assert compared_items("What are FD rates?") == []


def test_account_balance_request_is_account_specific() -> None:
    import re as _re

    cfg = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))
    pats = next(x["patterns"] for x in cfg["secure_intents"] if x["id"] == "account_specific")
    hit = lambda q: any(_re.search(p, q, _re.I) for p in pats)  # noqa: E731
    assert hit("Can you tell me my current savings account balance?")
    assert hit("what is my balance")
    assert not hit("What happens if I don't maintain the minimum balance in my savings account?")


def test_rewrite_with_years_is_not_given_extra_months() -> None:
    import inspect

    from saarthi.rag import engine

    src = inspect.getsource(engine.Engine._understand)
    assert "replaced, not appended" in src  # "3 years" becomes "36 months", never "3 years 36 months"
    assert asked_tenure("recurring deposit interest rate 3 years") == 36


def test_agent_recovers_final_answer_sent_as_imaginary_json_tool() -> None:
    import json as _json

    from saarthi.agent.loop import _recover_final_answer

    gen = _json.dumps({"name": "json", "arguments": {"answerable": True, "answer": "Rates are 7.25% [T1]."}})
    detail = _json.dumps({"error": {"message": "attempted to call tool 'json'", "type": "invalid_request_error", "code": "tool_use_failed", "failed_generation": gen}})
    assert _json.loads(_recover_final_answer(detail, {"lookup_rate", "calc_fd"}))["answer"] == "Rates are 7.25% [T1]."
    assert _recover_final_answer(detail, {"json"}) is None  # a real tool: not ours to reinterpret
    assert _recover_final_answer('{"error": {"code": "rate_limit"}}', {"x"}) is None


def test_payout_mechanics_follow_up_is_not_a_how_much_question() -> None:
    from saarthi.rag import tool_fastpaths as tf

    q = "could you tell me if i will get it every month or how, and when will i get what"
    assert tf.payout_mechanics_asked(q, "monthly")
    assert tf.monthly_income_followup(q, "", 1_500_000.0, "monthly") is None
    assert not tf.payout_mechanics_asked("Since I am not a senior citizen, how much max can I earn?", "monthly")
    assert not tf.payout_mechanics_asked(q, None)  # only after a monthly-income answer


# ---------------------------------------------------------------- deposit needed for a wanted monthly income

_FD_MONTHLY = [
    "For Domestic, NRE & NRO Retail Monthly Payout Fixed Deposits w.e.f. 16th December, 2026",
    "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.32% | Senior Citizen Interest Rates (per annum): 6.81%",
    "Tenures: 12 Months 1 Day to 24 Months | Interest Rates (per annum): 7.21% | Senior Citizen Interest Rates (per annum): 7.70%",
]
_FD_TERMS = [
    "Monthly Payout Fixed Deposits are available only for tenures above 3 months 13.",
    "Monthly Payout Fixed Deposits are available at discounted rates as mentioned above 15.",
    "The penalty on premature closure / withdrawal of Retail Fixed Deposits including sweep-in and partial closures has been fixed by the Bank at the rate of 1% 9.",
    "Interest compounding frequency and interest payout frequency, on our Fixed Deposits, is on anniversary basis 12.",
]
_BULK_URL = "https://bank.example/bulk-fd-rates"
_BULK_MONTHLY = [
    "Tenure: 12 months 1 day to 24 months | 3 Cr to <=5 Cr: 7.21% | >5 Cr to <=10 Cr: 7.55%",
    "Tenure: 24 months 1 day to 36 months | 3 Cr to <=5 Cr: 7.55% | >5 Cr to <=10 Cr: 7.45%",
]


class _TargetReader:
    async def chunks(self, url: str) -> list[Chunk]:
        if url == _BULK_URL:
            return [
                _chunk(0, _BULK_MONTHLY, "Bulk › Non-Financial Monthly Payout FD Rate for amount INR 3 Crore and Above with Premature Withdrawal", _BULK_URL, "Bulk FD"),
                _chunk(1, ["Above rates are applicable to Senior Citizens as well"], "Bulk › Terms and Conditions", _BULK_URL, "Bulk FD"),
            ]
        return [
            _chunk(0, _FD_REG, "FD › Regular", _FD_URL, "FD Rates"),
            _chunk(1, _FD_SEN, "FD › Senior Citizen", _FD_URL, "FD Rates"),
            _chunk(2, _FD_MONTHLY, "FD › Retail Monthly Payout", _FD_URL, "FD Rates"),
            _chunk(3, _FD_TERMS, "FD › Terms and Conditions", _FD_URL, "FD Rates"),
        ]


def _target_cfg() -> dict:
    cfg = default_config()
    cfg["rate_tables"] = {**cfg["rate_tables"], "fd": {"url": _FD_URL}, "fd_bulk": {"url": _BULK_URL, "bulk": True}}
    return cfg


def test_income_target_is_detected_and_not_confused_with_income_from_a_deposit() -> None:
    from saarthi.rag import tool_fastpaths as tf

    assert tf.income_target_asked("how much should i keep in fd agar mujhe monthly interest 2lakh rupees chahiye") == (200_000.0, "month")
    assert tf.income_target_asked("nhi agar mujhe interest me 2lakh rupay chahiye toh mera fd amount kitna hona chahiye") == (200_000.0, "month")
    assert tf.income_target_asked("How much to deposit for ₹50,000 monthly income?") == (50_000.0, "month")
    assert tf.income_target_asked("₹50,000 monthly income ke liye kitna deposit karun?") == (50_000.0, "month")
    assert tf.income_target_asked("I need ₹6 lakh interest per year, how much should I invest in an FD?") == (600_000.0, "year")
    # the amount is the deposit, or the income is what is asked: the monthly-income answer handles these
    assert tf.income_target_asked("I have ₹15 lakh and want monthly income.") is None
    assert tf.income_target_asked("How much interest will I get monthly if I deposit 15 lakh?") is None
    assert tf.income_target_asked("15 lakh ko fd me rakhu toh monthly kitna milega") is None
    assert tf.income_target_asked("how much should I invest in FD?") is None
    assert tf.income_target_asked("EMI for 20 lakh loan, how much should I keep aside monthly?") is None


def test_income_target_retail_deposit_from_published_monthly_rates() -> None:
    from saarthi.rag import tool_fastpaths as tf

    q = "I want ₹50,000 per month as interest, how much should I invest in FD?"
    ans = asyncio.run(tf.build_income_target(_TargetReader(), _target_cfg(), tf.income_target_asked(q), q, "", Lang.EN))  # type: ignore[arg-type]
    assert ans is not None and ans.verified
    # 50,000 × 1200 ÷ 7.21% = ₹83,21,775 → rounded up to the next ₹1,000
    assert "**₹83.22 lakh** (₹83,22,000)" in ans.text and "7.21%" in ans.text
    table = ans.cards[0]
    assert table.data["columns"] == ["FD tenure", "Rate", "Deposit", "Senior citizen"]
    hl = [r for r in table.data["rows"] if r["highlight"]]
    assert len(hl) == 1 and hl[0]["cells"][2] == "₹83.22 lakh"
    assert any(c.type == "calc_result" for c in ans.cards)


def test_income_target_above_three_crore_uses_bulk_monthly_rates() -> None:
    from saarthi.rag import tool_fastpaths as tf

    q = "how much should i keep in fd agar mujhe monthly interest 2lakh rupees chahiye"
    ans = asyncio.run(tf.build_income_target(_TargetReader(), _target_cfg(), tf.income_target_asked(q), q, "", Lang.HINGLISH))  # type: ignore[arg-type]
    assert ans is not None and ans.verified
    # retail would need ₹3.33 crore (not a retail FD); the bulk 3–5 Cr slab at 7.55% needs ₹3,17,89,000
    assert "**₹3.18 crore** (₹3,17,89,000)" in ans.text
    assert "bulk" in ans.text and "senior citizens ke liye bhi yahi" in ans.text
    assert all(c.type != "calc_result" for c in ans.cards)  # the retail payout calculator does not cover ₹3 crore+
    assert any("Senior Citizens as well" in c.quote for c in ans.citations)


def test_monthly_income_answer_quotes_au_terms_and_asks_to_narrow_down() -> None:
    from saarthi.rag import tool_fastpaths as tf

    q = "I hv 15 lakh and want monthly income."
    ans = asyncio.run(tf.build_monthly_income(_TargetReader(), _target_cfg(), tf.monthly_income_asked(q), q, "", Lang.EN, extra_urls=[_FD_URL]))  # type: ignore[arg-type]
    assert ans is not None and ans.verified
    assert "published monthly payout rates effective **16 December 2026**" in ans.text
    assert "**What this means**" in ans.text and "**Important things to know**" in ans.text
    assert "penalty on premature closure" in ans.text and "discounted rates." in ans.text
    assert "anniversary" not in ans.text  # read alone it suggests a yearly payout
    assert ans.text.rstrip().endswith("Tell me and I'll narrow it down.")
    assert ans.followups and "senior citizen" in ans.followups[1].lower()
