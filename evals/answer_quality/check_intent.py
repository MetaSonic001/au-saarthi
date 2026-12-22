"""Does the understand model read what customers want? One short call per question in cases_intent.yaml.

    cd backend
    uv run --no-sync python ../evals/answer_quality/check_intent.py [--pace 8] [--only 1,5,9]

Run it after changing the understand prompt or the fast model. Needs no index, so the API can keep running.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

import yaml

from saarthi.config import get_settings
from saarthi.providers.llm import OpenAICompatLLM, parse_json
from saarthi.rag import intent, prompts

FIELDS = ("deposit", "goal", "age")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pace", type=float, default=8.0, help="seconds between calls (provider token limits)")
    ap.add_argument("--only", default="", help="1-based question numbers")
    a = ap.parse_args()
    cases = yaml.safe_load(Path(__file__).with_name("cases_intent.yaml").read_text(encoding="utf-8"))
    only = {int(x) for x in a.only.split(",") if x}
    st = get_settings()
    llm = OpenAICompatLLM(st)
    good = total = 0
    for i, c in enumerate(cases, 1):
        if only and i not in only:
            continue
        total += 1
        t = time.perf_counter()
        try:
            r = await llm.chat(prompts.understand_messages(c["q"], []), model=st.llm_model_fast, json_mode=True, max_tokens=400, timeout=20, max_wait=60)
            got = intent.parse(parse_json(r.text), c["q"])
        except Exception as exc:
            print(f"{i:>2} ERROR {c['q']} | {exc!r:.160}")
            continue
        ok = got is not None and got.kind in c["want"] and all(getattr(got, f) == c[f] for f in FIELDS if f in c)
        good += ok
        read = f"{got.kind} deposit={got.deposit} goal={got.goal} age={got.age}" if got else "unreadable"
        print(f"{i:>2} {'ok  ' if ok else 'MISS'} {c['q']} | {read} | {(time.perf_counter() - t) * 1000:.0f} ms, {r.completion_tokens} tokens", flush=True)
        await asyncio.sleep(a.pace)
    print(f"{good}/{total} read correctly")


asyncio.run(main())
