"""Vector index on Qdrant: named dense + sparse (IDF) vectors, hybrid search with Reciprocal Rank Fusion.

Index versions: each full rebuild writes a new collection `saarthi_v<N>`; the active version is a pointer in
the relational store, so rollback is a pointer switch. Nightly incremental updates write into the active
version in place (upsert changed chunks, delete removed ones).
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from qdrant_client import AsyncQdrantClient, models

from saarthi.domain import Chunk
from saarthi.providers.embeddings import SparseVec

log = structlog.get_logger(__name__)

PREFIX = "saarthi_v"


class VectorStore:
    def __init__(self, url: str | None, path: str | None, api_key: str | None = None) -> None:
        if url:
            self.client = AsyncQdrantClient(url=url, api_key=api_key, timeout=10)
        else:
            self.client = AsyncQdrantClient(path=path)
        self.collection: str | None = None
        # Embedded Qdrant scores sparse vectors in pure Python (~2 s at 40k chunks); in local mode searches go to
        # an in-memory numpy/scipy mirror instead. A Qdrant server (every deployed environment) is used directly.
        self._local = not url
        self._mirror: _Mirror | None = None
        self._mirror_lock = asyncio.Lock()

    async def ensure_collection(self, name: str, dim: int) -> None:
        if await self.client.collection_exists(name):
            return
        await self.client.create_collection(
            name,
            vectors_config={"dense": models.VectorParams(size=dim, distance=models.Distance.COSINE, on_disk=False)},
            sparse_vectors_config={"sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            optimizers_config=models.OptimizersConfigDiff(default_segment_number=2),
        )
        for field, schema in (
            ("page_id", models.PayloadSchemaType.KEYWORD),
            ("url", models.PayloadSchemaType.KEYWORD),
            ("page_type", models.PayloadSchemaType.KEYWORD),
        ):
            try:
                await self.client.create_payload_index(name, field, schema)
            except Exception as exc:
                if not self._local:
                    log.warning("vectors.payload_index_failed", collection=name, field=field, error=repr(exc))
        log.info("vectors.collection_created", name=name, dim=dim)

    async def list_versions(self) -> list[str]:
        cols = await self.client.get_collections()
        return sorted((c.name for c in cols.collections if c.name.startswith(PREFIX)), key=lambda n: int(n[len(PREFIX) :]))

    async def drop(self, name: str) -> None:
        await self.client.delete_collection(name)

    def use(self, name: str) -> None:
        if name != self.collection:
            self._mirror = None
        self.collection = name

    def _col(self, name: str | None) -> str:
        col = name or self.collection
        if not col:
            raise RuntimeError("no active index version")
        return col

    async def upsert(self, chunks: list[Chunk], dense: list[list[float]], sparse: list[SparseVec], collection: str | None = None) -> None:
        col = self._col(collection)
        points = [
            models.PointStruct(
                id=_point_id(c.id),
                vector={"dense": d, "sparse": models.SparseVector(indices=s.indices, values=s.values)},
                payload=c.model_dump(mode="json"),
            )
            for c, d, s in zip(chunks, dense, sparse, strict=True)
        ]
        for i in range(0, len(points), 128):
            await self.client.upsert(col, points=points[i : i + 128], wait=True)
        if self._mirror is not None and self._mirror.collection == self._col(collection):
            await asyncio.to_thread(self._mirror.replace, set(), chunks, dense, sparse)

    async def delete_pages(self, page_ids: list[str], collection: str | None = None) -> None:
        if not page_ids:
            return
        col = self._col(collection)
        selector: models.PointIdsList | models.FilterSelector
        if self._local and self._mirror is not None and self._mirror.collection == col:
            # the embedded store would test every passage in Python, on the thread that answers customers (seconds per
            # page on a small server); the mirror knows which passages these pages have
            ids = [_point_id(c) for p in page_ids for c in self._mirror.passage_ids(p)]
            if not ids:
                return
            selector = models.PointIdsList(points=ids)  # type: ignore[arg-type]
        else:
            selector = models.FilterSelector(filter=models.Filter(must=[models.FieldCondition(key="page_id", match=models.MatchAny(any=page_ids))]))
        await self.client.delete(col, points_selector=selector, wait=True)
        if self._mirror is not None and self._mirror.collection == self._col(collection):
            await asyncio.to_thread(self._mirror.replace, set(page_ids), [], [], [])

    async def ping(self) -> bool:
        try:
            await self.client.get_collections()
            return True
        except Exception:
            return False

    async def count(self, collection: str | None = None) -> int:
        return (await self.client.count(self._col(collection), exact=True)).count

    async def warm(self) -> None:
        """Build the in-memory mirror (embedded mode) once; concurrent first requests wait for the same build."""
        if not self._local:
            return
        async with self._mirror_lock:
            if self._mirror is None or self._mirror.collection != self._col(None):
                self._mirror = await _Mirror.build(self.client, self._col(None))

    async def hybrid(
        self, dense: list[float], sparse: SparseVec, k: int, exclude_types: list[str] | None = None, with_vectors: bool = False
    ) -> list[tuple[Chunk, float, list[float] | None]]:
        if self._local:
            await self.warm()
            return self._mirror.hybrid(dense, sparse, k, exclude_types, with_vectors)  # type: ignore[union-attr]
        flt = None
        if exclude_types:
            flt = models.Filter(must_not=[models.FieldCondition(key="page_type", match=models.MatchAny(any=exclude_types))])
        res = await self.client.query_points(
            self._col(None),
            prefetch=[
                models.Prefetch(query=dense, using="dense", limit=k, filter=flt),
                models.Prefetch(query=models.SparseVector(indices=sparse.indices, values=sparse.values), using="sparse", limit=k, filter=flt),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=k,
            with_payload=True,
            with_vectors=["dense"] if with_vectors else False,
        )
        out = []
        for p in res.points:
            vec = p.vector.get("dense") if with_vectors and isinstance(p.vector, dict) else None
            out.append((Chunk.model_validate(p.payload), float(p.score), vec))  # type: ignore[arg-type]
        return out

    async def get_chunk(self, chunk_id: str) -> Chunk | None:
        if self._local and self._mirror is not None:
            return self._mirror.by_id(chunk_id)
        pts = await self.client.retrieve(self._col(None), ids=[_point_id(chunk_id)], with_payload=True)
        return Chunk.model_validate(pts[0].payload) if pts else None

    async def scroll_page(self, page_id: str) -> list[Chunk]:
        if self._local and self._mirror is not None:  # a dictionary lookup; the embedded store scans every point
            return self._mirror.page(page_id)
        pts, _ = await self.client.scroll(
            self._col(None),
            scroll_filter=models.Filter(must=[models.FieldCondition(key="page_id", match=models.MatchValue(value=page_id))]),
            limit=200,
            with_payload=True,
        )
        return [Chunk.model_validate(p.payload) for p in pts]

    async def all_payloads(self, collection: str | None = None, fields: list[str] | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = None
        while True:
            pts, offset = await self.client.scroll(self._col(collection), limit=512, offset=offset, with_payload=fields or True)
            out.extend(p.payload or {} for p in pts)
            if offset is None:
                break
        return out

    async def close(self) -> None:
        await self.client.close()


def _point_id(chunk_id: str) -> str:
    import uuid

    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


class _Mirror:
    """In-memory copy of one collection for local search: dense cosine (numpy) + BM25 with IDF (scipy CSR),
    fused with RRF like the Qdrant server query. A write changes only the pages it touches (`replace`)."""

    def __init__(self, collection: str) -> None:
        self.collection = collection

    @classmethod
    async def build(cls, client: AsyncQdrantClient, collection: str) -> _Mirror:
        import time

        import numpy as np
        from scipy.sparse import csr_matrix

        t0 = time.time()
        m = cls(collection)
        payloads: list[dict[str, Any]] = []
        dense: list[list[float]] = []
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        vocab: dict[int, int] = {}
        offset = None
        while True:
            pts, offset = await client.scroll(collection, limit=1024, offset=offset, with_payload=True, with_vectors=True)
            for p in pts:
                vec = p.vector if isinstance(p.vector, dict) else {}
                d = vec.get("dense")
                sp = vec.get("sparse")
                if d is None:
                    continue
                r = len(payloads)
                payloads.append(p.payload or {})
                dense.append(d)  # type: ignore[arg-type]
                if sp is not None:
                    for idx, val in zip(sp.indices, sp.values, strict=True):  # type: ignore[union-attr]
                        rows.append(r)
                        cols.append(vocab.setdefault(idx, len(vocab)))
                        vals.append(val)
            if offset is None:
                break
        n = len(payloads)
        m.payloads = payloads
        m.chunks: list[Chunk | None] = [None] * n
        mat = np.asarray(dense, dtype=np.float32) if n else np.zeros((0, 1), dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        m.dense = mat / np.maximum(norms, 1e-9)
        m.vocab = vocab
        m.sparse = csr_matrix((vals, (rows, cols)), shape=(n, max(1, len(vocab))), dtype=np.float32)
        m._derive()
        m.uses_bm25 = any(k >= (1 << 20) for k in vocab)
        log.info("vectors.local_mirror", collection=collection, points=n, terms=len(vocab), seconds=round(time.time() - t0, 1))
        return m

    def _derive(self) -> None:
        """What depends on the whole collection: term rarity, page types and the page and passage lookups."""
        import numpy as np

        n = len(self.payloads)
        df = np.bincount(self.sparse.indices, minlength=self.sparse.shape[1]) if self.sparse.nnz else np.zeros(self.sparse.shape[1])
        self.idf = np.log(1.0 + (n - df + 0.5) / (df + 0.5)).astype(np.float32)
        self.types = np.asarray([p.get("page_type", "") for p in self.payloads])
        self.pages: dict[str, list[int]] = {}
        self.ids: dict[str, int] = {}
        for i, p in enumerate(self.payloads):
            self.pages.setdefault(p.get("page_id", ""), []).append(i)
            self.ids[p.get("id", "")] = i

    def page(self, page_id: str) -> list[Chunk]:
        return [self._chunk(i) for i in self.pages.get(page_id, [])[:200]]

    def passage_ids(self, page_id: str) -> list[str]:
        return [self.payloads[i]["id"] for i in self.pages.get(page_id, [])]

    def by_id(self, chunk_id: str) -> Chunk | None:
        i = self.ids.get(chunk_id)
        return self._chunk(i) if i is not None else None

    def replace(self, drop_pages: set[str], chunks: list[Chunk], dense: list[list[float]], sparse: list[SparseVec]) -> None:
        """Remove these pages and add (or overwrite) these passages. The new arrays are built aside and swapped in
        together, so a search running meanwhile sees either the old index or the new one."""
        import copy

        import numpy as np
        from scipy.sparse import csr_matrix, vstack

        new = copy.copy(self)
        incoming = {c.id for c in chunks}
        keep = [i for i, p in enumerate(self.payloads) if p.get("page_id") not in drop_pages and p.get("id") not in incoming]
        new.vocab = dict(self.vocab)
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        for r, sp in enumerate(sparse):
            for idx, val in zip(sp.indices, sp.values, strict=True):
                rows.append(r)
                cols.append(new.vocab.setdefault(idx, len(new.vocab)))
                vals.append(val)
        width = max(1, len(new.vocab))
        old = self.sparse[keep]
        old = csr_matrix((old.data, old.indices, old.indptr), shape=(len(keep), width), dtype=np.float32)
        new.sparse = old if not chunks else vstack([old, csr_matrix((vals, (rows, cols)), shape=(len(chunks), width), dtype=np.float32)], format="csr")
        kept = self.dense[keep]
        if chunks:
            add = np.asarray(dense, dtype=np.float32)
            add /= np.maximum(np.linalg.norm(add, axis=1, keepdims=True), 1e-9)
            kept = np.vstack([kept, add]) if len(keep) else add
        new.dense = kept
        new.payloads = [self.payloads[i] for i in keep] + [c.model_dump(mode="json") for c in chunks]
        new.chunks = [self.chunks[i] for i in keep] + [None] * len(chunks)
        new._derive()
        self.__dict__ = new.__dict__  # one assignment: the swap is atomic for readers

    def _chunk(self, i: int) -> Chunk:
        c = self.chunks[i]
        if c is None:
            c = self.chunks[i] = Chunk.model_validate(self.payloads[i])
        return c

    def hybrid(
        self, dense: list[float], sparse: SparseVec, k: int, exclude_types: list[str] | None, with_vectors: bool
    ) -> list[tuple[Chunk, float, list[float] | None]]:
        import copy

        import numpy as np

        self = copy.copy(self)  # one consistent view, even if a crawl swaps the index during this search
        n = len(self.payloads)
        if not n:
            return []
        q = np.asarray(dense, dtype=np.float32)
        q /= max(float(np.linalg.norm(q)), 1e-9)
        qs = np.zeros(self.sparse.shape[1], dtype=np.float32)
        for idx, val in zip(sparse.indices, sparse.values, strict=True):
            col = self.vocab.get(idx)
            if col is not None:
                qs[col] += val * self.idf[col]
        sscore = self.sparse @ qs
        allowed = ~np.isin(self.types, exclude_types) if exclude_types else np.ones(n, dtype=bool)
        if q.shape[0] != self.dense.shape[1]:
            raise ValueError(f"embedding dimension mismatch: query has dim {q.shape[0]}, index '{self.collection}' has dim {self.dense.shape[1]}")
        passes: list[tuple[Any, bool]] = [(self.dense @ q, False), (sscore, True)]
        fused: dict[int, float] = {}
        for scores, only_positive in passes:
            s = np.where(allowed, scores, -np.inf)
            if only_positive:
                s = np.where(s > 0, s, -np.inf)
            top = np.argpartition(-s, min(k, n - 1))[:k]
            top = top[np.argsort(-s[top])]
            for rank, i in enumerate(top):
                if np.isfinite(s[i]):
                    fused[int(i)] = fused.get(int(i), 0.0) + 1.0 / (2 + rank)
        best = sorted(fused.items(), key=lambda x: -x[1])[:k]
        return [(self._chunk(i), sc, self.dense[i].tolist() if with_vectors else None) for i, sc in best]
