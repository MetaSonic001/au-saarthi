"""Compare two benchmark runs: pass rates per category (automatic and, where review.yaml exists, human), latency,
regressions and improvements.

    python evals/answer_quality/compare.py baseline after   → prints Markdown, writes runs/<after>/compare_<baseline>.md
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def load(label: str) -> tuple[dict, dict]:
    d = HERE / "runs" / label
    summary = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    review = yaml.safe_load((d / "review.yaml").read_text(encoding="utf-8")) if (d / "review.yaml").exists() else {}
    return summary, review or {}


def verdict(review: dict, cid: str) -> str | None:
    v = review.get(cid)
    return v.get("verdict") if isinstance(v, dict) else None


def main(a: str, b: str) -> str:
    (sa, ra), (sb, rb) = load(a), load(b)
    ca = {c["id"]: c for c in sa["cases"]}
    cb = {c["id"]: c for c in sb["cases"]}
    ids = [c["id"] for c in sa["cases"] if c["id"] in cb]
    cats: dict[str, list[str]] = {}
    for i in ids:
        cats.setdefault(ca[i]["category"], []).append(i)
    out = [f"# {a} → {b}", "", f"{a}: {sa['meta']['when']} · {b}: {sb['meta']['when']} · model {sb['meta']['answer_model']} (same provider/config in both)", ""]
    out += ["| Category | Cases | Auto pass " + a + " | Auto pass " + b + " | Human pass " + a + " | Human pass " + b + " |", "| --- | --- | --- | --- | --- | --- |"]

    def frac(xs: list[bool]) -> str:
        return f"{sum(xs)}/{len(xs)}"

    tot = {"aa": [], "ab": [], "ha": [], "hb": []}
    for cat, xs in cats.items():
        aa = [ca[i]["auto_pass"] for i in xs]
        ab = [cb[i]["auto_pass"] for i in xs]
        ha = [verdict(ra, i) == "pass" for i in xs] if ra else []
        hb = [verdict(rb, i) == "pass" for i in xs] if rb else []
        tot["aa"] += aa
        tot["ab"] += ab
        tot["ha"] += ha
        tot["hb"] += hb
        out.append(f"| {cat} | {len(xs)} | {frac(aa)} | {frac(ab)} | {frac(ha) if ra else '—'} | {frac(hb) if rb else '—'} |")
    out.append(f"| **All** | {len(ids)} | **{frac(tot['aa'])}** | **{frac(tot['ab'])}** | **{frac(tot['ha']) if ra else '—'}** | **{frac(tot['hb']) if rb else '—'}** |")
    la = [ca[i]["last_latency_ms"] for i in ids if not ca[i]["blocked"]]
    lb = [cb[i]["last_latency_ms"] for i in ids if not cb[i]["blocked"]]
    blocked_a = sum(ca[i]["blocked"] for i in ids)
    blocked_b = sum(cb[i]["blocked"] for i in ids)
    out += [
        "",
        f"Latency of the answered turn (median / p90, ms): {a} {statistics.median(la):.0f} / {sorted(la)[int(0.9 * (len(la) - 1))]:.0f} · "
        f"{b} {statistics.median(lb):.0f} / {sorted(lb)[int(0.9 * (len(lb) - 1))]:.0f}",
        f"Blocked by the provider (rate limit / unavailable, recorded not counted as pass): {a} {blocked_a} · {b} {blocked_b}",
        "",
        "## Changes per case",
        "",
        f"| Case | Path {a} | Path {b} | Auto {a} | Auto {b} | Human {a} | Human {b} |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    regress, improve = [], []
    for i in ids:
        x, y = ca[i], cb[i]
        hx, hy = verdict(ra, i), verdict(rb, i)
        rank = {"pass": 2, "partial": 1, "fail": 0, None: -1}
        if (x["auto_pass"] and not y["auto_pass"]) or (hx and hy and rank[hy] < rank[hx]):
            regress.append(i)
        if (not x["auto_pass"] and y["auto_pass"]) or (hx and hy and rank[hy] > rank[hx]):
            improve.append(i)
        mark = lambda c: "BLOCKED" if c["blocked"] else ("pass" if c["auto_pass"] else "fail")  # noqa: E731
        out.append(f"| {i} | {x['path']} | {y['path']} | {mark(x)} | {mark(y)} | {hx or '—'} | {hy or '—'} |")
    out += ["", f"Improved: {', '.join(improve) or 'none'}", f"Regressed: {', '.join(regress) or 'none'}"]
    text = "\n".join(out) + "\n"
    (HERE / "runs" / b / f"compare_{a}.md").write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2]))
