"""Composition root: builds every adapter from Settings. The API, the CLI and the tests all start here."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import structlog
from sqlalchemy import select, update

from saarthi.config import Settings, get_settings
from saarthi.ingest.site import SiteRules
from saarthi.ops.config_store import ConfigStore
from saarthi.providers.cache import Cache, build_cache
from saarthi.providers.embeddings import Embedder, Reranker, build_embedder, build_reranker
from saarthi.providers.llm import LLM, BedrockLLM, FakeLLM, OpenAICompatLLM
from saarthi.providers.stt import SpeechToText
from saarthi.rag.pins import PinStore
from saarthi.storage.blobs import BlobStore, LocalBlobStore, S3BlobStore
from saarthi.storage.db import Database, IndexVersion
from saarthi.storage.vectors import PREFIX, VectorStore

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
    crawl_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pins: PinStore = field(default_factory=PinStore)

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

    async def aclose(self) -> None:
        await self.llm.aclose()
        await self.stt.aclose()
        await self.vectors.close()
        await self.db.close()


def build_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "fake":
        return FakeLLM()
    if settings.llm_provider == "bedrock":
        return BedrockLLM(settings)
    if settings.llm_api_key is None:
        log.warning("llm.no_api_key", hint="set SAARTHI_LLM_API_KEY; running in offline extractive mode")
        return FakeLLM()
    return OpenAICompatLLM(settings)


async def build_runtime(settings: Settings | None = None, *, llm: LLM | None = None) -> Runtime:
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database_url)
    await db.create_all()
    blobs: BlobStore = S3BlobStore(settings.s3_bucket) if settings.blob_store == "s3" and settings.s3_bucket else LocalBlobStore(settings.raw_dir)
    rt = Runtime(
        settings=settings,
        db=db,
        vectors=VectorStore(settings.qdrant_url, str(settings.qdrant_path), settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None),
        embedder=build_embedder(settings),
        reranker=build_reranker(settings),
        llm=llm or build_llm(settings),
        cache=build_cache(settings.redis_url),
        stt=SpeechToText(settings),
        blobs=blobs,
        rules=SiteRules.load(settings.site_config),
        config=ConfigStore(db),
    )
    await rt.config.bootstrap()
    await rt.pins.refresh(db)
    await rt.activate_index()
    return rt
