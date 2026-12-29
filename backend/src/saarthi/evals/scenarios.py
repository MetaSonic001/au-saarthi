"""Real-life scenarios across every department (evals/scenarios.jsonl), asked over the API like a customer would.

Each conversation keeps one session, so memory, switching between people and follow-ups are tested as they are used.
`want` are patterns that must appear in the answer or its cards, `avoid` patterns that must not. They catch a missing
figure, a forgotten fact or a leaked code; whether an answer reads well is for a person, so the report prints them all.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

DEVANAGARI = re.compile(r"[\u0900-\u097f]")
# Words that give away an English draft translated word by word (the style rules in rag/prompts.py say what to use)
STIFF = {
    "hi": re.compile(r"गणना|देनदारि|धनराशि|वेतनभोगी|आरामदायक|ऊपरी अनुमान|हेतु|\bto \d+ months|सकता हूँ|सकती हूँ", re.I),
    "hinglish": re.compile(
        r"\bevaluate\b|\bobligations?\b|\bbhugtan\b|\bshamil\b|\bassumption:|\bliquidity\b|\bcomfortable (?:planning|estimate|range|level)|sakta hoon|sakti hoon",
        re.I,
    ),
}


def check_turn(turn: dict[str, Any], lang: str, body: dict[str, Any]) -> list[str]:
    text = str(body.get("text") or "").replace("’", "'")
    everything = text + " " + json.dumps(body.get("cards") or [], ensure_ascii=False)
    out = [f"missing /{p}/" for p in turn.get("want", []) if not re.search(p, everything, re.I)]
    out += [f"should not say /{p}/" for p in turn.get("avoid", []) if re.search(p, text, re.I)]
    if body.get("status") == "not_found":
        out.append("not found")
    if (lang == "hi") != (len(DEVANAGARI.findall(text)) > 10):
        out.append(f"answered in the wrong script for '{lang}'")
    if re.search(r"\[[ST]\d+\]|\"\}|\bthe tool\b|\btool's\b|\bthe sources?\b|\bthe cited\b|\breturned here\b|\bplanner\b", text, re.I):
        out.append("internal wording shown to the customer")
    if lang in STIFF and (m := STIFF[lang].search(text)):
        out.append(f"stiff wording: {m.group(0)}")
    return out


async def _ask(c: httpx.AsyncClient, q: str, sid: str) -> tuple[dict[str, Any], float]:
    for _ in range(6):
        t0 = time.perf_counter()
        r = await c.post("/v1/chat", json={"question": q, "session_id": sid})
        if r.status_code != 429:
            return (r.json() if r.status_code == 200 else {"status": f"http {r.status_code}", "text": ""}), time.perf_counter() - t0
        await asyncio.sleep(10)
    return {"status": "rate limited", "text": ""}, 0.0


async def run_scenarios(args: argparse.Namespace) -> int:
    items = [json.loads(x) for x in Path(args.data).read_text(encoding="utf-8").splitlines() if x.strip()]
    if args.only:
        items = [x for x in items if re.search(args.only, f"{x['id']} {x['area']} {x['lang']} {' '.join(x['tags'])}", re.I)]
    gate = asyncio.Semaphore(args.parallel)

    async def talk(c: httpx.AsyncClient, item: dict[str, Any]) -> dict[str, Any]:
        async with gate:
            sid, rows = str(uuid.uuid4()), []
            for turn in item["turns"]:
                body, secs = await _ask(c, turn["q"], sid)
                rows.append(
                    {
                        "q": turn["q"],
                        "text": body.get("text"),
                        "status": body.get("status"),
                        "seconds": round(secs, 1),
                        "cards": [x["type"] for x in body.get("cards") or []],
                        "actions": [a.get("label") for a in body.get("actions") or []][:2],
                        "pages": list(dict.fromkeys(x["url"].split("au.bank.in")[-1] for x in body.get("citations") or []))[:4],
                        "problems": check_turn(turn, item["lang"], body),
                    }
                )
            return {**{k: item[k] for k in ("id", "area", "lang", "tags")}, "turns": rows}

    async with httpx.AsyncClient(base_url=args.api, timeout=90) as c:
        done = await asyncio.gather(*(talk(c, x) for x in items))
    turns = [(x, t) for x in done for t in x["turns"]]
    secs = sorted(t["seconds"] for _, t in turns)

    def rate(rows: list[tuple[dict[str, Any], dict[str, Any]]]) -> str:
        return f"{sum(not t['problems'] for _, t in rows)}/{len(rows)}"

    lines = [f"# Scenarios: {rate(turns)} turns passed", "", f"Time: median {statistics.median(secs)} s, slowest {secs[-1]} s", ""]
    for lang in ("en", "hi", "hinglish"):
        lines.append(f"- {lang}: {rate([x for x in turns if x[0]['lang'] == lang])}")
    lines.append(f"- memory: {rate([x for x in turns if 'memory' in x[0]['tags']])}")
    summary = "\n".join(lines)
    for x in done:
        lines += ["", f"## {x['id']} ({x['area']}, {x['lang']})"]
        for t in x["turns"]:
            lines += ["", f"**{t['q']}** — {t['status']}, {t['seconds']} s, cards {t['cards']}, buttons {t['actions']}, pages {t['pages']}", "", str(t["text"])]
            lines += [f"- PROBLEM: {p}" for p in t["problems"]]
    out = Path(args.out) / f"scenarios-{datetime.now():%Y%m%d-%H%M%S}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    print(summary)
    for x, t in turns:
        if t["problems"]:
            print(f"  {x['id']}: {t['q'][:60]} → {'; '.join(t['problems'])}")
    print(f"report: {out.with_suffix('.md')}")
    return 0 if all(not t["problems"] for _, t in turns) else 1
