"""Export the text of every indexed page, exactly as it was chunked before embedding, as one zip.

    cd backend; uv run --no-sync python scripts/export_text.py [--out var/snapshots/text]

The zip holds:
  pages/<host>/<path>.txt   one file per page or PDF: URL, title, type and crawl time, then each chunk's heading path
                            and text in page order (what the embedder saw, minus the "title. section" header it adds)
  chunks.jsonl              one line per chunk: url, title, section, position, page_type, crawled_at, text
  pages.csv                 one line per page: url, title, page_type, chunks, characters, crawled_at
Run it while no API or crawl holds the embedded Qdrant folder.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from saarthi.runtime import build_runtime


def _file_for(url: str) -> str:
    u = urlparse(url)
    path = re.sub(r"[^A-Za-z0-9._/-]+", "_", (u.path or "/").strip("/")) or "index"
    if u.query:
        path += "_" + re.sub(r"[^A-Za-z0-9]+", "_", u.query)[:40]
    return f"pages/{u.netloc}/{path.removesuffix('.pdf')}{'.pdf' if url.lower().split('?')[0].endswith('.pdf') else ''}.txt"


async def main(out_dir: Path) -> Path:
    rt = await build_runtime()
    rows = await rt.vectors.all_payloads(
        fields=["url", "title", "section", "text", "position", "page_type", "crawled_at", "lang"],
    )
    by_url: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("url"):
            by_url[r["url"]].append(r)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    dest = out_dir / f"saarthi-text-{stamp}.zip"
    index = io.StringIO()
    w = csv.writer(index)
    w.writerow(["url", "title", "page_type", "chunks", "characters", "crawled_at", "file"])
    jl = io.StringIO()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for url in sorted(by_url):
            cs = sorted(by_url[url], key=lambda c: c.get("position") or 0)
            head = cs[0]
            body = [
                f"URL: {url}",
                f"Title: {head.get('title') or ''}",
                f"Type: {head.get('page_type') or ''}",
                f"Crawled: {head.get('crawled_at') or ''}",
                "",
            ]
            for c in cs:
                body += [f"## {c.get('section') or ''}".rstrip(), c.get("text") or "", ""]
                jl.write(
                    json.dumps({k: c.get(k) for k in ("url", "title", "section", "position", "page_type", "crawled_at", "lang", "text")}, ensure_ascii=False)
                    + "\n"
                )
            name = _file_for(url)
            text = "\n".join(body)
            z.writestr(name, text)
            w.writerow([url, head.get("title") or "", head.get("page_type") or "", len(cs), len(text), head.get("crawled_at") or "", name])
        z.writestr("pages.csv", index.getvalue())
        z.writestr("chunks.jsonl", jl.getvalue())
    await rt.vectors.close()
    print(f"{dest}  pages={len(by_url)} chunks={len(rows)}")
    return dest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="var/snapshots/text")
    asyncio.run(main(Path(ap.parse_args().out)))
