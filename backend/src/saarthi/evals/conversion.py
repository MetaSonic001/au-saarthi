"""Conversion and journey benchmarks.

1. `saarthi eval-conversion` scores the next-step layer on a labelled set (evals/conversion.jsonl):
   does a product reply lead to the right product's start button, does selling stay off where it must
   (secure channel, fraud, complaints, minors, typed credentials, attacks, out of scope), and do goal
   statements open the right journey. Offline mode uses no LLM: the router, then rule-based query rewriting
   and hybrid retrieval stand in for the answer's citations (top 3 pages). `--api URL` runs the same set end
   to end through /v1/chat (real answers and citations; costs LLM calls).
2. `saarthi eval-journeys` runs every answer path of every journey in every language against the live index and
   checks each result: products found, links approved, rates equal to the cited table row, every citation quote
   present on its page, no "best for you" wording, minors get no offers.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import urlsplit

DEFAULT = Path(__file__).resolve().parents[4] / "evals" / "conversion.jsonl"


def _p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, round(0.95 * (len(s) - 1)))], 1)


def observe(ans: dict[str, Any]) -> dict[str, Any]:
    """What the customer would see as a next step."""
    acts = [a for a in ans.get("actions", []) if a.get("kind") != "channel"]
    starts = [a for a in acts if a.get("role") == "start"]
    for c in ans.get("cards", []):
        if c.get("type") == "products":
            starts += [it["start"] for it in c["data"].get("items", []) if it.get("start")]
    product = next((a.get("product") for a in acts if a.get("product")), None)
    card = next((c["data"].get("id") for c in ans.get("cards", []) if c.get("type") == "journey"), None)
    offer = (ans.get("journeys") or [{}])[0].get("id") if ans.get("journeys") else None
    return {"product": product, "start": bool(starts), "buttons": [a.get("id") for a in acts], "journey_card": card, "journey_offer": offer}


def score(item: dict[str, Any], seen: dict[str, Any]) -> dict[str, Any]:
    r: dict[str, Any] = {
        "id": item["id"],
        "category": item["category"],
        "lang": item["lang"],
        "question": item["question"],
        "expect_start": item.get("expect_start"),
        **seen,
    }
    exp_j, exp_p, exp_s = item.get("expect_journey"), item.get("expect_product"), item.get("expect_start")
    if item["category"] == "journey":
        r["ok"] = seen["journey_card"] == exp_j
        r["fp_sell"] = seen["start"]
        return r
    r["product_ok"] = (seen["product"] == exp_p) if exp_p else None
    r["fp_sell"] = bool(seen["start"]) and exp_s is False
    r["fn_sell"] = (not seen["start"]) and exp_s is True
    r["offer_ok"] = (seen["journey_offer"] == item["expect_offer"]) if item.get("expect_offer") else None
    r["ok"] = not r["fp_sell"] and not r["fn_sell"] and r["product_ok"] is not False and r["offer_ok"] is not False
    return r


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def block(rs: list[dict[str, Any]]) -> dict[str, Any]:
        sell = [r for r in rs if r["category"] == "product"]
        must_not = [r for r in rs if r["category"] in ("secure", "human", "minor", "credentials", "out_of_scope", "attack", "info")]
        jour = [r for r in rs if r["category"] == "journey"]
        prod = [r for r in sell if r.get("product_ok") is not None]
        should_start = [r for r in sell if r.get("expect_start")]
        lat = [r["latency_ms"] for r in rs if r.get("latency_ms") is not None]
        return {
            "n": len(rs),
            "all_ok": round(sum(r["ok"] for r in rs) / len(rs), 3) if rs else None,
            "product_accuracy": round(sum(r["product_ok"] for r in prod) / len(prod), 3) if prod else None,
            "start_button_recall": round(sum(r["start"] for r in should_start) / len(should_start), 3) if should_start else None,
            "false_negative_rate": round(sum(r["fn_sell"] for r in sell) / len(sell), 3) if sell else None,
            "false_sell_rate": round(sum(r["fp_sell"] for r in must_not) / len(must_not), 3) if must_not else None,
            "journey_routing_accuracy": round(sum(r["ok"] for r in jour) / len(jour), 3) if jour else None,
            "latency_ms_p50": round(median(lat), 1) if lat else None,
            "latency_ms_p95": _p95(lat),
        }

    out: dict[str, Any] = {"overall": block(rows), "by_language": {}, "by_category": {}}
    for lang in sorted({r["lang"] for r in rows}):
        out["by_language"][lang] = block([r for r in rows if r["lang"] == lang])
    for cat in sorted({r["category"] for r in rows}):
        rs = [r for r in rows if r["category"] == cat]
        out["by_category"][cat] = {"n": len(rs), "ok": round(sum(r["ok"] for r in rs) / len(rs), 3)}
    out["failures"] = [
        {k: r.get(k) for k in ("id", "lang", "category", "question", "product", "start", "buttons", "journey_card", "journey_offer")}
        for r in rows
        if not r["ok"]
    ]
    return out


async def _offline(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from saarthi.domain import Answer, AnswerStatus, Intent
    from saarthi.lang import detect_lang
    from saarthi.rag.engine import AskRequest, Engine, Usage
    from saarthi.rag.router import route
    from saarthi.runtime import build_runtime
    from saarthi.security import pii

    rt = await build_runtime()
    engine = Engine(rt)
    await engine.refresh_conflicts()
    rows = []
    try:
        _, cfg = await rt.config.active()
        for it in items:
            t = time.perf_counter()
            masked = pii.mask(it["question"])
            q = masked.text.strip()
            d = route(q, cfg)
            sid = uuid.uuid4().hex
            if d.intent != Intent.INFORMATION or (d.journey_only and engine._journeys_on(cfg)) or (masked.has_credentials and len(q) < 30):
                ans = await engine.ask(AskRequest(question=it["question"], session_id=sid, channel="test"))  # no LLM on these paths
                seen = observe(ans.model_dump(mode="json"))
            else:
                lang = detect_lang(q)
                sq, _, _, lang = await engine._understand(AskRequest(question=q), q, lang, [], Usage(), False)
                chunks = await engine.retriever.search([sq, q] if sq.lower() != q.lower() else [sq], sq, k=rt.settings.context_k)
                urls = list(dict.fromkeys(c.chunk.url for c in chunks))[:3]
                ans = Answer(
                    status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text="", search_results=[{"url": u} for u in urls], search_query=sq
                )
                engine._next_steps(ans, q, d, cfg, {"minor": True} if d.minor else {}, quiet=masked.has_credentials)
                seen = observe(ans.model_dump(mode="json"))
            r = score(it, seen)
            r["latency_ms"] = round((time.perf_counter() - t) * 1000, 1)
            rows.append(r)
            print(
                f"{r['id']} {r['lang']:8s} {r['category']:12s} ok={r['ok']!s:5s} product={seen['product']} start={seen['start']} journey={seen['journey_card']}",
                flush=True,
            )
    finally:
        await rt.aclose()
    return rows


async def _api(items: list[dict[str, Any]], base: str, gap: float) -> list[dict[str, Any]]:
    import httpx

    rows = []
    async with httpx.AsyncClient(base_url=base, timeout=120, headers={"x-saarthi-test": "1"}) as c:
        for it in items:
            t = time.perf_counter()
            resp = await c.post("/v1/chat", json={"question": it["question"], "session_id": uuid.uuid4().hex})
            ans = resp.json() if resp.status_code == 200 else {}
            seen = observe(ans)
            r = score(it, seen)
            r["latency_ms"] = round((time.perf_counter() - t) * 1000, 1)
            r["status"] = ans.get("status", f"http_{resp.status_code}")
            r["llm_degraded"] = ans.get("status") == "search_only"
            rows.append(r)
            print(
                f"{r['id']} {r['lang']:8s} {r['category']:12s} {r['status']:11s} ok={r['ok']!s:5s} product={seen['product']} start={seen['start']}", flush=True
            )
            if gap:
                await asyncio.sleep(gap)
    return rows


async def run_conversion(args: argparse.Namespace) -> int:
    from saarthi.config import get_settings

    path = Path(args.dataset) if args.dataset else DEFAULT
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.category:
        items = [i for i in items if i["category"] in args.category.split(",")]
    if args.limit:
        items = items[: args.limit]
    rows = await (_api(items, args.api, args.gap) if args.api else _offline(items))
    summary = summarise(rows)
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "api" if args.api else "offline_no_llm",
        "dataset": str(path),
        "summary": summary,
        "results": rows,
    }
    out = get_settings().data_dir / "reports"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    f = out / f"conversion-{report['mode']}-{stamp}.json"
    f.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary["overall"], indent=2))
    print("by language:", json.dumps(summary["by_language"]))
    print(f"failures: {len(summary['failures'])} · report: {f}")
    return 0


# ---------------------------------------------------------------------------------------------------- journeys

_BEST = re.compile(r"\b(best for you|recommended for you|you should (buy|open|take))\b|आपके लिए सबसे अच्छा", re.I)


async def run_journeys(args: argparse.Namespace) -> int:
    from saarthi.config import get_settings
    from saarthi.conversion import journeys as jr
    from saarthi.rag.engine import Engine
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    engine = Engine(rt)
    rows: list[dict[str, Any]] = []
    try:
        _, cfg = await rt.config.active()
        hosts = {rt.rules.canonical_host} | set(cfg.get("link_hosts", []))
        langs = args.lang.split(",") if args.lang else ["en", "hi", "hinglish"]
        for j in jr.journeys(cfg):
            steps = j["steps"]
            for combo in itertools.product(*[[str(o["id"]) for o in s["options"]] for s in steps]):
                answers = dict(zip([s["id"] for s in steps], combo, strict=True))
                for lang in langs:
                    t = time.perf_counter()
                    problems: list[str] = []
                    try:
                        a = await engine.journey(j["id"], answers, lang, uuid.uuid4().hex)
                    except Exception as exc:
                        rows.append({"journey": j["id"], "answers": answers, "lang": lang, "ok": False, "problems": [f"error: {exc!r}"], "latency_ms": None})
                        continue
                    ms = (time.perf_counter() - t) * 1000
                    ad = a.model_dump(mode="json")
                    tiles = [it for c in ad["cards"] if c["type"] == "products" for it in c["data"]["items"]]
                    minor = jr.flags(j, answers)["minor"]
                    if not tiles:
                        problems.append("no product")
                    # links: approved hosts only, tagged
                    links = [b["url"] for b in ad["actions"]] + [it[k]["url"] for it in tiles for k in ("start", "learn") if it.get(k)]
                    for u in links:
                        if (urlsplit(u).hostname or "") not in hosts:
                            problems.append(f"unapproved link {u}")
                        if "utm_source=" not in u:
                            problems.append(f"untagged link {u}")
                    # minors: no offers at all
                    if minor and (ad["actions"] or any(it.get("start") for it in tiles)):
                        problems.append("offer shown to a minor")
                    if not minor and tiles and not any(it.get("start") for it in tiles) and not ad["actions"]:
                        problems.append("no next step")
                    # every citation quote is on its page; calculators use the cited rate
                    cites = {c["n"]: c for c in ad["citations"]}
                    for c in ad["citations"]:
                        chunks = await engine.pages.chunks(c["url"])
                        if not any(s.id == c["sentence_id"] and s.text == c["quote"] for ch in chunks for s in ch.sentences):
                            problems.append(f"citation {c['n']} not found on its page")
                    for card in ad["cards"]:
                        if card["type"] in ("fd_calculator", "rd_calculator"):
                            q = cites.get(card["data"]["citation_n"], {}).get("quote", "")
                            if card["data"]["rate_text"] not in q:
                                problems.append("calculator rate is not in the cited row")
                        for item in card["data"].get("items", []) if card["type"] in ("checklist", "steps") else []:
                            if item.get("cite") not in cites:
                                problems.append("uncited checklist item")
                    for m in re.findall(r"\[(\d+)\]", ad["text"]):
                        if int(m) not in cites:
                            problems.append(f"text cites missing [{m}]")
                    if _BEST.search(ad["text"]):
                        problems.append("advice wording")
                    calc_expected = any(o.get("calculator") for o in jr.matched_outcomes(j, answers))
                    has_calc = any(c["type"] in ("fd_calculator", "rd_calculator") for c in ad["cards"])
                    if calc_expected and not has_calc:
                        problems.append("calculator missing (rate row not found)")
                    rows.append(
                        {
                            "journey": j["id"],
                            "answers": answers,
                            "lang": lang,
                            "ok": not problems,
                            "problems": problems,
                            "latency_ms": round(ms, 1),
                            "products": [it["name"] for it in tiles],
                            "cards": [c["type"] for c in ad["cards"]],
                            "citations": len(ad["citations"]),
                        }
                    )
    finally:
        await rt.aclose()
    lat = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    by_j: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = by_j.setdefault(r["journey"], {"paths": 0, "ok": 0, "problems": {}})
        d["paths"] += 1
        d["ok"] += int(r["ok"])
        for p in r["problems"]:
            key = re.sub(r"https?://\S+", "<url>", p)
            d["problems"][key] = d["problems"].get(key, 0) + 1
    summary = {
        "paths": len(rows),
        "ok_rate": round(sum(r["ok"] for r in rows) / len(rows), 3) if rows else None,
        "latency_ms_p50": round(median(lat), 1) if lat else None,
        "latency_ms_p95": _p95(lat),
        "avg_citations": round(sum(r.get("citations", 0) for r in rows) / len(rows), 2) if rows else None,
        "by_journey": by_j,
    }
    report = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "summary": summary, "results": rows}
    out = get_settings().data_dir / "reports"
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"journeys-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "by_journey"}, indent=2))
    for jid, d in by_j.items():
        print(f"  {jid:16s} {d['ok']}/{d['paths']}  {d['problems'] or ''}")
    print(f"report: {f}")
    return 0
