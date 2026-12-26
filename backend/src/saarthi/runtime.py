"""Composition root: builds every adapter from Settings. The API, the CLI and the tests all start here."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select, update

from saarthi.config import Settings, get_settings
from saarthi.factsheets.store import load_raw, parse
from saarthi.ingest.site import SiteRules
from saarthi.ops.config_store import ConfigStore
from saarthi.privacy import PiiModel
from saarthi.providers.cache import Cache, build_cache
from saarthi.providers.compute import Compute
from saarthi.providers.embeddings import Embedder, Reranker, build_embedder, build_reranker
from saarthi.providers.llm import LLM, BedrockLLM, FakeLLM, OpenAICompatLLM
from saarthi.providers.stt import SpeechToText
from saarthi.rag.pins import PinStore
from saarthi.storage.blobs import BlobStore, LocalBlobStore, S3BlobStore
from saarthi.storage.db import Database, IndexVersion
from saarthi.storage.vectors import PREFIX, VectorStore

if TYPE_CHECKING:
    from saarthi.ingest.job import CrawlJob

log = structlog.get_logger(__name__)


@dataclass
class Runtime:
    settings: Settings
    db: Database
    vectors: VectorStore
    embedder: Embedder
    reranker: Reranker
    llm: LLM
    cache: Cache
    stt: SpeechToText
    blobs: BlobStore
    rules: SiteRules
    config: ConfigStore
    compute: Compute = field(default_factory=Compute)
    pii: PiiModel | None = None  # None: rules only
    crawl_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    crawl_job: CrawlJob | None = None  # the running or last content update
    asking: int = 0  # questions being answered now: updates wait for them
    pins: PinStore = field(default_factory=PinStore)
    pending: set[asyncio.Task[Any]] = field(default_factory=set)

    @property
    def llm_is_fake(self) -> bool:
        return isinstance(self.llm, FakeLLM)

    async def activate_index(self, name: str | None = None) -> str:
        """Point the vector store at `name` (or the active/latest version), creating v1 if none exists."""
        async with self.db.session() as s:
            if name is None:
                row = (await s.execute(select(IndexVersion).where(IndexVersion.active.is_(True)))).scalar_one_or_none()
                name = row.name if row else None
            if name is None:
                existing = await self.vectors.list_versions()
                name = existing[-1] if existing else f"{PREFIX}1"
            await s.execute(update(IndexVersion).values(active=False))
            row = await s.get(IndexVersion, name)
            if row is None:
                s.add(IndexVersion(name=name, active=True, note="created"))
            else:
                row.active = True
        await self.vectors.ensure_collection(name, self.embedder.dim)
        self.vectors.use(name)
        log.info("index.active", name=name)
        return name

    def defer(self, work: Coroutine[Any, Any, Any]) -> None:
        """Run bookkeeping (the interaction log) after the reply has gone, so the customer never waits on a write."""
        task = asyncio.create_task(work)
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

    async def drain(self) -> None:
        """Wait for deferred writes; anything that reads the log (feedback, clicks, admin views) calls this first."""
        if self.pending:
            await asyncio.gather(*list(self.pending), return_exceptions=True)

    async def aclose(self) -> None:
        await self.drain()
        await self.llm.aclose()
        await self.stt.aclose()
        await self.vectors.close()
        await self.db.close()
        self.compute.close()


def build_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "fake":
        return FakeLLM()
    if settings.llm_provider == "bedrock":
        return BedrockLLM(settings)
    from saarthi.providers.llm import api_keys

    if not api_keys(settings):
        log.warning("llm.no_api_key", hint="set a provider key (SAARTHI_GROQ_API_KEY, SAARTHI_OPENAI_API_KEY, ...); running in offline extractive mode")
        return FakeLLM()
    log.info("llm.provider", vendor=settings.llm_vendor, base_url=settings.llm_base_url, answer=settings.llm_model_answer, fast=settings.llm_model_fast)
    return OpenAICompatLLM(settings)


async def build_runtime(settings: Settings | None = None, *, llm: LLM | None = None) -> Runtime:
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database_url)
    await db.create_all()
    blobs: BlobStore = S3BlobStore(settings.s3_bucket) if settings.blob_store == "s3" and settings.s3_bucket else LocalBlobStore(settings.raw_dir)
    compute = Compute(settings.model_threads)
    finder = None
    if settings.pii_model and settings.embedder != "hashing":
        finder = await asyncio.to_thread(PiiModel.load, settings.pii_model_dir or settings.data_dir / "models" / "pii")
        if finder:
            finder.never_a_person([s.name for s in parse(load_raw(None))])
    rt = Runtime(
        settings=settings,
        db=db,
        vectors=VectorStore(settings.qdrant_url, str(settings.qdrant_path), settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None),
        embedder=build_embedder(settings, compute.threads),
        reranker=build_reranker(settings, compute.threads),
        llm=llm or build_llm(settings),
        cache=build_cache(settings.redis_url),
        stt=SpeechToText(settings),
        blobs=blobs,
        rules=SiteRules.load(settings.site_config),
        config=ConfigStore(db),
        compute=compute,
        pii=finder,
    )
    await rt.config.bootstrap()
    await rt.pins.refresh(db)
    await rt.activate_index()
    return rt
