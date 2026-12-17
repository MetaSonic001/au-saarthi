"""Compare answer models on the same 10 questions (in-process; stop the API first, the local index is single-client).

  uv run --no-sync python scripts/compare_models.py --list-models
      model ids the OpenAI key can use (SAARTHI_OPENAI_API_KEY in backend/.env; keys are never printed)
  uv run --no-sync python scripts/compare_models.py --run groq --run openai:<model>:low --run openai:<model>:none
      each run answers the same questions with that model and reasoning effort; the understand step uses the same
      model unless --fast <model> is given. --price <model>=<in>,<out> (USD per 1M tokens) fills in the cost column.

Every answer is then scored by the offline judge (the Groq judge model, a different family from both answer models)
for groundedness, right page and completeness. Report: var/evals/model_compare.md and .json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from saarthi.config import get_settings
from saarthi.evals.judge import judge_one
from saarthi.rag.engine import AskRequest, Engine
from saarthi.runtime import build_llm, build_runtime

# Questions the model has to answer (rate-table questions skip the model, so they are left out), with a fact a
# correct answer must contain where one is known.
QUESTIONS: list[tuple[str, list[str]]] = [
    ("Can I break my FD before maturity? Is there a penalty?", ["1%"]),
    ("What documents do I need to open a savings account with AU?", ["pan"]),
    ("What is the annual rent for a small locker in a category A branch?", ["2,000", "2000"]),
    ("Can I get an overdraft against my FD?", ["overdraft"]),
    ("credit card late payment charges kitne hain?", ["15%"]),
    ("वीडियो केवाईसी से बचत खाता कैसे खोलें?", []),
    ("How do I report an unauthorised transaction on my account?", ["1800 1200 1200"]),
    ("Compare AU Royale and AU Digital savings accounts", []),
    ("How can I update my mobile number with AU Bank?", []),
    ("Do NRIs get the senior citizen FD rate?", []),
]


def _openai_key() -> str:
    key = os.environ.get("SAARTHI_OPENAI_API_KEY", "")
    if not key:
        env = Path(__file__).resolve().parents[1] / ".env"
        for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
            if line.startswith("SAARTHI_OPENAI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"')
    if not key:
        raise SystemExit("Add SAARTHI_OPENAI_API_KEY=... to backend/.env first.")
    return key


def list_models() -> None:
    r = httpx.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {_openai_key()}"}, timeout=20)
    r.raise_for_status()
    ids = sorted(m["id"] for m in r.json()["data"])
    print("\n".join(ids))


def variant(base: Any, spec: str, fast: str | None) -> Any:
    """'groq' = the configured Groq setup; 'openai:<model>:<effort>' = that OpenAI model and reasoning effort."""
    if spec == "groq":
        return base
    _, model, effort = [*spec.split(":"), "low"][:3]
    return base.model_copy(
        update={
            "llm_api_key": SecretStr(_openai_key()),
            "llm_api_keys": None,  # never send the Groq keys to another provider
            "llm_base_url": "https://api.openai.com/v1",
            "llm_vendor": "openai",
            "llm_provider": "openai_compat",
            "llm_model_answer": model,
            "llm_model_fallback": model,
            "llm_model_fast": fast or model,
            "llm_reasoning_effort": effort,
        }
    )


async def run(specs: list[str], fast: str | None, prices: dict[str, tuple[float, float]], gap: float, limit: int) -> None:
    base = get_settings()
    base.llm_prices.update(prices)
    rt = await build_runtime(base)
    judge_llm, judge_settings = rt.llm, base
    results: dict[str, list[dict[str, Any]]] = {}
    # Untimed warm-up (models load on first use; a rate-table question needs no LLM call).
    await Engine(rt).ask(AskRequest(question="What are the FD interest rates?", session_id=str(uuid.uuid4())))
    try:
        for spec in specs:
            s = variant(base, spec, fast)
            rt.settings, rt.llm = s, build_llm(s) if spec != "groq" else judge_llm
            engine = Engine(rt)
            rows = []
            for q, expect in QUESTIONS[:limit]:
                t = time.perf_counter()
                ans = await engine.ask(AskRequest(question=q, session_id=str(uuid.uuid4())))
                wall = (time.perf_counter() - t) * 1000
                text = ans.text or ""
                hit = None if not expect else any(e.lower() in text.lower() for e in expect)
                score: float | None = None
                if ans.status.value == "answered" and ans.citations:
                    ev = [{"n": c.n, "url": c.url, "quote": c.quote} for c in ans.citations]
                    pages = [{"url": p.url, "title": p.title} for p in (ans.pages or [])[:5]]
                    try:
                        score = (await judge_one(judge_llm, judge_settings, q, text, ev, pages))["score"]
                    except Exception as exc:  # a judge failure leaves the score empty
                        print(f"  judge failed: {exc!r}")
                rows.append(
                    {
                        "q": q,
                        "status": ans.status.value,
                        "verified": ans.verified,
                        "fact_ok": hit,
                        "judge": score,
                        "ms": round(wall),
                        "cost": ans.cost_usd,
                        "text": text,
                    }
                )
                print(f"[{spec}] {ans.status.value:10} {round(wall):6} ms judge={score} fact={hit}  {q[:50]}")
                await asyncio.sleep(gap)
            results[spec] = rows
    finally:
        rt.settings = base
        await rt.aclose()
    write_report(results)


def write_report(results: dict[str, list[dict[str, Any]]]) -> None:
    out = Path(get_settings().data_dir) / "evals"
    out.mkdir(parents=True, exist_ok=True)
    (out / "model_compare.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [
        "# Answer model comparison (same 10 questions)",
        "",
        "| Run | Answered | Verified | Known fact right | Judge (mean) | Latency mean / max (ms) | Cost per answer |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for spec, rows in results.items():
        ans = [r for r in rows if r["status"] == "answered"]
        facts = [r["fact_ok"] for r in rows if r["fact_ok"] is not None]
        judged = [r["judge"] for r in rows if r["judge"] is not None]
        ms = [r["ms"] for r in rows]
        cost = statistics.mean(r["cost"] for r in ans) if ans else 0
        lines.append(
            f"| {spec} | {len(ans)}/{len(rows)} | {sum(r['verified'] for r in ans)}/{len(ans)} | {sum(facts)}/{len(facts)} | "
            f"{statistics.mean(judged):.2f} | {statistics.mean(ms):.0f} / {max(ms)} | ${cost:.5f} |"
            if judged
            else f"| {spec} | {len(ans)}/{len(rows)} | {sum(r['verified'] for r in ans)}/{len(ans)} | {sum(facts)}/{len(facts)} | – | {statistics.mean(ms):.0f} / {max(ms)} | ${cost:.5f} |"
        )
    lines += ["", "## Answers side by side", ""]
    for i, (q, _) in enumerate(QUESTIONS):
        lines += [f"### {i + 1}. {q}", ""]
        for spec, rows in results.items():
            if i >= len(rows):
                continue
            r = rows[i]
            lines += [f"**{spec}** ({r['status']}, judge {r['judge']}, {r['ms']} ms): {r['text'][:600]}", ""]
    (out / "model_compare.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nReport: {out / 'model_compare.md'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--run", action="append", default=[], help="groq | openai:<model>:<none|minimal|low|medium|high>")
    ap.add_argument("--fast", help="model for the understand step of OpenAI runs (default: the answer model)")
    ap.add_argument("--price", action="append", default=[], help="<model>=<input>,<output> USD per 1M tokens")
    ap.add_argument("--gap", type=float, default=4.0, help="seconds between questions (free-tier rate limits)")
    ap.add_argument("--limit", type=int, default=len(QUESTIONS), help="only the first N questions")
    a = ap.parse_args()
    if a.list_models:
        list_models()
        return
    prices = {m: tuple(float(x) for x in v.split(",")) for m, v in (p.split("=", 1) for p in a.price)}
    asyncio.run(run(a.run or ["groq"], a.fast, prices, a.gap, a.limit))  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
