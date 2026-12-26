"""Dense + sparse embeddings and reranking, all CPU (ONNX via fastembed). No GPU needed.

`HashingEmbedder` is a deterministic, dependency-free stand-in used by tests and CI.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Protocol

import structlog

from saarthi.config import Settings

log = structlog.get_logger(__name__)


class SparseVec:
    __slots__ = ("indices", "values")

    def __init__(self, indices: list[int], values: list[float]) -> None:
        self.indices = indices
        self.values = values


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
    def sparse_documents(self, texts: list[str]) -> list[SparseVec]: ...
    def sparse_query(self, text: str) -> SparseVec: ...


class Reranker(Protocol):
    def rerank(self, query: str, docs: list[str]) -> list[float]: ...


_TOKEN = re.compile(r"[\wऀ-ॿ]+")


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def _hash_index(token: str, mod: int) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big") % mod


def hashed_sparse(text: str, mod: int = 2**20) -> SparseVec:
    """BM25-style term-frequency sparse vector (Qdrant applies IDF with the `idf` modifier)."""
    tf = Counter(_tokens(text))
    merged: dict[int, float] = {}
    for tok, c in tf.items():
        i = _hash_index(tok, mod)
        merged[i] = merged.get(i, 0.0) + (c * 2.2) / (c + 1.2)
    return SparseVec(list(merged.keys()), list(merged.values()))


class HashingEmbedder:
    """Character-trigram hashing embedder. Deterministic; good enough for tests, not for production."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in _tokens(text):
            grams = [tok] + [tok[i : i + 3] for i in range(max(1, len(tok) - 2))]
            for g in grams:
                v[_hash_index(g, self.dim)] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def sparse_documents(self, texts: list[str]) -> list[SparseVec]:
        return [hashed_sparse(t) for t in texts]

    def sparse_query(self, text: str) -> SparseVec:
        tf = {_hash_index(t, 2**20): 1.0 for t in _tokens(text)}
        return SparseVec(list(tf.keys()), list(tf.values()))


def onnx_providers(device: str) -> tuple[list[str], str]:
    """Pick ONNX Runtime execution providers: CUDA when asked for (or auto) and actually usable, else CPU.

    The GPU runtime is optional (`onnxruntime-gpu`, see backend/README.md); machines without it, or without an NVIDIA
    GPU, transparently use the CPU. Returns (providers, device actually used)."""
    if device == "cpu":
        return ["CPUExecutionProvider"], "cpu"
    try:
        import onnxruntime as ort

        if "CUDAExecutionProvider" in ort.get_available_providers():
            try:
                ort.preload_dlls()  # CUDA/cuDNN from the pip nvidia-* wheels
            except Exception:
                pass
            return ["CUDAExecutionProvider", "CPUExecutionProvider"], "cuda"
    except ImportError:
        pass
    if device == "cuda":
        log.warning("embedder.cuda_unavailable", hint="install onnxruntime-gpu; falling back to CPU")
    return ["CPUExecutionProvider"], "cpu"


def _session_device(model: object) -> str:
    """Which provider the loaded ONNX session really uses (CUDA can fail to initialise and silently drop to CPU)."""
    try:
        sess = model.model.model  # type: ignore[attr-defined]
        return "cuda" if "CUDAExecutionProvider" in sess.get_providers() else "cpu"
    except Exception:
        return "unknown"


class FastEmbedEmbedder:
    def __init__(self, settings: Settings, threads: int | None = None) -> None:
        from fastembed import SparseTextEmbedding, TextEmbedding

        cache = str(settings.model_cache_dir) if settings.model_cache_dir else None
        providers, wanted = onnx_providers(settings.embed_device)
        self._dense = TextEmbedding(settings.dense_model, cache_dir=cache, providers=providers, threads=threads)
        self._model_name, self._cache = settings.dense_model, cache
        # BM25 is a tokenizer + counts, not a neural model: always CPU.
        self._sparse = SparseTextEmbedding(settings.sparse_model, cache_dir=cache)
        self._e5 = "e5" in settings.dense_model.lower()
        self._batch = settings.embed_batch
        self.device = _session_device(self._dense) if wanted == "cuda" else "cpu"
        self.dim = len(next(iter(self._dense.embed(["dim probe"]))))
        log.info("embedder.ready", dense=settings.dense_model, sparse=settings.sparse_model, dim=self.dim, device=self.device)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        prefixed = [f"passage: {t}" for t in texts] if self._e5 else texts
        return self._embed_resilient(prefixed, self._batch)

    def _embed_resilient(self, texts: list[str], batch: int) -> list[list[float]]:
        """GPU memory is small on laptops (4 GB) and shared with OCR: on an allocation failure halve the batch and
        retry; below batch 4, switch this embedder to the CPU for good."""
        try:
            return [v.tolist() for v in self._dense.embed(texts, batch_size=batch)]
        except Exception as exc:
            msg = str(exc)
            if "alloc" not in msg.lower() and "BFCArena" not in msg and "out of memory" not in msg.lower():
                raise
            if batch > 4:
                log.warning("embedder.gpu_memory", batch=batch, retry_batch=batch // 2)
                out: list[list[float]] = []
                for i in range(0, len(texts), batch // 2):
                    out.extend(self._embed_resilient(texts[i : i + batch // 2], batch // 2))
                return out
            if self.device != "cpu":
                from fastembed import TextEmbedding

                log.warning("embedder.cpu_fallback", reason="GPU out of memory")
                self._dense = TextEmbedding(self._model_name, cache_dir=self._cache, providers=["CPUExecutionProvider"])
                self.device = "cpu"
                return [v.tolist() for v in self._dense.embed(texts, batch_size=self._batch)]
            raise

    def embed_query(self, text: str) -> list[float]:
        q = f"query: {text}" if self._e5 else text
        return next(iter(self._dense.query_embed(q))).tolist()

    def sparse_documents(self, texts: list[str]) -> list[SparseVec]:
        return [SparseVec(e.indices.tolist(), e.values.tolist()) for e in self._sparse.embed(texts, batch_size=64)]

    def sparse_query(self, text: str) -> SparseVec:
        e = next(iter(self._sparse.query_embed(text)))
        return SparseVec(e.indices.tolist(), e.values.tolist())


class FastEmbedReranker:
    def __init__(self, settings: Settings, threads: int | None = None) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        cache = str(settings.model_cache_dir) if settings.model_cache_dir else None
        self._model = TextCrossEncoder(settings.rerank_model, cache_dir=cache, providers=onnx_providers(settings.embed_device)[0], threads=threads)
        log.info("reranker.ready", model=settings.rerank_model)

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        return [float(s) for s in self._model.rerank(query, docs, batch_size=16)]


class LexicalReranker:
    """Fallback reranker: token overlap. Used in tests and when the cross-encoder is disabled."""

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        q = set(_tokens(query))
        out = []
        for d in docs:
            dt = set(_tokens(d))
            out.append(len(q & dt) / (len(q) or 1) * 4 - 2)
        return out


def build_embedder(settings: Settings, threads: int | None = None) -> Embedder:
    if settings.embedder == "hashing":
        return HashingEmbedder()
    return FastEmbedEmbedder(settings, threads)


def build_reranker(settings: Settings, threads: int | None = None) -> Reranker:
    if settings.reranker in ("cross_encoder", "fastembed") and settings.embedder != "hashing":
        return FastEmbedReranker(settings, threads)
    return LexicalReranker()
