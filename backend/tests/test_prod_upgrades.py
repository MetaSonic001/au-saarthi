"""Unit tests for Phase 0 fixes, 3-tier memory, card catalog/Edu Loan policy, and 4-tier PII guard."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from saarthi.agent import catalog, memory
from saarthi.agent.loop import _AGENT_TRIGGER
from saarthi.agent.people import read as read_people
from saarthi.config import Settings
from saarthi.domain import ActionButton
from saarthi.ops.metrics import cost_usd
from saarthi.rag import card_catalog
from saarthi.rag.goal_fastpath import _HOW_MUCH
from saarthi.rag.hindi_units import hindi_units
from saarthi.rag.retriever import Retriever
from saarthi.rag.tool_fastpaths import parse_tenure_months
from saarthi.security import pii, pii_guard


# ---------- Phase 0 regression tests ----------
def test_agent_trigger_no_false_positives() -> None:
    assert not _AGENT_TRIGGER.search("AU Bank branch in Srinagar")
    assert not _AGENT_TRIGGER.search("सावधि जमा क्या होता है?")
    assert not _AGENT_TRIGGER.search("manager contact number")
    assert _AGENT_TRIGGER.search("FD में 2 लाख जमा करने पर कितना मिलेगा?")
    assert _AGENT_TRIGGER.search("2 lakh par kitna byaj milega")


def test_hindi_units_and_dates() -> None:
    assert hindi_units("16 December 2026 से लागू, 24 Months 1 Day to 30 Months, 7.5% p.a.") == (
        "16 दिसंबर 2026 से लागू, 24 महीने 1 दिन से 30 महीने, 7.5% सालाना"
    )
    assert hindi_units("16th December, 2026") == "16 दिसंबर 2026"
    assert hindi_units("December 16, 2026") == "16 दिसंबर 2026"


def test_hindi_word_tenure_and_goal_how_much() -> None:
    assert parse_tenure_months("पाँच साल के लिए FD") == 60.0
    assert parse_tenure_months("do saal ke liye RD") == 24.0
    assert _HOW_MUCH.search("मुझे 2 साल में 3 लाख चाहिए AU RD से। हर महीने कितने रुपये जमा करने होंगे?")
    assert _HOW_MUCH.search("हर महीने कितने पैसे लगाने होंगे?")


def test_education_loan_catalog_and_policy() -> None:
    p = catalog.for_url("https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/Schedule-of-Charges-education-loan-24.pdf")
    assert p is not None and p.id == "education_loan"
    assert card_catalog.is_education_loan_query("Does AU offer education loan for MBA?")
    assert card_catalog.is_education_loan_query("क्या AU एजुकेशन लोन देता है?")
    actions = card_catalog.education_loan_actions("en")
    assert len(actions) == 2 and {a.product for a in actions} == {"personal_loan", "gold_loan"}


def test_retriever_lexical_terms_devanagari_no_stopwords() -> None:
    terms = Retriever._lexical_terms("पर्सनल लोन की ब्याज दर क्या है?")
    assert "पर्सनल" in terms and "लोन" in terms and "ब्याज" in terms
    assert "की" not in terms and "क्या" not in terms and "है" not in terms


def test_cost_usd_with_cached_tokens_and_prod_models() -> None:
    s = Settings()
    assert "gpt-5.6-luna" in s.llm_prices and "gpt-5.4-nano" in s.llm_prices
    full = cost_usd(s.llm_prices, "gpt-5.6-luna", 1_000_000, 0, cached_tokens=0)
    half_cached = cost_usd(s.llm_prices, "gpt-5.6-luna", 1_000_000, 0, cached_tokens=1_000_000)
    assert full > 0 and half_cached == pytest.approx(full * 0.5)


# ---------- Phase 1: Memory, Negation, People, Card Catalog ----------
def test_memory_preferences_avoidance_and_cta_filtering() -> None:
    sess: dict[str, Any] = {}
    prefs, avoid = memory.update_session_constraints(sess, "I prefer low risk and want to avoid credit cards.")
    assert prefs["risk"] == "low"
    assert "credit_card" in avoid
    assert "credit cards" not in memory.strip_negated_clauses("I want to avoid credit cards.").lower()

    actions = [
        ActionButton(id="apply_credit_card", label="Apply for a credit card online", url="https://cc.au.bank.in", kind="primary", product="credit_card"),
        ActionButton(id="open_fd", label="Open an FD online", url="https://fd.au.bank.in", kind="secondary", product="fd"),
    ]
    kept = memory.filter_avoided_actions(actions, avoid)
    assert [a.id for a in kept] == ["open_fd"]


def test_memory_shortcut_bypass_detection() -> None:
    assert memory.should_skip_shortcut("And what would I get on the same FD, and remind me what I wanted to avoid in my first message?", has_history=True)
    assert not memory.should_skip_shortcut("What are AU's FD interest rates?", has_history=True)
    assert not memory.should_skip_shortcut("remind me what I said", has_history=False)


def test_people_deterministic_salary_fallback() -> None:
    _, facts = read_people({}, "Hi, I'm Arjun, 35, salaried, earning 1,00,000 a month with an existing car EMI of 15,000.")
    assert facts.get("monthly_income") == 100000.0
    _, facts2 = read_people({}, "my salary is 1.5 lakh per month")
    assert facts2.get("monthly_income") == 150000.0


def test_card_catalog_filters_unrelated_variants() -> None:
    class _Chunk:
        def __init__(self, url: str) -> None:
            self.url = url

    chunks = [
        _Chunk("https://www.au.bank.in/premium-banking/credit-cards/traverse-credit-card"),
        _Chunk("https://www.au.bank.in/personal-banking/credit-cards/vetta-credit-card"),
        _Chunk("https://www.au.bank.in/SOC_CC-MITC(with-Schedule-of-Charges).pdf"),
    ]
    slugs = card_catalog.detect_card_slugs("Compare AU Vetta and AU Altura Plus credit cards")
    assert slugs == ["altura-plus-credit-card", "vetta-credit-card"] or set(slugs) == {"vetta-credit-card", "altura-plus-credit-card"}
    filtered = card_catalog.filter_card_chunks(chunks, slugs)
    urls = [c.url for c in filtered]
    assert not any("traverse" in u for u in urls)
    assert any("vetta" in u for u in urls) and any("SOC_CC-MITC" in u for u in urls)


# ---------- Phase 2: 4-Tier PII Guard ----------
def test_devanagari_mobile_masked_in_base_pii() -> None:
    res = pii.mask("मेरा मोबाइल नंबर ९८७६५४३२१० है")
    assert "9876543210" not in res.text and "९८७६५४३२१०" not in res.text
    assert "phone" in res.found


def test_pii_guard_tier1_gstin_ifsc_pincode_dob_and_safe_banking_numbers() -> None:
    # GSTIN valid mod-36 check digit test
    gst_prefix = "27ABCDE1234F1Z"
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = sum((chars.index(ch) * (1 if i % 2 == 0 else 2)) // 36 + (chars.index(ch) * (1 if i % 2 == 0 else 2)) % 36 for i, ch in enumerate(gst_prefix))
    valid_gstin = gst_prefix + chars[(36 - (total % 36)) % 36]
    assert pii_guard.gstin_valid(valid_gstin)

    async def _run() -> None:
        res = await pii_guard.sanitize(f"GSTIN {valid_gstin}, IFSC AUBL0002011, pincode 302001, DOB 15/08/1990, call 18001200120, FD 500000, age 65")
        assert "gstin" in res.found and valid_gstin not in res.text
        assert "[PAN hidden]" not in res.text  # GSTIN must NOT be half-masked as PAN
        assert "AUBL0002011" in res.text  # IFSC stays visible (public branch code)
        assert "pincode" in res.found and "302001" not in res.text
        assert "dob" in res.found and "15/08/1990" not in res.text
        assert "18001200120" in res.text  # toll-free safe
        assert "500000" in res.text  # banking amount safe
        assert "65" in res.text  # age safe
        # Tier-2 gate skips ML on plain banking query
        assert not pii_guard.needs_ml_scan("What are AU's FD interest rates for 2 years?")
        assert pii_guard.needs_ml_scan("My name is Rohit Sharma and I live in Jaipur")
        assert pii_guard.needs_ml_scan("Rahul Sharma 302001")

    asyncio.run(_run())


def test_pii_guard_tier3_mock_policy_and_reversible_person() -> None:
    class _FakeNER:
        async def detect(self, text: str, *, timeout_s: float = 0.15) -> list[pii_guard.EntitySpan]:
            idx = text.find("Rohit Verma")
            return [pii_guard.EntitySpan(idx, idx + len("Rohit Verma"), "person", "Rohit Verma")] if idx >= 0 else []

    async def _run() -> None:
        t0 = time.perf_counter()
        # Default: irreversible [NAME hidden]
        irrev = await pii_guard.sanitize("My name is Rohit Verma and OTP is 452211", ner=_FakeNER())
        assert "Rohit Verma" not in irrev.text and "452211" not in irrev.text
        assert "[NAME hidden]" in irrev.text and "[OTP hidden]" in irrev.text
        assert irrev.used_ml and (time.perf_counter() - t0) < 0.5

        # Optional reversible PERSON only
        rev = await pii_guard.sanitize("My name is Rohit Verma", ner=_FakeNER(), allow_reversible_person=True)
        assert "[PERSON_1]" in rev.text and "Rohit Verma" not in rev.text
        assert "Rohit Verma" not in rev.search_text and "[PERSON_1]" not in rev.search_text
        restored = rev.restore("Hello [PERSON_1], fake [PERSON_9], [OTP hidden] [1]")
        assert "Rohit Verma" in restored and "[PERSON_9]" not in restored
        assert "[OTP hidden]" in restored and "[1]" in restored  # must keep citations & masks intact!
        rev.clear()
        assert "[PERSON_1]" not in rev.restore("Hi [PERSON_1]")

    asyncio.run(_run())


def test_whole_year_tenure_days_snap_and_explicit_days() -> None:
    """Whole-year drift (e.g. 3*365.25 = 1096 days) must snap to 36 months unless user asked for days."""
    from types import SimpleNamespace

    from saarthi.agent.ledger import EvidenceLedger
    from saarthi.agent.tools import ToolContext, _run_lookup_rate
    from saarthi.rag import rate_tables as rtab

    seen: list[tuple[str, float | int]] = []

    class _FakeTable:
        effective = "01 Jan 2026"
        url = "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"
        variant = "retail"
        rows = []
        yields = {}

        def at_days(self, d: int):
            seen.append(("days", d))
            return None

        def at(self, m: float):
            seen.append(("months", m))
            return None

        def compounding(self, row):
            return 4

    async def _run() -> None:
        orig_tables = rtab.tables_for
        orig_pick = rtab.pick
        rtab.tables_for = lambda *_a, **_kw: asyncio.sleep(0, result=[_FakeTable()])  # type: ignore[assignment]
        rtab.pick = lambda *_a, **_kw: _FakeTable()  # type: ignore[assignment]
        try:
            ctx_yr = ToolContext(reader=SimpleNamespace(), retriever=SimpleNamespace(), cfg={}, ledger=EvidenceLedger(), question="मेरी उम्र 65 साल है। 3 साल की FD पर क्या ब्याज?")
            await _run_lookup_rate({"product": "fd", "tenure_days": 1096, "category": "senior"}, ctx_yr)
            assert seen[-1] == ("months", 36.0)

            ctx_days = ToolContext(reader=SimpleNamespace(), retriever=SimpleNamespace(), cfg={}, ledger=EvidenceLedger(), question="What is the FD rate for 1096 days?")
            await _run_lookup_rate({"product": "fd", "tenure_days": 1096, "category": "regular"}, ctx_days)
            assert seen[-1] == ("days", 1096)
        finally:
            rtab.tables_for = orig_tables  # type: ignore[assignment]
            rtab.pick = orig_pick  # type: ignore[assignment]

    asyncio.run(_run())


def test_xpress_smartloan_synonym_and_bulk_rate_no_chooser() -> None:
    from saarthi.agent import state as ag_state
    from saarthi.rag.verify import product_mismatch

    assert product_mismatch("What is AU credit card Xpress Loan interest rate?", "SMARTLoan on AU Credit Card charges 15% p.a.") is None
    assert product_mismatch("What is AU credit card SmartLoan interest rate?", "Xpress Loan terms and conditions") is None
    assert product_mismatch("What is AU Bank boat loan rate?", "Gold loan rates start at 9.5%") == "boat loan"

    slots = ag_state.BankingSlots(product="fd", amount=50_000_000.0)
    assert ag_state.missing_slots_for("What are the FD interest rates for a 5 crore deposit?", slots, is_followup=False) == []


def test_prior_verified_inr_and_pii_gap_regressions() -> None:
    from saarthi.agent import memory as mem
    from saarthi.security import pii

    turns = [
        {"status": "answered", "verified": True, "a": "At 7.25% p.a., ₹3,00,000 grows to ₹3,46,362."},
        {"status": "not_found", "verified": False, "a": "Could not verify ₹9,99,999 at 12%."},
        {"status": "answered", "verified": False, "a": "Unverified ₹7,77,777."},
    ]
    inr = mem.prior_verified_inr(turns)
    assert 300000.0 in inr and 346362.0 in inr
    assert 999999.0 not in inr and 777777.0 not in inr
    assert 7.25 not in inr  # rates are NEVER added to trusted prose recall pool

    assert mem.should_skip_shortcut("And what would I get on the same FD, and remind me what I told you I wanted to avoid in my first message?", has_history=True)

    # Gap & trap regressions from 28-case stress test
    assert "452211" not in pii.mask("OTP after 5000 debited is 452211").text
    assert "5000" in pii.mask("OTP after 5000 debited is 452211").text
    assert "742" not in pii.mask("742 is written near my card cvv").text
    assert "5678" not in pii.mask("5678 I typed as my mpin").text
    assert "sunshine" not in pii.mask("my password for login is sunshine").text
    assert "500000" in pii.mask("I lost 500000 after sharing the OTP").text
    assert "250000" in pii.mask("I paid 250000 and got no OTP").text


def test_audit_polish_fixes() -> None:
    from saarthi.agent.loop import _sanitize_markdown
    from saarthi.rag import goal_fastpath
    from saarthi.rag.hindi_units import hindi_units

    # RD Hindi disclaimer must not say "FD खुलवाने"
    assert "FD" not in goal_fastpath.T["estimate"]["hi"]
    # Short apostrophe dates & crore in Hindi
    assert hindi_units("1 Jul’26 से 30 Sep’26 तक ₹3 crore") == "1 जुलाई 2026 से 30 सितंबर 2026 तक ₹3 करोड़"
    # Short markdown table row padded cleanly to header column count
    tbl = "| | AU Vetta | AU Altura Plus |\n|---|---|---|\n| Approval | May approve [7][8] |"
    fixed = _sanitize_markdown(tbl)
    assert fixed.splitlines()[-1].count("|") == 4 and fixed.splitlines()[-1].endswith("| — |")


async def test_deterministic_otp_help_reply_zero_llm_variance(indexed) -> None:  # type: ignore[no-untyped-def]
    """OTP 'what should I do' queries must return deterministic safety wording (never reversed)."""
    from saarthi.rag.engine import AskRequest, Engine

    eng = Engine(indexed)
    for q, must in [
        ("मेरा OTP ४५२२११ आया है, क्या करूँ?", "बिना OTP बताए कोई अनजान लेनदेन पूरा नहीं हो सकता"),
        ("I got an OTP 452211, what should I do?", "cannot complete without the OTP"),
        ("Mera OTP 452211 aaya hai, kya karu?", "bina OTP bataye koi anjaan transaction poora nahi ho sakta"),
    ]:
        ans = await eng.ask(AskRequest(question=q, session_id="otp-test"))
        assert ans.status.value == "redirected"
        assert "452211" not in ans.text and "४५२२११" not in ans.text
        assert "डालकर कोई transaction पूरा नहीं होगा" not in ans.text
        assert must in ans.text
