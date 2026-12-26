"""The assistant beyond FDs: the product tree, tool choice, the planners, and who the customer is asking for."""

from __future__ import annotations

import re

import pytest

from saarthi.agent import catalog, people, router
from saarthi.agent.loop import _CITE_RUN, _TRAILING_FOLLOWUPS
from saarthi.agent.tools import agent_tool_schemas
from saarthi.calculators import planning as pl
from saarthi.ops.config_store import default_config
from saarthi.rag.claims import check_claims, subjects_in
from saarthi.rag.verify import _POLICY


# ---------- the tree ----------
def test_product_tree_is_consistent_with_the_buttons() -> None:
    ps = catalog.products()
    assert len({p.id for p in ps}) == len(ps) > 70
    cfg = default_config()
    actions = {a["id"] for a in cfg["actions"]}
    for pid, p in cfg["products"].items():
        assert p["learn"] in actions and (not p.get("start") or p["start"] in actions), pid


@pytest.mark.parametrize(
    ("text", "product"),
    [
        ("education loan for my daughter", "education_loan"),
        ("gold loan on 50 grams", "gold_loan"),
        ("loan for a tractor", "tractor_loan"),
        ("nri savings account", "nri"),
        ("overdraft against fixed deposit", "fd_overdraft"),
    ],
)
def test_the_named_product_is_found(text: str, product: str) -> None:
    found = catalog.find(text)
    assert found and (found[0].id == product or found[0].id.startswith(product)), [p.id for p in found]


def test_a_page_belongs_to_its_most_specific_product() -> None:
    assert catalog.for_url(catalog.BASE + "/personal-banking/vehicle-loan/tractor-loan/x").id == "tractor_loan"  # type: ignore[union-attr]
    assert catalog.for_url(catalog.BASE + "/personal-banking/vehicle-loan/anything").id == "car_loan"  # type: ignore[union-attr]


# ---------- tools ----------
@pytest.mark.parametrize(
    ("query", "area", "must"),
    [
        ("home loan amount for salary 80000", "loans", "plan_loan_budget"),
        ("gold loan for 50 grams", "loans", "gold_loan_value"),
        ("education loan amount for a masters course", "loans", "study_loan_plan"),
        ("invest 5000 monthly for 10 years at 12%", "investments", "sip_projection"),
        ("which account for an NRI", "nri", "list_products"),
        ("TDS on FD interest", "deposits", "calc_tds"),
        ("how do I do something", "", "list_products"),
    ],
)
def test_each_question_gets_a_short_and_fitting_tool_list(query: str, area: str, must: str) -> None:
    names = router.tools_for(query, area)
    assert must in names and len(names) <= router.MAX_TOOLS and "search_au" in names
    assert {s["function"]["name"] for s in agent_tool_schemas(names)} == set(names)


# ---------- planners ----------
def test_loan_budget_from_income() -> None:
    r = pl.plan_loan_budget("home", 80_000, 12.83)
    assert r.summary["emi"] == 32_000 and r.summary["comfortable_loan"] == 2_760_000
    # paying that EMI for 20 years at that rate repays that loan
    assert pl.principal_for(32_000, 12.83, 240) == pytest.approx(2_760_000, rel=0.002)
    assert {"en", "hi", "hinglish"} <= set(r.kpis[0]["label"])
    less = pl.plan_loan_budget("home", 80_000, 12.83, existing_emis=20_000)
    assert less.summary["comfortable_loan"] < r.summary["comfortable_loan"]


def test_loan_budget_stops_at_the_published_maximum_and_at_retirement() -> None:
    r = pl.plan_loan_budget("personal", 500_000, 19.59, max_loan=1_500_000)
    assert r.summary["upper_loan"] == 1_500_000
    assert pl.plan_loan_budget("home", 80_000, 12.83, age=60).summary["months"] <= (pl.RETIRE_AGE - 60) * 12


def test_estimates_are_round_but_close() -> None:
    for v in (999.4, 12_345, 278_912, 2_759_843.41, 98_765_432):
        assert pl.tidy(v) == pytest.approx(v, rel=0.005)
    assert pl.tidy(2_759_843.41) == 2_760_000


def test_purchase_study_gold_and_sip() -> None:
    p = pl.plan_purchase("home", 6_000_000, 12.83).summary
    assert p["loan_needed"] + p["own_funds"] == 6_000_000 and p["emi"] / p["income_needed"] == pytest.approx(0.4, abs=0.001)
    assert pl.gold_loan_value(100, 10_000, 75).summary["loan"] == 750_000  # AU's own example
    assert pl.sip_projection(5_000, 10, 12).summary["projected_value"] == 1_160_000
    assert pl.sip_projection(5_000, 10, 0).summary["growth"] == 0
    with pytest.raises(ValueError, match="no loan"):
        pl.study_loan_plan(500_000, 11, own_funds=600_000)


# ---------- people ----------
def test_facts_are_kept_per_person_and_only_when_said() -> None:
    sess: dict = {}
    who, facts = people.read({"person": "mother", "facts": {"age": 65, "monthly_income": 90_000}}, "FD rate for my mother, she is 65")
    assert who == "mother" and facts == {"age": 65}, "an income nobody mentioned is not a fact"
    assert people.update(sess, who, facts) and people.category(people.current(sess)) == "senior"
    # "and for me?" must not keep the mother's senior rate
    assert people.update(sess, *people.read({"person": "self", "facts": {}}, "and for me?"))
    assert people.current(sess) == {} and people.category(people.current(sess)) is None
    # back to her: still 65
    people.update(sess, "mother", {})
    assert people.current(sess)["age"] == 65


def test_yearly_income_becomes_monthly_and_nri_seniors_get_no_senior_rate() -> None:
    _, facts = people.read({"facts": {"monthly_income": 100_000}}, "I earn 12 lakh a year")
    assert facts["monthly_income"] == 100_000
    assert people.category({"age": 70, "residency": "nri"}) == "regular"
    assert people.category({"age": 59}) == "regular"


def test_a_turnover_is_not_an_income_or_an_amount() -> None:
    _, facts = people.read({"facts": {"turnover": 4_000_000}}, "I run a kirana shop, turnover 40 lakh")
    assert facts == {"turnover": 4_000_000}


# ---------- checks ----------
def test_subjects_are_recognised_in_hindi() -> None:
    assert "loan" in subjects_in("₹5 लाख के लोन की EMI ₹13,133 है")
    assert "savings account" in subjects_in("बचत खाता खोलें")


def test_an_nre_answer_may_cite_the_savings_page() -> None:
    src = {"S1": "Savings Account for NRIs: NRE deposits in foreign currency can be sent abroad without restrictions."}
    claim = "An NRE account lets you send money abroad without restrictions. [S1]"
    assert not [
        p
        for p in check_claims(claim, card=None, sources=src, context={"S1": "NRI Banking"}, neighbours={}, question="Which account should an NRI open?")
        if "savings account" in p
    ]


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("Enter your Aadhaar on AU's website to start.", False),
        ("Enter your OTP here in this chat.", True),
        ("Please share your PIN.", True),
    ],
)
def test_process_steps_pass_but_asking_for_secrets_does_not(text: str, bad: bool) -> None:
    assert any(re.search(p, text, re.I) for p, why in _POLICY if why == "asks_credentials") is bad


def test_answer_tidying() -> None:
    assert _TRAILING_FOLLOWUPS.search('Text. [S1]\nfollowups: ["a b c", "d"]')
    assert _CITE_RUN.search("Fact [S1][S2][S3][S4]") and not _CITE_RUN.search("Fact [S1][S2]")
