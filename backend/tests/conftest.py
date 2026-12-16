from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from saarthi.config import Settings
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.providers.llm import FakeLLM
from saarthi.runtime import Runtime, build_runtime
from tests.fixtures.site import PAGES


def make_settings(tmp: Path, **kw) -> Settings:  # type: ignore[no-untyped-def]
    base = dict(
        env="test",
        data_dir=tmp,
        database_url=f"sqlite+aiosqlite:///{(tmp / 'test.db').as_posix()}",
        embedder="hashing",
        reranker="none",
        llm_provider="fake",
        min_rerank_score=-1.6,
        admin_api_key="test-admin-key",
        rate_limit_per_minute=1000,
        crawl_delay_s=0,
        index_frozen=False,  # tests build their own throwaway index, even when the local .env freezes the real one
    )
    base.update(kw)
    return Settings(**base)


@pytest.fixture
async def rt(tmp_path: Path) -> AsyncIterator[Runtime]:
    runtime = await build_runtime(make_settings(tmp_path), llm=FakeLLM())
    yield runtime
    await runtime.aclose()


@pytest.fixture
async def indexed(rt: Runtime) -> Runtime:
    for url, html in PAGES.items():
        try:
            await save_capture(rt, url, html)
        except ValueError:
            pass
    await IngestPipeline(rt).run(trigger="test", urls=list(PAGES), fetch=False)
    return rt


@pytest.fixture(autouse=True)
def _unfrozen_by_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A developer's .env may freeze the real index (SAARTHI_INDEX_FROZEN=true); tests use throwaway data."""
    from saarthi.config import get_settings

    monkeypatch.setenv("SAARTHI_INDEX_FROZEN", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
