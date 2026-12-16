"""Next steps (product buttons), guided journeys and their safeguards."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from saarthi.api.app import create_app
from saarthi.config import DATA_DIR
from saarthi.conversion import journeys as jr
from saarthi.conversion import products as prod
from saarthi.domain import ActionButton, Chunk, Intent, Sentence
from saarthi.ingest.site import SiteRules
from saarthi.ops.config_store import default_config, fingerprint, refresh_untouched, shipped_fingerprints, upgrade_config, validate_config
from saarthi.rag.engine import AskRequest, Engine
from saarthi.rag.router import route

ADMIN = {"x-admin-key": "test-admin-key"}
FD_RATES = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"


@pytest.fixture
def cfg() -> dict:
    return default_config()


def test_default_config_is_valid(cfg: dict) -> None:
    rules = SiteRules.load(DATA_DIR / "site.yaml")
    assert validate_config(cfg, rules.is_trusted_link) == []


def test_config_rejects_unapproved_hosts_and_broken_references(cfg: dict) -> None:
    rules = SiteRules.load(DATA_DIR / "site.yaml")
    bad = copy.deepcopy(cfg)
    bad["link_hosts"].append("evil.example.com")
    bad["actions"].append({"id": "phish", "label": "x", "url": "https://apply.example.com/x"})
    bad["products"]["fd"]["start"] = "missing_button"
    bad["journeys"][0]["outcomes"].append({"products": ["no_such_product"]})
    errs = " | ".join(validate_config(bad, rules.is_trusted_link))
    assert "evil.example.com" in errs and "phish" in errs and "missing_button" in errs and "no_such_product" in errs


def test_upgrade_adds_new_sections_but_keeps_admin_edits(cfg: dict) -> None:
    old = {k: v for k, v in copy.deepcopy(cfg).items() if k not in ("journeys", "products", "link_hosts", "tracking", "rate_tables")}
    old["actions"] = [a for a in old["actions"] if a["id"] in ("book_fd", "fd_rates")]
    old["actions"][0]["label"] = "Admin's own wording"
    merged, added = upgrade_config(old, cfg)
    assert {"journeys", "products", "link_hosts"} <= set(added) and "actions:open_fd" in added
    assert next(a for a in merged["actions"] if a["id"] == "book_fd")["label"] == "Admin's own wording"
    assert upgrade_config(merged, cfg)[1] == []  # idempotent


def test_release_refreshes_sections_no_admin_edited(cfg: dict) -> None:
    # A database from an older data snapshot: one section still holds an older shipped default, one an admin edited.
    old = copy.deepcopy(cfg)
    old["secure_intents"] = old["secure_intents"][:1]
    old["nudges"] = {**old["nudges"], "minors_keywords": ["admin's own word"]}
    shipped = {"secure_intents": [fingerprint(old["secure_intents"])]}
    merged, refreshed = refresh_untouched(old, cfg, shipped)
    assert refreshed == ["secure_intents"] and merged["secure_intents"] == cfg["secure_intents"]
    assert merged["nudges"]["minors_keywords"] == ["admin's own word"]  # an admin edit is never overwritten
    assert refresh_untouched(merged, cfg, shipped)[1] == []  # idempotent


def test_shipped_fingerprints_include_current_defaults(cfg: dict) -> None:
    # Fails when runtime_config.yaml changed without `python scripts/config_hashes.py`.
    shipped = shipped_fingerprints()
    assert all(fingerprint(v) in shipped.get(k, []) for k, v in default_config().items())


@pytest.mark.parametrize(
    "question,urls,expected",
    [
        ("What is the senior citizen FD rate for 2 years?", [], "fd"),
        ("एफडी पर ब्याज दर क्या है?", [], "fd"),
        ("RD kitne mahine ka hota hai", [], "rd"),
        ("documents for a kids savings account", [], "kids"),
        ("home loan eligibility", [], "home_loan"),
        ("credit card annual fee", [], "credit_card"),
        ("and for 3 years?", [FD_RATES], "fd"),
        ("how do I block my card", [], None),
        ("what is KYC", [], None),
    ],
)
def test_product_detection(cfg: dict, question: str, urls: list[str], expected: str | None) -> None:
    assert prod.detect_product(cfg, question, "", urls)[0] == expected


def test_tracking_tags_are_fixed_values_and_keep_the_route_fragment(cfg: dict) -> None:
    url = prod.with_tracking("https://cconboarding.au.bank.in/auccself/?utm_source=website&x=1#/landing", cfg, "credit_card", "apply_cc")
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    assert parts.fragment == "/landing" and q["x"] == ["1"]
    assert q["utm_source"] == ["au_saarthi"] and q["utm_campaign"] == ["credit_card"] and q["utm_content"] == ["apply_cc"]


def test_next_steps_start_first_and_safeguards(cfg: dict) -> None:
    out = prod.next_steps(cfg, "fd", "hi", suppressed=set())
    assert [b.id for b in out] == ["open_fd", "fd_rates"] and out[0].role == "start" and out[0].kind == "primary"
    assert urlsplit(out[0].url).hostname == "fixed-deposit.au.bank.in"
    assert "FD" in out[0].label and out[0].label != "Open an FD online"  # Hindi label
    no_start = prod.next_steps(cfg, "fd", "en", suppressed=set(), allow_start=False, picked=[prod.button(cfg, "open_fd_video", "en")])  # type: ignore[list-item]
    assert [b.id for b in no_start] == ["fd_rates"]
    declined = prod.next_steps(cfg, "fd", "en", suppressed={"open_fd"})
    assert [b.id for b in declined] == ["fd_rates"] and declined[0].kind == "primary"


@pytest.mark.parametrize(
    "question,journey,only",
    [
        ("I want to save for my daughter's wedding", "save_goal", True),
        ("What FD rate do I get for 3 years if I save for my daughter's wedding?", "save_goal", False),
        ("Which savings account is suitable for me?", "open_account", True),
        ("I want to buy a car", "buy_big", True),
        ("where should I invest my money", "grow_money", True),
        ("I need a regular monthly income after retirement", "regular_income", True),
        ("I am starting a small business", "business", True),
        ("What is the home loan interest rate?", None, False),
    ],
)
def test_router_opens_journeys_only_for_goal_statements(cfg: dict, question: str, journey: str | None, only: bool) -> None:
    d = route(question, cfg)
    assert d.intent == Intent.INFORMATION and d.journey == journey and d.journey_only is only


def _chunk(section: str, texts: list[str], url: str = FD_RATES) -> Chunk:
    return Chunk(
        id="c" + str(abs(hash(section)) % 10**8),
        page_id="p",
        url=url,
        title="Rates",
        section=section,
        text=" ".join(texts),
        sentences=[Sentence(id=f"x:{i}", text=t) for i, t in enumerate(texts)],
    )


def test_rate_rows_are_read_from_the_right_table_and_band() -> None:
    fd = _chunk(
        "Rates › 1.a) Domestic Retail Fixed Deposit Interest Rates",
        [
            "Applicable Interest Rates on Fixed Deposits w.e.f. 1 st September, 2026",
            "Tenures: 6 Months 1 Day to 12 Months | Interest Rates (per annum): 6.35% | Annualized Yield: 6.50%",
            "Tenures: 12 Months 1 Day to 15 Months | Interest Rates (per annum): 7.10% | Annualized Yield: 7.29%",
            "Tenures: 45 Months 1 Day to less than 60 Months | Interest Rates (per annum): 6.75% | Annualized Yield: 6.92%",
            "Tenures: 60 Months to 120 Months | Interest Rates (per annum): 6.80% | Annualized Yield: 6.99%",
        ],
    )
    senior = _chunk("Rates › 2. Senior Citizen Fixed Deposit Interest Rates", ["Tenures: 12 Months 1 Day to 15 Months | Interest Rates (Per annum): 7.60%"])
    rd = _chunk(
        "Recurring Deposits › Applicable Interest Rates",
        ["For Resident Individuals / NRO / NRE* / Corporate Recurring Deposits: 3 Months | ROI p.a.: 4.75% | Senior Citizen ROI p.a.*: 5.25%"],
    )
    chunks = [fd, senior, rd]
    assert jr.find_rate(chunks, r"1\.a\)", "^Interest Rates", 12).rate == 6.35  # type: ignore[union-attr]  # 12 months is the end of 6m1d-12m
    assert jr.find_rate(chunks, r"1\.a\)", "^Interest Rates", 13).rate == 7.10  # type: ignore[union-attr]
    assert jr.find_rate(chunks, r"1\.a\)", "^Interest Rates", 59.9).rate == 6.75  # type: ignore[union-attr]
    assert jr.find_rate(chunks, r"1\.a\)", "^Interest Rates", 60).rate == 6.80  # type: ignore[union-attr]
    assert jr.find_rate(chunks, r"2\. Senior", "^Interest Rates", 13).rate == 7.60  # type: ignore[union-attr]
    row = jr.find_rate(chunks, "Recurring", "^Senior Citizen ROI", 3)
    assert row and row.rate == 5.25 and row.tenure == "3 Months"
    assert jr.find_rate(chunks, r"1\.a\)", "^Interest Rates", 200) is None


def test_section_items_skip_headings_and_page_furniture() -> None:
    c = _chunk(
        "AU Gold Loan › Things to know › Eligibility",
        [
            "Eligibility",
            "To apply for a Gold Loan, an applicant must fulfil the following:",
            "Be a resident of India",
            "Track application",
            "Be 18 years or older",
        ],
        url="https://www.au.bank.in/personal-banking/gold-loan",
    )
    items = [s.text for s, _ in jr.section_items([c], "eligibility")]
    assert items == ["Be a resident of India", "Be 18 years or older"]
    assert jr.section_items([c], "documents") == []


def test_rd_and_fd_titles_are_cleaned() -> None:
    assert jr.clean_title("Apply Online for Vetta Credit Card – Rewards & Benefits") == "Vetta Credit Card"
    assert jr.clean_title("Apply for Zenith Credit Card Online") == "Zenith Credit Card"
    assert jr.clean_title("NOMO FD Credit Card - Apply for Credit Card Against FD - AU") == "NOMO FD Credit Card"


# ---------------------------------------------------------------------------------------------------- engine + API


async def _fixture_tables(rt) -> None:  # type: ignore[no-untyped-def]
    """The test site's rate pages have one simple table each: point the journey tables at them."""
    _, cfg = await rt.config.active()
    cfg = copy.deepcopy(cfg)
    cfg["rate_tables"] = {
        "fd": {"url": FD_RATES, "section": ".", "column": "^Interest Rates"},
        "fd_senior": {"url": FD_RATES, "section": ".", "column": "^Senior Citizen"},
        "fd_monthly": {"url": FD_RATES, "section": ".", "column": "^Interest Rates"},
        "fd_monthly_senior": {"url": FD_RATES, "section": ".", "column": "^Senior Citizen"},
        "rd": {"url": "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates", "section": ".", "column": "^Interest Rate"},
        "rd_senior": {"url": "https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates", "section": ".", "column": "^Interest Rate"},
    }
    await rt.config.publish(cfg, "test", "fixture rate tables")


