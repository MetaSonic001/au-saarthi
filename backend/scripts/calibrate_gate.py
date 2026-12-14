"""Calibrate the retrieval confidence gate on the live index (no LLM calls).

Prints the top fast-rerank score for questions the site answers and for ones it does not, plus the gate value
that best separates them. Usage: uv run python scripts/calibrate_gate.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from saarthi.rag.retriever import Retriever
from saarthi.runtime import build_runtime

ANSWERABLE = [
    ("What is the FD interest rate for senior citizens for 2 years?", "fixed-deposit-interest-rates"),
    ("savings account interest rate for balance above 1 lakh", "savings-account-interest-rates"),
    ("What is the current MCLR for 1 year?", "mclr"),
    ("RD interest rate for 12 months", "recurring-deposits-interest-rates"),
    ("Can I close my FD before maturity on AU 0101?", "pre-mature-closure"),
    ("What is video KYC?", "what-is-video-kyc"),
    ("How do I report an unauthorised transaction?", "report-unauthorised-transactions"),
    ("Tax saving FD lock-in period", "tax-saving-fixed-deposit"),
    ("Can I get an overdraft against my fixed deposit?", "overdraft-against-fixed-deposit"),
    ("Who can open a kids savings account?", "kids-savings-account"),
    ("What is a green fixed deposit?", "planet-first"),
    ("What is a BSBDA account?", "bsbda"),
    ("customer care number", "contact-us"),
    ("aadhaar update at branch", "aadhaar-services"),
    ("bulk FD rate for 5 crore 1 year", "bulk-fixed-deposit"),
    ("home loan features", "home-loan"),
]
UNANSWERABLE = [
    "What is the gold loan LTV ratio?",
    "Who won the cricket world cup?",
    "What is AU Bank's share price target?",
    "Best mutual fund to invest in",
    "two wheeler loan interest rate",
    "forex card markup charges",
    "What is the locker rent in Jaipur?",
    "how to make biryani",
]


async def main() -> None:
    rt = await build_runtime()
    ret = Retriever(rt)
    print("mode", ret.mode, "current gate", ret.gate)
    good, bad = [], []
    for q, expect in ANSWERABLE:
        hits = await ret.search([q], q)
        top = hits[0].rerank_score if hits else -9
        found = next((i for i, h in enumerate(hits[:5]) if expect in h.chunk.url), None)
        good.append(top)
        print(f"  OK? {'hit@' + str(found + 1) if found is not None else 'MISS ':6s} {top:6.2f}  {q[:55]:55s} -> {hits[0].chunk.url[23:80] if hits else ''}")
    for q in UNANSWERABLE:
        hits = await ret.search([q], q)
        top = hits[0].rerank_score if hits else -9
        bad.append(top)
        print(f"  OUT          {top:6.2f}  {q[:55]:55s} -> {hits[0].chunk.url[23:80] if hits else ''}")
    best = max(
        (sum(g >= t for g in good) + sum(b < t for b in bad), t) for t in [x / 100 for x in range(-200, 300, 5)]
    )
    print(f"best gate {best[1]:.2f}: {best[0]}/{len(good) + len(bad)} separated")
    await rt.aclose()


asyncio.run(main())
