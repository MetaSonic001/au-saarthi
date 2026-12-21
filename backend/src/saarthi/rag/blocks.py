"""The answer's structured blocks: the model plans them, this module checks and builds them.

The model never writes a table or a figure it computed. It returns a plan:

    {"type": "table", "table": "T1", "highlight": ["S14"]}
    {"type": "calculation", "id": "C1", "kind": "balance_interest", "table": "T1", "inputs": {...}, "cite": "S19"}
    {"type": "conditions", "items": [{"text": "...", "cite": "S20"}]}

and this module turns each into a widget card from the source data itself:

* a table block is the complete source table (evidence.SourceTable), every row cited to its own sentence;
* a calculation block runs rag/calc.py on that table's rows and the customer's inputs; its result references
  ({C1.total}) are filled into the answer text only after the text passed verification;
* a conditions block keeps only items whose citation exists; their text is verified with the answer.

Anything that cannot be built (unknown table, wrong kind of table for the calculation, missing input, a reference to
a calculation that does not exist) is reported as a problem so the answer is regenerated, never shown half-built.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.domain import Card
from saarthi.rag import calc
from saarthi.rag.evidence import SourceTable
from saarthi.rag.rate_tables import implied_compounding, short_date

_RATE_COL = r"rate|interest|roi|p\.?a\.?"
_YIELD_COL = r"yield|annuali[sz]ed"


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
        for i, text in enumerate(getattr(t, "moved_text", [])[:4]):
            # a long methodology cell repeated on every row: cite the first row carrying it
            src = next((r for r in t.rows if text in r.sentence.text), None)
            if src:
                notes.append({"id": sid(src.sentence, src.chunk), "text": text[:400]})
        item: dict[str, Any] = {"id": t.id, "page": t.title, "section": t.section, "columns": t.columns, "rows": rows, "notes": notes}
        if t.effective and t.effective_ref:
            item["effective"] = t.effective
            item["effective_id"] = sid(*t.effective_ref)
        item["kind"] = table_kind(t)
        payload.append(item)
    return payload, sid_of


def table_kind(t: SourceTable) -> str:
    """'amount_slabs', 'tenure_bands' or 'other', from the first column's cells (for the model and the calculator)."""
    firsts = [r.cells[0] for r in t.rows if r.cells]
    if firsts and sum(calc.amount_range(c) is not None for c in firsts) >= 0.6 * len(firsts):
        return "amount_slabs"
    from saarthi.conversion.journeys import parse_band

    if firsts and sum(parse_band(c) is not None for c in firsts) >= 0.6 * len(firsts):
        return "tenure_bands"
    return "other"


def calc_rows(t: SourceTable, sid_of: dict[str, str], column: str | None = None) -> list[tuple[str, str, str | None, str | None]]:
    """(first cell, rate cell, source id, yield cell) per row. `column` picks a rate column by (part of) its label when
    a table has several (e.g. resident vs senior-citizen payout rates)."""
    rate_i = None
    if column:
        want = column.lower().strip()
        rate_i = next((i for i, c in enumerate(t.columns) if i > 0 and (want in c.lower() or c.lower() in want)), None)
    if rate_i is None:
        rate_i = next((i for i, c in enumerate(t.columns) if i > 0 and re.search(_RATE_COL, c, re.I) and not re.search(_YIELD_COL, c, re.I)), None)
    if rate_i is None:
        rate_i = next((i for i in range(1, len(t.columns)) if all("%" in r.cells[i] for r in t.rows if r.cells[i])), None)
    if rate_i is None:
        return []
    y_i = next((i for i, c in enumerate(t.columns) if re.search(_YIELD_COL, c, re.I)), None)
    return [(r.cells[0], r.cells[rate_i], sid_of.get(r.sentence.id), r.cells[y_i] if y_i is not None else None) for r in t.rows]


# ----------------------------------------------------------------------------------------------------- planning
@dataclass
class Plan:
    blocks: list[dict[str, Any]] = field(default_factory=list)  # checked blocks, in order
    calcs: dict[str, calc.Calculation] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    sids: list[str] = field(default_factory=list)  # every source id the blocks cite, in order
    verify_texts: list[str] = field(default_factory=list)  # block text the verifier must check (conditions)


