"""Wave 2B agentic layer: bounded tool-calling loop, tool guard, evidence ledger, and session slots."""

from saarthi.agent.guard import GuardResult, ToolGuard
from saarthi.agent.ledger import EvidenceLedger, ToolEvidence
from saarthi.agent.loop import AgentOutcome, AgentRunner, should_run_agent
from saarthi.agent.state import (
    BankingSlots,
    PendingClarification,
    build_clarification,
    extract_category,
    extract_slots_from_text,
    is_slot_followup,
    load_pending,
    load_slots,
    merge_slots,
    missing_slots_for,
    save_slots,
)
from saarthi.agent.tools import LookupRateInput, SearchAuInput, ToolContext, agent_tool_schemas, build_tool_guard, execute_agent_tool

__all__ = [
    "AgentOutcome",
    "AgentRunner",
    "BankingSlots",
    "EvidenceLedger",
    "GuardResult",
    "LookupRateInput",
    "PendingClarification",
    "SearchAuInput",
    "ToolContext",
    "ToolEvidence",
    "ToolGuard",
    "agent_tool_schemas",
    "build_clarification",
    "build_tool_guard",
    "execute_agent_tool",
    "extract_category",
    "extract_slots_from_text",
    "is_slot_followup",
    "load_pending",
    "load_slots",
    "merge_slots",
    "missing_slots_for",
    "save_slots",
    "should_run_agent",
]