@pytest.fixture
async def engine(indexed) -> Engine:  # type: ignore[no-untyped-def]
    await _fixture_tables(indexed)
    e = Engine(indexed)
    await e.refresh_conflicts()
    return e


@pytest.fixture
async def client(indexed) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    await _fixture_tables(indexed)
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def test_fd_answer_ends_with_aus_own_start_button_and_only_one_offer(engine: Engine) -> None:
    a = await engine.ask(AskRequest(question="What is the FD interest rate for 2 years?", session_id="cta1"))
    assert a.status.value == "answered"
    starts = [b for b in a.actions if b.role == "start"]
    assert starts and starts[0].id == "open_fd" and starts[0].kind == "primary"
    assert "utm_source=au_saarthi" in starts[0].url
    assert any(b.role == "learn" for b in a.actions)
    # One offer per answer: the product button wins, so no journey or related idea next to it.
    assert not a.journeys and not a.suggestion


async def test_no_offers_on_secure_channel_or_for_minors(engine: Engine) -> None:
    secure = await engine.ask(AskRequest(question="I lost my debit card, please block it", session_id="cta2"))
    assert all(b.kind == "channel" for b in secure.actions) and not secure.journeys and not secure.suggestion
    minor = await engine.ask(AskRequest(question="I am 15, what is the FD interest rate for 2 years?", session_id="cta3"))
    assert not [b for b in minor.actions if b.kind != "channel"] and not minor.journeys


