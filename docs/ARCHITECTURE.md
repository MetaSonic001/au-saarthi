# AU Saarthi — Architecture

Saarthi is an embeddable, grounded, multilingual search assistant for AU Small Finance Bank's public website.
It answers only from approved, crawled AU pages, cites every claim down to the sentence, highlights the
source sentence on the page, and ends with an approved official next step. It never touches an account.

## Design principles

1. **Grounded or silent.** Every answer is built from retrieved sentences. Every number in an answer must
   appear verbatim in a cited sentence (number check). If verification fails twice, the user gets
   "I couldn't find this reliably" plus the right official page — never a guess.
2. **Verify before showing.** Answers are generated in full, verified, then sent. The UI streams progress
   states (understanding → searching → checking) so the wait feels short, but no unverified text reaches a customer.
3. **Ports and adapters.** Every external dependency sits behind a small interface, chosen by config:

| Port | Local (dev) | AWS ap-south-1 (prod) |
| --- | --- | --- |
| LLM | GroqCloud (OpenAI-compatible) | GPT Luna (OpenAI API) or Bedrock (Converse) |
| Speech-to-text | Groq `whisper-large-v3` | OpenAI / Groq / any OpenAI-compatible audio endpoint |
| Embeddings (dense) | fastembed `intfloat/multilingual-e5-large` (ONNX, CPU) | same, in the container (no GPU) |
| Sparse | fastembed `Qdrant/bm25` | same |
| Reranker | fastembed `BAAI/bge-reranker-v2-m3-int8` (CPU) | same |
| Vector store | Qdrant embedded (on disk) | Qdrant server on ECS + EFS, nightly snapshot to S3 |
| Relational | SQLite | RDS PostgreSQL (Multi-AZ in prod) |
| Cache, sessions, rate limits | in-process | ElastiCache Serverless (Valkey) |
| Raw page store | local folder | S3 (versioned) |
| Jobs | CLI / in-process scheduler | EventBridge Scheduler → ECS task (nightly), SQS → worker (on-demand) |

   Tests use a deterministic hashing embedder and a fake LLM, so the whole suite runs offline in seconds.
4. **Cheap by construction.** No GPUs, no SageMaker. CPU ONNX models, small prompts (top-k reranked chunks),
   a router that skips the LLM for secure-channel, attack and out-of-scope requests, a retrieval-confidence
   gate that skips generation when nothing relevant was found, and an answer cache keyed on index + config version.

## Request flow

```
widget ──POST /v1/chat (SSE)──► API
  1. guard: size limits, rate limit, credential firewall (mask OTP/card/Aadhaar/PAN/account), kill switch
  2. understand: rules router (secure channel, human, attack, out-of-scope, minors) → small-LLM rewrite
     (language, English search query, sub-questions, follow-up resolution from session memory)
  3. retrieve: hybrid dense+BM25 (Qdrant RRF) per sub-question and per query variant → cross-encoder
     rerank → per-page diversity → authority boost → confidence gate
  4. generate: answer JSON with [S#] sentence citations, follow-ups, approved action ids, optional card
  5. verify: citation validity, number check, link allow-list, policy check (no advice/transaction claims,
     no urgency, no "best for you") → regenerate once → else safe fallback
  6. compose: citations (URL + sentence for highlight), cards (FD calculator from cited rate, comparison,
     checklist, steps), approved buttons, labelled suggestion slot (off for minors and fraud flows)
  7. log: masked interaction, nudge log, cost, latency, metrics
```

## Ingestion flow (nightly and on demand)

```
robots.txt → sitemap index → sitemaps → URL normalise + exclusion rules + domain allow-list
→ conditional fetch (ETag/Last-Modified, throttled, retries, redirect tracking, challenge detection)
   or browser capture import
→ extract blocks (headings, paragraphs, list items, tables kept whole) → site-wide boilerplate removal
→ dedupe (canonical tag, URL aliases, content hash, MinHash near-duplicates)
→ injection scan (quarantine pages carrying instructions to the model)
→ chunk by heading with context header → sentence ids → facts (rates, fees, limits, dates)
→ conflict radar (same fact, different values across pages) + stale detector
→ embed only changed chunks → upsert into the live index version; full rebuilds create a new version
   (alias switch = instant rollback)
```

## Compliance mapping (summary — see COMPLIANCE.md)

