import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from saarthi.config import get_settings
from saarthi.ingest.pipeline import IngestPipeline, save_capture
from saarthi.providers.llm import parse_json
from saarthi.rag import prompts
from saarthi.rag.retriever import Retriever
from saarthi.runtime import build_runtime
from tests.fixtures.site import PAGES


async def main(q):
    tmp = Path(tempfile.mkdtemp())
    s = get_settings().model_copy(
        update={"data_dir": tmp, "database_url": f"sqlite+aiosqlite:///{(tmp / 'x.db').as_posix()}", "embedder": "fastembed", "reranker": "fast"}
    )
    rt = await build_runtime(s)
    for u, h in PAGES.items():
        try:
            await save_capture(rt, u, h)
        except ValueError:
            pass
    await IngestPipeline(rt).run(trigger="d", urls=list(PAGES), fetch=False)
    r = await rt.llm.chat(prompts.understand_messages(q, []), model=s.llm_model_fast, json_mode=True, max_tokens=220)
    u = parse_json(r.text)
    print(u)
    ret = Retriever(rt)
    print("gate", ret.gate)
    for c in await ret.search([u["search_query"], *u.get("sub_questions", []), q], u["search_query"]):
        print(round(c.rerank_score, 2), c.chunk.url[-40:], c.chunk.text[:70])
    await rt.aclose()
    shutil.rmtree(tmp, ignore_errors=True)


asyncio.run(main(sys.argv[1]))