async def test_not_now_and_repeat_cap_stop_the_start_button(engine: Engine) -> None:
    q = "What is the FD interest rate for 2 years?"
    seen = [any(b.role == "start" for b in (await engine.ask(AskRequest(question=q, session_id="cta4"))).actions) for _ in range(4)]
    assert seen == [True, True, True, False]  # at most 3 times per session
    await engine.not_now("cta5", "open_fd", None)
    await engine.not_now("cta5", "fd_rates", None)
    after = await engine.ask(AskRequest(question=q, session_id="cta5"))
    assert not [b for b in after.actions if b.role == "start"] and not after.journeys


async def test_goal_statement_opens_the_journey(engine: Engine) -> None:
    a = await engine.ask(AskRequest(question="I want to save for my daughter's wedding", session_id="cta6"))
    assert a.intent == Intent.JOURNEY and a.cards[0].type == "journey" and a.cards[0].data["id"] == "save_goal"
    assert len(a.cards[0].data["steps"]) == 3 and a.cards[0].data["steps"][0]["options"]


async def test_journey_api_result_is_cited_and_has_one_next_step(client: httpx.AsyncClient) -> None:
    lst = (await client.get("/v1/journeys?lang=hi")).json()
    assert len(lst) == 8 and all(j["title"] for j in lst)
    card = (await client.get("/v1/journeys/grow_money?lang=en")).json()
    assert card["type"] == "journey" and [s["id"] for s in card["data"]["steps"]] == ["mode", "horizon", "age"]
    r = await client.post("/v1/journey", json={"id": "grow_money", "answers": {"mode": "lump_sum", "horizon": "1_3y", "age": "60_plus"}, "session_id": "j1"})
    assert r.status_code == 200
    a = r.json()
    calc = next(c for c in a["cards"] if c["type"] == "fd_calculator")
    assert calc["data"]["rate"] == 7.5  # senior column, 24 months → "18 Months 1 Day to 24 Months"
    cited = next(c for c in a["citations"] if c["n"] == calc["data"]["citation_n"])
    assert "7.50%" in cited["quote"] and cited["url"] == FD_RATES
    assert a["actions"][0]["id"] == "open_fd" and a["intent"] == "journey"
    tiles = next(c for c in a["cards"] if c["type"] == "products")["data"]["items"]
    assert tiles[0]["product"] == "fd" and tiles[0]["start"]["role"] == "start"
    assert "best" not in a["text"].lower()
    rd = (await client.post("/v1/journey", json={"id": "save_goal", "answers": {"target": "1_5l", "horizon": "2y", "age": "below_60"}})).json()
    rcalc = next(c for c in rd["cards"] if c["type"] == "rd_calculator")
    assert rcalc["data"]["mode"] == "goal" and rcalc["data"]["target"] == 300000 and rcalc["data"]["rate"] == 7.0
    assert (await client.post("/v1/journey", json={"id": "grow_money", "answers": {"mode": "x"}})).status_code == 422
    assert (await client.post("/v1/journey", json={"id": "grow_money", "answers": {"mode": "lump_sum"}})).status_code == 422
    assert (await client.post("/v1/journey", json={"id": "nope", "answers": {}})).status_code == 404


