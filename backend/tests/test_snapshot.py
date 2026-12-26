"""Moving the crawled data between machines: private data left out, checksums verified, old exports cleared."""

import json
import os
import sqlite3
from pathlib import Path

import pytest

from saarthi.ops import snapshot as snap


def _make_data(d: Path) -> None:
    d.mkdir(parents=True)
    c = sqlite3.connect(d / "saarthi.db")
    c.executescript(
        """
        create table pages (id text primary key, content_hash text, status text, chunk_count int);
        create table index_versions (name text primary key, chunks int, pages int, active bool);
        create table config_versions (id int primary key, active bool);
        create table interactions (id int, question text);
        create table audit_log (id int, actor text);
        insert into pages values ('p1', 'h1', 'ok', 3), ('p2', 'h2', 'error', 0);
        insert into index_versions values ('saarthi_v1', 1, 1, 0), ('saarthi_v2', 3, 1, 1);
        insert into config_versions values (1, 0), (2, 1);
        insert into interactions values (1, 'my account balance?');
        insert into audit_log values (1, 'admin-key');
        """
    )
    c.commit()
    c.close()
    for col in ("saarthi_v1", "saarthi_v2"):
        q = d / "qdrant" / "collection" / col
        q.mkdir(parents=True)
        qc = sqlite3.connect(q / "storage.sqlite")
        qc.execute("create table points (id text, point blob)")
        qc.execute("insert into points values ('a', ?)", (os.urandom(50_000),))
        qc.commit()
        qc.close()
    (d / "qdrant" / "meta.json").write_text(json.dumps({"collections": {"saarthi_v1": {}, "saarthi_v2": {}}, "aliases": {}}))
    (d / "raw" / "blocks").mkdir(parents=True)
    (d / "raw" / "blocks" / "b.json").write_text('{"text": "cached OCR"}')
    (d / "raw" / "pages" / "ab").mkdir(parents=True)
    (d / "raw" / "pages" / "ab" / "x.html.gz").write_bytes(b"\x1f\x8b raw page")


def test_snapshot_round_trip_split_private_data_and_checksums(tmp_path: Path) -> None:
    src = tmp_path / "a" / "var"
    _make_data(src)
    fp = snap.fingerprint(src)
    s = snap.export(src, full=True, dense_model="m-e5", sparse_model="bm25", part_size=4096, repo_dir=tmp_path)
    mf = s.manifest
    assert mf["fingerprint"] == fp and mf["collection"] == "saarthi_v2" and mf["chunks"] == 3
    assert sum(f["archive"] == "core" for f in mf["files"]) > 1  # split into parts
    assert any(f["archive"] == "raw" for f in mf["files"])

    dst = tmp_path / "b" / "var"
    _make_data(dst)  # a teammate's existing (older) data is moved aside, not lost
    with pytest.raises(snap.SnapshotError, match="embedded with"):
        snap.import_(s.folder, dst, dense_model="other-model")
    res = snap.import_(s.folder, dst, dense_model="m-e5")
    assert res["raw_included"] and res["previous_data"] and Path(res["previous_data"], "saarthi.db").exists()

    c = sqlite3.connect(dst / "saarthi.db")
    assert c.execute("select count(*) from interactions").fetchone()[0] == 0  # visitor questions never ship
    assert c.execute("select count(*) from audit_log").fetchone()[0] == 0
    assert c.execute("select name from index_versions").fetchall() == [("saarthi_v2",)]
    c.close()
    assert not (dst / "qdrant" / "collection" / "saarthi_v1").exists()
    assert list(json.loads((dst / "qdrant" / "meta.json").read_text())["collections"]) == ["saarthi_v2"]
    assert (dst / "raw" / "blocks" / "b.json").read_text() == '{"text": "cached OCR"}'
    assert (dst / "raw" / "pages" / "ab" / "x.html.gz").exists()
    assert snap.fingerprint(dst) == fp
    assert not list(s.folder.glob("*.joined.zip"))

    # a damaged download is refused before anything is touched
    part = s.folder / mf["files"][0]["name"]
    part.write_bytes(part.read_bytes()[:-1] + b"x")
    with pytest.raises(snap.SnapshotError, match="damaged"):
        snap.import_(s.folder, dst)


def test_snapshot_keeps_only_recent_exports(tmp_path: Path) -> None:
    src = tmp_path / "var"
    _make_data(src)
    for _ in range(3):
        snap.export(src, keep=2, repo_dir=tmp_path)
        c = sqlite3.connect(src / "saarthi.db")
        c.execute("update pages set content_hash = content_hash || 'x'")  # new content → new fingerprint/name
        c.commit()
        c.close()
    assert len(snap.list_local(src / "snapshots")) <= 2


def test_listed_snapshots_have_absolute_paths(tmp_path, monkeypatch) -> None:
    """`publish` runs gh from the repo folder, so a relative `var/snapshots` must not leak into the upload paths."""
    folder = tmp_path / "snapshots" / "saarthi-data-x"
    folder.mkdir(parents=True)
    (folder / "saarthi-data-x.manifest.json").write_text('{"name": "saarthi-data-x", "created_at": "x"}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert [s.folder for s in snap.list_local(Path("snapshots"))] == [folder.resolve()]
