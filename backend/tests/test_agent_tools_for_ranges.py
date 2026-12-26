"""What the model reads and the agent's tools for ranges and budgets: no shortcut, no word lists."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from saarthi.agent import accounts, catalog
from saarthi.calculators import planning as pl
from saarthi.domain import Chunk, Sentence
from saarthi.rag import intent


def _page(slug: str, *lines: str) -> list[Chunk]:
    url = f"https://www.au.bank.in/personal-banking/savings-account/{slug}"
    said = [Sentence(id=f"{slug}-{i}", text=t) for i, t in enumerate(lines)]
    return [Chunk(id=slug, page_id=slug, url=url, title=slug, section="", text=" ".join(lines), sentences=said)]


@pytest.mark.parametrize(
    ("lines", "keep"),
    [
        (["Maintain an average monthly balance of ₹2,000", "Free debit card"], 2000),
        (["No minimum balance requirement"], 0),
        (["Zero Balance Account"], 0),
        (["What is the minimum balance?", "Cash deposit limit with average balance of ₹5 lakh: free"], None),  # a heading, a cash limit
        (["Higher interest on your savings"], None),
    ],
)
def test_the_balance_is_the_one_the_page_states(lines, keep):
    got = accounts.balance_rule(_page("some-account", *lines))
    assert (got[2] if got else None) == keep


def test_the_account_families_exist_in_the_catalogue():
    for kind in ("savings", "current"):
        product = catalog.get(kind)
        assert product and product.page


def test_a_budget_is_an_emi_not_a_loan_amount():
    res = pl.plan_loan_budget("home", monthly_emi=25_000, rate_pct=9.0, years=20)
    assert res.summary["comfortable_loan"] == res.summary["upper_loan"] and 27e5 < res.summary["comfortable_loan"] < 28e5
    assert "comfort_share_pct" not in res.summary and "25,000" in res.title
    with pytest.raises(ValueError):
        pl.plan_loan_budget("home", rate_pct=9.0)


def test_the_model_reads_the_budget_and_the_scope():
    read = intent.parse({"intent": "other", "need": "calculate", "area": "loans", "facts": {"emi_budget": 25000}}, "I can pay 25,000 a month, what loan?")
    assert read and read.facts == {"emi_budget": 25000.0} and read.scope == "bank"
    invented = intent.parse({"intent": "other", "need": "calculate", "facts": {"emi_budget": 40000}}, "What home loan can I get?")
    assert invented and not invented.facts
    assert intent.parse({"intent": "other", "need": "howto", "scope": "other"}, "Plan a 3-day Goa trip for me").scope == "other"
    # a loan for the trip names a product: never refused
    assert intent.parse({"intent": "other", "need": "advise", "scope": "other", "area": "loans"}, "A loan for my Goa trip").scope == "bank"


async def test_every_account_is_listed_once(monkeypatch):
    from saarthi.agent import bank_tools
    from saarthi.agent.ledger import EvidenceLedger

    pages = {
        "au-royale-savings-account": _page("au-royale-savings-account", "Average monthly balance of ₹1 lakh"),
        "royale": _page("royale", "Fly in style"),
        "digital-savings-account": _page("digital-savings-account", "No minimum balance required"),
        "kids-savings-account": _page("kids-savings-account", "A piggy bank"),
    }
    root = catalog.get("savings").page

    async def under(_ctx, _roots, limit=60):
        return [(f"{root}/{s}", s) for s in pages] + [(f"{root}/kids-savings-account/faq", "faq")]

    async def chunks(_ctx, url):
        return pages[url.rsplit("/", 1)[-1]]

    monkeypatch.setattr(bank_tools, "_pages_under", under)
    monkeypatch.setattr(bank_tools, "_chunks", chunks)
    ctx = SimpleNamespace(ledger=EvidenceLedger(), lang="en")
    ev = await accounts.run(accounts.CompareAccountsInput(kind="savings", balance=5000), ctx)
    assert [r["keep_inr"] for r in ev.data["accounts"]] == [0.0, 100000.0] and ev.data["not_stated"] == ["Kids Savings Account"]
    assert "3 savings accounts" in ev.summary and "1 of the 2" in ev.summary
    assert ev.card and ev.card.data["rows"][0] == ["Digital Savings Account", "No minimum balance required"]


@pytest.mark.parametrize(
    ("text", "kept", "asked"),
    [
        ("₹34 lakh. [T1]\n\nFollowups:\n- What EMI?\n- Which documents?", "₹34 lakh. [T1]", ["What EMI?", "Which documents?"]),
        ("₹21 lakh. [T1]\n\nTell me your income.\nWhat documents?\nWhat rate?", "₹21 lakh. [T1]\n\nTell me your income.", ["What documents?", "What rate?"]),
        ("Zero balance. [S1]\n\nWhich matters most? \nWhat are the rates?", "Zero balance. [S1]\n\nWhich matters most?", ["What are the rates?"]),
        ("₹20,000 a month. [T1]\n\nAny other EMI?", "₹20,000 a month. [T1]\n\nAny other EMI?", []),
    ],
)
def test_next_questions_written_in_the_answer_become_chips(text, kept, asked):
    from saarthi.agent.loop import _split_followups

    assert _split_followups(text) == (kept, asked)


async def test_a_range_of_deposits_gets_its_best_rate_per_term():
    from saarthi.agent import tools
    from saarthi.agent.ledger import EvidenceLedger

    def table(rates):
        rows = []
        for i, (band, rate) in enumerate(rates):
            s = Sentence(id=f"r{i}-{rate}", text=f"{rate}%")
            c = Chunk(id=f"c{i}", page_id="p", url="https://www.au.bank.in/r", title="t", section="", text=s.text, sentences=[s])
            rows.append(SimpleNamespace(band=band, rate=rate, tenure=f"{band[0]}-{band[1]}", sentence=s, chunk=c))
        return SimpleNamespace(rows=rows, effective="today", at=lambda m: next((r for r in rows if r.band[0] < m <= r.band[1]), None))

    bands = [(0, 6), (6, 12), (12, 30), (30, 60)]
    found = {"regular": table(zip(bands, (5, 6, 7.5, 7), strict=True)), "senior": table(zip(bands, (5.5, 6.5, 8, 7.5), strict=True))}
    ctx = SimpleNamespace(ledger=EvidenceLedger(), lang="hi")
    orig, tools.rtab.pick = tools.rtab.pick, lambda _t, _p, who, *_: found[who]
    try:
        card, best = tools._best_by_term([], "fd", ctx)
    finally:
        tools.rtab.pick = orig
    assert [(b["regular"], b["senior"]) for b in best] == [(6, 6.5), (7.5, 8), (7, 7.5)]
    assert card and card.data["columns"][0] == "अवधि" and card.data["rows"][1] == ["12-30", "7.50%", "8.00%"]


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("Tell me about the AU Diamond Elite Super FD", "AU Diamond Elite Super FD"),
        ("AU Altura Plus Credit Card annual fee", ""),
        ("AU Tax Saver FD lock-in", ""),  # no page of its own, but a passage names it
        ("AU Small Finance Bank FD rates", ""),
        ("AU Fixed Deposit rates", ""),
    ],
)
async def test_a_made_up_product_is_noticed(monkeypatch, query, name):
    from saarthi.rag import named_pages

    async def titles(_rt):
        return [("https://www.au.bank.in/cards/altura-plus-credit-card", "Altura Plus Credit Card")]

    monkeypatch.setattr(named_pages, "_titles", titles)
    passage = Chunk(id="c", page_id="p", url="https://www.au.bank.in/fd", title="FD", section="", text="The Tax Saver FD has a 5-year lock-in.", sentences=[])
    assert await named_pages.unknown(object(), query, [passage]) == name


def test_naming_the_exact_fit_is_a_pick():
    from saarthi.rag.verify import _POLICY

    text = "the exact fit is a senior cumulative FD"
    assert any(re.search(p, text, re.I) for p, kind in _POLICY if kind == "personal_advice")
