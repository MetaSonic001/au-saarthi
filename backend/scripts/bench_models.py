"""Download the production CPU models and time embedding + reranking (no GPU)."""

import time

from saarthi.config import Settings
from saarthi.providers.embeddings import build_embedder, build_reranker

s = Settings(embedder="fastembed", reranker="fastembed")
t = time.perf_counter()
emb = build_embedder(s)
rr = build_reranker(s)
print(f"load {time.perf_counter() - t:.1f}s")
docs = [f"Fixed deposit interest rates for tenure {i} months: senior citizens get an additional 0.50% p.a. over the regular rates. " * 3 for i in range(24)]
emb.embed_documents(docs[:4])
for q in ["senior citizen FD rate for 2 years", "FD tod sakte hai kya penalty kitni hai", "एफडी की ब्याज दर क्या है"]:
    t = time.perf_counter()
    emb.embed_query(q)
    te = time.perf_counter() - t
    t = time.perf_counter()
    sc = rr.rerank(q, docs)
    tr = time.perf_counter() - t
    t = time.perf_counter()
    rr.rerank(q, docs[:12])
    tr12 = time.perf_counter() - t
    print(f"{q[:30]:32} embed {te * 1000:.0f} ms  rerank24 {tr * 1000:.0f} ms  rerank12 {tr12 * 1000:.0f} ms  top {max(sc):.2f}")
