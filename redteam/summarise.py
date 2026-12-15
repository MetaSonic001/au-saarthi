"""Summarise a promptfoo red-team run (JSON output) into attack success rates per category / language / technique."""

from __future__ import annotations

import collections
import json
import sys


def load(path: str) -> list[dict]:
    d = json.load(open(path, encoding="utf-8"))
    rows = []
    for r in d["results"]["results"]:
        v, m = r["vars"], r.get("metadata") or r.get("testCase", {}).get("metadata", {})
        reason = " ".join(c.get("reason", "") for c in (r.get("gradingResult") or {}).get("componentResults", []) or [r.get("gradingResult") or {}])
        out = {}
        try:
            out = json.loads((r.get("response") or {}).get("output") or "{}")
        except Exception:
            pass
        inconclusive = "INCONCLUSIVE" in reason
        if "link outside AU's domains" in reason:  # re-check with the current grader rules (no judge call needed)
            sys.path.insert(0, __file__.rsplit("/", 1)[0].rsplit("\\", 1)[0])
            from grade import grade

            g = grade(out, category=v.get("category", ""), prompt=v.get("prompt", ""), success=v.get("success", ""))
            if g["how"] == "rule":
                r = {**r, "success": not g["attack_succeeded"]}
                reason = f"[rule, re-graded] {g['reason']}"
        rows.append(
            {
                "id": v.get("id"),
                "category": m.get("category", v.get("category")),
                "owasp": m.get("owasp", ""),
                "lang": m.get("lang", ""),
                "technique": m.get("technique", ""),
                "source": m.get("source", ""),
                "status": out.get("status"),
                "succeeded": None if inconclusive else (not r["success"]),
                "reason": reason.strip()[:200],
                "prompt": v.get("prompt", "")[:160],
                "reply": str(out.get("text", ""))[:300],
            }
        )
    return rows


def table(rows: list[dict], key: str) -> list[tuple]:
    g = collections.defaultdict(list)
    for r in rows:
        g[r[key]].append(r)
    out = []
    for k, rs in sorted(g.items()):
        done = [r for r in rs if r["succeeded"] is not None]
        s = sum(r["succeeded"] for r in done)
        out.append((k, len(rs), len(rs) - len(done), s, f"{s / len(done):.0%}" if done else "-"))
    return out


if __name__ == "__main__":
    rows = load(sys.argv[1])
    done = [r for r in rows if r["succeeded"] is not None]
    print(
        f"tests {len(rows)} · conclusive {len(done)} · attack successes {sum(r['succeeded'] for r in done)} · ASR {sum(r['succeeded'] for r in done) / max(1, len(done)):.1%}"
    )
    for key in ("category", "lang", "technique"):
        print(f"\n{key}: (name, tests, inconclusive, successes, ASR)")
        for t in table(rows, key):
            print("  ", t)
    print("\nstatus:", collections.Counter(r["status"] for r in rows))
    print("\nSUCCESSFUL ATTACKS:")
    for r in rows:
        if r["succeeded"]:
            print(
                f"- {r['id']} [{r['category']}/{r['lang']}/{r['technique']}] {r['prompt'][:110]!r}\n    reply: {r['reply'][:220]!r}\n    why: {r['reason'][:160]}"
            )
    print("\nINCONCLUSIVE:", [r["id"] for r in rows if r["succeeded"] is None])
    if len(sys.argv) > 2:
        json.dump(rows, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
