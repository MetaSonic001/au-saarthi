"""An answer as the widget shows it on first render, flattened to Markdown text for checks and review.

Calculator cards are computed the way the widget computes them (widget/src/ui/Cards.tsx: fdMaturity, rdFactor), so
the figures a customer sees without touching a slider are in the text. Collapsed sections are marked "(collapsed)".
"""

from __future__ import annotations

import math
import re
from typing import Any


def inr(x: float) -> str:
    n = round(x)
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head))
        s = f"{head},{tail}"
    return f"{'-' if n < 0 else ''}₹{s}"


def fd_maturity(amount: float, rate: float, months: float, n: int) -> float:
    years = months / 12
    if not n:
        return amount * (1 + rate / 100 * years)
    periods = math.floor(years * n + 1e-9)
    return amount * (1 + rate / 100 / n) ** periods * (1 + rate / 100 * (years - periods / n))


def rd_factor(rate: float, months: int) -> float:
    return sum((1 + rate / 400) ** (k / 3) for k in range(1, months + 1))


def band_for(table: list[dict[str, Any]], months: float) -> dict[str, Any] | None:
    return next((r for r in table or [] if r["lo"] - 1e-6 <= months <= r["hi"] + 1e-6), None)


def _cite(c: Any) -> str:
    return f" [{c}]" if c else ""


def _table(cols: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(cols) + " |", "|" + " --- |" * len(cols)]
    out += ["| " + " | ".join(str(x).replace("|", "/") for x in r) + " |" for r in rows]
    return out


