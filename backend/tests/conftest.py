from __future__ import annotations

from collections.abc import AsyncIterator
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
        rate_limit_ip_per_minute=100_000,
        rate_limit_ip_per_day=0,
        crawl_delay_s=0,
        # updates pause on a busy machine; what the developer's laptop is doing must not decide whether a test passes
        crawl_max_cpu_pct=1000,
        crawl_max_memory_pct=1000,
        crawl_max_lag_ms=60_000,
    )
    base.update(kw)
    # a developer's own backend/.env (keys, an admin password) must not change what a test sees
    return Settings(_env_file=None, **base)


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
