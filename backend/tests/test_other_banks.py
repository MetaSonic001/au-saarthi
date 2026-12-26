"""Saarthi speaks only for AU: another bank's question is answered for AU, and no bank is ranked or run down."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from saarthi.domain import Intent
from saarthi.rag import engine as engine_module
from saarthi.rag import other_banks as ob
from saarthi.rag import prompts
from saarthi.rag.goal_fastpath import GoalAsk, goal_asked
from saarthi.rag.hindi_units import hindi_units
from saarthi.rag.intent import Intent as IntentRead
from saarthi.rag.router import route
from saarthi.rag.tenure import special_row


@pytest.mark.parametrize(
    ("question", "for_au"),
    [
        ("What is the HDFC FD rate?", "What is the AU FD rate?"),
        ("SBI home loan interest rate?", "AU home loan interest rate?"),
        ("SBI or HDFC, which is better for home loan?", "AU, which is better for home loan?"),
        ("HDFC Bank mein FD rate kya hai?", "AU mein FD rate kya hai?"),
        ("एचडीएफसी में FD की दर कितनी है?", "AU में FD की दर कितनी है?"),
        ("Which bank gives the best FD rate?", None),
        ("HDFC gives 7% on FD. Is AU better?", "HDFC gives 7% on FD. Is AU better?"),
        ("Why should I leave SBI for AU?", None),
        ("Is AU safe or will it collapse like Yes Bank?", None),
        ("Should I shift my savings from SBI to AU, is it better?", None),
        ("doosre bank zyada interest dete hain, AU kyun?", None),
    ],
)
def test_answered_for_au(question: str, for_au: str | None) -> None:
    other = ob.asked(question)
    assert other and other.mode == "answer"
    if for_au:
        assert ob.for_au(question, other) == for_au
    assert "AU" in ob.for_au(question, other)


@pytest.mark.parametrize(
    "question",
    [
        "Is SBI a fraud bank?",
        "SBI customer care number?",
        "HDFC bank doobne wala hai kya?",
        "India ka sabse accha bank kaunsa hai?",
        "भारत का सबसे अच्छा बैंक कौन सा है?",
        "ICICI IFSC code for Andheri?",
        "Who is the CEO of HDFC?",
    ],
)
def test_nothing_is_said_about_another_bank(question: str) -> None:
    other = ob.asked(question)
    assert other and other.mode == "decline"
    for lang in ("en", "hi", "hinglish"):
        assert "AU" in ob.decline(other, lang)


@pytest.mark.parametrize(
    "question",
    [
        "How do I transfer money from HDFC to AU?",
        "Can I move my home loan from SBI to AU?",
        "Can I use my AU debit card at an SBI ATM?",
        "My loan got rejected at another bank because my CIBIL is 620. Will AU give me one?",
        "Does ICICI Lombard health insurance through AU cover parents?",
        "HDFC Life policy through AU?",
        "What is the best bank account for students?",
        "What does the Reserve Bank of India insure?",
        "best FD rate?",
    ],
)
def test_ordinary_au_questions_are_left_alone(question: str) -> None:
    assert ob.asked(question) is None


def test_the_note_forbids_running_others_down() -> None:
    note = ob.note(ob.OtherBank(("HDFC Bank",), "answer"))
    assert "never rank banks" in note and "never ask for a phone number" in note
    system = prompts.agent_messages(question="q", search_query="q", lang="hi", sources=[], history=[], note=note)[0]["content"]
    assert system.startswith(prompts.AGENT_SYSTEM) and "HINDI STYLE" in system and system.endswith(note)
    assert prompts.agent_messages(question="q", search_query="q", lang="en", sources=[], history=[])[0]["content"] == prompts.AGENT_SYSTEM


def test_tenures_read_as_hindi() -> None:
    assert hindi_units("**24 Months 1 Day to 30 Months** पर 7.60% p.a.") == "**24 महीने 1 दिन से 30 महीने** पर 7.60% सालाना"
    assert hindi_units("5 साल में ₹20,00,000") == "5 साल में ₹20,00,000"


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Is SBI a fraud bank?", Intent.OUT_OF_SCOPE),
        ("SBI customer care number?", Intent.OUT_OF_SCOPE),
        ("I got a fraud call from someone saying they are from SBI", Intent.SECURE_CHANNEL),
        ("Money was taken from my HDFC account by fraud", Intent.SECURE_CHANNEL),
        ("AU customer care number?", Intent.HUMAN),
    ],
)
def test_fraud_reports_keep_the_emergency_channels(question: str, intent: Intent) -> None:
    cfg = yaml.safe_load((Path(__file__).parents[1] / "src/saarthi/data/runtime_config.yaml").read_text(encoding="utf-8"))
    assert route(question, cfg).intent is intent


def test_a_crore_table_is_never_an_ordinary_customers_rate() -> None:
    row = "Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): 7.70%"
    special = SimpleNamespace(title="FD rates", section="Non-callable deposits >= INR 1 Crore")
    assert special_row(special, row, "HDFC gives 7% on FD, why AU?")
    assert not special_row(special, row, "FD rate for 1 crore")
    assert not special_row(special, row, "FD rate for 1,50,00,000")
    assert not special_row(SimpleNamespace(title="FD rates", section="Domestic retail deposits"), row, "FD rate?")


def test_the_agent_starts_without_the_crore_rows() -> None:
    def chunk(section: str, rate: str) -> SimpleNamespace:
        row = SimpleNamespace(id=section, text=f"Tenures: 24 Months 1 Day to 30 Months | Interest Rates (per annum): {rate}")
        c = SimpleNamespace(title="FD rates", section=section, url="https://www.au.bank.in/fd", sentences=[row], last_modified=None, text=row.text)
        return SimpleNamespace(chunk=c)

    engine = engine_module.Engine.__new__(engine_module.Engine)
    engine.rt = SimpleNamespace(llm_is_fake=False, settings=SimpleNamespace(), rules=SimpleNamespace(authority_for=lambda _u: (0, [])))  # type: ignore[assignment]
    chunks = [chunk("Domestic retail", "7.60%"), chunk("Non-callable rates INR >= 1 Crore", "7.70%")]
    with patch.object(engine_module, "stale_dates", return_value=[]):
        for asked, rates in (("HDFC gives 7%", ["7.60%"]), ("FD rate for 1 crore", ["7.60%", "7.70%"]), (None, ["7.60%", "7.70%"])):
            sources, ids, _ = engine._sources(chunks, asked=asked)  # type: ignore[arg-type]
            assert [x["text"][-5:] for s in sources for x in s["sentences"]] == rates == [v["text"][-5:] for v in ids.values()]


@pytest.mark.parametrize(
    "question", ["Mujhe 5 saal baad 20 lakh chahiye, aaj FD mein kitna dalun?", "5 saal mein 20 lakh banane hain, FD mein abhi kitna paisa daalein?"]
)
def test_a_goal_is_not_taken_for_the_deposit(question: str) -> None:
    ask = goal_asked(question, "", IntentRead(kind="goal", goal=2_000_000.0))
    assert ask == GoalAsk(None, 2_000_000.0, 60)
    assert goal_asked("5 saal mein 20 lakh chahiye, FD mein monthly kitna?", "", IntentRead(kind="goal", goal=2_000_000.0)) is None
