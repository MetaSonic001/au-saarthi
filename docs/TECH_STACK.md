# Technology stack

What AU Saarthi is built with, why each piece was chosen, and what it would be swapped for. Versions are those
locked in `backend/uv.lock` and `widget/package-lock.json` at the time of writing. Diagrams: [diagrams/](diagrams/).

## 1. At a glance

| Layer | Choice | Licence | Why this one |
| --- | --- | --- | --- |
| Language (backend) | Python 3.12, managed by **uv** | PSF / MIT-Apache | Best ecosystem for retrieval, PDF and OCR; uv gives locked, reproducible installs |
| API | **FastAPI** 0.168 on **Uvicorn** 0.56 | MIT / BSD-3 | Async (one process holds many conversations while waiting on the LLM), OpenAPI docs at `/docs`, Server-Sent Events for progress |
| Settings | pydantic-settings (`SAARTHI_*` env vars, `.env`) | MIT | Typed config, same code for laptop and AWS |
| Relational store | **SQLite** (local) → **PostgreSQL 17** on RDS (AWS) via SQLAlchemy 2.1 async (aiosqlite / asyncpg) | Public domain / PostgreSQL | Pages, facts, conflicts, config versions, index versions, masked logs. One code path, two engines |
| Vector index | **Qdrant** (qdrant-client 1.20): embedded on disk (local) → Qdrant server on ECS + EFS (AWS) | Apache-2.0 | Native dense + sparse (BM25 with IDF) hybrid search, server-side fusion, named collections for versioning and rollback. See section 3 |
| Dense embeddings | `intfloat/multilingual-e5-large` (1024-d) via **fastembed** on **ONNX Runtime** (CPU, or CUDA when present) | MIT / Apache-2.0 / MIT | Strong on Hindi, Hinglish and English in one model; runs without a GPU in AWS |
| Sparse (keyword) | `Qdrant/bm25` sparse vectors | Apache-2.0 | Exact terms (product names, "MCLR", "Royale") that dense search misses |
| Re-scoring | "fast": stored e5 cosine + query-term coverage; optional cross-encoder `BAAI/bge-reranker-v2-m3` | — / Apache-2.0 | ~1 ms on CPU; the cross-encoder is a switch away when a bigger CPU/GPU is available |
| LLM (answers) | OpenAI-compatible client. Answers are written and measured with **`gpt-6-luna`** on the ChatGPT API; Groq (`openai/gpt-oss-120b`) and **Amazon Bedrock** (Converse) also work | provider terms | One model reads the question and answers it in the same call. The provider follows the key given (OpenAI, Groq, DeepSeek, Baseten; AWS credentials → Bedrock) with its URL, models and reasoning setting (`providers/presets.py`); any explicit `SAARTHI_LLM_*` setting wins |
| LLM judge (offline) | A different model family from the answer model (`SAARTHI_LLM_MODEL_JUDGE`) | provider terms | No self-grading |
| Speech to text | Whisper `whisper-large-v3-turbo` (Groq or any OpenAI-compatible audio endpoint); browser SpeechRecognition fallback | MIT | Hindi + English + code-mixed speech |
| Speech out | Browser **speechSynthesis** (Hindi voice for Hindi, Indian-English voice for English/Hinglish) | — | Free, nothing leaves the device |
| HTML extraction | selectolax + lxml, own block extractor (headings, lists, whole tables) | MIT / BSD-3 | Fast; keeps tables intact so rate rows can be cited and highlighted |
| PDF extraction | **pdfplumber** + **pypdfium2** | MIT / Apache-2.0 | Text and tables with page numbers (citations open at `#page=N`). PyMuPDF avoided (AGPL) |
| OCR | **RapidOCR** with PP-OCRv5 models on ONNX Runtime | Apache-2.0 | Scanned PDFs, CPU or GPU; permissive licence |
| De-duplication | datasketch MinHash, rapidfuzz | MIT | Near-duplicate pages and re-issued PDF versions |
| Cache, sessions, rate limits | in-process (local) → **Valkey** (ElastiCache Serverless) via redis-py | BSD-3 / MIT | Stateless API tasks can scale out |
| Jobs | CLI (`saarthi crawl`, `judge`, `purge`) + APScheduler locally; EventBridge Scheduler → ECS tasks on AWS | MIT | Same image runs API and jobs |
| Resilience | One retry for a lost request, a call and time budget per question, circuit breaker → search-only mode | Own code | Graceful failure when the LLM is slow or rate-limited |
| Logging / metrics | structlog (JSON), Prometheus client (`/metrics`), CloudWatch on AWS | MIT-Apache / Apache-2.0 | Cost and latency per answer, alarms |
| Admin auth | Admin API key (local); Cognito JWT with MFA (AWS) via PyJWT | MIT | SSO for AU staff in production |
| Widget | **Preact** 10 web component in a Shadow DOM, built with **Vite** 7 and **TypeScript** 5.9; ~60 KB gzip, loader 0.6 KB | MIT / MIT / Apache-2.0 | Tiny, framework-agnostic, AU's CSS can't leak in; script tag or npm |
| Demo extension | Chrome/Edge Manifest V3 extension (content script + background worker) | — | Shows the real widget on www.au.bank.in without changing AU's site |
| Browser capture | Playwright 1.66 driving installed Chrome (optional) | Apache-2.0 | Polite capture where the CDN blocks plain HTTP clients |
| Tests | pytest (offline: fake LLM + hashing embedder), Vitest + happy-dom, ruff | MIT | Whole suite runs offline in CI |
| Benchmark | own runner (`saarthi eval`), LLM-as-judge, human rating sheets, `saarthi loadtest` | — | Every metric the brief lists |
| Container | Docker multi-stage image (Python 3.12 slim, non-root, tini, models baked in) | — | Same image for API and jobs; CI builds and smoke-tests it |
| Infrastructure | Terraform (AWS provider) for ap-south-1: VPC, ECS Fargate ARM, ALB + WAF, RDS, ElastiCache, EFS, S3, CloudFront, Cognito, Scheduler, CloudWatch, Budgets | BUSL-1.1 (Terraform CLI); MPL-2.0 (provider) | Reviewable, repeatable environments (dev/test/prod). OpenTofu (MPL-2.0) runs the same files if BUSL is a concern |
| CI | GitHub Actions: lint, tests, bundle budget, terraform fmt/validate, image build + smoke test, Trivy, dependency audits; search, product answers and masking with the real models; optional release to EC2 (`CI_CD.md`) | — | Every push |
| Data sharing | `saarthi snapshot` → GitHub Releases | — | Teammates skip hours of crawling, OCR and embedding |