| Requirement | Where |
| --- | --- |
| AI disclosure, human option always visible (RBI MRM guidance 2026) | widget header, every session |
| Kill switch (RBI MRM guidance 2026) | admin + env; generation off → search-only fallback; automatic breaker on error spikes |
| Hallucination controls, red-teaming | verifier, benchmark, red-team suite |
| No dark patterns (RBI SFB RBC Directions 2026, CCPA 2023) | nudge rules, equal-weight buttons, labelled suggestion, nudge log |
| DPDP Act 2023 / Rules 2025 | no collection, masking in browser and server, short retention, no tracking cookies |
| No credentials | credential firewall in browser, on voice transcripts and before logs |

## Additions (current version)

- **Re-scoring:** default `reranker=fast`: stored e5 vectors (cosine) + share of query terms covered, with no
  second model on the hot path. The cross-encoder stays available (`SAARTHI_RERANKER=cross_encoder`). The answer
  gate (`min_fast_score=1.0`) was calibrated on live AU pages: answerable questions scored ≥ 1.21, off-site ≤ 0.85.
- **Ranked pages:** retrieval also returns every candidate page above a relevance floor, one entry per page,
  cited pages first (`Answer.pages`). The widget shows them as "Pages about this".
- **Wrong-page loop:** `POST /v1/feedback/page` (only pages that were shown) → `page_feedback` → admin
  "Fix suggestions" → approve → `ranking_pins` (terms → URL, +boost in re-scoring) → audit log. Pins are
  part of the answer-cache key and reload on every API task within 60 s.
- **Offline judge:** `saarthi judge` / `POST /v1/admin/judge` / nightly ECS task. Uses a model family different from
  the answer model and only cited quotes as evidence. Low scores become `page_feedback(source=judge)`.
- **Change tracking and freshness:** each crawl diffs facts per page (`fact_changed old → new`, added, removed) into
  `crawl_events`. Chunk ids stay stable across edits (highlight links keep working), but a changed content hash
  re-embeds the chunk. The engine keys its answer cache on the latest content-changing event, so cached answers
  retire as soon as content changes.
- **Browser capture with indexing:** `POST /v1/admin/capture?index=true` (capture token) stores the page and runs a
  debounced incremental index of just those URLs, with no outbound fetching. Used by the extension's
  "Learn pages as I browse".
- **Admin SSO:** `GET /v1/auth/config` exposes the IdP endpoints; the console signs in with OIDC code + PKCE.
  The API checks the ID token (issuer, audience, `saarthi-admin` group). The console page has a strict CSP.

## Answer framework (December 2026)

Rate and calculation answers follow [ANSWER_STANDARD.md](ANSWER_STANDARD.md):
- complete source tables (`rag/evidence.py`);
- an LLM answer plan with table, calculation and conditions blocks (`rag/blocks.py`);
- deterministic calculations (`rag/calc.py`);
- generic widget renderers.

The investigation, benchmark and results are in [ANSWER_QUALITY_REPORT.md](ANSWER_QUALITY_REPORT.md).

## The advisor

Search answers "what does AU's page say about X". It cannot answer "which card suits my trip", because no page compares them.
Four small parts do that:

- **Product map and fact sheets** (`factsheets/`, `data/product_tree.yaml`): department → family → product → facts (fee, forex, lounge,
  who can get it). The model reads each product page once, after a crawl, and only when the page changed. Code keeps a fact only
  when its sentence is on the page and holds every figure in it, and checks again before each use. `list_products` compares all
  products of a kind from these sheets in one step.
- **Aim** (`session["aim"]`): a line of what the customer is trying to get done, rewritten with each message. "I have ₹15 lakh saved too"
  after a home-loan question is read as the down payment.
- **Next step, chosen by the agent**: a product's page, a guided journey that opens with the customer's own answers filled in, or
  nothing. Code checks that the product or journey exists and that offers are allowed (not for minors, not after "not now").
- **One wrong line no longer costs the answer**: a failed check is sent back once with the reason. If a line still fails, that line is left
  out and the rest is checked again; the first sentence must stand.

The keyword rules in front now only handle safety (attacks, credentials, lost cards) and plain rate or sum questions. The model decides
everything else.

- **Privacy** (`privacy/`): one module, `mask(text)`. Rules and number checks always run; a small model for names and addresses runs
  when the console switch is on. The browser mirrors the rules in `firewall.ts`; both are tested from one case file.
- **Local models** (`providers/compute.py`): one bounded pool, so embedding and name finding never slow the web server.
- **Languages**: English, Hindi and Hinglish end to end. For other Indian languages the question is understood and answered in that
  language with the same figure checks; buttons and cards stay in Hindi or English.
- **Reader changes**: `saarthi crawl --reread` reads the saved pages again after a change to the page reader, without asking AU's site.
