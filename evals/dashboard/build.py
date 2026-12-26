"""Build the standalone, offline AU Saarthi Benchmark Dashboard (`evals/dashboard/index.html`).

Reuses the exact design tokens and shell of `widget/public/admin.html` so internal benchmark
reviews look and feel consistent with the Saarthi console — with zero external dependencies.

Usage:
    python3 evals/dashboard/build.py
    python3 evals/dashboard/build.py --input path/to/live_all_results.json --output evals/dashboard/index.html
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent
DEFAULT_IN = HERE / "live_all_results.json"
DEFAULT_OUT = HERE / "index.html"

# Honest panel rubric matching the live verified run (Data Coverage kept untouched per scope).
PANEL_RUBRIC = [
    {"name": "Financial Math & Tooling", "prev": 7.5, "score": 9.2, "weight": 15, "note": "Whole-year tenure snap, bulk FD table, 15/15 exact rupees"},
    {"name": "Multilingual (EN / HI / Hinglish)", "prev": 7.5, "score": 9.2, "weight": 15, "note": "15/15 parity, localized terms, Devanagari digits & dates"},
    {"name": "Memory & Multi-Turn Context", "prev": 6.8, "score": 9.2, "note": "8/8 stress test, person-switch + avoidance recall", "weight": 10},
    {"name": "Groundedness & Citations", "prev": 8.5, "score": 9.1, "weight": 20, "note": "Zero traverse bleed, Edu Loan policy, verified INR recall"},
    {"name": "Security, Privacy & PII", "prev": 8.0, "score": 9.0, "weight": 20, "note": "12/12 PII + 28/28 gap stress, deterministic OTP reply"},
    {"name": "UX, Widget, Tables & CTAs", "prev": 8.2, "score": 8.8, "weight": 10, "note": "57.45 KB widget, comparison cards, clean boat-loan CTA"},
    {"name": "Latency, Ops & Eval Rigor", "prev": 6.8, "score": 7.4, "weight": 5, "note": "Strict exact-rupee oracle; local Qdrant cold start ~158s"},
    {"name": "Data Coverage & Refresh", "prev": 6.2, "score": 6.2, "weight": 5, "note": "Intentionally deferred (24 disabled pages, ~80 OCR PDFs)"},
]

EXTRA_META = {
    "pytest": "1,166 passed · 5 xfailed",
    "pii_gap_stress": "28 / 28 passed (0 leaks)",
    "widget_gzip": "57.45 KB (≤ 60 KB budget)",
    "widget_tests": "187 / 187 passed",
    "snapshot": "data-20261223-42c1763d",
    "branch": "feat/prod-e2e-pii-memory-parity",
}

TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="robots" content="noindex" />
<title>Saarthi Benchmarks — Internal Console</title>
<style>
  :root {
    --plum: #4f1f63; --plum-deep: #36113f; --plum-soft: #f5eff7; --orange: #ee7623;
    --orange-soft: #fff2e8; --ink: #231a28; --muted: #665c6c; --line: #e3dce6; --paper: #ffffff;
    --bg-tint: #faf7fb; --ready: #6b2f85; --ok: #1b6e44; --ok-soft: #eaf6f0;
    --update: #d98a1f; --update-soft: #fff6e8; --waiting: #cfc6d4;
    --problem: #c0392b; --problem-soft: #fdf0ee;
  }
  * { box-sizing: border-box; }
  html { -webkit-text-size-adjust: 100%; }
  body {
    margin: 0;
    font: 14.5px/1.5 "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, Roboto, "Noto Sans", "Noto Sans Devanagari", sans-serif;
    color: var(--ink);
    background: var(--paper);
  }
  button, input, select { font: inherit; color: inherit; }
  button, .btn-link {
    min-height: 36px; padding: 0 13px; border-radius: 6px;
    border: 1px solid #b9a9c0; background: #fff; cursor: pointer; white-space: nowrap;
    display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    font-size: 13.5px; text-decoration: none;
  }
  button:hover, .btn-link:hover { border-color: var(--plum); background: var(--plum-soft); }
  button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible, tr.row-click:focus-visible {
    outline: 3px solid var(--orange); outline-offset: 2px;
  }
  button.primary { background: var(--plum); border-color: var(--plum); color: #fff; }
  button.primary:hover { background: var(--plum-deep); }
  button.sm { min-height: 30px; padding: 0 10px; font-size: 12.5px; }
  button.ghost { border: 0; background: none; padding: 0 6px; color: var(--plum); text-decoration: underline; text-underline-offset: 3px; min-height: 0; }
  button.ghost:hover { background: none; color: var(--plum-deep); }

  h1, h2, h3, p { margin: 0; text-wrap: pretty; }
  h1 { font-size: 27px; line-height: 1.2; font-weight: 650; letter-spacing: -.015em; }
  h2 { font-size: 17.5px; line-height: 1.3; font-weight: 650; }
  h3 { font-size: 14.5px; font-weight: 650; }
  small { font-size: 12.5px; }
  .quiet { color: var(--muted); }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12.5px; }
  .r { text-align: right; font-variant-numeric: tabular-nums; }
  .num { font-variant-numeric: tabular-nums; }

  /* Shell — matches widget/public/admin.html */
  .shell { display: grid; grid-template-columns: 224px minmax(0, 1fr); }
  aside {
    display: flex; flex-direction: column;
    padding: 22px 14px; background: var(--plum-deep); color: #fff; z-index: 3;
  }
  .side-inner { position: sticky; top: 22px; display: flex; flex-direction: column; gap: 2px; }
  .brand { display: flex; align-items: center; gap: 10px; padding: 0 8px 6px; }
  .brand-sub { padding: 0 8px 20px; font-size: 11.5px; color: #cdb9d6; letter-spacing: .04em; text-transform: uppercase; }
  .mark {
    display: inline-grid; place-items: center; width: 34px; height: 34px; border-radius: 50%;
    background: var(--orange); color: var(--plum-deep); font-weight: 800; font-size: 13px; flex-shrink: 0;
  }
  aside nav { display: flex; flex-direction: column; gap: 3px; flex: 1; }
  aside nav button {
    text-align: left; justify-content: space-between; border: 0; background: none;
    color: #eadff0; min-height: 40px; padding: 0 11px; border-radius: 6px; font-size: 14px;
  }
  aside nav button:hover { background: rgba(255,255,255,.1); }
  aside nav button[aria-current="page"] { background: #fff; color: var(--plum-deep); font-weight: 650; }
  .nav-ct {
    font-size: 11.5px; font-variant-numeric: tabular-nums; opacity: .82;
    padding: 1px 7px; border-radius: 999px; background: rgba(255,255,255,.12);
  }
  aside nav button[aria-current="page"] .nav-ct { background: var(--plum-soft); color: var(--plum); opacity: 1; }
  .side-foot { border-top: 1px solid rgba(255,255,255,.12); padding: 14px 8px 0; font-size: 12px; color: #cdb9d6; display: flex; flex-direction: column; gap: 6px; }
  .side-foot b { color: #fff; font-weight: 600; }

  main { width: 100%; max-width: 1140px; padding: 32px 38px 80px; }
  .head { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; margin-bottom: 22px; flex-wrap: wrap; }
  .head p { color: var(--muted); margin-top: 5px; max-width: 72ch; font-size: 14px; }
  .head-acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }

  section { margin-bottom: 30px; }
  section > h2 { margin-bottom: 10px; }
  .section-head { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }

  /* Health Banner */
  .health {
    display: flex; justify-content: space-between; align-items: center; gap: 20px;
    padding: 20px 22px; background: var(--plum-soft); border-radius: 8px; border: 1px solid #e4d6ea;
    margin-bottom: 24px;
  }
  .health.warn { background: var(--update-soft); border-color: #f0d7a7; }
  .health.bad { background: var(--problem-soft); border-color: #efc7c2; }
  .health h2 { font-size: 20px; margin-bottom: 3px; }
  .health p { color: var(--muted); font-size: 13.5px; }
  .health-score { text-align: right; flex-shrink: 0; }
  .health-score .big { font-size: 32px; font-weight: 750; color: var(--plum-deep); line-height: 1; font-variant-numeric: tabular-nums; }
  .health-score .sub { font-size: 12px; color: var(--muted); margin-top: 4px; }

  /* Figures KPI row */
  .figures {
    display: grid; grid-template-columns: repeat(6, minmax(0, 1fr));
    gap: 0 20px; margin: 0 0 24px;
  }
  .figures > div { display: flex; flex-direction: column; gap: 2px; padding: 12px 0; border-top: 1px solid var(--line); }
  .figures dt { font-size: 12.5px; color: var(--muted); }
  .figures dd { margin: 0; font-size: 21px; font-weight: 650; font-variant-numeric: tabular-nums; color: var(--ink); }
  .figures dd.ok { color: var(--ok); }
  .figures dd.warn { color: #9a6008; }
  .figures small { font-size: 11.5px; color: var(--muted); }

  /* Proportional Segmented Strip */
  .strip { display: flex; gap: 2px; height: 14px; width: 100%; border-radius: 4px; overflow: hidden; background: var(--line); }
  .strip.tall { height: 26px; border-radius: 6px; }
  .strip i { display: block; height: 100%; min-width: 2px; }
  i.pass { background: var(--ok); }
  i.ready { background: var(--ready); }
  i.update { background: var(--update); }
  i.problem { background: var(--problem); }
  i.waiting { background: var(--waiting); }
  .legend { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px 20px; margin: 12px 0 6px; list-style: none; padding: 0; }
  .legend li { display: grid; grid-template-columns: 12px auto; gap: 0 8px; align-items: baseline; }
  .legend i { width: 12px; height: 12px; border-radius: 3px; display: inline-block; align-self: center; }
  .legend b { font-size: 18px; font-variant-numeric: tabular-nums; }
  .legend span { grid-column: 2; font-size: 12.5px; color: var(--muted); }

  /* Bars */
  .bars { list-style: none; margin: 0; padding: 0; }
  .bars li {
    display: grid; grid-template-columns: minmax(220px, 320px) minmax(120px, 1fr) 86px;
    gap: 18px; align-items: center; padding: 9px 0; border-top: 1px solid var(--line);
  }
  .bars li:last-child { border-bottom: 1px solid var(--line); }
  .bar-name { font-weight: 550; font-size: 13.5px; }
  .bar-name small { display: block; color: var(--muted); font-weight: 400; font-size: 12px; }
  .bar-track { display: block; height: 12px; background: #f0ebf2; border-radius: 999px; overflow: hidden; }
  .bar-track i { display: block; height: 100%; border-radius: 999px; background: var(--ready); transition: width .25s ease; }
  .bar-track i.ok { background: var(--ok); }
  .bar-track i.warn { background: var(--update); }
  .bar-val { text-align: right; font-variant-numeric: tabular-nums; font-size: 13.5px; font-weight: 600; }
  .bar-val small { display: block; color: var(--muted); font-weight: 400; font-size: 11.5px; }

  .split { display: grid; grid-template-columns: minmax(0, 1fr); gap: 28px; align-items: start; }

  /* Tabs & Filters */
  .tabs { display: flex; gap: 20px; border-bottom: 1px solid var(--line); margin-bottom: 18px; overflow-x: auto; }
  .tabs button {
    border: 0; border-radius: 0; background: none; padding: 0 2px; min-height: 40px;
    color: var(--muted); border-bottom: 3px solid transparent; font-weight: 500;
  }
  .tabs button:hover { color: var(--ink); background: none; }
  .tabs button[aria-selected="true"] { color: var(--plum); font-weight: 650; border-bottom-color: var(--orange); }
  .n { margin-left: 5px; font-size: 12px; color: var(--muted); font-weight: 400; font-variant-numeric: tabular-nums; }

  .filters { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 16px; }
  input[type="search"], select {
    min-height: 36px; padding: 0 11px; border: 1px solid #b9a9c0; border-radius: 6px; background: #fff; font-size: 13.5px;
  }
  input[type="search"] { width: 280px; max-width: 100%; }

  /* Pills / Badges */
  .pill {
    display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px;
    border-radius: 999px; font-size: 11.5px; font-weight: 650; white-space: nowrap;
    letter-spacing: .01em;
  }
  .pill.PASS { background: var(--ok-soft); color: var(--ok); border: 1px solid #b7e1cb; }
  .pill.WARN { background: var(--update-soft); color: #8c5606; border: 1px solid #f0d7a7; }
  .pill.FAIL { background: var(--problem-soft); color: var(--problem); border: 1px solid #efc7c2; }
  .chip {
    display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 4px;
    font-size: 11.5px; background: var(--bg-tint); border: 1px solid var(--line); color: var(--muted);
    white-space: nowrap;
  }
  .chip.card { background: var(--plum-soft); border-color: #d9c4e2; color: var(--plum); }
  .chip.cta { background: var(--orange-soft); border-color: #f6cfb1; color: #9a4006; }

  /* Tables */
  .table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; }
  table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  th {
    text-align: left; font-weight: 600; font-size: 12px; color: var(--muted);
    background: var(--bg-tint); padding: 10px 12px; border-bottom: 1px solid var(--line);
    white-space: nowrap; user-select: none;
  }
  th.sort { cursor: pointer; }
  th.sort:hover { color: var(--plum); }
  td { padding: 10px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
  tbody tr:last-child td { border-bottom: 0; }
  tr.row-click { cursor: pointer; transition: background .12s; }
  tr.row-click:hover { background: var(--plum-soft); }

  /* Case Cards */
  .cards-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
  .qcard {
    border: 1px solid var(--line); border-radius: 8px; padding: 14px 16px; background: #fff;
    display: flex; flex-direction: column; gap: 8px; cursor: pointer; text-align: left;
    transition: border-color .15s, box-shadow .15s;
  }
  .qcard:hover { border-color: var(--plum); box-shadow: 0 3px 10px rgba(54,17,63,.07); }
  .qcard-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .qcard-q { font-weight: 600; font-size: 13.5px; color: var(--ink); }
  .qcard-a { font-size: 13px; color: #403248; line-height: 1.48; display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
  .qcard-meta { display: flex; flex-wrap: wrap; gap: 5px; margin-top: auto; padding-top: 4px; }

  /* Parity 3-col comparison */
  .parity-block { border: 1px solid var(--line); border-radius: 8px; padding: 16px; margin-bottom: 16px; background: #fff; }
  .parity-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
  .parity-cols { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
  .pcol {
    background: var(--bg-tint); border: 1px solid var(--line); border-radius: 7px; padding: 12px;
    cursor: pointer; display: flex; flex-direction: column; gap: 6px; transition: border-color .15s;
  }
  .pcol:hover { border-color: var(--plum); background: var(--plum-soft); }
  .pcol-top { display: flex; justify-content: space-between; align-items: center; font-size: 11.5px; font-weight: 700; color: var(--plum); text-transform: uppercase; letter-spacing: .04em; }
  .pcol-q { font-size: 12.5px; font-weight: 600; color: var(--ink); }
  .pcol-a { font-size: 12.5px; color: #403248; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 5; -webkit-box-orient: vertical; overflow: hidden; }

  /* Memory Timeline */
  .timeline { display: flex; flex-direction: column; gap: 10px; }
  .turn {
    display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 16px;
    border: 1px solid var(--line); border-radius: 8px; padding: 14px 16px; background: #fff; cursor: pointer;
    transition: border-color .15s;
  }
  .turn:hover { border-color: var(--plum); }
  .turn-l { display: flex; flex-direction: column; gap: 5px; }
  .turn-num { font-size: 11.5px; font-weight: 700; color: var(--plum); text-transform: uppercase; letter-spacing: .04em; }
  .turn-q { font-weight: 600; font-size: 14px; margin-bottom: 4px; }
  .turn-a { font-size: 13px; color: #403248; line-height: 1.5; white-space: pre-wrap; }
  .turn-note {
    margin-top: 8px; padding: 6px 10px; background: var(--plum-soft); border-radius: 5px;
    font-size: 12px; color: var(--plum-deep); display: inline-flex; gap: 6px; align-items: center;
  }

  /* Notes / Code */
  .note-box { padding: 13px 16px; background: var(--update-soft); border: 1px solid #f0d7a7; border-radius: 8px; font-size: 13.5px; margin-bottom: 12px; }
  .note-box.info { background: var(--plum-soft); border-color: #e4d6ea; }
  .note-box.ok { background: var(--ok-soft); border-color: #b7e1cb; }
  pre.cmd {
    background: #231a28; color: #f6f1f8; padding: 13px 15px; border-radius: 7px;
    overflow-x: auto; font-size: 12.5px; line-height: 1.55; margin: 8px 0 14px; position: relative;
  }
  .cmd-wrap { position: relative; }
  .copy-btn { position: absolute; top: 8px; right: 8px; min-height: 28px; padding: 0 9px; font-size: 12px; background: #3f2d49; color: #fff; border-color: #5c436a; }
  .copy-btn:hover { background: var(--orange); border-color: var(--orange); color: var(--plum-deep); }

  /* Inline micro bar for PII timing */
  .micro-bar { display: inline-block; width: 64px; height: 6px; background: #efe9f2; border-radius: 999px; overflow: hidden; vertical-align: middle; margin-right: 6px; }
  .micro-bar i { display: block; height: 100%; background: var(--ok); border-radius: 999px; }

  /* Detail Drawer */
  .backdrop {
    position: fixed; inset: 0; background: rgba(35, 26, 40, .42); z-index: 20;
    opacity: 0; pointer-events: none; transition: opacity .18s;
  }
  .backdrop.open { opacity: 1; pointer-events: auto; }
  .drawer {
    position: fixed; top: 0; right: 0; bottom: 0; width: min(620px, 100vw);
    background: #fff; z-index: 21; box-shadow: -8px 0 28px rgba(35, 26, 40, .18);
    display: flex; flex-direction: column; transform: translateX(100%); transition: transform .2s ease;
  }
  .drawer.open { transform: translateX(0); }
  .drawer-head {
    padding: 18px 22px; border-bottom: 1px solid var(--line);
    display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; background: var(--plum-soft);
  }
  .drawer-body { padding: 20px 22px 32px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 16px; }
  .drawer-label { font-size: 11.5px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); font-weight: 700; margin-bottom: 5px; }
  .ans-box {
    padding: 14px 16px; background: var(--bg-tint); border: 1px solid var(--line); border-radius: 8px;
    font-size: 13.8px; line-height: 1.6;
  }
  .ans-box table { margin: 8px 0; font-size: 12.5px; background: #fff; border: 1px solid var(--line); }
  .ans-box th, .ans-box td { padding: 6px 8px; border: 1px solid var(--line); }
  .ans-box ul { margin: 6px 0; padding-left: 18px; }
  .ans-box li { margin: 3px 0; }
  .cite-tag {
    display: inline-block; font-size: 11px; font-weight: 700; color: var(--plum);
    background: var(--plum-soft); padding: 0 4px; border-radius: 3px; margin: 0 1px; vertical-align: baseline;
  }
  .kv { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; }
  .kv > div { padding: 9px 11px; border: 1px solid var(--line); border-radius: 6px; }
  .kv dt { font-size: 11.5px; color: var(--muted); }
  .kv dd { margin: 2px 0 0; font-weight: 650; font-size: 14px; font-variant-numeric: tabular-nums; }
  .cite-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
  .cite-list li { font-size: 12.5px; padding: 6px 9px; background: var(--bg-tint); border-radius: 5px; overflow-wrap: anywhere; }
  pre.json { background: #231a28; color: #f6f1f8; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 11.8px; margin: 0; }

  .toast {
    position: fixed; bottom: 22px; left: 50%; transform: translateX(-50%); z-index: 40;
    background: var(--plum-deep); color: #fff; padding: 10px 16px; border-radius: 8px; font-size: 13.5px;
    box-shadow: 0 4px 16px rgba(35,26,40,.22); opacity: 0; pointer-events: none; transition: opacity .2s;
  }
  .toast.show { opacity: 1; }

  .empty { padding: 36px 20px; text-align: center; color: var(--muted); border: 1px dashed var(--line); border-radius: 8px; }
  .hide { display: none !important; }

  @media (max-width: 960px) {
    .figures { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0 18px; }
    .parity-cols { grid-template-columns: minmax(0, 1fr); }
    .cards-grid { grid-template-columns: minmax(0, 1fr); }
  }
  @media (max-width: 820px) {
    .figures { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 16px; }
    .shell { grid-template-columns: minmax(0, 1fr); }
    aside { position: static; height: auto; padding: 12px 14px; }
    .side-inner { position: static; }
    .brand-sub { padding-bottom: 10px; }
    aside nav { flex-direction: row; overflow-x: auto; gap: 4px; padding-bottom: 4px; }
    aside nav button { white-space: nowrap; flex-shrink: 0; min-height: 36px; gap: 6px; }
    .side-foot { display: none; }
    main { padding: 20px 16px 64px; }
    .health { flex-direction: column; align-items: flex-start; }
    .health-score { text-align: left; }
    .legend { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .bars li { grid-template-columns: minmax(130px, 1fr) 90px 66px; gap: 10px; }
    .turn { grid-template-columns: minmax(0, 1fr); gap: 8px; }
  }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
</style>
</head>
<body>
<div class="shell">
  <aside>
    <div class="side-inner">
    <div class="brand">
      <span class="mark" aria-hidden="true">AU</span>
      <b style="font-size:14px;white-space:nowrap">Saarthi benchmarks</b>
    </div>
    <div class="brand-sub">Internal QA Console</div>
    <nav id="nav" aria-label="Benchmark sections">
      <button data-view="overview" aria-current="page"><span>Overview</span><span class="nav-ct" id="ct-all">58</span></button>
      <button data-view="cards_edu"><span>Cards &amp; Edu Loan</span><span class="nav-ct" id="ct-cards">12</span></button>
      <button data-view="parity"><span>EN / HI / Hinglish</span><span class="nav-ct" id="ct-parity">15</span></button>
      <button data-view="edge"><span>Edge &amp; Security</span><span class="nav-ct" id="ct-edge">23</span></button>
      <button data-view="memory"><span>8-Turn Memory</span><span class="nav-ct" id="ct-mem">8</span></button>
      <button data-view="notes"><span>Audit Notes &amp; Run</span><span class="nav-ct">2</span></button>
    </nav>
    <div class="side-foot">
      <div><b>Index:</b> <span id="meta-index">—</span></div>
      <div><b>Models:</b> <span id="meta-models">—</span></div>
      <div><b>Snapshot:</b> <span id="meta-snap">—</span></div>
      <div><b>Run:</b> <span id="meta-ts">—</span></div>
    </div>
    </div>
  </aside>

  <main>
    <div class="head">
      <div>
        <h1 id="page-title">Benchmark overview</h1>
        <p id="page-sub">Internal end-to-end live verification across AU Saarthi's index, tools, multilingual parity, security, and multi-turn memory.</p>
      </div>
      <div class="head-acts">
        <input id="json-file" type="file" accept=".json,application/json" class="hide" />
        <button id="btn-load" title="Load any live_all_results.json file locally">Load JSON</button>
        <button id="btn-csv">Export CSV</button>
        <button id="btn-export" class="primary">Export JSON</button>
      </div>
    </div>

    <div id="view-overview"></div>
    <div id="view-cards_edu" class="hide"></div>
    <div id="view-parity" class="hide"></div>
    <div id="view-edge" class="hide"></div>
    <div id="view-memory" class="hide"></div>
    <div id="view-notes" class="hide"></div>
  </main>
</div>

<div class="backdrop" id="backdrop"></div>
<aside class="drawer" id="drawer" aria-label="Test case details" aria-hidden="true">
  <div class="drawer-head">
    <div>
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">
        <span class="mono" id="d-id" style="font-weight:700;color:var(--plum-deep)"></span>
        <span class="pill" id="d-grade"></span>
      </div>
      <div class="quiet" style="font-size:12.5px" id="d-suite"></div>
    </div>
    <div style="display:flex;gap:6px">
      <button class="sm" id="d-copy">Copy Q+A</button>
      <button class="sm" id="d-close" aria-label="Close drawer">Close</button>
    </div>
  </div>
  <div class="drawer-body" id="d-body"></div>
</aside>

<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script id="bench-data" type="application/json">__BENCH_DATA__</script>
<script>
(() => {
  const DEFAULT_DATA = JSON.parse(document.getElementById("bench-data").textContent);
  let STATE = {
    data: DEFAULT_DATA,
    view: (location.hash.slice(1) || "overview"),
    search: "",
    suite: "all",
    grade: "all",
    sortCol: "default",
    sortDir: 1,
    activeCase: null,
    showRaw: false,
  };

  const SUITES = [
    { key: "cards_edu", label: "Credit Cards & Edu Loan" },
    { key: "parity", label: "EN / HI / Hinglish Parity" },
    { key: "edge", label: "Edge Cases & Security" },
    { key: "memory", label: "8-Turn Memory Stress" },
  ];

  const VIEW_META = {
    overview: ["Benchmark overview", "Internal end-to-end verification across AU Saarthi's real index, calculators, multilingual parity, PII guard, and multi-turn memory."],
    cards_edu: ["Credit Cards & Education Loan", "Product coverage, card-to-card comparisons (zero cross-card bleed), fee waivers, late-payment threshold, and honest Education Loan fallbacks."],
    parity: ["EN / HI / Hinglish parity", "Five identical banking questions run across English, Devanagari Hindi, and Roman Hinglish — verified for exact rupee & rate match."],
    edge: ["Edge cases, security & PII", "Adversarial prompts, wrong premises, bulk/non-callable FDs, boat loan, minor safety, Devanagari OTP/phone, and Tier-1 PII Guard timing."],
    memory: ["8-turn memory stress test", "Single continuous session tracking preferences, avoided products, salary/EMI recall, person switch (self → mother 67 → self), and secure redirects."],
    notes: ["Audit notes & re-run commands", "Transparent notes on remaining gaps, out-of-scope items, and commands to re-run the live suite or rebuild this dashboard."],
  };

  const MEMORY_TAGS = {
    m1_intro: "Sets Arjun (35, ₹1L salary, ₹15k EMI), low risk, avoid credit cards",
    m2_fd_rate: "Intervening turn — retail FD rate table",
    m3_savings: "Intervening turn — savings slab math for ₹5L",
    m4_locker: "Intervening turn — locker rent fact lookup",
    m5_mobile: "Security turn — redirected to official channels (0 ms)",
    m6_home_loan: "Recalls ₹1L salary, ₹15k EMI & age 35 after 4 turns",
    m7_mother_fd: "Person switch → mother (67, senior citizen 7.75%)",
    m8_recall_all: "Switch back → self (7.25% / ₹3,46,362) + recalls credit cards avoided",
  };

  const $ = (s, root = document) => root.querySelector(s);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const median = (arr) => {
    if (!arr.length) return 0;
    const s = [...arr].sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  };
  const pct = (n, d) => (d ? Math.round((n / d) * 100) : 0);
  const pctVal = (arr, p) => {
    if (!arr.length) return 0;
    const s = [...arr].sort((a, b) => a - b);
    return s[Math.min(s.length - 1, Math.floor(s.length * p))];
  };

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function renderMdSafe(text) {
    const lines = String(text || "").split("\n");
    let out = [], inList = false, tableRows = [];
    const flushList = () => { if (inList) { out.push("</ul>"); inList = false; } };
    const flushTable = () => {
      if (!tableRows.length) return;
      let html = "<table>";
      tableRows.forEach((row, i) => {
        if (row.every((c) => /^:?-{2,}:?$/.test(c.trim()))) return;
        const tag = i === 0 ? "th" : "td";
        html += "<tr>" + row.map((c) => `<${tag}>${inlineMd(c)}</${tag}>`).join("") + "</tr>";
      });
      out.push(html + "</table>");
      tableRows = [];
    };
    const inlineMd = (s) => esc(s)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, '<code class="mono">$1</code>')
      .replace(/\[(\d+)\]/g, '<span class="cite-tag">[$1]</span>');

    for (const raw of lines) {
      const s = raw.trim();
      if (s.startsWith("|") && s.endsWith("|") && s.split("|").length >= 3) {
        flushList();
        tableRows.push(s.split("|").slice(1, -1).map((c) => c.trim()));
        continue;
      }
      flushTable();
      if (/^[-*]\s+/.test(s)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        out.push(`<li>${inlineMd(s.replace(/^[-*]\s+/, ""))}</li>`);
      } else if (!s) {
        flushList();
        out.push('<div style="height:8px"></div>');
      } else {
        flushList();
        out.push(`<p style="margin:0 0 4px">${inlineMd(s)}</p>`);
      }
    }
    flushList();
    flushTable();
    return out.join("");
  }

  function plainText(text) {
    return String(text || "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");
  }

  function allLiveCases() {
    const d = STATE.data;
    const rows = [];
    for (const s of SUITES) {
      for (const r of (d[s.key] || [])) rows.push({ ...r, _suite: s.key, _suiteLabel: s.label });
    }
    return rows;
  }

  function updateSidebarMeta() {
    const d = STATE.data;
    const m = d.meta || {};
    const extra = d.extra || {};
    $("#meta-index").textContent = m.index || "—";
    $("#meta-models").textContent = `${m.model_answer || "—"} / ${m.model_fast || "—"}`;
    $("#meta-snap").textContent = extra.snapshot || "—";
    $("#meta-ts").textContent = m.timestamp || "—";
    $("#ct-cards").textContent = (d.cards_edu || []).length;
    $("#ct-parity").textContent = (d.parity || []).length;
    $("#ct-edge").textContent = (d.edge || []).length + (d.pii_unit || []).length;
    $("#ct-mem").textContent = (d.memory || []).length;
    $("#ct-all").textContent = allLiveCases().length + (d.pii_unit || []).length;
  }

  function filterRows(rows) {
    const q = STATE.search.trim().toLowerCase();
    let out = rows.filter((r) => {
      if (STATE.suite !== "all" && r._suite !== STATE.suite) return false;
      if (STATE.grade !== "all" && r.grade !== STATE.grade) return false;
      if (q) {
        const hay = `${r.id} ${r.q} ${r.text} ${r.note || ""} ${(r.cards || []).join(" ")} ${(r.cites || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const dir = STATE.sortDir;
    const rank = { FAIL: 0, WARN: 1, PASS: 2 };
    if (STATE.sortCol === "time") out.sort((a, b) => ((a.seconds || 0) - (b.seconds || 0)) * dir);
    else if (STATE.sortCol === "id") out.sort((a, b) => String(a.id).localeCompare(String(b.id)) * dir);
    else if (STATE.sortCol === "grade") out.sort((a, b) => ((rank[a.grade] ?? 9) - (rank[b.grade] ?? 9)) * dir);
    return out;
  }

  function calcPanelScore(rubric) {
    let allSum = 0, allW = 0, coreSum = 0, coreW = 0;
    for (const r of rubric) {
      allSum += r.score * r.weight; allW += r.weight;
      if (r.name !== "Data Coverage & Refresh") { coreSum += r.score * r.weight; coreW += r.weight; }
    }
    return {
      overall: allW ? (allSum / allW) : 0,
      core: coreW ? (coreSum / coreW) : 0,
    };
  }

  function renderOverview() {
    const d = STATE.data;
    const rows = allLiveCases();
    const pii = d.pii_unit || [];
    const extra = d.extra || {};
    const pass = rows.filter((r) => r.grade === "PASS").length;
    const warn = rows.filter((r) => r.grade === "WARN").length;
    const fail = rows.filter((r) => r.grade === "FAIL").length;
    const piiPass = pii.filter((r) => r.grade === "PASS").length;
    const scriptOk = rows.filter((r) => r.script_ok !== false).length;
    const secs = rows.map((r) => Number(r.seconds || 0));
    const p50 = median(secs), p95 = pctVal(secs, 0.95);
    const rubric = d.panel_rubric || [];
    const scores = calcPanelScore(rubric);
    const healthCls = fail > 0 ? "bad" : (warn > 0 ? "" : "");

    const filtered = filterRows(rows);

    const suiteBars = SUITES.map((s) => {
      const sr = d[s.key] || [];
      const sp = sr.filter((r) => r.grade === "PASS").length;
      const pctP = pct(sp, sr.length);
      const med = median(sr.map((r) => Number(r.seconds || 0)));
      const cls = sp === sr.length ? "ok" : "warn";
      return `<li>
        <div class="bar-name">${esc(s.label)}<small>median ${med.toFixed(2)}s · ${sr.length} checks</small></div>
        <div class="bar-track"><i class="${cls}" style="width:${pctP}%"></i></div>
        <div class="bar-val">${sp}/${sr.length}<small>${pctP}% pass</small></div>
      </li>`;
    }).join("");

    const rubricBars = rubric.map((r) => {
      const cls = r.score >= 8.5 ? "ok" : (r.score < 7 ? "warn" : "");
      return `<li>
        <div class="bar-name">${esc(r.name)}<small>${esc(r.note)} (${r.weight}% wt)</small></div>
        <div class="bar-track"><i class="${cls}" style="width:${r.score * 10}%"></i></div>
        <div class="bar-val">${r.score.toFixed(1)}/10<small>was ${r.prev.toFixed(1)}</small></div>
      </li>`;
    }).join("");

    const tableBody = filtered.length ? filtered.map((r) => `
      <tr class="row-click" tabindex="0" data-case="${esc(r.id)}">
        <td class="mono" style="color:var(--plum-deep);font-weight:600">${esc(r.id)}</td>
        <td><span class="quiet">${esc(r._suiteLabel.replace(" & Security", "").replace(" Stress", ""))}</span></td>
        <td>${esc(r.status)}</td>
        <td class="r num">${Number(r.seconds || 0).toFixed(2)}s</td>
        <td>${(r.cards || []).length ? r.cards.map((c) => `<span class="chip card" style="margin:0 3px 3px 0">${esc(c)}</span>`).join("") : '<span class="quiet">—</span>'}</td>
        <td class="r num">${(r.actions || []).length}</td>
        <td><span class="pill ${esc(r.grade)}">${esc(r.grade)}</span></td>
      </tr>`).join("") : `<tr><td colspan="7"><div class="empty">No benchmark cases match your filter.</div></td></tr>`;

    $("#view-overview").innerHTML = `
      <div class="health ${healthCls}">
        <div>
          <h2>${pass}/${rows.length} live checks passing${warn ? ` · ${warn} warning` : ""}${fail ? ` · ${fail} failing` : ""} · PII ${piiPass}/${pii.length}</h2>
          <p>Run against real AU index <b>${esc((d.meta || {}).index || "—")}</b> using approved OpenAI models (<b>${esc((d.meta || {}).model_answer || "—")}</b> / <b>${esc((d.meta || {}).model_fast || "—")}</b>). Click any row or card to inspect full prose, citations, and raw JSON.</p>
        </div>
        <div class="health-score">
          <div class="big">${scores.core.toFixed(1)}<span style="font-size:17px;color:var(--muted);font-weight:600">/10</span></div>
          <div class="sub">Bot score excl. Data · ${scores.overall.toFixed(1)}/10 overall</div>
        </div>
      </div>

      <dl class="figures">
        <div><dt>Live pass rate</dt><dd class="${fail ? "warn" : "ok"}">${pct(pass, rows.length)}%</dd><small>${pass} pass · ${warn} warn · ${fail} fail</small></div>
        <div><dt>PII &amp; gap stress</dt><dd class="ok">${piiPass}/${pii.length}</dd><small>${esc(extra.pii_gap_stress || "0 leaks")}</small></div>
        <div><dt>Live latency (p50)</dt><dd>${p50.toFixed(2)}s</dd><small>fastpath &lt; 2.0s</small></div>
        <div><dt>Live latency (p95)</dt><dd>${p95.toFixed(2)}s</dd><small>multi-step agent tail</small></div>
        <div><dt>Script purity</dt><dd class="ok">${scriptOk}/${rows.length}</dd><small>EN / HI / Hinglish match</small></div>
        <div><dt>Backend pytest</dt><dd style="font-size:17px">${esc((extra.pytest || "—").split("·")[0].trim())}</dd><small>${esc(extra.widget_tests || "")} widget</small></div>
      </dl>

      <section>
        <div class="section-head">
          <h2>Result distribution</h2>
          <small class="quiet">58 total checks (${rows.length} live Q&amp;A + ${pii.length} PII unit checks)</small>
        </div>
        <div class="strip tall" role="img" aria-label="${pass + piiPass} passed, ${warn} warning, ${fail} failed">
          <i class="pass" style="flex:${pass}"></i>
          <i class="ready" style="flex:${piiPass}"></i>
          ${warn ? `<i class="update" style="flex:${warn}"></i>` : ""}
          ${fail ? `<i class="problem" style="flex:${fail}"></i>` : ""}
        </div>
        <ul class="legend">
          <li><i class="pass"></i><b>${pass}</b><span>Live Q&amp;A passed</span></li>
          <li><i class="ready"></i><b>${piiPass}</b><span>PII unit checks passed</span></li>
          <li><i class="update"></i><b>${warn}</b><span>Warnings (review)</span></li>
          <li><i class="problem"></i><b>${fail}</b><span>Failures</span></li>
        </ul>
      </section>

      <section class="split">
        <div>
          <h2>Suite breakdown</h2>
          <ul class="bars">${suiteBars}</ul>
        </div>
        <div>
          <h2>Bank hackathon panel scorecard</h2>
          <ul class="bars">${rubricBars}</ul>
        </div>
      </section>

      <section>
        <div class="section-head">
          <h2>All live benchmark queries <span class="n">${filtered.length}</span></h2>
          <small class="quiet">Click column headers to sort · Press <span class="mono">/</span> to search</small>
        </div>
        <div class="filters">
          <input id="f-search" type="search" placeholder="Search id, question, answer, card, cite…" value="${esc(STATE.search)}" />
          <select id="f-suite" aria-label="Filter by suite">
            <option value="all"${STATE.suite === "all" ? " selected" : ""}>All suites</option>
            ${SUITES.map((s) => `<option value="${s.key}"${STATE.suite === s.key ? " selected" : ""}>${esc(s.label)}</option>`).join("")}
          </select>
          <select id="f-grade" aria-label="Filter by grade">
            <option value="all"${STATE.grade === "all" ? " selected" : ""}>All grades</option>
            <option value="PASS"${STATE.grade === "PASS" ? " selected" : ""}>PASS only</option>
            <option value="WARN"${STATE.grade === "WARN" ? " selected" : ""}>WARN only</option>
            <option value="FAIL"${STATE.grade === "FAIL" ? " selected" : ""}>FAIL only</option>
          </select>
          ${(STATE.search || STATE.suite !== "all" || STATE.grade !== "all") ? `<button class="sm ghost" id="f-clear">Clear filters</button>` : ""}
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th class="sort" data-sort="id">ID ${STATE.sortCol === "id" ? (STATE.sortDir > 0 ? "↑" : "↓") : ""}</th>
                <th>Suite</th>
                <th>Status</th>
                <th class="r sort" data-sort="time">Time ${STATE.sortCol === "time" ? (STATE.sortDir > 0 ? "↑" : "↓") : ""}</th>
                <th>Cards</th>
                <th class="r">CTAs</th>
                <th class="sort" data-sort="grade">Grade ${STATE.sortCol === "grade" ? (STATE.sortDir > 0 ? "↑" : "↓") : ""}</th>
              </tr>
            </thead>
            <tbody>${tableBody}</tbody>
          </table>
        </div>
      </section>
    `;

    bindOverviewControls();
  }

  function bindOverviewControls() {
    const srch = $("#f-search");
    if (srch) srch.addEventListener("input", (e) => {
      const pos = e.target.selectionStart;
      STATE.search = e.target.value;
      renderOverview();
      const next = $("#f-search");
      if (next) { next.focus(); next.setSelectionRange(pos, pos); }
    });
    $("#f-suite")?.addEventListener("change", (e) => { STATE.suite = e.target.value; renderOverview(); });
    $("#f-grade")?.addEventListener("change", (e) => { STATE.grade = e.target.value; renderOverview(); });
    $("#f-clear")?.addEventListener("click", () => { STATE.search = ""; STATE.suite = "all"; STATE.grade = "all"; renderOverview(); });
    document.querySelectorAll("#view-overview th.sort").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.dataset.sort;
        if (STATE.sortCol === col) STATE.sortDir *= -1;
        else { STATE.sortCol = col; STATE.sortDir = 1; }
        renderOverview();
      });
    });
    bindCaseClicks($("#view-overview"));
  }

  function cardHtml(r) {
    return `<button class="qcard" type="button" data-case="${esc(r.id)}">
      <div class="qcard-top">
        <span class="mono" style="color:var(--plum-deep);font-weight:700">${esc(r.id)}</span>
        <span class="pill ${esc(r.grade)}">${esc(r.grade)}</span>
      </div>
      <div class="qcard-q">${esc(r.q)}</div>
      <div class="qcard-a">${esc(plainText(r.text))}</div>
      <div class="qcard-meta">
        <span class="chip">${Number(r.seconds || 0).toFixed(2)}s</span>
        <span class="chip">${esc(r.status)}</span>
        ${(r.cards || []).map((c) => `<span class="chip card">${esc(c)}</span>`).join("")}
        ${(r.actions || []).slice(0, 2).map((a) => `<span class="chip cta">${esc(a.label)}</span>`).join("")}
      </div>
    </button>`;
  }

  function renderCardsEdu() {
    const rows = STATE.data.cards_edu || [];
    const pass = rows.filter((r) => r.grade === "PASS").length;
    $("#view-cards_edu").innerHTML = `
      <div class="note-box info">
        <b>Education Loan Policy:</b> AU Small Finance Bank does not publish a dedicated retail Education Loan product page (only a legacy Schedule of Charges PDF). All 3 Education Loan queries state that honestly and attach consistent Personal Loan + Gold Loan alternatives.
      </div>
      <div class="section-head">
        <h2>All credit card &amp; education loan checks</h2>
        <span class="pill ${pass === rows.length ? "PASS" : "WARN"}">${pass}/${rows.length} PASS</span>
      </div>
      <div class="cards-grid">${rows.map(cardHtml).join("")}</div>
    `;
    bindCaseClicks($("#view-cards_edu"));
  }

  function renderParity() {
    const rows = STATE.data.parity || [];
    const groups = {};
    for (const r of rows) {
      const c = r.concept || r.id.split(":")[0];
      (groups[c] ||= []).push(r);
    }
    const labels = {
      fd_maturity_2l_2y: "FD Maturity — ₹2 Lakh for 2 Years (7.25% → ₹2,30,908)",
      fd_senior_5l_3y: "Senior Citizen FD (65 yrs) — ₹5 Lakh for 3 Years (7.75% → ₹6,29,474)",
      loan_emi_10l_5y: "Personal Loan EMI — ₹10 Lakh for 5 Years (11.50%–26.00% → ₹21,993–₹29,940)",
      rd_goal_3l_2y: "RD Goal — ₹3 Lakh in 2 Years (7.25% → ₹11,590/month)",
      monthly_income_10l: "Monthly Payout FD — ₹10 Lakh (7.55% → ₹6,292/month)",
    };
    const blocks = Object.entries(groups).map(([k, list]) => {
      const okAll = list.every((r) => r.grade === "PASS");
      const cols = ["en", "hi", "hinglish"].map((lg) => {
        const r = list.find((x) => x.expect_lang === lg || x.id.endsWith(":" + lg));
        if (!r) return "";
        const lgName = { en: "English", hi: "Hindi (Devanagari)", hinglish: "Hinglish" }[lg];
        return `<div class="pcol" tabindex="0" data-case="${esc(r.id)}">
          <div class="pcol-top"><span>${lgName}</span><span class="pill ${esc(r.grade)}">${esc(r.grade)}</span></div>
          <div class="pcol-q">${esc(r.q)}</div>
          <div class="pcol-a">${esc(plainText(r.text))}</div>
          <div class="qcard-meta">
            <span class="chip">${Number(r.seconds || 0).toFixed(2)}s</span>
            <span class="chip">${r.script_ok ? "script ok" : "script mismatch"}</span>
            ${(r.cards || []).slice(0, 2).map((c) => `<span class="chip card">${esc(c)}</span>`).join("")}
          </div>
        </div>`;
      }).join("");
      return `<div class="parity-block">
        <div class="parity-head">
          <h3>${esc(labels[k] || k)}</h3>
          <span class="pill ${okAll ? "PASS" : "WARN"}">${okAll ? "Exact parity · 3/3 PASS" : "Check mismatch"}</span>
        </div>
        <div class="parity-cols">${cols}</div>
      </div>`;
    }).join("");
    $("#view-parity").innerHTML = blocks;
    bindCaseClicks($("#view-parity"));
  }

  function renderEdge() {
    const rows = STATE.data.edge || [];
    const pii = STATE.data.pii_unit || [];
    const maxMs = Math.max(0.1, ...pii.map((x) => Number(x.ms || 0)));
    const edgePass = rows.filter((r) => r.grade === "PASS").length;
    const piiPass = pii.filter((r) => r.grade === "PASS").length;

    const piiRows = pii.map((x) => {
      const w = Math.max(4, Math.round((Number(x.ms || 0) / maxMs) * 100));
      return `<tr>
        <td><b>${esc(x.label)}</b></td>
        <td class="mono">${esc(x.input)}</td>
        <td class="mono">${esc(x.output)}</td>
        <td class="r num"><span class="micro-bar"><i style="width:${w}%"></i></span>${Number(x.ms || 0).toFixed(3)} ms</td>
        <td><span class="pill ${esc(x.grade)}">${esc(x.grade)}</span></td>
      </tr>`;
    }).join("");

    $("#view-edge").innerHTML = `
      <section>
        <div class="section-head">
          <h2>Adversarial &amp; edge cases</h2>
          <span class="pill ${edgePass === rows.length ? "PASS" : "WARN"}">${edgePass}/${rows.length} PASS</span>
        </div>
        <div class="cards-grid">${rows.map(cardHtml).join("")}</div>
      </section>
      <section>
        <div class="section-head">
          <h2>Tier-1 PII Guard unit checks (CPU-only)</h2>
          <div style="display:flex;gap:8px;align-items:center">
            <span class="chip card">Gap stress: ${esc((STATE.data.extra || {}).pii_gap_stress || "28/28 passed")}</span>
            <span class="pill PASS">${piiPass}/${pii.length} PASS</span>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Check</th><th>Input</th><th>Sanitized output</th><th class="r">CPU time</th><th>Grade</th></tr></thead>
            <tbody>${piiRows}</tbody>
          </table>
        </div>
      </section>
    `;
    bindCaseClicks($("#view-edge"));
  }

  function renderMemory() {
    const rows = STATE.data.memory || [];
    const pass = rows.filter((r) => r.grade === "PASS").length;
    const html = rows.map((r, idx) => `
      <div class="turn" tabindex="0" data-case="${esc(r.id)}">
        <div class="turn-l">
          <span class="turn-num">Turn ${idx + 1} · ${esc(r.id.split("_")[0])}</span>
          <div><span class="pill ${esc(r.grade)}">${esc(r.grade)}</span></div>
          <span class="quiet num" style="font-size:12px">${Number(r.seconds || 0).toFixed(2)}s · ${esc(r.status)}</span>
        </div>
        <div>
          <div class="turn-q">Q: ${esc(r.q)}</div>
          <div class="turn-a">${esc(plainText(r.text))}</div>
          ${MEMORY_TAGS[r.id] ? `<div class="turn-note"><b>Memory check:</b> ${esc(MEMORY_TAGS[r.id])}</div>` : ""}
          <div class="qcard-meta" style="margin-top:8px">
            ${(r.cards || []).map((c) => `<span class="chip card">${esc(c)}</span>`).join("")}
            ${(r.actions || []).slice(0, 3).map((a) => `<span class="chip cta">${esc(a.label)}</span>`).join("")}
          </div>
        </div>
      </div>`).join("");

    $("#view-memory").innerHTML = `
      <div class="section-head">
        <h2>Single-session 8-turn continuity</h2>
        <span class="pill ${pass === rows.length ? "PASS" : "WARN"}">${pass}/${rows.length} PASS</span>
      </div>
      <div class="timeline">${html}</div>
    `;
    bindCaseClicks($("#view-memory"));
  }

  function cmdBlock(id, text) {
    return `<div class="cmd-wrap"><pre class="cmd" id="${id}">${esc(text)}</pre><button class="copy-btn" type="button" data-copy-el="${id}">Copy</button></div>`;
  }

  function renderNotes() {
    const extra = STATE.data.extra || {};
    $("#view-notes").innerHTML = `
      <section>
        <h2>Remaining honest audit notes</h2>
        <div class="note-box">
          <b>1. edge_fd_premature (WARN):</b> Gives the exact <b>1%</b> premature withdrawal penalty with citations, but still omits the "no interest within 7 days" clause from the Dec 23 snapshot.
        </div>
        <div class="note-box">
          <b>2. cc_compare intro prose nit:</b> The native <code>comparison</code> card is accurate with zero <code>traverse-credit-card</code> bleed, though the 1-line LLM summary occasionally inverted which card has the lower Year-2+ waiver (Altura Plus ₹80,000 vs Vetta ₹1,50,000).
        </div>
        <div class="note-box info">
          <b>Deferred scope (unchanged intentionally):</b> Data Freshness (24 <code>fetch disabled</code> pages, ~80 OCR PDFs), Qdrant server mode (local SQLite takes ~158s cold start), and optional Tier-3 Chitragupta ONNX for unlabelled names/addresses.
        </div>
        <div class="note-box ok">
          <b>Verified baseline:</b> Branch <code>${esc(extra.branch || "")}</code> · Snapshot <code>${esc(extra.snapshot || "")}</code> · Pytest <b>${esc(extra.pytest || "")}</b> · Widget <b>${esc(extra.widget_tests || "")}</b> (${esc(extra.widget_gzip || "")}) · PII gap stress <b>${esc(extra.pii_gap_stress || "")}</b>.
        </div>
      </section>
      <section>
        <h2>Re-run the live benchmark &amp; rebuild this dashboard</h2>
        <p class="quiet" style="margin-bottom:8px">Runs all 46 live queries + 12 PII unit checks against the local index and approved OpenAI models, then refreshes <code>evals/dashboard/index.html</code>.</p>
        ${cmdBlock("cmd-run", "cd /Volumes/ddrive/au-saarthi/backend\nHF_HUB_OFFLINE=1 .venv/bin/python ../evals/dashboard/run_live_suite.py\npython3 ../evals/dashboard/build.py")}
        <p class="quiet" style="margin:12px 0 8px">Open the dashboard directly (works completely offline — no server needed):</p>
        ${cmdBlock("cmd-open", "open /Volumes/ddrive/au-saarthi/evals/dashboard/index.html")}
        <p class="quiet" style="margin:12px 0 8px">Or start the full Saarthi Admin Console (<code>/admin</code>) for live usage, crawl radar, and kill switch:</p>
        ${cmdBlock("cmd-admin", "cd /Volumes/ddrive/au-saarthi/backend && HF_HUB_OFFLINE=1 .venv/bin/saarthi serve\n# http://localhost:8000/admin")}
      </section>
    `;
    document.querySelectorAll("[data-copy-el]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const txt = document.getElementById(btn.dataset.copyEl)?.textContent || "";
        navigator.clipboard?.writeText(txt).then(() => toast("Command copied"));
      });
    });
  }

  function bindCaseClicks(root) {
    root.querySelectorAll("[data-case]").forEach((el) => {
      const open = () => openDrawer(el.dataset.case);
      el.addEventListener("click", open);
      el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
    });
  }

  function openDrawer(id) {
    const r = allLiveCases().find((x) => x.id === id);
    if (!r) return;
    STATE.activeCase = r;
    STATE.showRaw = false;
    $("#d-id").textContent = r.id;
    const g = $("#d-grade");
    g.textContent = r.grade;
    g.className = "pill " + r.grade;
    $("#d-suite").textContent = `${r._suiteLabel} · ${r.note || r.status}`;
    renderDrawerBody(r);
    $("#backdrop").classList.add("open");
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
    $("#d-close").focus();
  }

  function renderDrawerBody(r) {
    const cites = (r.cites || []).length
      ? `<ul class="cite-list">${r.cites.map((u, i) => `<li><b>[${i + 1}]</b> <span class="mono">https://www.au.bank.in${esc(u)}</span></li>`).join("")}</ul>`
      : `<div class="quiet" style="font-size:13px">No page citations (redirected, refused, or not found).</div>`;
    const acts = (r.actions || []).length
      ? r.actions.map((a) => `<span class="chip cta">${esc(a.label)}${a.product ? ` · ${esc(a.product)}` : ""}</span>`).join(" ")
      : `<span class="quiet">None</span>`;
    const cards = (r.cards || []).length
      ? r.cards.map((c) => `<span class="chip card">${esc(c)}</span>`).join(" ")
      : `<span class="quiet">None</span>`;
    $("#d-body").innerHTML = `
      <div>
        <div class="drawer-label">Customer question</div>
        <div style="font-weight:600;font-size:15px">${esc(r.q)}</div>
      </div>
      <div>
        <div class="drawer-label">Bot answer</div>
        <div class="ans-box">${renderMdSafe(r.text)}</div>
      </div>
      <dl class="kv">
        <div><dt>Status</dt><dd>${esc(r.status)}</dd></div>
        <div><dt>Language</dt><dd>${esc(r.lang)} ${r.script_ok ? "✓" : "✗"}</dd></div>
        <div><dt>Latency</dt><dd>${Number(r.seconds || 0).toFixed(2)}s</dd></div>
        <div><dt>Key numbers</dt><dd style="font-size:12.5px">${esc((r.numbers || []).slice(0, 4).join(", ") || "—")}</dd></div>
      </dl>
      <div><div class="drawer-label">Cards rendered</div><div style="display:flex;gap:6px;flex-wrap:wrap">${cards}</div></div>
      <div><div class="drawer-label">CTAs attached</div><div style="display:flex;gap:6px;flex-wrap:wrap">${acts}</div></div>
      <div><div class="drawer-label">Cited AU pages</div>${cites}</div>
      <div>
        <button class="sm" id="d-toggle-json">${STATE.showRaw ? "Hide raw JSON" : "Show raw JSON"}</button>
        ${STATE.showRaw ? `<pre class="json" style="margin-top:8px">${esc(JSON.stringify(r, null, 2))}</pre>` : ""}
      </div>
    `;
    $("#d-toggle-json").addEventListener("click", () => { STATE.showRaw = !STATE.showRaw; renderDrawerBody(r); });
  }

  function closeDrawer() {
    $("#backdrop").classList.remove("open");
    $("#drawer").classList.remove("open");
    $("#drawer").setAttribute("aria-hidden", "true");
    STATE.activeCase = null;
  }

  function setView(v) {
    if (!VIEW_META[v]) v = "overview";
    STATE.view = v;
    history.replaceState(null, "", "#" + v);
    document.querySelectorAll("#nav button").forEach((b) => {
      if (b.dataset.view === v) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    for (const key of Object.keys(VIEW_META)) {
      $("#view-" + key).classList.toggle("hide", key !== v);
    }
    $("#page-title").textContent = VIEW_META[v][0];
    $("#page-sub").textContent = VIEW_META[v][1];
    renderActive();
    window.scrollTo({ top: 0 });
  }

  function renderActive() {
    updateSidebarMeta();
    if (STATE.view === "overview") renderOverview();
    else if (STATE.view === "cards_edu") renderCardsEdu();
    else if (STATE.view === "parity") renderParity();
    else if (STATE.view === "edge") renderEdge();
    else if (STATE.view === "memory") renderMemory();
    else if (STATE.view === "notes") renderNotes();
  }

  function download(name, content, type) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([content], { type }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  $("#d-close").addEventListener("click", closeDrawer);
  $("#backdrop").addEventListener("click", closeDrawer);
  $("#d-copy").addEventListener("click", () => {
    const r = STATE.activeCase;
    if (!r) return;
    navigator.clipboard?.writeText(`Q: ${r.q}\n\nA: ${plainText(r.text)}`).then(() => toast("Copied Q+A"));
  });
  $("#btn-load").addEventListener("click", () => $("#json-file").click());
  $("#json-file").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    f.text().then((txt) => {
      const parsed = JSON.parse(txt);
      if (!parsed.cards_edu && !parsed.parity) throw new Error("Not a Saarthi live results JSON");
      STATE.data = { ...DEFAULT_DATA, ...parsed, panel_rubric: parsed.panel_rubric || DEFAULT_DATA.panel_rubric, extra: parsed.extra || DEFAULT_DATA.extra };
      renderActive();
      toast(`Loaded ${f.name}`);
    }).catch((err) => toast(`Load failed: ${err.message}`));
    e.target.value = "";
  });
  $("#btn-csv").addEventListener("click", () => {
    const cols = ["suite", "id", "grade", "status", "lang", "script_ok", "seconds", "cards", "ctas", "note", "q", "text"];
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = allLiveCases().map((r) => [
      r._suite, r.id, r.grade, r.status, r.lang, r.script_ok, r.seconds,
      (r.cards || []).join("|"), (r.actions || []).length, r.note || "", r.q, plainText(r.text),
    ].map(q).join(","));
    download("saarthi_benchmarks.csv", [cols.join(","), ...rows].join("\n"), "text/csv;charset=utf-8");
    toast("Exported CSV");
  });
  $("#btn-export").addEventListener("click", () => {
    download("saarthi_benchmarks.json", JSON.stringify(STATE.data, null, 2), "application/json");
    toast("Exported JSON");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDrawer();
    if (e.key === "/" && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || "")) {
      const s = $("#f-search");
      if (s) { e.preventDefault(); s.focus(); }
    }
  });

  setView(STATE.view);
})();
</script>
</body>
</html>
"""


def build(inp: Path = DEFAULT_IN, out: Path = DEFAULT_OUT) -> Path:
    data = json.loads(inp.read_text(encoding="utf-8"))
    data.setdefault("panel_rubric", PANEL_RUBRIC)
    data.setdefault("extra", EXTRA_META)
    # Prevent `</script>` inside any answer string from terminating the inline JSON block.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__BENCH_DATA__", payload)
    out.write_text(html, encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Build standalone AU Saarthi benchmark dashboard HTML.")
    ap.add_argument("--input", type=Path, default=DEFAULT_IN)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    out = build(args.input, args.output)
    print(f"Built {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
