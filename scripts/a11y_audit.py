"""Accessibility audit of the AU Saarthi widget: axe-core (WCAG 2.0/2.1/2.2 A + AA rules) plus scripted keyboard checks.

Runs against the demo page served by a local API (`saarthi serve`), at desktop and phone widths, with the panel open
and an answer showing. axe scans inside the widget's open Shadow DOM. Automated rules cover roughly a third of WCAG AA;
docs/ACCESSIBILITY.md lists the manual checks that complete the audit.

    uv run --no-sync python ../scripts/a11y_audit.py [--api http://127.0.0.1:8000] [--out ../evals/results/a11y.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
AXE = ROOT / "widget" / "node_modules" / "axe-core" / "axe.min.js"
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
QUESTION = "What is the FD interest rate for senior citizens for 2 years?"


async def axe(page) -> dict:
    await page.add_script_tag(path=str(AXE))
    return await page.evaluate("(tags) => axe.run(document, {runOnly: {type: 'tag', values: tags}})", TAGS)


def summary(res: dict) -> dict:
    return {
        "violations": [
            {"id": v["id"], "impact": v["impact"], "help": v["help"], "nodes": len(v["nodes"]), "targets": [n["target"] for n in v["nodes"][:3]]}
            for v in res["violations"]
        ],
        "passes": len(res["passes"]),
        "incomplete": [{"id": v["id"], "help": v["help"], "nodes": len(v["nodes"])} for v in res["incomplete"]],
    }


async def widget_only(page, res: dict) -> dict:
    """Keep only results inside the widget (the demo page around it is not part of the product)."""
    keep = lambda nodes: [n for n in nodes if isinstance(n["target"][0], list)]  # noqa: E731  (shadow-DOM path = inside the widget)
    out = dict(res)
    for k in ("violations", "incomplete", "passes"):
        out[k] = [dict(v, nodes=keep(v["nodes"])) for v in res[k]]
        out[k] = [v for v in out[k] if v["nodes"]]
    return out


async def keyboard(page) -> dict:
    """Tab reaches the launcher, Enter opens the panel with focus inside, Escape closes it and focus returns."""
    checks: dict[str, bool] = {}
    await page.keyboard.press("Escape")
    await page.evaluate("document.activeElement && document.activeElement.blur()")
    found = False
    for _ in range(40):
        await page.keyboard.press("Tab")
        label = await page.evaluate(
            "() => { let a=document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a=a.shadowRoot.activeElement; return a ? (a.className||'') + '|' + (a.textContent||'').trim().slice(0,40) : '' }"
        )
        if "launcher" in label:
            found = True
            break
    checks["launcher reachable by Tab"] = found
    if found:
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(600)
        inside = await page.evaluate(
            "() => { const p=document.querySelector('#panel'); return !!(p && p.shadowRoot && p.shadowRoot.activeElement) }"
        )
        checks["Enter opens panel, focus moves inside"] = inside
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(400)
        closed = await page.evaluate("() => !document.querySelector('#panel').shadowRoot.querySelector('textarea')")
        back = await page.evaluate(
            "() => { const p=document.querySelector('#panel'); const a=p.shadowRoot.activeElement; return !!a && (a.className||'').includes('launcher') }"
        )
        checks["Escape closes panel"] = closed
        checks["focus returns to launcher"] = back
    return checks


async def run(api: str) -> dict:
    report: dict = {"tags": TAGS, "runs": {}}
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        except Exception:  # Playwright's own browser not downloaded: use the installed Google Chrome instead
            browser = await p.chromium.launch(channel="chrome")
        for name, vp in {"desktop 1280x800": (1280, 800), "phone 375x812": (375, 812)}.items():
            page = await browser.new_page(viewport={"width": vp[0], "height": vp[1]})
            await page.goto(f"{api}/static/demo.html", wait_until="networkidle")
            await page.locator("#panel button.launcher").click()
            await page.locator("#panel textarea").fill(QUESTION)
            await page.locator("#panel textarea").press("Enter")
            await page.wait_for_timeout(1500)
            await page.locator("#panel .msg.bot .sources, #panel .msg.bot .results").first.wait_for(timeout=60000)
            res = await widget_only(page, await axe(page))
            report["runs"][name] = summary(res)
            await page.close()
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        await page.goto(f"{api}/static/demo.html", wait_until="networkidle")
        report["keyboard"] = await keyboard(page)
        await browser.close()
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default=str(ROOT / "evals" / "results" / "a11y.json"))
    a = ap.parse_args()
    if not AXE.exists():
        sys.exit("axe-core missing: run `npm install` in widget/")
    rep = asyncio.run(run(a.api))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
    for name, r in rep["runs"].items():
        print(f"{name}: {len(r['violations'])} violation types, {r['passes']} rules passed, {len(r['incomplete'])} need manual review")
        for v in r["violations"]:
            print(f"  [{v['impact']}] {v['id']}: {v['help']} ({v['nodes']} nodes) {v['targets'][:2]}")
    for k, v in rep["keyboard"].items():
        print(f"keyboard: {k}: {'pass' if v else 'FAIL'}")


if __name__ == "__main__":
    main()
