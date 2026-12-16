"""Data snapshots: share the crawled, extracted and embedded corpus so nobody has to rebuild it.

A snapshot has two archives and a manifest:

* ``<name>-core.zip``: the database (pages, facts, config; chat logs and feedback removed), the active vector
  index and the cached PDF/OCR text. Enough to run the API and answer questions straight away.
* ``<name>-raw.zip`` (optional, ``--full``): every captured page and PDF, gzipped as stored. Needed only to re-index
  from scratch (``saarthi crawl --rebuild --no-fetch``) without capturing the site again.
* ``<name>.manifest.json``: what is inside, which code commit and models made it, and a SHA-256 for every file.

Archives larger than a GitHub release asset allows are split into ``.001``, ``.002`` parts and rejoined on import.

Commands: ``saarthi snapshot export|import|publish|pull|status``. After a crawl that changed the index, a core
snapshot is exported automatically (``SAARTHI_SNAPSHOT_AUTO_EXPORT``) and, if enabled, published
(``SAARTHI_SNAPSHOT_AUTO_PUBLISH``).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

FORMAT = 1
PART_SIZE = 1_900 * 1024 * 1024  # GitHub release assets must be under 2 GiB
TAG_PREFIX = "data-"
# Tables holding visitor questions, feedback or admin activity: emptied in every snapshot.
PRIVATE_TABLES = ("interactions", "nudge_log", "page_feedback", "audit_log")
CORE_RAW_DIRS = ("blocks",)  # cached PDF text and OCR output: small, and saves hours of OCR
FULL_RAW_DIRS = ("pages", "capture")


class SnapshotError(RuntimeError):
    pass


@dataclass
class Snapshot:
    folder: Path
    manifest: dict[str, Any]

    @property
    def name(self) -> str:
        return self.manifest["name"]


# ---------------------------------------------------------------- state of the local data


@contextmanager
def _db(path: Path, *, ro: bool = True) -> Iterator[sqlite3.Connection]:
    """Open and always close (Windows keeps files locked while a connection is open)."""
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True) if ro else sqlite3.connect(path)
    try:
        yield c
    finally:
        c.close()


def _db_path(data_dir: Path) -> Path:
    return data_dir / "saarthi.db"


def active_collection(data_dir: Path) -> str:
    db = _db_path(data_dir)
    if not db.exists():
        raise SnapshotError(f"no database at {db}: nothing to export")
    with _db(db) as c:
        row = c.execute("select name from index_versions where active = 1").fetchone()
    if not row:
        raise SnapshotError("no active index version (run `saarthi crawl --rebuild` first)")
    return row[0]


def fingerprint(data_dir: Path) -> str:
    """Changes whenever the indexed content changes: active index, its pages and their content, live config."""
    db = _db_path(data_dir)
    h = hashlib.sha256()
    with _db(db) as c:
        for row in c.execute("select name, chunks, pages from index_versions where active = 1"):
            h.update(repr(row).encode())
        for row in c.execute("select id, content_hash, status, chunk_count from pages order by id"):
            h.update(repr(row).encode())
        for row in c.execute("select id from config_versions where active = 1"):
            h.update(repr(row).encode())
    return h.hexdigest()[:12]


def _stats(db: Path) -> dict[str, Any]:
    with _db(db) as c:
        status = dict(c.execute("select status, count(*) from pages group by status").fetchall())
        idx = c.execute("select name, chunks, pages from index_versions where active = 1").fetchone()
        cfg = c.execute("select id from config_versions where active = 1").fetchone()
    return {"pages_by_status": status, "chunks": idx[1] if idx else 0, "indexed_pages": idx[2] if idx else 0, "config_version": cfg[0] if cfg else None}


def _git(*args: str, cwd: Path | None = None) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=30).stdout.strip()  # noqa: S603, S607 - git from PATH, fixed arguments
    except (OSError, subprocess.SubprocessError):
        return None


def _version(pkg: str) -> str | None:
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return None


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _sqlite_copy(src: Path, dst: Path) -> None:
    """Consistent copy even while the API or a crawl has the file open."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with _db(src) as s, _db(dst, ro=False) as d:
        s.backup(d)