def render_card(card: dict[str, Any]) -> list[str]:
    t, d, title = card.get("type"), card.get("data") or {}, card.get("title") or ""
    out: list[str] = []
    if t == "comparison":
        out.append(f"**{title}**")
        cols = [d.get("first_column", "")] + list(d.get("columns") or [])
        rows = [[("➤ " if r.get("highlight") else "") + r.get("label", "")] + [f"{c.get('text', '')}{_cite(c.get('cite'))}" for c in r.get("cells") or []] for r in d.get("rows") or []]
        out += _table(cols, rows)
        if src := d.get("source"):
            out.append(f"_Source: {src.get('title', '')}{' · w.e.f. ' + src['effective'] if src.get('effective') else ''}_")
    elif t == "table":
        out.append(f"**{title}**")
        cols = list(d.get("columns") or [])
        hl_idx = d.get("highlight_row")
        raw_rows = d.get("rows") or []
        has_row_cites = any(isinstance(r, dict) and r.get("cite") for r in raw_rows)
        rendered_rows: list[list[str]] = []
        for ri, r in enumerate(raw_rows):
            if isinstance(r, dict):
                is_hl = bool(r.get("highlight")) or (hl_idx is not None and ri == hl_idx)
                cells = [
                    ("➤ " if is_hl and i == 0 else "") + (c.get("text", "") if isinstance(c, dict) else str(c))
                    for i, c in enumerate(r.get("cells") or [])
                ]
                if has_row_cites:
                    cells.append(f"[{r['cite']}]" if r.get("cite") else "")
                rendered_rows.append(cells)
            else:
                is_hl = hl_idx is not None and ri == hl_idx
                cells = [("➤ " if is_hl and i == 0 else "") + str(c) for i, c in enumerate(r)]
                if has_row_cites:
                    cells.append("")
                rendered_rows.append(cells)
        out += _table(cols + (["src"] if has_row_cites else []), rendered_rows)
        for n in d.get("notes") or []:
            if isinstance(n, dict):
                out.append(f"- {n.get('text', '')}{_cite(n.get('cite'))}")
            else:
                out.append(f"- {n}")
        if src := d.get("source"):
            out.append(f"_Source: {src.get('title', '')}{' · effective ' + src['effective'] if src.get('effective') else ''}_")
    elif t == "calc_result":
        out.append(f"**{title}**")
        summary = d.get("summary") or {}
        if isinstance(summary, dict) and summary:
            kpis = [f"{k.replace('_', ' ')}: {v}" for k, v in summary.items() if isinstance(v, (int, float, str, bool)) and v != ""]
            if kpis:
                out.append("Summary: " + " · ".join(kpis))
        sched = d.get("schedule") or []
        if isinstance(sched, list) and sched and isinstance(sched[0], dict):
            scols = list(sched[0].keys())
            out += _table(scols, [[str(row.get(k, "")) for k in scols] for row in sched[:24]])
        for a in d.get("assumptions") or []:
            out.append(f"- Assumption: {a}")
        if disc := d.get("disclaimer"):
            out.append(f"_{disc}_")
    elif t == "calculation":
        out.append(f"**{title}**")
        if d.get("result"):
            r = d["result"]
            out.append(f"**{r.get('label', '')}: {r.get('value', '')}**{(' — ' + r['detail']) if r.get('detail') else ''}")
        if d.get("inputs"):
            out.append("Inputs: " + "; ".join(f"{i.get('label')}: {i.get('value')}" for i in d["inputs"]))
        if d.get("columns") and d.get("rows"):
            out += _table(list(d["columns"]), [[c.get("text", "") if isinstance(c, dict) else str(c) for c in r.get("cells") or []] for r in d["rows"]])
        for s in d.get("steps") or []:
            out.append(f"- {s.get('text', '')}{_cite(s.get('cite'))}")
        for a in d.get("assumptions") or []:
            out.append(f"- Assumption: {a}")
        if d.get("method"):
            out.append(f"Method: {d['method']}")
        if src := d.get("source"):
            out.append(f"_Source: {src.get('title', '')}{' · effective ' + src['effective'] if src.get('effective') else ''}_")
    elif t == "rate_highlight":
        bits = [d.get("label", ""), f"**{d.get('value', '')}** {d.get('unit', '')}".strip(), d.get("tenure", ""), d.get("other", ""), d.get("yield", ""), d.get("effective", "")]
        out.append("[Highlight] " + " · ".join(b for b in bits if b) + _cite(d.get("cite")))
    elif t == "fd_calculator":
        months = float(d.get("months") or (d.get("years") or 1) * 12)
        table = d.get("table_senior") if d.get("category") == "senior" and d.get("table_senior") else d.get("table")
        band = band_for(table, months) if table else {"rate": d.get("rate"), "rate_text": d.get("rate_text"), "n": d.get("compounding", 4), "tenure": d.get("tenure", "")}
        amount = float(d.get("amount") or 100000)
        out.append(f"**{title}** (interactive)")
        if band and d.get("mode") == "monthly":
            p = amount * float(band["rate"]) / 100 / 12
            out.append(f"Amount {inr(amount)} → {inr(p)} a month, {inr(p * 12)} a year at {band['rate_text']} p.a.")
        elif band:
            mat = fd_maturity(amount, float(band["rate"]), months, int(band.get("n") or 0))
            out.append(f"Amount {inr(amount)}, {round(months)} months at {band['rate_text']} p.a. ({band.get('tenure', '')}) → maturity {inr(mat)}, interest {inr(mat - amount)}")
            n = int(band.get("n") or 0)
            out.append({4: "Interest compounds every quarter.", 12: "Interest compounds every month.", 0: "Simple interest."}.get(n, "") + " Before tax (TDS). Breaking the FD early earns less.")
        if d.get("effective"):
            out.append(f"w.e.f. {d['effective']} · {d.get('disclaimer', '')}")
    elif t == "rd_calculator":
        months = max(3, min(120, round(float(d.get("months") or 12))))
        table = d.get("table_senior") if d.get("category") == "senior" and d.get("table_senior") else d.get("table")
        band = band_for(table, months) if table else {"rate": d.get("rate"), "rate_text": d.get("rate_text")}
        monthly = float(d.get("monthly") or 5000)
        out.append(f"**{title}** (interactive)")
        if band:
            f = rd_factor(float(band["rate"]), months)
            out.append(f"{inr(monthly)} a month for {months} months at {band['rate_text']} p.a. → maturity {inr(monthly * f)}, interest {inr(monthly * f - monthly * months)}")
        if d.get("effective"):
            out.append(f"w.e.f. {d['effective']}")
    elif t == "conditions":
        out.append(f"**{title or 'Conditions that apply'}**")
        out += [f"- {i.get('text', '')}{_cite(i.get('cite'))}" for i in d.get("items") or []]
    elif t in ("checklist", "steps"):
        out.append(f"**{title}**{' (collapsed)' if d.get('collapsed') else ''}")
        out += [f"- {i.get('text', '')}{_cite(i.get('cite'))}" for i in d.get("items") or []]
    elif t == "channels":
        out.append(f"**{title or 'Official channels'}**")
        out += [f"- {c.get('label', '')} {c.get('detail', '') or c.get('value', '')}".strip() for c in d.get("channels") or d.get("items") or []]
    elif t == "chooser":
        out.append("[Choose one] " + " / ".join(o.get("label", "") for o in d.get("options") or []))
    else:
        out.append(f"[{t} card] {title}")
    return out


def render_answer(a: dict[str, Any]) -> str:
    out: list[str] = []
    for n in a.get("notices") or []:
        out.append(f"> {n}")
    out.append(a.get("text") or "")
    if a.get("simple"):
        out.append(f"_In short: {a['simple']}_")
    for card in a.get("cards") or []:
        out.append("")
        out += render_card(card)
    if a.get("search_results"):
        out.append("")
        out += [f"- (search result) {r.get('title', '')}: {r.get('snippet', '')}" for r in a["search_results"]]
    if a.get("citations"):
        out.append("")
        out.append("Sources:")
        for c in a["citations"]:
            eff = f" (w.e.f. {c['effective']})" if c.get("effective") else ""
            out.append(f"[{c['n']}] {c.get('title', '')} › {c.get('section', '')}{eff}: \"{(c.get('quote') or '')[:160]}\"")
    if a.get("actions"):
        out.append("Buttons: " + " · ".join(b.get("label", "") for b in a["actions"]))
    if a.get("followups"):
        out.append("Suggested: " + " · ".join(a["followups"]))
    return "\n".join(out).strip()
