"""SAARTHI_INDEX_FROZEN: nothing may re-index, switch the index or change a snapshot; answering still works."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from saarthi.api.app import create_app
from saarthi.ingest.pipeline import IndexFrozenError, IngestPipeline
from saarthi.ops import snapshot as snap
from saarthi.ops.maintenance import start_scheduler
from saarthi.providers.llm import FakeLLM
from saarthi.rag.engine import AskRequest, Engine
from saarthi.runtime import build_runtime
from tests.conftest import make_settings

ADMIN = {"x-admin-key": "test-admin-key"}


@pytest.fixture
async def frozen(indexed, tmp_path: Path):  # type: ignore[no-untyped-def]
    # Same data as the indexed fixture, reopened with the freeze switched on.
    s = make_settings(indexed.settings.data_dir, index_frozen=True)
    await indexed.aclose()
    rt = await build_runtime(s, llm=FakeLLM())
    yield rt
    await rt.aclose()


async def test_pipeline_index_switch_and_scheduler_refuse(frozen) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(IndexFrozenError):
        await IngestPipeline(frozen).run(trigger="test", fetch=False)
    with pytest.raises(RuntimeError, match="frozen"):
        await frozen.activate_index("saarthi_v9")
    assert start_scheduler(frozen) is None


async def test_answers_still_work_when_frozen(frozen) -> None:  # type: ignore[no-untyped-def]
    a = await Engine(frozen).ask(AskRequest(question="What is the FD interest rate for 2 years?", session_id="fz1"))
    assert a.status.value == "answered"


async def test_admin_write_paths_return_409(frozen) -> None:  # type: ignore[no-untyped-def]
    app = create_app(frozen.settings, runtime=frozen)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/v1/admin/crawl", json={"scope": "all"}, headers=ADMIN)
            assert r.status_code == 409 and "frozen" in r.text
            r = await c.post("/v1/admin/index/saarthi_v1/activate", headers=ADMIN)
            assert r.status_code == 409


def test_snapshot_functions_refuse(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SAARTHI_INDEX_FROZEN", "true")
    from saarthi.config import get_settings

    get_settings.cache_clear()
    try:
        for call in (
            lambda: snap.export(tmp_path),
            lambda: snap.import_(tmp_path, tmp_path),
            lambda: snap.pull(tmp_path, tmp_path),
        ):
            with pytest.raises(snap.SnapshotError, match="frozen"):
                call()
    finally:
        monkeypatch.setenv("SAARTHI_INDEX_FROZEN", "false")
        get_settings.cache_clear()
