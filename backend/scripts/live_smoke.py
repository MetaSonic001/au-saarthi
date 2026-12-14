"""Live check with the real LLM (Groq) over the test fixture corpus: verifies prompts, JSON, verification, latency."""

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from saarthi.config import get_settings  # noqa: E402
from saarthi.ingest.pipeline import IngestPipeline, save_capture  # noqa: E402
from saarthi.rag.engine import AskRequest, Engine  # noqa: E402
from saarthi.runtime import build_runtime  # noqa: E402
from tests.fixtures.site import PAGES  # noqa: E402

QS = [
    "What is the FD rate for senior citizens for 30 to 36 months?",
    "FD tod sakte hai kya? penalty kitni hai",
    "एफडी के लिए पैन ज़रूरी है क्या?",
    "and what about auto renewal?",
    "Compare minimum balance of senior citizen savings account and RD minimum instalment",
    "What is the LTV for gold loans?",
]


async def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    s = get_settings().model_copy(update={"data_dir": tmp, "database_url": f"sqlite+aiosqlite:///{(tmp / 'x.db').as_posix()}", "embedder": "fastembed", "reranker": "fast"})
    rt = await build_runtime(s)
    try:
        for u, h in PAGES.items():
            try:
                await save_capture(rt, u, h)
            except ValueError:
                pass
        await IngestPipeline(rt).run(trigger="live", urls=list(PAGES), fetch=False)
        eng = Engine(rt)
        for q in QS:
            a = await eng.ask(AskRequest(question=q, session_id="live"))
            print(f"\nQ: {q}\n  [{a.status.value} {a.lang.value} {a.timings_ms.get('total')}ms ${a.cost_usd}] {a.text}")
            for c in a.citations:
                print(f"   [{c.n}] {c.quote[:90]}")
            await asyncio.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 0)  # free-tier tokens-per-minute
            print("   actions:", [b.label for b in a.actions], "| cards:", [c.type for c in a.cards], "| notices:", a.notices)
    finally:
        await rt.aclose()
        shutil.rmtree(tmp, ignore_errors=True)


asyncio.run(main())