def _num(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.strip():
        a = calc.parse_amount(v)
        return a
    return None


def plan(
    raw: Any,
    tables: list[SourceTable],
    sid_of: dict[str, str],
    sid_map: dict[str, dict[str, Any]],
    answer_text: str,
    asked_amount: float | None = None,
) -> Plan:
    """Check the model's blocks and build them. asked_amount: the customer's own amount in the question; when a slab
    table applies to it, the answer must show the calculation (a single slab rate is not what that amount earns)."""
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
        elif kind == "calculation":
            cid = str(b.get("id") or f"C{len(p.calcs) + 1}")
            t = by_id.get(str(b.get("table")))
            if not t:
                p.problems.append(f"calculation {cid} names unknown table {b.get('table')!r}")
                continue
            inputs = b.get("inputs") or {}
            try:
                c = _run(str(b.get("kind")), t, inputs, sid_of)
            except calc.CalcError as e:
                p.problems.append(f"calculation {cid} ({b.get('kind')} on {t.id}): {e}")
                continue
            cite = b.get("cite")
            if isinstance(cite, str) and cite in sid_map:
                c.cites.append(cite)
                c.steps.insert(0, calc.Step(_method_line(c, sid_map[cite]["text"]), cite))
            c.source = {"title": t.title, "url": t.url, "effective": short_date(t.effective) if t.effective else None, "section": t.heading}  # type: ignore[attr-defined]
            p.calcs[cid] = c
            p.blocks.append({"type": "calculation", "id": cid, "calc": c})
            p.sids += c.cites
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
    if asked_amount and not p.calcs and any(table_kind(t) == "amount_slabs" for t in tables):
        t = next(t for t in tables if table_kind(t) == "amount_slabs")
        p.problems.append(
            f"the customer gave their own amount and {t.id} is a slab table: add a calculation block (balance_interest on {t.id}) and give its result first"
        )
    refs = {cid for cid, _ in calc.REF.findall(answer_text)}
    for cid in p.calcs:
        if cid not in refs:
            p.problems.append(f"calculation {cid} is never referred to in answer: give its result, e.g. {{{cid}.total}}, in the first sentence")
    for cid, key in calc.REF.findall(answer_text):
        c = p.calcs.get(cid)
        if not c:
            p.problems.append(f"answer refers to {{{cid}.{key}}} but there is no calculation {cid}")
        elif key not in c.values:
            p.problems.append(f"{{{cid}.{key}}} is not a result of {c.kind}; use one of {sorted(c.values)}")
    return p


def _method_line(c: calc.Calculation, note: str) -> str:
    note = re.sub(r"^[\s*^#\-•]+", "", note).strip()
    return f"How the bank applies it: {note[:220]}{'…' if len(note) > 220 else ''}"


def _run(kind: str, t: SourceTable, inputs: dict[str, Any], sid_of: dict[str, str]) -> calc.Calculation:
    rows = calc_rows(t, sid_of, str(inputs.get("column") or "") or None)
    if not rows:
        raise calc.CalcError("this table has no rate column")
    if kind == "balance_interest":
        bal = _num(inputs.get("balance") or inputs.get("amount"))
        if not bal:
            raise calc.CalcError("needs inputs.balance")
        days = int(_num(inputs.get("days")) or 365)
        method = "flat" if str(inputs.get("method", "incremental")).lower().startswith("flat") else "incremental"
        slabs = calc.rows_with_amount_ranges(rows)
        # The table's own evidence decides the method when it can: a note saying slabs are "incremental" covers the
        # rows without a footnote mark; a row marked (*, ^, #) follows its own note, which the model must read.
        notes = " ".join([s.text for s, _ in t.notes] + list(getattr(t, "moved_text", [])))
        row = next((r for r in slabs if r.lo <= bal < r.hi), None)
        if row and re.search(r"\bincremental\b", notes, re.I) and not re.search(r"[*^#†]", row.rate_text + next((c for c, rc, _, _ in rows if c == row.label), "")):
            marked = any(re.search(r"[*^#†]", rc) for c, rc, _, _ in rows if c == row.label)
            if not marked:
                method = "incremental"
        return calc.balance_interest(slabs, bal, method=method, days=max(1, min(days, 3650)))
    if kind in ("deposit_maturity", "recurring_deposit", "periodic_payout"):
        band_rows = calc.rows_with_tenure_bands(rows)
        if not band_rows:
            raise calc.CalcError("this table has no tenure bands")
        months = _num(inputs.get("months"))
        if kind == "deposit_maturity":
            amount = _num(inputs.get("amount"))
            if not amount or not months:
                raise calc.CalcError("needs inputs.amount and inputs.months")
            row = next((r for r in band_rows if r.lo - 1e-6 <= months <= r.hi + 1e-6), None)
            n = _periods(band_rows, row)
            return calc.deposit_maturity(band_rows, amount, months, periods_per_year=n)
        if kind == "recurring_deposit":
            monthly = _num(inputs.get("monthly") or inputs.get("amount"))
            if not monthly or not months:
                raise calc.CalcError("needs inputs.monthly and inputs.months")
            return calc.recurring_deposit(band_rows, monthly, int(round(months)))
        amount = _num(inputs.get("amount"))
        if not amount:
            raise calc.CalcError("needs inputs.amount")
        per_year = int(_num(inputs.get("per_year")) or 12)
        return calc.periodic_payout(band_rows, amount, months, per_year=4 if per_year == 4 else 12)
    raise calc.CalcError(f"unknown calculation kind {kind!r}")


def _periods(rows: list[calc.TableRow], row: calc.TableRow | None) -> int:
    """Compounding per year as the table's own yield column implies it (the row's, else the table's usual), else 4."""
    for r in [row, *rows]:
        if r and r.yield_rate and r.rate:
            n = implied_compounding(r.rate, r.yield_rate)
            if n:
                return n
    return 4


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
            notes = []
            data = {
                "columns": t.columns,
                "rows": rows,
                "notes": notes,
                "source": {"title": t.title, "url": t.url, "effective": short_date(t.effective) if t.effective else None, "cite": n(sid_of.get(t.effective_ref[0].id)) if t.effective_ref else None},
            }
            out.append(Card(type="table", title=t.heading, data=data))
        elif b["type"] == "calculation":
            c: calc.Calculation = b["calc"]
            d = c.to_card_data()
            for row in d["rows"]:
                row["cite"] = n(row.get("cite"))
            for st in d["steps"]:
                st["cite"] = n(st.get("cite"))
            d["source"] = getattr(c, "source", None)
            out.append(Card(type="calculation", title=c.title, data=d))
        elif b["type"] == "conditions":
            out.append(Card(type="conditions", title="", data={"items": [{"text": i["text"], "cite": n(i["cite"])} for i in b["items"]]}))
    return out


def text_of_cards(p: Plan) -> str:
    """The figures the blocks show, for logs and the offline evaluator (not for verification: they are computed)."""
    parts = []
    for b in p.blocks:
        if b["type"] == "calculation":
            c = b["calc"]
            parts.append(f"{c.title}: {c.result_label} {c.result_value}")
    return " ".join(parts)