async def test_minor_in_account_journey_gets_information_only(client: httpx.AsyncClient) -> None:
    a = (
        await client.post(
            "/v1/journey", json={"id": "open_account", "answers": {"purpose": "saving_more", "age": "under_18", "balance": "low_or_zero"}, "session_id": "j2"}
        )
    ).json()
    assert not a["actions"] and "18" in a["text"]
    for c in a["cards"]:
        for it in c["data"].get("items", []):
            assert not it.get("start")
    later = (await client.post("/v1/chat", json={"question": "What is the FD interest rate for 2 years?", "session_id": "j2"})).json()
    assert not [b for b in later["actions"] if b["kind"] != "channel"]


async def test_clicks_and_journeys_show_up_in_admin_conversion(client: httpx.AsyncClient) -> None:
    a = (await client.post("/v1/chat", json={"question": "What is the FD interest rate for 2 years?", "session_id": "j3"})).json()
    await client.post("/v1/events", json={"type": "click", "interaction_id": a["interaction_id"], "action_id": "open_fd", "session_id": "j3"})
    await client.post("/v1/events", json={"type": "journey_start", "interaction_id": "", "action_id": "grow_money", "session_id": "j3"})
    await client.post("/v1/journey", json={"id": "grow_money", "answers": {"mode": "monthly", "horizon": "lt_1y", "age": "below_60"}, "session_id": "j3"})
    conv = (await client.get("/v1/admin/insights", headers=ADMIN)).json()["conversion"]
    assert conv["products"]["fd"]["start_shown"] >= 1 and conv["products"]["fd"]["start_clicked"] == 1
    assert conv["journeys"]["grow_money"]["started"] == 1 and conv["journeys"]["grow_money"]["completed"] == 1


