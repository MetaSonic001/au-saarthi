"""The answer's structured blocks: the model plans them, this module checks and builds them.

The model never writes a table itself. It returns a plan:

    {"type": "table", "table": "T1", "highlight": ["S14"]}
    {"type": "conditions", "items": [{"text": "...", "cite": "S20"}]}

and this module turns each into a widget card from the source data itself:

* a table block is the complete source table (evidence.SourceTable), every row cited to its own sentence;
* a conditions block keeps only items whose citation exists; their text is verified with the answer.

Anything that cannot be built (unknown table, condition missing a valid source id) is reported as a problem so the
answer is regenerated, never shown half-built. Numeric calculations are handled separately by `saarthi.calculators`
and `saarthi.agent` (`calc_result` cards).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.conversion.journeys import parse_band
from saarthi.domain import Card
from saarthi.rag.evidence import SourceTable
from saarthi.rag.rate_tables import parse_amount_slab, short_date


# ----------------------------------------------------------------------------------------------------- registration
def register(tables: list[SourceTable], sid_map: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Give every table sentence (rows, notes, effective line) a source id the model can cite, reusing the id a
    retrieved sentence already has. Returns the TABLES payload and sentence-id → source-id."""
    sid_of = {v["sentence"].id: k for k, v in sid_map.items()}
    n = max((int(k[1:]) for k in sid_map if k[1:].isdigit()), default=0)

    def sid(sentence: Any, chunk: Any) -> str:
        nonlocal n
        if sentence.id not in sid_of:
            n += 1
            k = f"S{n}"
            sid_map[k] = {"text": sentence.text, "sentence": sentence, "chunk": chunk}
            sid_of[sentence.id] = k
        return sid_of[sentence.id]

    payload = []
    for t in tables:
        rows = [{"id": sid(r.sentence, r.chunk), "cells": r.cells} for r in t.rows]
        notes = [{"id": sid(s, c), "text": s.text[:300]} for s, c in t.notes[:12]]
        for text in getattr(t, "moved_text", [])[:4]:
            # a long methodology cell repeated on every row: cite the first row carrying it
            src = next((r for r in t.rows if text in r.sentence.text), None)
            if src:
                notes.append({"id": sid(src.sentence, src.chunk), "text": text[:400]})
        item: dict[str, Any] = {
            "id": t.id,
            "page": t.title,
            "section": t.section,
            "columns": t.columns,
            "rows": rows,
            "notes": notes,
        }
        if t.effective and t.effective_ref:
            item["effective"] = t.effective
            item["effective_id"] = sid(*t.effective_ref)
        item["kind"] = table_kind(t)
        payload.append(item)
    return payload, sid_of


def table_kind(t: SourceTable) -> str:
    """'amount_slabs', 'tenure_bands' or 'other', from the first column's cells."""
    firsts = [r.cells[0] for r in t.rows if r.cells]
    if firsts and sum(parse_amount_slab(c) is not None for c in firsts) >= 0.6 * len(firsts):
        return "amount_slabs"
    if firsts and sum(parse_band(c) is not None for c in firsts) >= 0.6 * len(firsts):
        return "tenure_bands"
    return "other"


# ----------------------------------------------------------------------------------------------------- planning
@dataclass
class Plan:
    blocks: list[dict[str, Any]] = field(default_factory=list)  # checked blocks, in order
    problems: list[str] = field(default_factory=list)
    sids: list[str] = field(default_factory=list)  # every source id the blocks cite, in order
    verify_texts: list[str] = field(default_factory=list)  # block text the verifier must check (conditions)


def plan(
    raw: Any,
    tables: list[SourceTable],
    sid_of: dict[str, str],
    sid_map: dict[str, dict[str, Any]],
) -> Plan:
    """Check the model's `table` and `conditions` blocks and build a verified Plan."""
    p = Plan()
    by_id = {t.id: t for t in tables}
    if not isinstance(raw, list):
        raw = []
    seen_tables: set[str] = set()
    for b in raw[:6]:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "table":
            t = by_id.get(str(b.get("table")))
            if not t:
                p.problems.append(f"table block names unknown table {b.get('table')!r}")
                continue
            if t.id in seen_tables:
                continue
            seen_tables.add(t.id)
            hl = [h for h in (b.get("highlight") or []) if isinstance(h, str)]
            p.blocks.append({"type": "table", "table": t, "highlight": hl})
            p.sids += [s for s in (sid_of.get(r.sentence.id) for r in t.rows) if s]
            if t.effective_ref and (e := sid_of.get(t.effective_ref[0].id)):
                p.sids.append(e)
        elif kind == "conditions":
            items = []
            for it in (b.get("items") or [])[:4]:
                if not isinstance(it, dict) or not str(it.get("text", "")).strip():
                    continue
                cite = it.get("cite")
                if not (isinstance(cite, str) and cite in sid_map):
                    p.problems.append(f"condition without a valid source id: {str(it.get('text'))[:60]!r}")
                    continue
                text = re.sub(r"\s*[\[【〔]\s*S\d+\s*[\]】〕]", "", str(it["text"])).strip()
                items.append({"text": text, "cite": cite})
                p.verify_texts.append(f"{text} [{cite}]")
                p.sids.append(cite)
            if items:
                p.blocks.append({"type": "conditions", "items": items})
    return p


# ----------------------------------------------------------------------------------------------------- cards
def cards(p: Plan, order: dict[str, int], sid_of: dict[str, str]) -> list[Card]:
    out: list[Card] = []

    def n(sid: str | None) -> int | None:
        return order.get(sid) if sid else None

    for b in p.blocks:
        if b["type"] == "table":
            t: SourceTable = b["table"]
            hl = set(b.get("highlight") or [])
            rows = []
            for r in t.rows:
                s = sid_of.get(r.sentence.id)
                rows.append({"cells": [{"text": c} for c in r.cells], "cite": n(s), "highlight": s in hl})
            notes: list[dict[str, Any]] = []
            data = {
                "columns": t.columns,
                "rows": rows,
                "notes": notes,
                "source": {
                    "title": t.title,
                    "url": t.url,
                    "effective": short_date(t.effective) if t.effective else None,
                    "cite": n(sid_of.get(t.effective_ref[0].id)) if t.effective_ref else None,
                },
            }
            out.append(Card(type="table", title=t.heading, data=data))
        elif b["type"] == "conditions":
            out.append(Card(type="conditions", title="", data={"items": [{"text": i["text"], "cite": n(i["cite"])} for i in b["items"]]}))
    return out
