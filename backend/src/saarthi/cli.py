"""Command line: serve, crawl (the nightly job), import captures, eval, index and config operations.

In AWS the nightly refresh is `saarthi crawl` run as an ECS task by EventBridge Scheduler.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from saarthi.config import get_settings


async def _crawl(args: argparse.Namespace) -> int:
    from saarthi.ingest.pipeline import IngestPipeline
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        if args.reread:
            from saarthi.ingest.job import CrawlJob
            from saarthi.ingest.update import reread_plan

            pages = (await reread_plan(rt))[: args.max_pages]
            print(f"pages that read differently now: {len(pages)}", flush=True)
            job = CrawlJob(rt.settings, started_by=args.trigger, guard=not args.no_wait)
            res = await IngestPipeline(rt).update(pages, trigger=args.trigger, scope="saved copies read again", fetch=False, job=job)
        elif args.changed:
            from saarthi.ingest.job import CrawlJob
            from saarthi.ingest.update import check

            plan = await check(rt, live=not args.no_fetch)
            print(
                f"new {len(plan.new)} · changed {len(plan.changed)} · saved, waiting {len(plan.saved)} · retry {len(plan.retry)} · rate pages to re-read {len(plan.rates)}"
            )
            job = CrawlJob(rt.settings, started_by=args.trigger, guard=not args.no_wait)
            res = await IngestPipeline(rt).update(
                plan.entries()[: args.max_pages], trigger=args.trigger, scope="new and changed pages", fetch=not args.no_fetch, job=job
            )
        else:
            res = await IngestPipeline(rt).run(
                trigger=args.trigger, urls=args.url or None, prefix=args.prefix, rebuild=args.rebuild, fetch=not args.no_fetch, max_pages=args.max_pages
            )
        print(json.dumps(res, indent=2, default=str))
        ok = res["status"] in ("ok", "degraded")
    finally:
        await rt.aclose()
    if ok:
        _auto_snapshot()
    return 0 if ok else 1


def _repo_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def _auto_snapshot() -> None:
    """After a crawl: export a snapshot if the indexed content changed since the last one (and publish if enabled)."""
    from saarthi.ops import snapshot as snap

    st = get_settings()
    if not st.snapshot_auto_export or st.qdrant_url:
        return
    try:
        fp = snap.fingerprint(st.data_dir)
        local = snap.list_local(st.data_dir / "snapshots")
        latest = local[-1] if local else None
        if latest and latest.manifest.get("fingerprint") == fp and (latest.manifest.get("full") or not st.snapshot_auto_full):
            s = latest
            print(f"snapshot: index unchanged since {s.name}")
        else:
            print("snapshot: index changed, exporting a data snapshot...")
            s = snap.export(
                st.data_dir, full=st.snapshot_auto_full, dense_model=st.dense_model, sparse_model=st.sparse_model, keep=st.snapshot_keep, repo_dir=_repo_dir()
            )
            print(f"snapshot: {s.folder}")
        if st.snapshot_auto_publish:
            tag = snap.publish(s, _repo_dir())
            print(f"snapshot: published as release {tag}" if tag else "snapshot: already published")
        elif not latest or latest.manifest.get("fingerprint") != fp:
            print("snapshot: share it with `saarthi snapshot publish`")
    except snap.SnapshotError as exc:
        print(f"snapshot: skipped ({exc})", file=sys.stderr)


async def _snapshot(args: argparse.Namespace) -> int:
    from saarthi.ops import snapshot as snap

    st = get_settings()
    out_root = st.data_dir / "snapshots"
    repo = _repo_dir()
    try:
        if args.action == "export":
            s = snap.export(
                st.data_dir,
                full=args.full,
                out_dir=Path(args.out) if args.out else None,
                dense_model=st.dense_model,
                sparse_model=st.sparse_model,
                keep=st.snapshot_keep,
                repo_dir=repo,
            )
            _print_snapshot(s)
        elif args.action == "import":
            res = snap.import_(Path(args.source), st.data_dir, dense_model=st.dense_model, force=args.force, backup=not args.no_backup)
            print(json.dumps(res, indent=2))
            print("Imported. Start the API with `uv run saarthi serve`.")
        elif args.action == "publish":
            fp = snap.fingerprint(st.data_dir)
            local = snap.list_local(out_root)
            s = next((x for x in reversed(local) if x.manifest.get("fingerprint") == fp and (x.manifest.get("full") or not args.full)), None)
            if not s:
                print("exporting the current data first...")
                s = snap.export(st.data_dir, full=args.full, dense_model=st.dense_model, sparse_model=st.sparse_model, keep=st.snapshot_keep, repo_dir=repo)
            tag = snap.publish(s, repo)
            print(f"published release {tag}" if tag else f"already published ({s.name}): nothing to do")
        elif args.action == "pull":
            dest = snap.pull(repo, out_root / "downloads", tag=args.tag, full=args.full)
            res = snap.import_(dest, st.data_dir, dense_model=st.dense_model, force=args.force, backup=not args.no_backup)
            print(json.dumps(res, indent=2))
            print("Imported. Start the API with `uv run saarthi serve`.")
        else:  # status
            fp = snap.fingerprint(st.data_dir)
            local = snap.list_local(out_root)
            print(f"current data: fingerprint {fp}, index {snap.active_collection(st.data_dir)}")
            for s in local:
                same = "  <- current" if s.manifest.get("fingerprint") == fp else ""
                print(f"local: {s.name} ({'full' if s.manifest.get('full') else 'core'}){same}")
            if args.remote:
                pub = snap.published_fingerprints(repo)
                print("published: up to date" if fp[:8] in pub else "published: OUT OF DATE, run `saarthi snapshot publish`")
                return 0 if fp[:8] in pub else 3
        return 0
    except snap.SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _print_snapshot(s) -> None:
    m = s.manifest
    print(f"snapshot {s.name}: {m.get('chunks')} chunks, pages {m.get('pages_by_status')}")
    for f in m["files"]:
        print(f"  {f['name']}  {f['size'] / 1e6:,.0f} MB")
    print(f"folder: {s.folder}")


async def _import(args: argparse.Namespace) -> int:
    """Import captured pages: a folder of JSON files [{url, html}] or .html files with a urls.json map."""
    from saarthi.ingest.pipeline import save_capture
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    n = 0
    try:
        for f in sorted(Path(args.folder).glob("*.json")):
            for item in json.loads(f.read_text(encoding="utf-8")):
                try:
                    await save_capture(rt, item["url"], item["html"])
                    n += 1
                except ValueError as exc:
                    print(f"skip {item.get('url')}: {exc}", file=sys.stderr)
        print(f"imported {n} captured pages")
        return 0
    finally:
        await rt.aclose()


async def _browser_crawl(args: argparse.Namespace) -> int:
    """Capture pages, blogs and PDFs with a real browser (Playwright + installed Chrome); index with `crawl --no-fetch`."""
    from saarthi.ingest.browser_crawl import BrowserCrawler
    from saarthi.ingest.site import SiteRules

    settings = get_settings()
    rules = SiteRules.load(settings.site_config)
    bc = BrowserCrawler(settings, rules, headless=args.headless, delay=(args.delay, args.delay + 2), channel=args.channel)
    if args.seed and not bc.progress.items:
        # Pages captured earlier by hand / in the app's browser: mark them so they are not fetched again.
        old = json.loads(Path(args.seed).read_text(encoding="utf-8"))
        lm = (
            json.loads(Path(args.seed).with_name("sitemap_lastmod.json").read_text(encoding="utf-8"))
            if Path(args.seed).with_name("sitemap_lastmod.json").exists()
            else {}
        )
        for url, rec in old.items():
            if rec.get("result") in ("captured", "redirect_offsite"):
                bc.progress.items[rules.normalize(url)] = {"status": rec["result"], "lastmod": lm.get(url) or lm.get(url.rstrip("/")), "seeded": True}
        bc.progress.save()
        print(f"seeded {len(bc.progress.items)} earlier captures", flush=True)
    res = await bc.run(what=set(args.what.split(",")), limit=args.limit, refresh=args.refresh, urls=args.url or None)
    print(json.dumps(res, indent=2, default=str))
    return 0 if res["status"] == "ok" else 2


async def _loadtest(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from saarthi.evals.load import run

    report = await run(args.api, args.users, args.spike, args.seconds)
    out = get_settings().data_dir / "reports" / f"load-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"api": args.api, "users": args.users, "spike": args.spike, "seconds": args.seconds, "phases": report}, indent=2), encoding="utf-8"
    )
    print(f"report: {out}")
    return 0 if all(p["failure_rate"] < 0.01 for p in report.values()) else 1


async def _human(args: argparse.Namespace) -> int:
    """Summarise filled-in human evaluation sheets (one CSV per reviewer) into reports/human-latest.json."""
    from saarthi.evals.runner import summarise_human

    res = summarise_human([Path(p) for p in args.sheets])
    out = get_settings().data_dir / "reports" / "human-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


async def _ask(args: argparse.Namespace) -> int:
    from saarthi.assistant import AskRequest, build
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        eng = build(rt)
        await eng.refresh_conflicts()
        for q in args.question:
            ans = await eng.ask(AskRequest(question=q, session_id=args.session or "cli"))
            print(json.dumps(ans.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0
    finally:
        await rt.aclose()


async def _index(args: argparse.Namespace) -> int:
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        if args.activate:
            await rt.activate_index(args.activate)
        print(json.dumps({"active": rt.vectors.collection, "versions": await rt.vectors.list_versions(), "chunks": await rt.vectors.count()}, indent=2))
        return 0
    finally:
        await rt.aclose()


async def _models(_: argparse.Namespace) -> int:
    from saarthi.privacy.model import fetch

    s = get_settings()
    folder = s.pii_model_dir or s.data_dir / "models" / "pii"
    print(json.dumps({"folder": str(folder), "downloaded": fetch(folder)}, indent=2))
    return 0


async def _factsheets(args: argparse.Namespace) -> int:
    from saarthi.factsheets.build import build
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        print(json.dumps(await build(rt, only=args.only, force=args.force, ship=args.ship), indent=2))
        return 0
    finally:
        await rt.aclose()


async def _purge(_: argparse.Namespace) -> int:
    from saarthi.ops.maintenance import purge_old_records
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        print(await purge_old_records(rt))
        return 0
    finally:
        await rt.aclose()


async def _judge(args: argparse.Namespace) -> int:
    from saarthi.evals.judge import run_nightly, to_json
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        print(to_json(await run_nightly(rt, days=args.days, sample=args.sample, threshold=args.threshold, gap=args.gap)))
    finally:
        await rt.aclose()
    return 0


async def _config_defaults(args: argparse.Namespace) -> int:
    import copy

    from saarthi.ops.config_store import default_config, validate_config
    from saarthi.runtime import build_runtime

    rt = await build_runtime()
    try:
        version, cfg = await rt.config.active()
        cfg, defaults = copy.deepcopy(cfg), default_config()
        for key in [k.strip() for k in args.keys.split(",") if k.strip()]:
            *parents, leaf = key.split(".")
            src, dst = defaults, cfg
            for part in parents:
                src, dst = src[part], dst.setdefault(part, {})
            if leaf not in src:
                print(f"unknown key {key}")
                return 2
            dst[leaf] = copy.deepcopy(src[leaf])
        errors = validate_config(cfg, rt.rules.is_trusted_link)
        if errors:
            print("not published:", *errors, sep="\n  ")
            return 1
        new = await rt.config.publish(cfg, "system", f"reset to defaults: {args.keys}")
        print(f"published config version {new} (was {version}); roll back from the admin console if needed")
        return 0
    finally:
        await rt.aclose()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="saarthi")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--workers", type=int, default=1)

    c = sub.add_parser("crawl", help="discover, fetch, index (the nightly job)")
    c.add_argument("--url", action="append", help="crawl only this URL (repeatable)")
    c.add_argument("--changed", action="store_true", help="only pages AU added or changed (by its site map), one page at a time")
    c.add_argument("--reread", action="store_true", help="read the saved copies again after a change to the page reader; fetches nothing")
    c.add_argument(
        "--no-wait", action="store_true", help="with --changed: don't pause for a busy machine or stop at the page limit (only where no customers are served)"
    )
    c.add_argument("--prefix", help="crawl only paths starting with this, e.g. /personal-banking")
    c.add_argument("--rebuild", action="store_true", help="build a new index version and switch to it")
    c.add_argument("--no-fetch", action="store_true", help="re-process stored/captured pages without fetching")
    c.add_argument("--max-pages", type=int)
    c.add_argument("--trigger", default="cli")

    i = sub.add_parser("import-captures", help="import pages captured by a browser")
    i.add_argument("folder")

    b = sub.add_parser("browser-crawl", help="capture pages / blogs / PDFs with a real browser (Playwright + Chrome)")
    b.add_argument("--what", default="pages,blogs,pdfs", help="comma-separated: pages, blogs, pdfs")
    b.add_argument("--limit", type=int, help="at most this many pages (and PDFs) this run")
    b.add_argument("--delay", type=float, default=3.0, help="seconds between requests (randomised +0-2 s)")
    b.add_argument("--headless", action="store_true", help="no visible window (the default shows Chrome)")
    b.add_argument("--channel", default="chrome", help="installed browser to drive: chrome, msedge, or '' for Playwright's Chromium")
    b.add_argument("--refresh", action="store_true", help="re-check everything (pages and PDFs) instead of only changed ones")
    b.add_argument("--seed", help="progress.json from an earlier manual capture, to skip pages already captured")
    b.add_argument("--url", action="append", help="only these URLs")

    hu = sub.add_parser("eval-human", help="summarise filled-in human evaluation sheets (one CSV per reviewer)")
    hu.add_argument("sheets", nargs="+")

    lt = sub.add_parser("loadtest", help="many simultaneous users against a running API, with a sudden spike")
    lt.add_argument("--api", default="http://127.0.0.1:8000")
    lt.add_argument("--users", type=int, default=10, help="baseline concurrent users")
    lt.add_argument("--spike", type=int, default=50, help="concurrent users in the spike")
    lt.add_argument("--seconds", type=float, default=60, help="length of the baseline and spike phases")

    a = sub.add_parser("ask", help="ask questions from the terminal")
    a.add_argument("question", nargs="+")
    a.add_argument("--session")

    x = sub.add_parser("index", help="show or switch index versions (rollback)")
    x.add_argument("--activate")

    sub.add_parser("models", help="download the name and address finder (about 148 MB, checked against its hash); without it the masking rules work alone")
    fs = sub.add_parser("factsheets", help="make the product fact sheets from AU's indexed pages (only new and changed products)")
    fs.add_argument("--only", default="", help="one product or department id from data/product_tree.yaml")
    fs.add_argument("--force", action="store_true", help="read every page again")
    fs.add_argument("--ship", action="store_true", help="also write the copy that comes with the code (data/fact_sheets.json)")

    sub.add_parser("purge", help="apply the log retention policy")

    sn = sub.add_parser("snapshot", help="export / import / publish / pull the crawled and embedded data")
    sn.add_argument("action", choices=["export", "import", "publish", "pull", "status"])
    sn.add_argument("source", nargs="?", help="import: snapshot folder or *.manifest.json")
    sn.add_argument("--full", action="store_true", help="include raw page and PDF captures (needed only to re-index from scratch)")
    sn.add_argument("--out", help="export: folder to write to (default data_dir/snapshots)")
    sn.add_argument("--tag", help="pull: a specific release tag (default: newest data-* release)")
    sn.add_argument("--force", action="store_true", help="import even if the embedding model differs")
    sn.add_argument("--no-backup", action="store_true", help="import: delete current data instead of moving it to data_dir/backup-*")
    sn.add_argument("--remote", action="store_true", help="status: also check GitHub releases (exit 3 if out of date)")

    j = sub.add_parser("judge", help="nightly LLM-as-judge on a sample of recent answers → admin fix suggestions")
    j.add_argument("--days", type=int, default=1)
    j.add_argument("--sample", type=int, default=50)
    j.add_argument("--threshold", type=float, default=0.7)
    j.add_argument("--gap", type=float, default=0.0, help="seconds between calls (free-tier rate limits)")

    e = sub.add_parser("eval", help="run the benchmark")
    e.add_argument("--dataset", default=None)
    e.add_argument("--limit", type=int)
    e.add_argument("--concurrency", type=int, default=1)
    e.add_argument("--build", action="store_true", help="(re)build the dataset from captured pages first")
    e.add_argument("--retrieval-only", action="store_true", help="no LLM: retrieval relevance and gate decisions for every item")
    e.add_argument("--api", help="test a running server end to end, e.g. http://127.0.0.1:8000")
    e.add_argument("--min-hit5", type=float, help="fail when the right page is in the first five results less often than this, e.g. 0.88")
    e.add_argument("--category", help="comma-separated categories")
    e.add_argument("--lang", help="comma-separated: en,hi,hinglish")
    e.add_argument("--gap", type=float, default=0.0, help="seconds between questions (free-tier LLM rate limits)")
    e.add_argument("--seed", type=int, default=7)
    e.add_argument("--judge", action="store_true", help="add an LLM-as-judge score (different model family) for answered items")

    ec = sub.add_parser("eval-conversion", help="benchmark product buttons, no-sell safeguards and journey routing (evals/conversion.jsonl)")
    ec.add_argument("--dataset", default=None)
    ec.add_argument("--api", help="run end to end against a running server, e.g. http://127.0.0.1:8000 (uses LLM calls)")
    ec.add_argument("--category", help="comma-separated categories")
    ec.add_argument("--limit", type=int)
    ec.add_argument("--gap", type=float, default=0.0, help="seconds between questions in --api mode")

    es = sub.add_parser("eval-scenarios", help="ask real-life scenarios across every department, with memory (evals/scenarios.jsonl)")
    es.add_argument("--api", required=True, help="a running server, e.g. http://127.0.0.1:8000 (uses LLM calls)")
    es.add_argument("--data", default=str(_repo_dir() / "evals" / "scenarios.jsonl"))
    es.add_argument("--only", help="regex on id, area, language or tag, e.g. memory or 'Home Loan'")
    es.add_argument("--parallel", type=int, default=3)
    es.add_argument("--out", default=str(get_settings().data_dir / "reports"))

    ts = sub.add_parser("tests", help="every test in one place, saved for the console's Tests page (list / run / keep)")
    ts.add_argument("action", choices=["list", "run", "keep"])
    ts.add_argument("suites", nargs="*", help="run: which ones (default: all but the load test)")
    ts.add_argument("--api", help="the running server the load test asks, e.g. http://127.0.0.1:8000")
    ts.add_argument("--limit", type=int, help="only this many cases of each, spread evenly")

    ej = sub.add_parser("eval-journeys", help="run every path of every guided journey against the index and check the results")
    ej.add_argument("--lang", help="comma-separated: en,hi,hinglish")

    sub.add_parser("admin-password", help="hash a new admin console password (prints SAARTHI_ADMIN_PASSWORD_HASH's value)")
    cd = sub.add_parser("config-defaults", help="reset chosen runtime-config keys to the shipped defaults (publishes a new, reversible version)")
    cd.add_argument("keys", help="comma-separated top-level or dotted keys, e.g. products,journeys,nudges.minors_keywords")

    args = p.parse_args(argv)
    if args.cmd == "admin-password":
        import getpass

        from saarthi.api.security import hash_password

        pw = getpass.getpass("New admin console password: ")
        if len(pw) < 16:
            print("Use at least 16 characters.", file=sys.stderr)
            return 2
        if getpass.getpass("Again: ") != pw:
            print("The two entries differ.", file=sys.stderr)
            return 2
        print(hash_password(pw))
        return 0
    if args.cmd == "eval-conversion":
        from saarthi.evals.conversion import run_conversion

        return asyncio.run(run_conversion(args))
    if args.cmd == "tests":
        from saarthi.evals.suites import run_cli as run_tests

        return asyncio.run(run_tests(args))
    if args.cmd == "eval-scenarios":
        from saarthi.evals.scenarios import run_scenarios

        return asyncio.run(run_scenarios(args))
    if args.cmd == "eval-journeys":
        from saarthi.evals.conversion import run_journeys

        return asyncio.run(run_journeys(args))
    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("saarthi.api.app:app_factory", factory=True, host=args.host, port=args.port, workers=args.workers, proxy_headers=True, log_level="info")
        return 0
    if args.cmd == "eval":
        from saarthi.evals.runner import run_cli

        return asyncio.run(run_cli(args))
    fn = {
        "config-defaults": _config_defaults,
        "crawl": _crawl,
        "browser-crawl": _browser_crawl,
        "loadtest": _loadtest,
        "eval-human": _human,
        "import-captures": _import,
        "ask": _ask,
        "index": _index,
        "models": _models,
        "factsheets": _factsheets,
        "purge": _purge,
        "snapshot": _snapshot,
        "judge": _judge,
    }[args.cmd]
    get_settings()
    return asyncio.run(fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
