"""What the assistant knows of AU's website, as a tree: department → product → pages, each page with its state.

Two sources are joined: AU's own site map (what exists) and the index (what is answerable). A page is
  ready    indexed and up to date          update   AU changed it after our copy
  waiting  on the site, not indexed yet    problem  could not be read, blocked, or has no text
A page with one suspicious passage is ready: only that passage is withheld, and `why` says so. Duplicates, excluded
pages, pages AU left empty and addresses AU answers with "not found" need no action and are only counted.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from sqlalchemy import select

from saarthi.agent import catalog
from saarthi.ingest.update import check
from saarthi.storage.db import Interaction, Page

if TYPE_CHECKING:
    from saarthi.runtime import Runtime

USED_DAYS = 30
STATES = ("ready", "update", "waiting", "problem")
_OTHER = "other"
_GONE = re.compile(r"HTTP (?:404|410)\b")


def _section(url: str) -> tuple[str, str]:
    """Where a page without a product goes: articles, documents, or the site section it sits in."""
    path = urlsplit(url).path.strip("/").lower()
    if path.endswith(".pdf"):
        return "documents", "Documents (PDF)"
    top = path.split("/", 1)[0] if path else "home"
    if top.startswith("blog"):
        return "blogs", "Articles and guides"
    return (f"section-{top}", top.replace("-", " ").capitalize()) if "/" in path else ("single", "Single pages")


def nothing_there(url: str, error: str | None) -> str:
    """Why an unread address needs no action: AU answers "not found", or the page has only its menu and footer
    (it is still tried again at every update); "" when somebody should look."""
    if _GONE.match(error or ""):
        return "not_found"
    return "empty" if error == "empty or 404 page" and not urlsplit(url).path.lower().endswith(".pdf") else ""


def page_state(url: str, status: str, error: str | None, chunks: int, changed: bool) -> tuple[str, str | None]:
    """(state, what a person should know about it) for one page."""
    if changed:
        return "update", None
    if chunks and status in ("ok", "near_duplicate"):
        return "ready", None
    if chunks and status == "quarantined":
        return "ready", "in use; one or more passages withheld for review (Website issues)"
    if status == "new" or (status == "error" and error == "fetch disabled"):
        return "waiting", None if status == "new" else "linked from an AU page, not downloaded yet"
    if status == "quarantined":
        return "problem", "held back for review"
    if status in ("ok", "near_duplicate"):
        return "problem", "only links or headings, no text to answer from"
    if error == "empty or 404 page":
        return "problem", "a scanned form or image: no text could be read"
    return "problem", error or "no readable text on the page"


async def _used(rt: Runtime) -> tuple[dict[str, int], int]:
    """How many answers of the last weeks quoted each page, and how many answers quoted any."""
    async with rt.db.session() as s:
        rows = (await s.execute(select(Interaction.citations).where(Interaction.at >= datetime.now(UTC) - timedelta(days=USED_DAYS)))).scalars().all()
    quoted = [set(r) for r in rows if r]
    return dict(Counter(u for q in quoted for u in q)), len(quoted)


async def _index(rt: Runtime, expected: int) -> dict[str, Any]:
    """Whether this server holds what it should: every passage in the search index, the product sheets, the name finder."""
    from saarthi.factsheets import store

    found = await rt.vectors.count()
    return {
        "expected": expected,
        "found": found,
        "ok": found == expected,
        "sheets": len(await store.all_sheets(rt)),
        "name_finder": rt.pii is not None,
    }


async def coverage(rt: Runtime) -> dict[str, Any]:
    plan = await check(rt, live=False)
    changed = {e.url for e in plan.changed}
    async with rt.db.session() as s:
        cols = (Page.url, Page.title, Page.status, Page.error, Page.last_crawled, Page.sitemap_lastmod, Page.chunk_count)
        rows = (await s.execute(select(*cols))).all()
    pages: dict[str, dict[str, Any]] = {}
    quiet: dict[str, int] = {}
    for url, title, status, error, crawled, lastmod, chunks in rows:
        if status in ("duplicate", "removed", "excluded"):
            quiet[status] = quiet.get(status, 0) + 1
            continue
        if status == "error" and (nothing := nothing_there(url, error)):
            quiet[nothing] = quiet.get(nothing, 0) + 1
            continue
        state, why = page_state(url, status, error, chunks or 0, url in changed)
        pages[url] = {"url": url, "title": title or "", "state": state, "why": why, "read_at": crawled, "au_changed": lastmod, "passages": chunks or 0}
    used, answers = await _used(rt)
    for url, row in pages.items():
        row["used"] = used.get(url, 0)
    for e in plan.new:
        pages.setdefault(
            e.url, {"url": e.url, "title": "", "state": "waiting", "why": None, "read_at": None, "au_changed": e.lastmod, "passages": 0, "used": 0}
        )

    departments: dict[str, dict[str, Any]] = {}
    for d in catalog.tree():
        departments[d["id"]] = {
            "id": d["id"],
            "name": d["name"],
            "products": {p.id: {"id": p.id, "name": p.name, "page": p.page, "has_page": bool(p.page), "pages": []} for p in d["products"]},
        }
    other = departments.setdefault(_OTHER, {"id": _OTHER, "name": "Everything else", "products": {}})
    for url, row in pages.items():
        if p := catalog.for_url(url):
            departments[p.department]["products"][p.id]["pages"].append(row)
        else:
            sid, name = _section(url)
            other["products"].setdefault(sid, {"id": sid, "name": name, "page": "", "has_page": True, "pages": []})["pages"].append(row)

    def count(rows_: list[dict[str, Any]]) -> dict[str, int]:
        return {"total": len(rows_), **{st: sum(r["state"] == st for r in rows_) for st in STATES}}

    order = {st: i for i, st in enumerate(("problem", "update", "waiting", "ready"))}
    out = []
    for d in departments.values():
        prods = list(d["products"].values())
        for p in prods:
            p["pages"].sort(key=lambda r: (order[r["state"]], r["url"]))
            p["counts"] = count(p["pages"])
            newest: list[datetime] = [r["read_at"] for r in p["pages"] if r["read_at"]]
            p["read_at"] = max(newest) if newest else None
            p["used"] = sum(r["used"] for r in p["pages"])
        if d["id"] == _OTHER:
            prods.sort(key=lambda p: -p["counts"]["total"])
        out.append({"id": d["id"], "name": d["name"], "products": prods, "counts": count([r for p in prods for r in p["pages"]])})
    return {
        "departments": out,
        "counts": count(list(pages.values())),
        "not_needed": quiet,
        "use": {"days": USED_DAYS, "answers": answers, "pages": sum(r["used"] > 0 for r in pages.values())},
        "index": await _index(rt, sum(r["passages"] for r in pages.values())),
        "on_site": plan.on_site,
        "site_map_read_at": plan.checked_at,
        "gone": plan.gone[:200],
    }


def slim(tree: dict[str, Any]) -> dict[str, Any]:
    """The tree without the page lists: what the console loads first."""
    return {**tree, "departments": [{**d, "products": [{k: v for k, v in p.items() if k != "pages"} for p in d["products"]]} for d in tree["departments"]]}