def _split(p: Path, size: int) -> list[Path]:
    if p.stat().st_size <= size:
        return [p]
    parts = []
    with p.open("rb") as f:
        i = 1
        while chunk := f.read(size):
            q = p.with_name(f"{p.name}.{i:03d}")
            q.write_bytes(chunk)
            parts.append(q)
            i += 1
    p.unlink()
    return parts


# ---------------------------------------------------------------- export


def _guard() -> None:
    from saarthi.config import get_settings

    if get_settings().index_frozen:
        raise SnapshotError("the index is frozen (SAARTHI_INDEX_FROZEN=true): no crawling, re-indexing, index switching or snapshot changes")


def export(
    data_dir: Path,
    *,
    full: bool = False,
    out_dir: Path | None = None,
    dense_model: str = "",
    sparse_model: str = "",
    keep: int = 2,
    part_size: int = PART_SIZE,
    repo_dir: Path | None = None,
) -> Snapshot:
    _guard()
    data_dir = data_dir.resolve()
    out_root = (out_dir or data_dir / "snapshots").resolve()
    col = active_collection(data_dir)
    qcol = data_dir / "qdrant" / "collection" / col / "storage.sqlite"
    if not qcol.exists():
        raise SnapshotError(f"active index {col} not found at {qcol} (only the embedded Qdrant can be exported)")
    fp = fingerprint(data_dir)
    now = datetime.now(UTC)
    name = f"saarthi-data-{now:%Y%m%d-%H%M}-{fp[:8]}"
    folder = out_root / name
    stage = out_root / f".stage-{name}"
    shutil.rmtree(stage, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        # database: consistent copy, then remove visitor questions, feedback and admin activity
        db = stage / "saarthi.db"
        _sqlite_copy(_db_path(data_dir), db)
        with _db(db, ro=False) as c:
            tables = {r[0] for r in c.execute("select name from sqlite_master where type = 'table'")}
            for t in PRIVATE_TABLES:
                if t in tables:
                    c.execute(f'delete from "{t}"')  # noqa: S608 - fixed table names
            c.execute("delete from index_versions where active = 0")  # only the active index ships
            c.commit()
            c.execute("vacuum")
        stats = _stats(db)
        # vector index: the active collection only
        _sqlite_copy(qcol, stage / "qdrant" / "collection" / col / "storage.sqlite")
        meta = json.loads((data_dir / "qdrant" / "meta.json").read_text(encoding="utf-8"))
        meta["collections"] = {k: v for k, v in meta.get("collections", {}).items() if k == col}
        meta["aliases"] = {k: v for k, v in (meta.get("aliases") or {}).items() if v == col}
        (stage / "qdrant" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

        files: list[dict[str, Any]] = []
        core = folder / f"{name}-core.zip"
        with zipfile.ZipFile(core, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(stage).as_posix())
            for sub in CORE_RAW_DIRS:
                _zip_tree(z, data_dir / "raw" / sub, data_dir, stored=True)
        files += [{"name": q.name, "archive": "core", "size": q.stat().st_size, "sha256": _sha256(q)} for q in _split(core, part_size)]
        if full:
            raw = folder / f"{name}-raw.zip"
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_STORED) as z:  # pages are gzipped already; PDFs are compressed
                for sub in FULL_RAW_DIRS:
                    _zip_tree(z, data_dir / "raw" / sub, data_dir, stored=True)
                _zip_tree(z, data_dir / "pdfs", data_dir, stored=True)
            files += [{"name": q.name, "archive": "raw", "size": q.stat().st_size, "sha256": _sha256(q)} for q in _split(raw, part_size)]

        repo = repo_dir or data_dir.parent
        commit = _git("rev-parse", "HEAD", cwd=repo)
        manifest = {
            "format": FORMAT,
            "name": name,
            "created_at": now.isoformat(timespec="seconds"),
            "fingerprint": fp,
            "full": full,
            "code_commit": commit,
            "code_dirty": bool(_git("status", "--porcelain", "--untracked-files=no", cwd=repo)) if commit else None,
            "collection": col,
            "dense_model": dense_model,
            "sparse_model": sparse_model,
            "qdrant_client": _version("qdrant-client"),
            "saarthi": _version("saarthi"),
            **stats,
            "files": files,
        }
        (folder / f"{name}.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    _prune(out_root, keep)
    return Snapshot(folder, manifest)


def _zip_tree(z: zipfile.ZipFile, root: Path, base: Path, *, stored: bool) -> None:
    if not root.exists():
        return
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.name.endswith(".tmp"):
            z.write(p, p.relative_to(base).as_posix(), compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)


def list_local(out_root: Path) -> list[Snapshot]:
    snaps = []
    if out_root.exists():
        for m in out_root.glob("saarthi-data-*/saarthi-data-*.manifest.json"):
            try:
                snaps.append(Snapshot(m.parent, json.loads(m.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
    return sorted(snaps, key=lambda s: s.manifest.get("created_at", ""))


def _prune(out_root: Path, keep: int) -> None:
    snaps = list_local(out_root)
    for s in snaps[: max(0, len(snaps) - max(1, keep))]:
        shutil.rmtree(s.folder, ignore_errors=True)


# ---------------------------------------------------------------- import


def _find_manifest(src: Path) -> Path:
    if src.is_file() and src.name.endswith(".manifest.json"):
        return src
    if src.is_dir():
        ms = sorted(src.glob("*.manifest.json"))
        if len(ms) == 1:
            return ms[0]
        raise SnapshotError(f"expected one *.manifest.json in {src}, found {len(ms)}")
    if src.is_file() and src.suffix == ".zip":
        return _find_manifest(src.parent)
    raise SnapshotError(f"{src}: not a snapshot folder or manifest")


def verify(src: Path) -> Snapshot:
    m = _find_manifest(src)
    manifest = json.loads(m.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT:
        raise SnapshotError(f"snapshot format {manifest.get('format')} is not supported by this code (expects {FORMAT}); pull newer code")
    for f in manifest["files"]:
        p = m.parent / f["name"]
        if not p.exists():
            if f["archive"] == "raw":
                continue  # the raw archive is optional
            raise SnapshotError(f"missing {f['name']}")
        if p.stat().st_size != f["size"] or _sha256(p) != f["sha256"]:
            raise SnapshotError(f"{f['name']} is damaged or incomplete (checksum mismatch): download it again")
    return Snapshot(m.parent, manifest)


def _archive(snap: Snapshot, kind: str) -> Path | None:
    """The archive of this kind, rejoining split parts into a temporary file (``*.joined.zip``)."""
    parts = [snap.folder / f["name"] for f in snap.manifest["files"] if f["archive"] == kind]
    if not parts or not all(p.exists() for p in parts):
        return None
    if len(parts) == 1:
        return parts[0]
    joined = snap.folder / f"{snap.name}-{kind}.joined.zip"
    with joined.open("wb") as out:
        for p in parts:
            with p.open("rb") as f:
                shutil.copyfileobj(f, out, 1 << 20)
    return joined


def import_(src: Path, data_dir: Path, *, dense_model: str = "", force: bool = False, backup: bool = True) -> dict[str, Any]:
    _guard()
    snap = verify(src)
    mf = snap.manifest
    if dense_model and mf.get("dense_model") and mf["dense_model"] != dense_model and not force:
        raise SnapshotError(
            f"snapshot was embedded with {mf['dense_model']} but SAARTHI_DENSE_MODEL is {dense_model}; "
            "questions would not match the index. Change the setting, or pass --force."
        )
    data_dir = data_dir.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    core = _archive(snap, "core")
    if not core:
        raise SnapshotError("core archive missing")
    raw = _archive(snap, "raw")

    # Move the current data aside (fails cleanly if the API or a crawl still has it open).
    moved: list[str] = []
    bak = data_dir / f"backup-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    targets = ["saarthi.db", "qdrant", *(f"raw/{d}" for d in CORE_RAW_DIRS)]
    if raw:
        targets += [*(f"raw/{d}" for d in FULL_RAW_DIRS), "pdfs"]
    for t in targets:
        p = data_dir / t
        if not p.exists():
            continue
        try:
            if backup:
                (bak / t).parent.mkdir(parents=True, exist_ok=True)
                p.rename(bak / t)
            elif p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            moved.append(t)
        except OSError as exc:
            for m in moved:  # put back what was already moved
                if backup and (bak / m).exists():
                    (bak / m).rename(data_dir / m)
            raise SnapshotError(f"{p} is in use: stop the API (and any crawl) and try again ({exc})") from exc

    for a in (core, raw):
        if a:
            with zipfile.ZipFile(a) as z:
                for info in z.infolist():
                    dest = (data_dir / info.filename).resolve()
                    if data_dir not in dest.parents:
                        raise SnapshotError(f"unsafe path in archive: {info.filename}")
                z.extractall(data_dir)
            if a.name.endswith(".joined.zip"):
                a.unlink()
    return {
        "snapshot": snap.name,
        "chunks": mf.get("chunks"),
        "pages": mf.get("pages_by_status"),
        "raw_included": bool(raw),
        "code_commit": mf.get("code_commit"),
        "previous_data": str(bak) if backup and moved else None,
    }


# ---------------------------------------------------------------- GitHub releases (private repo assets)


def _gh(*args: str, cwd: Path | None = None, capture: bool = True) -> str:
    if not shutil.which("gh"):
        raise SnapshotError("GitHub CLI `gh` not found: install it from https://cli.github.com and run `gh auth login`")
    r = subprocess.run(["gh", *args], cwd=cwd, capture_output=capture, text=True)  # noqa: S603, S607 - gh from PATH, fixed arguments
    if r.returncode != 0:
        raise SnapshotError(f"gh {' '.join(args[:2])} failed: {(r.stderr or r.stdout or '').strip()[:400]}")
    return r.stdout or ""


def releases(repo_dir: Path) -> list[dict[str, Any]]:
    out = _gh("release", "list", "--limit", "100", "--json", "tagName,createdAt,name", cwd=repo_dir)
    rels = [r for r in json.loads(out or "[]") if r["tagName"].startswith(TAG_PREFIX)]
    return sorted(rels, key=lambda r: r["createdAt"], reverse=True)


def tag_for(snap: Snapshot) -> str:
    return f"{TAG_PREFIX}{snap.manifest['created_at'][:10].replace('-', '')}-{snap.manifest['fingerprint'][:8]}"


def published_fingerprints(repo_dir: Path) -> set[str]:
    return {r["tagName"].rsplit("-", 1)[-1] for r in releases(repo_dir)}


def publish(snap: Snapshot, repo_dir: Path) -> str:
    _guard()
    fp8 = snap.manifest["fingerprint"][:8]
    if fp8 in published_fingerprints(repo_dir):
        return ""  # this exact data is already published
    mf = snap.manifest
    pages = mf.get("pages_by_status", {})
    notes = "\n".join(
        [
            f"Data snapshot of the AU Saarthi index: **{mf.get('chunks')} chunks** from **{pages.get('ok', 0)} pages/PDFs**.",
            "",
            f"* Created: {mf['created_at']} · code commit `{(mf.get('code_commit') or 'unknown')[:10]}`",
            f"* Embedding model: `{mf.get('dense_model')}` + `{mf.get('sparse_model')}` · index `{mf.get('collection')}`",
            f"* Archives: core (run the API){' + raw (re-index without re-capturing)' if mf.get('full') else ''}",
            "",
            "Get it: `cd backend; uv run saarthi snapshot pull` (core) or `... pull --full` (core + raw).",
            "Visitor questions, feedback and admin activity are not included.",
        ]
    )
    tag = tag_for(snap)
    assets = [str(snap.folder / f"{snap.name}.manifest.json")] + [str(snap.folder / f["name"]) for f in mf["files"]]
    _gh(
        "release",
        "create",
        tag,
        *assets,
        "--title",
        f"Data snapshot {mf['created_at'][:10]} ({mf.get('chunks')} chunks)",
        "--notes",
        notes,
        "--latest=false",
        cwd=repo_dir,
        capture=False,
    )
    return tag


def pull(repo_dir: Path, dest_root: Path, *, tag: str | None = None, full: bool = False) -> Path:
    _guard()
    rels = releases(repo_dir)
    if not rels:
        raise SnapshotError("no data snapshot has been published in this repository yet")
    tag = tag or rels[0]["tagName"]
    dest = dest_root / tag
    dest.mkdir(parents=True, exist_ok=True)
    patterns = ["*.manifest.json", "*-core.zip*"] + (["*-raw.zip*"] if full else [])
    args = ["release", "download", tag, "--dir", str(dest), "--clobber"]
    for p in patterns:
        args += ["--pattern", p]
    _gh(*args, cwd=repo_dir, capture=False)
    return dest
