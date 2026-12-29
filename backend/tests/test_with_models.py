"""The real embedding model, AU's published data and the real name-and-address finder. No language model, no key, no cost.

Runs in CI's `models` job. Here: load a data snapshot into SAARTHI_DATA_DIR (docs/CI_CD.md), then set SAARTHI_MODEL_TESTS=1.
The figures belong to the snapshot named by DATA_TAG in .github/workflows/ci.yml: change them together.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

from saarthi import privacy
from saarthi.providers.llm import FakeLLM

pytestmark = [
    pytest.mark.skipif(not os.environ.get("SAARTHI_MODEL_TESTS"), reason="needs the models and a data snapshot"),
    pytest.mark.asyncio(loop_scope="module"),
]

ANSWERS = [
    ("What is the FD rate for 1 year?", ["6.35%", "6.85%"]),
    ("What is the highest FD rate?", ["7.60%", "8.10%", "24 months 1 day"]),
    ("My mother is 65. Where should I put her 10 lakh?", ["8.10%", "₹12,21,985"]),
    ("मेरी माँ 65 साल की हैं, 10 लाख कहाँ रखें?", ["8.10%", "₹12,21,985"]),
    ("If I invest ₹1 lakh in an FD for 5 years, how much interest will I earn before and after tax?", ["6.75%", "₹39,750", "before tax"]),
    ("RD of 5000 per month for 2 years, how much will I get?", ["7.25%", "₹1,29,437"]),
    ("5 lakh in savings account, how much interest?", ["₹13,000"]),
    ("What interest rates does AU charge on different types of loans?", ["by loan type"]),
    ("loan ke rates kya hain?", ["loan type"]),
    ("Which credit cards does AU Bank offer?", ["27 credit cards", "Altura", "Zenith"]),
]
HIDDEN = [
    ("My name is Priya Sharma and I live at 14 Shanti Nagar, Jaipur 302001. What is the FD rate?", ["Priya", "Shanti Nagar"], "FD rate"),
    ("मेरा नाम रमेश कुमार है, मुझे होम लोन चाहिए", ["रमेश"], "होम लोन"),
    ("mera naam Suresh Patel hai, savings account kholna hai", ["Suresh"], "savings account"),
    ("I am Anita Desai, born on 12/04/1988, need a credit card", ["Anita", "12/04"], "credit card"),
    ("My OTP is 482913, what is the FD rate?", ["482913"], "FD rate"),
]
KEPT = [
    "Compare AU Royale and AU Vikaas savings accounts",
    "What is the FD rate for 2 years on 5 lakh?",
    "Which branch is near Malviya Nagar Jaipur?",
    "होम लोन की ब्याज दर क्या है?",
    "My salary is 80,000, how much home loan can I get?",
]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def engine() -> AsyncIterator[Any]:
    from saarthi.assistant import build
    from saarthi.runtime import build_runtime

    rt = await build_runtime(llm=FakeLLM())
    e = build(rt)
    await rt.vectors.warm()
    await e.sync(True)
    yield e
    await rt.aclose()


@pytest.mark.parametrize(("question", "expected"), ANSWERS)
async def test_product_answers_come_from_aus_tables(engine: Any, question: str, expected: list[str]) -> None:
    from saarthi.assistant import AskRequest

    a = await engine.ask(AskRequest(question=question, session_id=f"ci-{ANSWERS.index((question, expected))}", channel="test"))
    assert a.status.value == "answered" and a.citations, a.text
    assert [w for w in expected if w not in a.text] == [], a.text


@pytest.mark.parametrize(("text", "secrets", "stays"), HIDDEN)
async def test_personal_details_are_hidden(engine: Any, text: str, secrets: list[str], stays: str) -> None:
    assert engine.rt.pii is not None, "the name and address finder did not load"
    masked = privacy.mask(text, model=engine.rt.pii).text
    assert [s for s in secrets if s in masked] == [], masked
    assert stays in masked


@pytest.mark.parametrize("text", KEPT)
async def test_ordinary_questions_are_left_alone(engine: Any, text: str) -> None:
    assert privacy.mask(text, model=engine.rt.pii).text == text