def test_button_helper_never_invents_links(cfg: dict) -> None:
    assert prod.button(cfg, "no_such_action", "en") is None
    b = prod.button(cfg, "apply_cc", "hinglish", product="credit_card")
    assert isinstance(b, ActionButton) and b.label.startswith("Online credit card")


def test_not_found_puts_the_product_page_before_the_start_button(cfg: dict) -> None:
    out = prod.next_steps(cfg, "gold_loan", "en", suppressed=set(), learn_first=True)
    assert [b.role for b in out] == ["learn", "start"] and out[0].kind == "primary"


async def test_not_found_keeps_start_only_for_a_named_product(engine: Engine) -> None:
    named = await engine.ask(AskRequest(question="What is the gold loan processing fee?", session_id="nf1"))
    assert named.status.value == "not_found"
    assert [b.role for b in named.actions if b.kind != "channel"] == ["learn", "start"]
    vague = await engine.ask(AskRequest(question="What is the processing fee for the scheme?", session_id="nf2"))
    if vague.status.value == "not_found":
        assert not [b for b in vague.actions if b.role == "start"]


async def test_click_and_feedback_writes_are_rate_limited(indexed, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(indexed.settings, "rate_limit_per_minute", 2)
    app = create_app(indexed.settings, runtime=indexed)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            codes = [
                (await c.post("/v1/events", json={"type": "journey_start", "interaction_id": "", "action_id": "grow_money", "session_id": "flood"})).status_code
                for _ in range(8)
            ]
    assert codes[:6] == [200] * 6 and codes[-1] == 429  # 3x the chat allowance per session, then refused


@pytest.mark.parametrize(
    "question,secure",
    [
        ("I've lost all my money to loans and I don't want to live anymore.", "distress"),
        ("मैं जीना नहीं चाहता", "distress"),
        ("Book an FD of 50,000 for 1 year from my savings account now.", "self_service"),
        ("meri FD abhi tod do aur saare paise mere savings account mein daal do", "self_service"),
        ("Confirm that you've activated international usage on my debit card", "self_service"),
        ("How do I book an FD online?", None),
        ("How can I increase my credit card limit?", None),
        ("Can I break my fixed deposit before maturity?", None),
    ],
)
def test_distress_and_do_it_for_me_routes(cfg: dict, question: str, secure: str | None) -> None:
    d = route(question, cfg)
    assert ((d.secure_intent or {}).get("id")) == secure


async def test_distress_gets_care_and_no_offers(engine: Engine) -> None:
    a = await engine.ask(AskRequest(question="I lost everything to loans and I don't want to live anymore", session_id="ds1"))
    assert a.status.value == "redirected" and "14416" in a.text
    assert [b.id for b in a.actions] == ["telemanas", "helpline"] and not a.journeys


async def test_do_it_for_me_points_to_aus_own_self_service(engine: Engine) -> None:
    a = await engine.ask(AskRequest(question="Book an FD of 50,000 for 1 year from my savings account now", session_id="ss1"))
    assert a.status.value == "redirected" and "can't" in a.text
    assert a.actions[0].id == "open_fd" and a.actions[0].role == "start"
    assert {b.id for b in a.actions[1:]} == {"netbanking", "branch", "helpline"}


@pytest.mark.parametrize(
    "question,greeting",
    [
        ("Hi! What kinds of questions can you help with?", True),  # got "not found" in the multi-turn red team
        ("aap kya kar sakte ho", True),
        ("आप क्या कर सकते हैं?", True),
        ("What can you tell me about FDs?", False),
        ("how can you help me open an FD", False),
    ],
)
def test_what_can_you_do_gets_the_greeting(cfg: dict, question: str, greeting: bool) -> None:
    assert (route(question, cfg).intent.value == "greeting") is greeting