Before submission, regenerate the full dependency licence list with `uvx pip-licenses` (backend) and
`npx license-checker --summary` (widget) and attach it; the table above covers the direct dependencies.

## 2. Local vs AWS (ports and adapters)

Every external dependency sits behind a small interface chosen by configuration, so the laptop and AWS run the same code:

| Port | Local (laptop) | AWS |
| --- | --- | --- |
| Relational | SQLite file `backend/var/saarthi.db` | RDS PostgreSQL (Multi-AZ in prod) |
| Vectors | Qdrant embedded (`backend/var/qdrant`) + in-memory numpy/scipy mirror for speed | Qdrant server task + EFS |
| Cache / sessions | in-process | ElastiCache Serverless (Valkey) |
| Raw pages / PDFs | `backend/var/raw` | S3 (versioned) |
| LLM | ChatGPT API (`gpt-6-luna`) | ChatGPT API or Bedrock |
| Models | ONNX on CPU or CUDA GPU | ONNX on CPU (Graviton), baked into the image |

## 3. Why SQLite and Qdrant, and not Postgres + pgvector?

**Where things live today.** The 47,092 chunks (passages, 26 December data) and their vectors are in Qdrant: one collection per index
version (`saarthi_v5` is live), each point holding the 1024-d e5 vector, the BM25 sparse vector and the chunk text
and metadata (URL, title, sentence ids, page type). Everything else (pages, facts, conflicts, config and index
versions, masked logs) is relational, in SQLite locally and PostgreSQL on AWS.

**Why SQLite locally:** zero setup. A teammate unpacks one file and runs; the snapshot is that file. The code uses
SQLAlchemy, so the same models run on PostgreSQL in Docker Compose and on RDS; SQLite was never meant for production.

**Why Qdrant for vectors (and not pgvector):**

| Need | Qdrant | PostgreSQL + pgvector |
| --- | --- | --- |
| Hybrid dense + BM25 in one query | Native: sparse vectors with server-side IDF, fusion (RRF) in one call | Dense is native; BM25 needs Postgres full-text search (no Hindi dictionary, and `ts_rank` isn't BM25) or an extension such as ParadeDB `pg_search` (not available on RDS) |
| Hindi / Hinglish keywords | Our BM25 tokens are computed in Python, language-agnostic | Built-in text search configs don't cover Hindi |
| Versioning and rollback | One collection per index version; switching is a pointer change | Possible with versioned tables; more custom code |
| Local development | Embedded mode with the same API as the server | Needs a Postgres server with the extension |
| Fewer services on AWS | One extra ECS task + EFS (~$30/month) | One database for everything (simpler operations) |
| Scale | Comfortable well beyond AU's ~50–100k passages | Also fine at this size |

**Decision:** keep **PostgreSQL (relational) + Qdrant (vectors)**. It is built, measured (15 ms searches locally) and
handles Hindi keyword search properly. pgvector is a reasonable later simplification if AU wants one database: the
sparse BM25 vectors could be stored as `sparsevec` with IDF applied at query time. That needs a re-benchmark, and it
isn't needed for the competition.

## 4. Third-party services and data

| Service | Used for | Data sent |
| --- | --- | --- |
| ChatGPT API (today) or Amazon Bedrock; Groq for speech to text | Understanding, answers, judge, speech to text | Masked question, recent turns, retrieved AU passages. Never credentials (masked before sending) |
| AU Bank public website and sitemap | Content source (authorised public URLs only) | Polite HTTP requests with an identifying user agent |
| GitHub | Code, CI, data-snapshot releases | Code and AU public-page snapshots (the repository was public when checked on 30 December 2026) |
| Hugging Face (first run only) | Downloads the ONNX models | None |
