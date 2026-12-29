"""Customers who write in Tamil, Telugu, Kannada or another Indian language get the same facts and warnings, in their language."""

from __future__ import annotations

from typing import Any

import pytest

from saarthi.agent.ledger import EvidenceLedger
from saarthi.agent.tools import ToolContext, _run_lookup_rate, build_tool_guard, execute_agent_tool
from saarthi.assist import gather
from saarthi.assist.service import Assistant, Usage
from saarthi.providers.llm import FakeLLM, LLMResult
from tests.test_assist import gate

KANNADA = "ವೈಯಕ್ತಿಕ ಸಾಲದ ಬಡ್ಡಿ ದರ ವರ್ಷಕ್ಕೆ 11.50% ರಿಂದ 26.00% ಇದೆ. [S1]\n"
LOAN_ROW = "Personal loan interest rate: 11.50% to 26.00% per annum"


def test_a_right_rate_in_kannada_is_not_taken_out() -> None:
    """The check that a source is about the same product cannot read "loan" in Kannada letters, so it stands aside."""
    g = gate(LOAN_ROW, question="ವೈಯಕ್ತಿಕ ಸಾಲದ ಬಡ್ಡಿ ದರ ಎಷ್ಟು?", about="", reply_in="Kannada")
    assert "11.50%" in g.feed(KANNADA) + g.close() and not g.held


def test_a_wrong_rate_in_kannada_is_still_taken_out() -> None:
    g = gate(LOAN_ROW, question="ವೈಯಕ್ತಿಕ ಸಾಲದ ಬಡ್ಡಿ ದರ ಎಷ್ಟು?", about="", reply_in="Kannada")
    assert "9.50%" not in g.feed(KANNADA.replace("11.50", "9.50")) + g.close() and g.held


def _ctx(question: str, reader: Any = None) -> ToolContext:
    from saarthi.ops.config_store import default_config

    return ToolContext(reader=reader, retriever=None, cfg=default_config(), ledger=EvidenceLedger(), question=question, customer_text=question)  # type: ignore[arg-type]


async def test_the_regular_rate_comes_with_the_senior_one(indexed: Any) -> None:
    """Without it the model wrote that seniors get the same."""
    done = await _run_lookup_rate({"product": "fd", "tenure_months": 24}, _ctx("FD rate for 2 years", Assistant(indexed).pages))
    assert done.data["rate_pct"] == 7.00 and done.data["senior"]["rate_pct"] == 7.50
    assert "7.50%" in done.summary and done.data["senior"]["source_id"] in done.summary


async def test_a_return_nobody_named_is_not_assumed() -> None:
    """A SIP over 10 years was drawn at 1%, because small numbers counted as "close enough" to what was said."""
    ask = {"monthly": 3000, "years": 10, "assumed_return_pct": 1.0}
    done = await execute_agent_tool("sip_projection", ask, _ctx("₹3,000 a month in a SIP for 10 years?"), build_tool_guard())
    assert done.error == "input_not_given"
    done = await execute_agent_tool(
        "sip_projection", {**ask, "assumed_return_pct": 12}, _ctx("₹3,000 a month in a SIP for 10 years at 12%?"), build_tool_guard()
    )
    assert done.error is None


class Says(FakeLLM):
    def __init__(self, reply: str) -> None:
        super().__init__()
        self.reply = reply

    async def chat(self, messages: Any, **kw: Any) -> LLMResult:  # type: ignore[override]
        self.calls.append({"messages": messages})
        return LLMResult(text=self.reply, model="m")


WARNING = "This looks like a scam. Don't share the OTP. Call 1930."


@pytest.mark.parametrize(
    ("reply", "used"),
    [
        ("இது மோசடி போல் தெரிகிறது. OTP பகிர வேண்டாம். 1930 அழைக்கவும்.", True),
        ("இது மோசடி போல் தெரிகிறது. OTP பகிர வேண்டாம்.", False),  # the number to call is gone
        ("This looks like a scam. Call 1930.", False),
    ],
)
async def test_our_own_warnings_are_said_in_their_language(indexed: Any, reply: str, used: bool) -> None:
    indexed.llm = Says(reply)
    said = await Assistant(indexed)._in_their_language(WARNING, "Tamil", Usage())
    assert said == (reply if used else WARNING)


async def test_what_the_model_wrote_in_their_language_is_left_alone(indexed: Any) -> None:
    indexed.llm = Says("never used")
    text = "ஆண்டுக்கு 6.35% வட்டி கிடைக்கும். [1]"
    assert await Assistant(indexed)._in_their_language(text, "Tamil", Usage()) == text and not indexed.llm.calls
    assert gather.other_language(text) == "Tamil" and gather.other_language("एफडी की दर") == ""


async def test_someone_under_18_gets_no_steps_for_a_card_in_hindi(indexed: Any) -> None:
    """Asked in English this was refused; the Hindi word for "apply" was not known."""
    from tests.test_assist import ask

    await ask(indexed, ["never used"], "मेरी उम्र 16 साल है।", session_id="minor")
    ans, _, _ = await ask(indexed, ["Choose Apply Now in the app. [S1]"], "मुझे क्रेडिट कार्ड के लिए आवेदन करना है, लिंक दो।", session_id="minor")
    assert "Apply Now" not in ans.text and "18" in ans.text and not ans.actions
