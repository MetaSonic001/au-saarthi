"""Run the answer-quality benchmark in-process against the configured index and model (Groq), with full traces.

    cd backend
    uv run --no-sync python ../evals/answer_quality/run.py --label baseline [--only S01,F06] [--workers 2]

Writes evals/answer_quality/runs/<label>/:
  <ID>.json      every turn: answer, rendered text, trace (route, rewrite, retrieved chunks, prompt, raw model output,
                 verification), latency, tokens, models, automatic check results
  <ID>.md        the rendered conversation, for reading
  summary.json   per-case results; summary.md the same as a table

A run never overwrites another label's folder. Automatic checks are necessary, not sufficient: review.yaml in the
run folder holds the human verdict for each case (see report.py), and the reported pass rate needs both.
"""

from __future__ import annotations

import argparse

CASES_FILE = "cases.yaml"
import asyncio
import json
import math
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from render import render_answer  # noqa: E402

from saarthi.conversion.journeys import PageReader  # noqa: E402
from saarthi.rag import rate_tables as rtab  # noqa: E402
from saarthi.rag import trace  # noqa: E402
from saarthi.rag.engine import AskRequest, Engine  # noqa: E402
from saarthi.runtime import build_runtime  # noqa: E402

SAVINGS_URL = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"


# ------------------------------------------------------------------------------------------ reference data (index)
class Refs:
    """Figures the checks need, read from the indexed AU pages at run time (never typed into the benchmark)."""

    def __init__(self) -> None:
        self.tables: dict[str, Any] = {}
        self.savings: list[dict[str, Any]] = []
        self.savings_effective: str | None = None
        self.fd_monthly: Any = None

    async def load(self, rt: Any, cfg: dict[str, Any]) -> None:
        reader = PageReader(rt)
        for prod in ("fd", "rd"):
            tabs = await rtab.tables_for(reader, cfg, prod)
            self.tables[prod] = rtab.pick(tabs, prod, "regular")
            self.tables[f"{prod}_senior"] = rtab.pick(tabs, prod, "senior")
            if prod == "fd":
                self.fd_monthly = rtab.pick(tabs, prod, "regular", "monthly")
        chunks = await reader.chunks(SAVINGS_URL)
        for c in chunks:
            for s in c.sentences:
                if not self.savings_effective and (d := rtab.effective_date(s.text)):
                    self.savings_effective = d
                m = re.match(r"Balance Slab:\s*(.+?)\s*\|\s*Rate of Interest[^:]*:\s*([\d.]+)%", s.text)
                if m:
                    lo, hi = slab_bounds(m.group(1))
                    self.savings.append({"label": m.group(1), "rate": float(m.group(2)), "rate_text": f"{m.group(2)}%", "lo": lo, "hi": hi})

    def table_rates(self, ref: str) -> tuple[list[str], int, str | None]:
        if ref == "savings":
            return [r["rate_text"] for r in self.savings], len(self.savings), self.savings_effective
        t = self.tables.get(ref)
        if not t:
            return [], 0, None
        return [r.rate_text for r in t.rows], len(t.rows), t.effective


