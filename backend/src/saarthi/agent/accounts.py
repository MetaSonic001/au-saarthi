"""`compare_accounts`: every savings or current account AU has, with the balance its own page says to keep.

A search returns the passages closest to the question, so an answer named the two or three accounts it happened to find.
A list is complete only when it is read from the site's structure. Nothing about any account is typed in here.
"""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from saarthi.agent import catalog
from saarthi.domain import Card, Chunk, Sentence
from saarthi.rag.verify import number_values

if TYPE_CHECKING:
    from saarthi.agent.ledger import ToolEvidence
    from saarthi.agent.tools import ToolContext

DESCRIPTION = (
    "Every AU savings or current account with the balance its page says to keep, lowest first. Use it to introduce or "
    "compare accounts, for zero-balance accounts, or to see which accounts a balance qualifies for."
)
_BALANCE = re.compile(r"\b(?:balance|AMB|AQB)\b", re.I)
_RULE = re.compile(r"\b(?:zero|no|nil|minimum|average|maintain\w*)\b", re.I)
# sentences about something else that also mention a balance: headings, cash limits, what happens when it is not kept
_ASIDE = re.compile(r"[?:]$|^\W*e\.g\.|cash deposit|free limit|complimentary limit|family member|charged at|times of|as per program|not maintained", re.I)
_NONE = re.compile(r"\b(?:zero|no|nil|without a)\s+(?:minimum\s+|average\s+)?(?:monthly\s+)?(?:minimum\s+)?balance\b", re.I)
_HEAD = {"en": ("Account", "Balance to keep"), "hi": ("खाता", "कितना बैलेंस रखना है"), "hinglish": ("Account", "Kitna balance rakhna hai")}


class CompareAccountsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["savings", "current"] = Field(..., description="Which accounts.")
    balance: float | None = Field(default=None, ge=0, le=1e11, description="The balance in INR the customer can keep, only if they said it.")


def _name(url: str) -> str:
    """The account's name from its address: page titles are written for search engines ("High Interest Rate Savings Account Online")."""
    words = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].split("-")
    return " ".join(w.upper() if w in ("au", "nri", "bsbda") else w.capitalize() for w in words).removeprefix("AU ")


def balance_rule(chunks: list[Chunk]) -> tuple[Sentence, Chunk, float] | None:
    """(sentence, passage, rupees to keep) from an account's page: 0 for none, the smallest when it gives a choice."""
    for c in chunks:
        for s in c.sentences:
            if len(s.text) > 170 or not (_BALANCE.search(s.text) and _RULE.search(s.text)) or _ASIDE.search(s.text):
                continue
            if rupees := number_values(s.text)[1]:
                return s, c, min(rupees)
            if _NONE.search(s.text):
                return s, c, 0.0
    return None


async def run(a: CompareAccountsInput, ctx: ToolContext) -> ToolEvidence:
    from saarthi.agent.bank_tools import _chunks, _pages_under

    product = catalog.get(a.kind)
    root = product.page if product else ""
    urls = [u for u, _ in await _pages_under(ctx, [root], limit=60) if u.count("/") == root.count("/") + 1]
    found: dict[frozenset[str], tuple[str, tuple[Sentence, Chunk, float] | None]] = {}
    for url, chunks in zip(urls, await asyncio.gather(*(_chunks(ctx, u) for u in urls)), strict=True):
        name, rule = _name(url), balance_rule(chunks)
        key = frozenset(name.lower().split()) - {"savings", "account", "accounts", "current"} or frozenset([name])  # AU has two pages for some
        if chunks and (key not in found or (rule and not found[key][1])):
            found[key] = (name, rule)
    if len(found) < 2:
        return ctx.ledger.add_tool("compare_accounts", a.model_dump(), f"No list of {a.kind} accounts could be read. Use search_au.", data={"accounts": []})
    stated = sorted(((n, r) for n, r in found.values() if r), key=lambda x: x[1][2])
    silent = [n for n, r in found.values() if not r]
    rows = [{"id": ctx.ledger.add_source(s, c), "account": n, "keep_inr": v, "page_says": s.text.strip(" ·•*")} for n, (s, c, v) in stated]
    free = sum(1 for r in rows if r["keep_inr"] == 0)
    counts = {float(len(found)), float(len(rows)), float(free)}
    summary = f"AU's website has {len(found)} {a.kind} accounts; {free} say no balance has to be kept."
    if a.balance is not None:
        fits = sum(1 for r in rows if float(r["keep_inr"]) <= a.balance)
        counts.add(float(fits))
        summary += f" A balance of {a.balance:.0f} meets the rule of {fits} of the {len(rows)} that state one."
    head = _HEAD.get(ctx.lang, _HEAD["en"])
    return ctx.ledger.add_tool(
        "compare_accounts",
        a.model_dump(exclude_none=True),
        summary,
        data={
            "accounts": rows,
            "not_stated": silent,
            "note": "Some are only for certain customers (their names say whom). The customer sees this whole list as a table.",
        },
        verified_numbers=counts | {float(r["keep_inr"]) for r in rows},
        source_ids=[r["id"] for r in rows],
        card=Card(type="table", title=product.name if product else "", data={"columns": list(head), "rows": [[r["account"], r["page_says"]] for r in rows]}),
    )
