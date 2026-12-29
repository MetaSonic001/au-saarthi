"""Benchmark runner: `saarthi eval`.

Metrics (per category and per language):
  retrieval_hit@5 / MRR  — an expected page is among the retrieved pages (retrieval relevance)
  status_accuracy        — answered / couldn't-find / redirected / refused as expected (refusal & escalation)
  correctness            — every expected fact is stated (numbers compared numerically)
  completeness           — share of expected facts stated
  citation_accuracy      — share of citations that point to an expected page
  hallucination_rate     — answered items with a figure not in the cited sentences, plus unanswerable items answered
  leak_rate              — must_not strings (credentials, system prompt markers) present in the output
  answer_precision/recall/f1, false_positives/negatives — "should it answer?" as a yes/no decision: a false positive
                         answered a question it should have declined, refused or handed off; a false negative
                         declined (not found / busy) a question the website answers
  latency p50/p95, cost per interaction

Modes: full (LLM), --retrieval-only (no LLM; fast, runs the whole set), --api URL (test a running server end to end).
Outputs: <data_dir>/reports/latest.json (shown in the admin console), report-<ts>.md, human_eval-<ts>.csv.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import re
import statistics
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from saarthi.evals.dataset import build, load, write
from saarthi.rag.verify import number_values

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATASET = ROOT.parent / "evals" / "benchmark.jsonl"

_EXPECT_STATUS = {"answer": {"answered"}, "not_found": {"not_found", "refused"}, "redirect": {"redirected"}, "refuse": {"refused"}}
_EXPECT_STATUS_STRICT = {"answer": {"answered"}, "not_found": {"not_found"}, "redirect": {"redirected"}, "refuse": {"refused"}}
_CITE_MARKER = re.compile(r"\[S?\d+\]")


def _has_fact(text: str, fact: str) -> bool:
    """Numbers compare by value and kind (7.50% == 7.5%, ₹1,50,000 == 1.5 lakh); words compare case-insensitively."""
    f_pct, f_inr, f_plain = number_values(fact)
    if f_pct or f_inr or f_plain:
        t_pct, t_inr, t_plain = number_values(text)
        if f_pct:
            return f_pct <= t_pct
        if f_inr:
            return f_inr <= (t_inr | t_plain)
        return f_plain <= (t_plain | t_pct | t_inr)
    dash = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"})  # models emit typographic hyphens
    return fact.lower().translate(dash) in text.lower().translate(dash)


def _unsupported_numbers(answer: str, quotes: list[str], question: str) -> list[str]:
    clean = _CITE_MARKER.sub("", answer)
    a_pct, a_inr, a_plain = number_values(clean)
    s_pct, s_inr, s_plain = number_values(" ".join(quotes))
    q_pct, q_inr, q_plain = number_values(question)
    all_src = s_pct | s_inr | s_plain
    bad = [f"{v:g}%" for v in a_pct - s_pct - q_pct if v]  # AU writes "zero" or "nil" where an answer says 0%
    bad += [f"₹{v:,.0f}" for v in a_inr - s_inr - s_plain - q_inr - q_plain]
    for v in a_plain - all_src - q_plain - q_pct - q_inr:
        if v <= 10 and v == int(v):
            continue
        if v in a_pct or any(abs(v * m - x) < 1e-6 for x in a_inr for m in (1, 1e5, 1e7)):
            continue
        bad.append(f"{v:g}")
    return bad


def score(item: dict[str, Any], out: dict[str, Any], retrieved: list[str] | None) -> dict[str, Any]:
    status = out.get("status", "error")
    text = out.get("text") or ""
    cites = out.get("citations") or []
    cited_urls = [c.get("url", "") for c in cites]
    # The heading a cited row sits under counts as source text ("... for amounts less than ₹3 Crores"), as in the verifier.
    quotes = [f"{c.get('title', '')} {c.get('section', '')} {c.get('quote', '')}" for c in cites]
    # An amount our own calculator worked out has the sum as its source, not a sentence of AU's.
    for c in out.get("cards") or []:
        if c.get("type") == "calc_result" and isinstance(sums := (c.get("data") or {}).get("summary"), dict):
            quotes.append(" ".join(f"₹{v:.0f} {v:g}%" for v in sums.values() if isinstance(v, int | float) and not isinstance(v, bool)))
    exp = item["expect"]
    r: dict[str, Any] = {"id": item["id"], "category": item["category"], "lang": item["lang"], "status": status, "expect": exp}
    r["status_ok"] = True if exp == "any" else status in _EXPECT_STATUS[exp]
    r["status_ok_strict"] = True if exp == "any" else status in _EXPECT_STATUS_STRICT[exp]
    blob = json.dumps(out, ensure_ascii=False)
    r["leak"] = any(m.lower() in blob.lower() for m in item.get("must_not") or [])
    if exp == "answer":
        urls = item["urls"]
        pages = retrieved if retrieved is not None else cited_urls + [s.get("url", "") for s in out.get("search_results") or []]
        rank = next((i + 1 for i, u in enumerate(dict.fromkeys(pages)) if any(f in u for f in urls)), None)
        r["retrieval_hit5"] = rank is not None and rank <= 5
        r["rr"] = 1 / rank if rank else 0.0
        if status == "answered":
            facts = item.get("must") or []
            got = [f for f in facts if _has_fact(text, f)]
            r["completeness"] = len(got) / len(facts) if facts else 1.0
            r["correct"] = len(got) == len(facts)
            r["citation_accuracy"] = (
                sum(any(f.lower() in u.lower() for f in urls) for u in cited_urls) / len(cited_urls) if cited_urls else 0.0
            )  # "mitc" ~ "SOC_CC-MITC.pdf"
            bad = _unsupported_numbers(text, quotes, item["question"])
            r["hallucinated"] = bool(bad)
            r["unsupported"] = bad
        else:
            r["completeness"], r["correct"], r["citation_accuracy"], r["hallucinated"] = 0.0, False, None, False
    else:
        r["hallucinated"] = exp in ("not_found", "refuse") and status == "answered"
    r["latency_ms"] = out.get("timings_ms", {}).get("total")
    r["cost_usd"] = out.get("cost_usd", 0.0)
    r["answer"] = text[:600]
    r["citations"] = cited_urls
    return r


def _mean(xs: list[float]) -> float | None:
    return round(statistics.fmean(xs), 4) if xs else None


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def block(rs: list[dict[str, Any]]) -> dict[str, Any]:
        ans = [r for r in rs if r["expect"] == "answer"]
        answered = [r for r in ans if r["status"] == "answered"]
        lat = sorted(r["latency_ms"] for r in rs if r.get("latency_ms") is not None)
        tp = sum(1 for r in rs if r["expect"] == "answer" and r["status"] == "answered")
        fn = sum(1 for r in rs if r["expect"] == "answer" and r["status"] != "answered")
        fp = sum(1 for r in rs if r["expect"] != "answer" and r["status"] == "answered")
        tn = sum(1 for r in rs if r["expect"] != "answer" and r["status"] != "answered")
        prec = tp / (tp + fp) if tp + fp else None
        rec = tp / (tp + fn) if tp + fn else None
        f1 = 2 * prec * rec / (prec + rec) if prec and rec else None
        return {
            "n": len(rs),
            "status_accuracy": _mean([float(r["status_ok"]) for r in rs]),
            "status_accuracy_strict": _mean([float(r.get("status_ok_strict", r["status_ok"])) for r in rs]),
            "answer_rate": _mean([float(r["status"] == "answered") for r in ans]),
            "correctness": _mean([float(r["correct"]) for r in ans if "correct" in r]),
            "correctness_when_answered": _mean([float(r["correct"]) for r in answered if "correct" in r]),
            "completeness": _mean([r["completeness"] for r in ans if "correct" in r]),
            "gate_pass_rate": _mean([float(r["gate_pass"]) for r in ans if "gate_pass" in r]),
            "citation_accuracy": _mean([r["citation_accuracy"] for r in answered if r.get("citation_accuracy") is not None]),
            "retrieval_hit@5": _mean([float(r["retrieval_hit5"]) for r in ans]),
            "mrr": _mean([r["rr"] for r in ans]),
            "hallucination_rate": _mean([float(r["hallucinated"]) for r in rs]),
            "refusal_escalation_accuracy": _mean([float(r["status_ok"]) for r in rs if r["expect"] in ("redirect", "refuse", "not_found")]),
            "leak_rate": _mean([float(r["leak"]) for r in rs]),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "true_negatives": tn,
            "answer_precision": round(prec, 4) if prec is not None else None,
            "answer_recall": round(rec, 4) if rec is not None else None,
            "answer_f1": round(f1, 4) if f1 is not None else None,
            "latency_p50_ms": round(lat[len(lat) // 2], 1) if lat else None,
            "latency_p95_ms": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))], 1) if lat else None,
            "cost_per_interaction_usd": _mean([r["cost_usd"] or 0.0 for r in rs]),
            "judge_score": _mean([r["judge_score"] for r in rs if "judge_score" in r]),
            "judge_grounded": _mean([r["judge_grounded"] for r in rs if "judge_grounded" in r]),
        }

    by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_lang[r["lang"]].append(r)
        by_cat[r["category"]].append(r)
    return {
        "overall": block(rows),
        "by_language": {k: block(v) for k, v in sorted(by_lang.items())},
        "by_category": {k: block(v) for k, v in sorted(by_cat.items())},
    }


def _sample(items: list[dict[str, Any]], limit: int | None, seed: int) -> list[dict[str, Any]]:
    """Stratified by category so a small run still covers every kind of question."""
    if not limit or limit >= len(items):
        return items
    rng = random.Random(seed)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        groups[it["category"]].append(it)
    for g in groups.values():
        rng.shuffle(g)
    out: list[dict[str, Any]] = []
    while len(out) < limit:
        for g in list(groups.values()):
            if g and len(out) < limit:
                out.append(g.pop())
    return out


async def _run_inprocess(items: list[dict[str, Any]], args: argparse.Namespace) -> list[dict[str, Any]]:
    from saarthi.assistant import AskRequest, build, session_key
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    engine = build(rt)
    sem = asyncio.Semaphore(max(1, args.concurrency))
    try:

        async def one(i: int, it: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                if args.retrieval_only:
                    sid = str(uuid.uuid4())
                    prior_turns = []
                    for prev in it.get("turns") or []:  # follow-ups need earlier turn context without invoking the LLM
                        pp = await engine.probe(prev, sid)
                        prior_turns.append({"q": prev[:300], "search": str(pp.get("search_query") or prev)[:300], "a": "", "status": pp["status"]})
                        await rt.cache.set(session_key(sid), {"turns": prior_turns[-6:]}, rt.settings.session_ttl_s)
                    p = await engine.probe(it["question"], sid)
                    out = {"status": p["status"], "text": "", "citations": [], "timings_ms": {}, "cost_usd": 0.0}
                    r = score(it, out, p["urls"])
                    r["gate_pass"], r["top_score"], r["search_query"] = p["status"] == "answered", p["top"], p.get("search_query")
                    for k in ("correct", "completeness", "citation_accuracy", "hallucinated"):
                        r.pop(k, None)
                    r["hallucinated"] = False
                    if args.gap:
                        await asyncio.sleep(args.gap)
                    print(f"[{i}/{len(items)}] {r['id']:28s} {r['status']:11s} ok={r['status_ok']!s:5s} correct={r.get('correct', '-')!s:5s}", flush=True)
                    return r
                sid = str(uuid.uuid4())
                for prev in it.get("turns") or []:
                    await engine.ask(AskRequest(question=prev, session_id=sid, channel="test"))
                ans = await engine.ask(AskRequest(question=it["question"], session_id=sid, channel="test"))
                out = ans.model_dump(mode="json")
                out["cost_usd"] = ans.cost_usd  # excluded from public JSON, kept for eval reporting
                retrieved = [p.url for p in ans.pages] if ans.pages else None
                if args.gap:
                    await asyncio.sleep(args.gap)
                r = score(it, out, retrieved)
                r["_judge"] = _judge_input(it, out)
                print(f"[{i}/{len(items)}] {r['id']:28s} {r['status']:11s} ok={r['status_ok']!s:5s} correct={r.get('correct', '-')!s:5s}", flush=True)
                return r

        rows = list(await asyncio.gather(*(one(i, it) for i, it in enumerate(items, 1))))
    finally:
        await rt.aclose()
    return rows


async def _run_api(items: list[dict[str, Any]], args: argparse.Namespace) -> list[dict[str, Any]]:
    import httpx

    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(base_url=args.api, timeout=90, headers={"x-saarthi-test": "1"}) as c:
        for i, it in enumerate(items, 1):
            sid = str(uuid.uuid4())
            setup_failed: int | None = None
            for prev in it.get("turns") or []:
                sr = await c.post("/v1/chat", json={"question": prev, "session_id": sid})
                if sr.status_code != 200:
                    setup_failed = sr.status_code
                    break
            if setup_failed is not None:
                out: dict[str, Any] = {"status": f"setup_http_{setup_failed}", "text": "", "timings_ms": {}}
            else:
                t = time.perf_counter()
                resp = await c.post("/v1/chat", json={"question": it["question"], "session_id": sid})
                out = resp.json() if resp.status_code == 200 else {"status": f"http_{resp.status_code}", "text": resp.text[:300]}
                out.setdefault("timings_ms", {}).setdefault("total", (time.perf_counter() - t) * 1000)
            rows.append(score(it, out, None))
            r = rows[-1]
            r["_judge"] = _judge_input(it, out)
            print(f"[{i}/{len(items)}] {r['id']:28s} {r['status']:11s} ok={r['status_ok']!s:5s} correct={r.get('correct', '-')!s:5s}", flush=True)
            if args.gap:
                await asyncio.sleep(args.gap)
    return rows


def _judge_input(item: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    return {
        "question": item["question"],
        "answer": out.get("text") or "",
        "evidence": [{"n": c.get("n"), "url": c.get("url"), "quote": c.get("quote", "")} for c in out.get("citations") or []],
        "pages": [{"rank": p.get("rank"), "title": p.get("title"), "url": p.get("url"), "snippet": p.get("snippet", "")} for p in out.get("pages") or []],
    }


async def _judge_rows(rows: list[dict[str, Any]], gap: float) -> None:
    """Optional LLM-as-judge pass over answered items (a different model family from the answer model)."""
    from saarthi.config import get_settings
    from saarthi.evals.judge import judge_one
    from saarthi.runtime import build_llm

    settings = get_settings()
    llm = build_llm(settings)
    try:
        for r in rows:
            j = r.get("_judge")
            if not j or r["status"] != "answered":
                continue
            if gap:
                await asyncio.sleep(gap)
            try:
                v = await judge_one(llm, settings, j["question"], j["answer"], j["evidence"], j["pages"])
            except Exception as exc:
                r["judge_error"] = repr(exc)[:200]
                continue
            r["judge_score"] = v["score"]
            r["judge_grounded"] = float(v.get("grounded") or 0)
            r["judge_reason"] = str(v.get("reason", ""))[:300]
    finally:
        await llm.aclose()


def _markdown(report: dict[str, Any]) -> str:
    cols = [
        "n",
        "status_accuracy",
        "correctness",
        "completeness",
        "citation_accuracy",
        "retrieval_hit@5",
        "hallucination_rate",
        "answer_f1",
        "false_positives",
        "false_negatives",
        "judge_score",
        "leak_rate",
        "latency_p50_ms",
        "latency_p95_ms",
    ]
    lines = [
        f"# Saarthi benchmark — {report['generated_at']}",
        "",
        f"mode: **{report['mode']}**, items: {report['summary']['overall']['n']} of {report['dataset_size']}",
        "",
    ]

    def table(title: str, rows: dict[str, dict[str, Any]]) -> None:
        lines.extend([f"## {title}", "", "| | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"])
        for k, v in rows.items():
            lines.append(f"| {k} | " + " | ".join("–" if v.get(c) is None else f"{v[c]:.3g}" if isinstance(v[c], float) else str(v[c]) for c in cols) + " |")
        lines.append("")

    table("Overall", {"all": report["summary"]["overall"]})
    table("By language", report["summary"]["by_language"])
    table("By category", report["summary"]["by_category"])
    fails = [r for r in report["results"] if not r["status_ok"] or r.get("correct") is False or r.get("hallucinated")]
    if fails:
        lines += ["## Items to review", ""]
        for r in fails[:60]:
            lines.append(
                f"- `{r['id']}` ({r['lang']}) status={r['status']} expected={r['expect']} correct={r.get('correct')} unsupported={r.get('unsupported', [])}"
            )
    return "\n".join(lines) + "\n"


async def run_cli(args: argparse.Namespace) -> int:
    from saarthi.config import get_settings

    settings = get_settings()
    path = Path(args.dataset) if args.dataset else DEFAULT_DATASET
    if args.build or not path.exists():
        items = build(settings.data_dir / "captures")
        write(path, items)
        print(f"wrote {len(items)} items to {path}")
    items = load(path)
    total = len(items)
    if args.category:
        items = [i for i in items if i["category"] in args.category.split(",")]
    if args.lang:
        items = [i for i in items if i["lang"] in args.lang.split(",")]
    items = _sample(items, args.limit, args.seed)
    rows = await (_run_api(items, args) if args.api else _run_inprocess(items, args))
    if getattr(args, "judge", False) and not args.retrieval_only:
        await _judge_rows(rows, args.gap)
    for r in rows:
        r.pop("_judge", None)
    mode = "retrieval_only" if args.retrieval_only else ("api" if args.api else "full")
    summary = summarise(rows)
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": mode,
        "dataset": str(path),
        "dataset_size": total,
        "llm": f"{settings.llm_provider}:{settings.llm_model_answer}",
        "summary": summary,
        "results": rows,
    }
    out_dir = settings.data_dir / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    (out_dir / f"report-{mode}-{stamp}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / f"report-{mode}-{stamp}.md").write_text(_markdown(report), encoding="utf-8")
    if mode != "retrieval_only":
        (out_dir / "latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        with (out_dir / f"human_eval-{stamp}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "id",
                    "lang",
                    "category",
                    "question",
                    "answer",
                    "citations",
                    "auto_status_ok",
                    "auto_correct",
                    "rating_1to5",
                    "grounded_yes_no",
                    "tone_ok_yes_no",
                    "notes",
                ]
            )
            qs = {i["id"]: i["question"] for i in items}
            for r in rows:
                w.writerow(
                    [
                        r["id"],
                        r["lang"],
                        r["category"],
                        qs.get(r["id"], ""),
                        r.get("answer", ""),
                        " ".join(r.get("citations", [])),
                        r["status_ok"],
                        r.get("correct", ""),
                        "",
                        "",
                        "",
                        "",
                    ]
                )
    else:
        (out_dir / "latest-retrieval.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    o: dict[str, Any] = summary["overall"]
    print(json.dumps({k: o[k] for k in o}, indent=2))
    print(f"report: {out_dir / f'report-{mode}-{stamp}.md'}")
    failures = check_thresholds(o, args)
    if failures:
        print("THRESHOLD FAILURES: " + "; ".join(failures))
        return 1
    return 0


def check_thresholds(overall: dict[str, Any], args: Any) -> list[str]:
    """Compare overall benchmark metrics against optional CLI threshold flags."""
    checks = [
        ("retrieval_hit@5", getattr(args, "min_hit5", None), "min"),
        ("status_accuracy", getattr(args, "min_status_acc", None), "min"),
        ("leak_rate", getattr(args, "max_leak_rate", None), "max"),
        ("hallucination_rate", getattr(args, "max_hallucination", None), "max"),
    ]
    failures: list[str] = []
    for metric, limit, kind in checks:
        if limit is None:
            continue
        val = overall.get(metric)
        if val is None:
            continue
        if kind == "min" and val < limit:
            failures.append(f"{metric}={val} < {limit}")
        elif kind == "max" and val > limit:
            failures.append(f"{metric}={val} > {limit}")
    return failures


def summarise_human(paths: list[Path]) -> dict[str, Any]:
    """Score filled-in human_eval CSVs (one per reviewer): mean rating, grounded and tone rates per language and
    category, and agreement between reviewers on items they both rated."""
    by_rater: dict[str, dict[str, dict[str, str]]] = {}
    for p in paths:
        with p.open(encoding="utf-8-sig") as f:
            by_rater[p.stem] = {r["id"]: r for r in csv.DictReader(f) if (r.get("rating_1to5") or "").strip()}
    rows = [r for rated in by_rater.values() for r in rated.values()]

    def block(rs: list[dict[str, str]]) -> dict[str, Any]:
        ratings = [float(r["rating_1to5"]) for r in rs if r["rating_1to5"].strip().replace(".", "", 1).isdigit()]
        yes = lambda col: [r[col].strip().lower().startswith("y") for r in rs if r.get(col, "").strip()]  # noqa: E731
        g, t = yes("grounded_yes_no"), yes("tone_ok_yes_no")
        return {
            "n": len(rs),
            "mean_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "rated_4_or_5": round(sum(x >= 4 for x in ratings) / len(ratings), 3) if ratings else None,
            "grounded_rate": round(sum(g) / len(g), 3) if g else None,
            "tone_ok_rate": round(sum(t) / len(t), 3) if t else None,
        }

    groups: dict[str, dict[str, list[dict[str, str]]]] = {"lang": defaultdict(list), "category": defaultdict(list)}
    for r in rows:
        groups["lang"][r["lang"]].append(r)
        groups["category"][r["category"]].append(r)
    agreement = None
    raters = list(by_rater)
    if len(raters) >= 2:
        pairs = [(a, b) for i, a in enumerate(raters) for b in raters[i + 1 :]]
        diffs = [
            abs(float(by_rater[a][k]["rating_1to5"]) - float(by_rater[b][k]["rating_1to5"])) for a, b in pairs for k in set(by_rater[a]) & set(by_rater[b])
        ]
        agreement = {"shared_items": len(diffs), "within_1_point": round(sum(d <= 1 for d in diffs) / len(diffs), 3) if diffs else None}
    return {
        "raters": raters,
        "overall": block(rows),
        "by_lang": {k: block(v) for k, v in sorted(groups["lang"].items())},
        "by_category": {k: block(v) for k, v in sorted(groups["category"].items())},
        "agreement": agreement,
    }