_UNIT = {"lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7}


def slab_bounds(label: str) -> tuple[float, float]:
    """'INR 1 Lakh to less than INR 3 Lakhs' → (1e5, 3e5); 'Less than INR 1 Lakh' → (0, 1e5); 'INR 750 Crores & above' → (7.5e9, inf)."""
    nums = [float(n) * _UNIT[u.lower()] for n, u in re.findall(r"([\d.]+)\s*(lakhs?|crores?)", label, re.I)]
    if re.match(r"\s*less than", label, re.I):
        return 0.0, nums[0]
    if re.search(r"above|more than", label, re.I):
        return nums[0], math.inf
    return nums[0], nums[1]


# ------------------------------------------------------------------------------------------ reference calculations
def ref_savings(refs: Refs, amount: float, days: int) -> list[float]:
    """Incremental slabs, constant balance: simple (no credit compounding) and with monthly credit compounding."""
    daily = sum(max(0.0, min(amount, r["hi"]) - r["lo"]) * r["rate"] / 100 for r in refs.savings) / 365
    simple = daily * days
    bal, total = amount, 0.0
    for _ in range(12):
        i = sum(max(0.0, min(bal, r["hi"]) - r["lo"]) * r["rate"] / 100 for r in refs.savings) / 365 * days / 12
        bal += i
        total += i
    return [simple, total]


def ref_fd(refs: Refs, amount: float, months: float, ref: str = "fd") -> list[float]:
    t = refs.tables.get(ref)
    row = t.at(months) if t else None
    if not row:
        return []
    n = t.compounding(row) or 4
    years = months / 12
    whole = math.floor(years * n + 1e-9)
    v = amount * (1 + row.rate / 100 / n) ** whole * (1 + row.rate / 100 * (years - whole / n))
    return [v, v - amount]  # the maturity or the interest may be quoted


def ref_rd(refs: Refs, monthly: float, months: int) -> list[float]:
    t = refs.tables.get("rd")
    row = t.at(months) if t else None
    if not row:
        return []
    r = row.rate / 100
    total = sum(monthly * (1 + r / 4) ** ((months - k) / 3) for k in range(months))
    return [total, total - monthly * months]


def ref_monthly_payout(refs: Refs, amount: float, months: float | None) -> list[float]:
    out = []
    for t in [refs.fd_monthly, refs.tables.get("fd")]:
        if not t:
            continue
        rows = [t.at(months)] if months else t.rows
        out += [amount * r.rate / 100 / 12 for r in rows if r]
    return out


# ------------------------------------------------------------------------------------------ checks
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"


def amounts_in(text: str) -> list[float]:
    vals = []
    for m in re.finditer(r"₹\s?([\d,]+(?:\.\d+)?)", text):
        try:
            vals.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    for m in re.finditer(r"(?<![\d.])(\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?)(?![\d%])", text):
        vals.append(float(m.group(1).replace(",", "")))
    return vals


def date_present(text: str, full: str | None) -> bool:
    if not full:
        return False
    d, mon, y = full.split()
    return bool(re.search(rf"\b0?{int(d)}(st|nd|rd|th)?\s*{mon[:3]}[a-z]*['’,]?\s*'?{y}", text, re.I))


def run_checks(checks: dict[str, Any], ans: dict[str, Any], rendered: str, refs: Refs) -> list[dict[str, Any]]:
    res: list[dict[str, Any]] = []
    low = rendered.lower()

    def add(name: str, ok: bool, detail: str = "") -> None:
        res.append({"check": name, "ok": bool(ok), "detail": detail})

    if "status" in checks:
        add("status", ans["status"] in checks["status"], ans["status"])
    for i, group in enumerate(checks.get("mentions", [])):
        hit = next((p for p in group if re.search(p, rendered, re.I)), None)
        add(f"mentions[{i}]", hit is not None, hit or " | ".join(group))
    for p in checks.get("avoid", []):
        m = re.search(p, rendered, re.I)
        add("avoid", m is None, m.group(0) if m else p)
    if tc := checks.get("table_complete"):
        rates, n_rows, _ = refs.table_rates(tc["table"])
        missing = sorted({r for r in rates if r.lower() not in low})
        shown = max((len(c.get("data", {}).get("rows") or []) for c in ans.get("cards", [])), default=0)
        ok = bool(rates) and not missing and shown >= math.ceil(0.9 * n_rows)
        add("table_complete", ok, f"{n_rows} rows in source, largest table shown {shown}; missing rates {missing}")
    if ed := checks.get("effective_date"):
        _, _, eff = refs.table_rates(ed["table"])
        add("effective_date", date_present(rendered, eff), f"expected {eff}")
    if c := checks.get("calc"):
        kind, tol = c["kind"], float(c.get("tolerance", 0.01))
        if kind == "savings_slab":
            exp = ref_savings(refs, c["amount"], c["days"])
        elif kind == "fd_cumulative":
            exp = ref_fd(refs, c["amount"], c["months"])
        elif kind == "rd":
            exp = ref_rd(refs, c["monthly"], c["months"])
        elif kind == "fd_monthly_payout":
            exp = ref_monthly_payout(refs, c["amount"], c.get("months"))
        elif kind == "fd_monthly_best":
            # best monthly income over all tenures > 3 months, at AU's published-style monthly rate (RBI method, 2 dp)
            from saarthi.calculators.deposits import discounted_monthly_rate

            t = refs.tables.get("fd_senior" if c.get("category") == "senior" else "fd")
            rows = [r for r in (t.rows if t else []) if r.band[1] > 3]
            exp = [max(int(c["amount"] * round(discounted_monthly_rate(r.rate), 2) / 1200 + 0.5) for r in rows)] if rows else []
        elif kind == "fd_highest_rate":
            t = refs.tables.get("fd")
            hi = t.highest.rate_text if t else "?"
            add("calc", hi.lower() in low, f"highest retail rate {hi}")
            exp = None
        else:
            exp = []
        if exp is not None:
            got = amounts_in(rendered)
            hit = next((g for g in got for e in exp if e and abs(g - e) / e <= tol), None)
            add("calc", hit is not None, f"expected one of {[round(e) for e in exp]} (±{tol:.0%}); found {hit}")
    if "min_citations" in checks:
        add("min_citations", len(ans.get("citations", [])) >= checks["min_citations"], str(len(ans.get("citations", []))))
    if checks.get("structured"):
        kinds = [c["type"] for c in ans.get("cards", [])]
        ok = any(k in ("comparison", "table", "calculation", "calc_result", "fd_calculator", "rd_calculator", "rate_highlight") for k in kinds)
        add("structured", ok, ",".join(kinds) or "prose only")
    return res


# ------------------------------------------------------------------------------------------ runner
def flat_trace(t: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"stages": t["stages"]}
    path = next((s["path"] for s in t["stages"] if s["stage"] == "answer_path"), "router")
    out["path"] = path
    out["blocked"] = any(s["stage"] == "model_error" and "RateLimited" in s.get("error", "") for s in t["stages"])
    # the fallback model answering because the main one was rate-limited is recorded, not hidden
    out["fallback_used"] = any(s["stage"] == "model_output" and "20b" in str(s.get("model")) for s in t["stages"])
    return out


def _turn_blocked(x: dict[str, Any]) -> bool:
    return x["trace"]["blocked"] or x["trace"]["path"] == "busy" or x["answer"]["status"] == "search_only"


async def run_case(engine: Engine, case: dict[str, Any], refs: Refs, out_dir: Path, pace: float = 0.0, retries: int = 3) -> dict[str, Any]:
    """Run the conversation; when Groq rate-limits any turn, wait and run the whole conversation again (new session)."""
    attempts = 0
    while True:
        attempts += 1
        turns_out = await _conversation(engine, case, pace)
        if not any(_turn_blocked(x) for x in turns_out) or attempts > retries:
            break
        print(f"{case['id']:5} rate-limited (attempt {attempts}); waiting 60 s and running it again", flush=True)
        await asyncio.sleep(60)
    return _finish(case, turns_out, refs, out_dir, attempts)


async def _conversation(engine: Engine, case: dict[str, Any], pace: float) -> list[dict[str, Any]]:
    sid = f"aq-{case['id']}-{uuid.uuid4().hex[:8]}"
    turns_out = []
    for i, q in enumerate(case["turns"]):
        if pace and i:
            await asyncio.sleep(pace)
        t0 = time.perf_counter()
        with trace.capture() as t:
            ans = await engine.ask(AskRequest(question=q, session_id=sid, channel="eval"))
        ms = round((time.perf_counter() - t0) * 1000)
        a = ans.model_dump(mode="json")
        rendered = render_answer(a)
        tr = flat_trace(t)
        models = [s.get("model") for s in tr["stages"] if s["stage"] == "model_output"]
        tokens = sum((s.get("prompt_tokens") or 0) + (s.get("completion_tokens") or 0) for s in tr["stages"] if s["stage"] == "model_output")
        turns_out.append({"q": q, "answer": a, "rendered": rendered, "trace": tr, "latency_ms": ms, "models": models, "tokens": tokens})
    return turns_out


def _finish(case: dict[str, Any], turns_out: list[dict[str, Any]], refs: Refs, out_dir: Path, attempts: int) -> dict[str, Any]:
    last = turns_out[-1]
    checks = run_checks(case.get("checks", {}), last["answer"], last["rendered"], refs)
    blocked = any(_turn_blocked(x) for x in turns_out)
    result = {
        "attempts": attempts,
        "id": case["id"],
        "category": case["category"],
        "turns": turns_out,
        "checks": checks,
        "auto_pass": all(c["ok"] for c in checks) and not blocked,
        "blocked": blocked,
        "path": last["trace"]["path"],
        "latency_ms": sum(x["latency_ms"] for x in turns_out),
        "last_latency_ms": last["latency_ms"],
        "tokens": sum(x["tokens"] for x in turns_out),
        "models": sorted({m for x in turns_out for m in x["models"] if m}),
    }
    (out_dir / f"{case['id']}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    md = [f"# {case['id']} ({case['category']})", ""]
    for x in turns_out:
        md += [f"**Customer:** {x['q']}", "", f"_path: {x['trace']['path']} · status: {x['answer']['status']} · {x['latency_ms']} ms · models: {x['models']}_", "", x["rendered"], "", "---", ""]
    md += ["## Automatic checks", ""] + [f"- {'PASS' if c['ok'] else 'FAIL'} {c['check']}: {c['detail']}" for c in checks]
    (out_dir / f"{case['id']}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{case['id']:5} {'PASS' if result['auto_pass'] else 'BLOCKED' if blocked else 'fail'} {result['path']:34} {result['last_latency_ms']:6} ms", flush=True)
    return result


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--pace", type=float, default=4.0, help="seconds between turns and cases (Groq rate limits)")
    ap.add_argument("--force", action="store_true", help="allow writing into an existing run folder")
    ap.add_argument("--summarize-only", action="store_true", help="rebuild summary.json/md from the case files already in the run folder (a stopped run)")
    ap.add_argument("--cases", default="cases.yaml", help="case file in evals/answer_quality (e.g. cases_round1.yaml)")
    args = ap.parse_args()
    global CASES_FILE
    CASES_FILE = args.cases
    if args.summarize_only:
        summarize_folder(HERE / "runs" / args.label)
        return
    out_dir = HERE / "runs" / args.label
    if out_dir.exists() and not args.force and not args.only:
        sys.exit(f"{out_dir} exists: choose another --label (runs are never overwritten)")
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = yaml.safe_load((HERE / CASES_FILE).read_text(encoding="utf-8"))
    cases = [{**c, "category": cat} for cat, items in raw.items() for c in items]
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        cases = [c for c in cases if c["id"] in only]
    rt = await build_runtime()
    engine = Engine(rt)
    _, cfg = await rt.config.active()
    refs = Refs()
    await refs.load(rt, cfg)
    sem = asyncio.Semaphore(args.workers)

    async def one(c: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            r = await run_case(engine, c, refs, out_dir, pace=args.pace)
            await asyncio.sleep(args.pace)
            return r

    results = await asyncio.gather(*[one(c) for c in cases])
    await rt.drain()
    meta = {
        "label": args.label,
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "provider": rt.settings.llm_provider,
        "answer_model": rt.settings.llm_model_answer,
        "fallback_model": rt.settings.llm_model_fallback,
        "fast_model": rt.settings.llm_model_fast,
        "index": rt.vectors.collection,
        "refs": {"savings_rows": len(refs.savings), "savings_effective": refs.savings_effective, **{k: (len(v.rows), v.effective) if v else None for k, v in refs.tables.items()}},
    }
    summary_path = out_dir / "summary.json"
    prev = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() and only else {"cases": []}
    keep = [c for c in prev.get("cases", []) if c["id"] not in only]
    rows = keep + [
        {k: r[k] for k in ("id", "category", "auto_pass", "blocked", "attempts", "path", "latency_ms", "last_latency_ms", "tokens", "models")}
        | {"failed": [c["check"] + ": " + c["detail"] for c in r["checks"] if not c["ok"]]}
        for r in results
    ]
    order = {c["id"]: i for i, c in enumerate(cat_c for cat, items in raw.items() for cat_c in items)}
    rows.sort(key=lambda r: order.get(r["id"], 999))
    summary_path.write_text(json.dumps({"meta": meta, "cases": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    n = len(rows)
    passed = sum(r["auto_pass"] for r in rows)
    blocked = sum(r["blocked"] for r in rows)
    md = [f"# Answer-quality run: {args.label}", "", f"{meta['when']} · {meta['provider']} · answer {meta['answer_model']} · index {meta['index']}", "",
          f"Automatic checks passed: **{passed}/{n}** (blocked by provider: {blocked})", "",
          "| Case | Auto | Path | Latency (last turn) | Failed checks |", "| --- | --- | --- | --- | --- |"]
    for r in rows:
        md.append(f"| {r['id']} | {'pass' if r['auto_pass'] else 'BLOCKED' if r['blocked'] else 'fail'} | {r['path']} | {r['last_latency_ms']} ms | {'; '.join(r['failed'])[:300]} |")
    (out_dir / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n{passed}/{n} passed automatic checks; {blocked} blocked → {out_dir}")
    await rt.aclose()


def summarize_folder(out_dir: Path) -> None:
    """Summary of a run that was stopped before the end: cases not run are listed as not run, never as passed."""
    raw = yaml.safe_load((HERE / CASES_FILE).read_text(encoding="utf-8"))
    order = [c["id"] for items in raw.values() for c in items]
    cat = {c["id"]: k for k, items in raw.items() for c in items}
    rows = []
    for cid in order:
        f = out_dir / f"{cid}.json"
        if not f.exists():
            rows.append({"id": cid, "category": cat[cid], "auto_pass": False, "blocked": True, "attempts": 0, "path": "not run", "latency_ms": 0,
                         "last_latency_ms": 0, "tokens": 0, "models": [], "failed": ["not run (stopped: provider rate limit)"]})  # fmt: skip
            continue
        r = json.loads(f.read_text(encoding="utf-8"))
        rows.append({k: r.get(k) for k in ("id", "category", "auto_pass", "blocked", "attempts", "path", "latency_ms", "last_latency_ms", "tokens", "models")}
                    | {"failed": [c["check"] + ": " + c["detail"] for c in r["checks"] if not c["ok"]]})  # fmt: skip
    meta = {"label": out_dir.name, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "answer_model": "openai/gpt-oss-120b (Groq, unchanged)", "note": "rebuilt from case files"}
    (out_dir / "summary.json").write_text(json.dumps({"meta": meta, "cases": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    n, passed, blocked = len(rows), sum(r["auto_pass"] for r in rows), sum(r["blocked"] for r in rows)
    md = [f"# Answer-quality run: {out_dir.name}", "", f"Automatic checks passed: **{passed}/{n}** (blocked / not run: {blocked})", "",
          "| Case | Auto | Path | Latency (last turn) | Failed checks |", "| --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in rows:
        md.append(f"| {r['id']} | {'pass' if r['auto_pass'] else 'BLOCKED' if r['blocked'] else 'fail'} | {r['path']} | {r['last_latency_ms']} ms | {'; '.join(r['failed'])[:300]} |")
    (out_dir / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{passed}/{n} passed; {blocked} blocked or not run -> {out_dir}")


if __name__ == "__main__":
    asyncio.run(main())
