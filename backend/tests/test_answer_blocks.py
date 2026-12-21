"""Regression tests for the answer framework: complete source tables, the calculation engine, block checks, and the
routing / parsing fixes found by the answer-quality benchmark (docs/ANSWER_QUALITY_REPORT.md). The table texts are
synthetic: the code must work on any table with this shape, not on one bank page."""

from __future__ import annotations

import yaml

from saarthi.domain import Chunk, Sentence
from saarthi.lang import content_terms
from saarthi.rag import blocks, calc, evidence, rate_overview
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


def _chunk(i: int, texts: list[str], section: str = SEC) -> Chunk:
    return Chunk(id=f"c{i}", page_id="p", url=URL, title="Savings rates", section=section, text=" ".join(texts), position=i,
                 sentences=[Sentence(id=f"c{i}:{j}", text=t) for j, t in enumerate(texts)])  # fmt: skip


def _slab_chunks() -> list[Chunk]:
    rows = [f"Balance Slab: {a} | Rate of Interest applicable (per annum): {r} | {METHOD}" for a, r in SLABS]
    # the table is split over three chunks, as the chunker does with long tables
    return [
        _chunk(0, ["Applicable Interest Rates w.e.f. 1st Oct'2026", rows[0]]),
        _chunk(1, [rows[1], rows[2]]),
        _chunk(2, [rows[3], "*Flat rate applies on the entire balance for balances of 10 Crores and above."]),
    ]


def test_table_split_over_chunks_is_rebuilt_whole_with_date_and_notes() -> None:
    [t] = evidence.discover_tables(_slab_chunks())
    assert [r.cells[0] for r in t.rows] == [a for a, _ in SLABS]
    assert t.columns == ["Balance Slab", "Rate of Interest applicable (per annum)"]  # long prose column moved out
    assert any("incremental" in m for m in t.moved_text)  # type: ignore[attr-defined]
    assert t.effective == "1 October 2026"
    assert any("Flat rate" in s.text for s, _ in t.notes)
    assert blocks.table_kind(t) == "amount_slabs"


def test_incremental_slab_interest_matches_hand_calculation() -> None:
    rows = calc.rows_with_amount_ranges([(a, r, f"S{i}", None) for i, (a, r) in enumerate(SLABS)])
    c = calc.balance_interest(rows, 800_000)
    # 1L × 2% + 4L × 3% + 3L × 5% = 2,000 + 12,000 + 15,000
    assert round(c.values["total"]) == 29_000
    assert [r[1] for r in c.rows] == ["₹1,00,000", "₹4,00,000", "₹3,00,000"]
    assert c.values["total_with_monthly_credit"] > c.values["total"]
    flat = calc.balance_interest(rows, 800_000, method="flat")
    assert round(flat.values["total"]) == 40_000


def test_deposit_and_recurring_maturity_formulas() -> None:
    tenure = calc.rows_with_tenure_bands([("Tenures: 12 Months 1 Day to 24 Months", "8.00%", "S1", "8.24%")])
    m = calc.deposit_maturity(tenure, 100_000, 24, periods_per_year=4)
    assert round(m.values["total"]) == round(100_000 * 1.02**8)
    rd = calc.recurring_deposit(tenure, 1_000, 24)
    assert round(rd.values["total"]) == round(sum(1_000 * 1.02 ** ((24 - k) / 3) for k in range(24)))
    assert rate_overview.rd_maturity(1_000, 8.0, 24) == sum(1_000 * 1.02 ** (k / 3) for k in range(1, 25))


def test_plan_builds_blocks_and_rejects_bad_ones() -> None:
    [t] = evidence.discover_tables(_slab_chunks())
    t.id = "T1"
    sid_map: dict = {}
    _, sid_of = blocks.register([t], sid_map)
    raw = [{"type": "table", "table": "T1"}, {"type": "calculation", "id": "C1", "kind": "balance_interest", "table": "T1", "inputs": {"balance": 800000, "method": "flat"}}]
    p = blocks.plan(raw, [t], sid_of, sid_map, "You would earn about {C1.total} a year [S1].", 800000)
    assert not p.problems
    # the table's own "incremental" note decides the method for an unmarked slab
    assert round(p.calcs["C1"].values["total"]) == 29_000
    cards = blocks.cards(p, {s: i + 1 for i, s in enumerate(dict.fromkeys(p.sids))}, sid_of)
    assert [c.type for c in cards] == ["table", "calculation"] and len(cards[0].data["rows"]) == 4
    # an amount on a slab table with no calculation, an unknown table and a dangling reference are all refused
    bad = blocks.plan([{"type": "table", "table": "T9"}], [t], sid_of, sid_map, "It is {C2.total}.", 800000)
    assert len(bad.problems) == 3
    assert calc.fill("about {C1.total}", p.calcs) == "about ₹29,000"


def test_journey_opens_only_when_nothing_else_is_asked() -> None:
    cfg = {"journeys": [{"id": "life_stage", "triggers": ["(i am|i'm) an? (nri|senior citizen)"]}]}
    assert route("I am a senior citizen", cfg).journey_only
    assert not route("I am an NRI. What deposit options does the bank offer?", cfg).journey_only
    assert not route("What if I am a senior citizen?", cfg).journey_only


def test_age_is_not_a_tenure_and_instalments_are_recurring_deposits() -> None:
    assert asked_tenure("I am 62 years old and have ₹15 lakh") is None
    assert asked_tenure("aged 60 years") is None
    assert asked_tenure("FD rate kitna hai 2 saal ke liye?") == 24
    assert rate_overview.calc_asked("If I deposit ₹10,000 every month for 3 years, how much will I receive?") == ("rd", 10000.0, 36.0)
    assert rate_overview.calc_asked("What about 18 months?", "", context_amount=1_000_000) == ("fd", 1_000_000, 18.0)
    assert rate_overview.calc_asked("I want monthly income from ₹15 lakh for 2 years, how much will I get?") is None


def test_claims_split_and_stemming_accept_faithful_paraphrase() -> None:
    assert len(_claims("Rates go from **2%** p.a. for lower balances to **5%** p.a. for higher balances [S1].", None)) == 1
    assert content_terms("balances") == content_terms("balance") and content_terms("charged") == content_terms("charges")


def test_runtime_config_journeys_still_load() -> None:
    from pathlib import Path

    cfg = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))
    assert route("I am an NRI. What deposit options does AU offer?", cfg).journey_only is False
