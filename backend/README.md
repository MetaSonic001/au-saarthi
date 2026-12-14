# saarthi (backend)

FastAPI service, crawler/indexer and answer engine for AU Saarthi. See the repository [README](../README.md) and
[docs/EXPLAINER.md](../docs/EXPLAINER.md).

```powershell
uv sync
uv run saarthi serve --port 8000          # API, demo and admin pages
uv run saarthi crawl [--rebuild] [--no-fetch] [--prefix /path] [--url URL]
uv run saarthi import-captures var/captures   # pages saved by a browser when the CDN blocks plain requests
uv run saarthi ask "senior citizen FD rate for 2 years"
uv run saarthi eval [--retrieval-only] [--api URL] [--judge] [--lang hi] [--gap 20]
uv run saarthi judge [--sample 50]
uv run saarthi index [--activate saarthi_vN]
uv run saarthi purge
uv run pytest -q
```

| Package | Role |
| --- | --- |
| `ingest/` | sitemap discovery, fetch, extraction (tables), PDFs + OCR, dedupe, chunking, facts, conflicts, change log |
| `rag/` | router, understand, hybrid retrieval, gate, prompts, verification, ranked pages, pins, engine |
| `api/` | public `/v1` API, admin `/v1/admin` API, auth (key / OIDC), security headers, rate limits |
| `providers/` | LLM (OpenAI-compatible, Bedrock, fake), STT, embeddings, cache |
| `storage/` | SQLAlchemy models (SQLite / Postgres), Qdrant, blob store (local / S3) |
| `evals/` | dataset builder, runner, LLM judge |
| `ops/` | config store, logging, metrics, retention |

All settings are environment variables prefixed `SAARTHI_` (see `.env.example` and `src/saarthi/config.py`).

## GPU or CPU

Embeddings, reranking and OCR run on ONNX Runtime. They use an NVIDIA GPU when the GPU runtime is installed and a
CUDA device is present, and fall back to the CPU otherwise (`SAARTHI_EMBED_DEVICE=auto|cuda|cpu`, default `auto`).
The default install is CPU-only, so the same code runs on any machine and in the AWS containers.

```powershell
# This laptop (NVIDIA GPU): install the GPU runtime once, then keep uv from switching back to the CPU build
uv sync --group gpu --no-group cpu --group browser --extra ocr --extra aws
uv run --no-sync saarthi crawl --no-fetch
uv run --no-sync saarthi serve --port 8000
```
The log line `embedder.ready ... device=cuda` confirms the GPU is used. A machine without a GPU just runs `uv sync`
(or `uv sync --extra ocr` for OCR) and the plain `uv run` commands.

## PDFs, OCR and blogs

* **PDFs** are not in the sitemap: each crawl collects the PDF links of indexed pages and selects customer
  documents by the `pdfs:` policy in `data/site.yaml` (same domain; no `/old/` copies or older dated versions; no
  investor/stock-exchange filings; the English version of documents published in many languages).
* **Reading:** `ingest/pdf.py` reads the text layer (pdfplumber): repeated "bold" glyphs and text outside the page
  are removed, overlaid stamps are separated, tables become labelled rows ("Late Payment Charges | 15% of TAD"),
  headings come from font size. Each passage keeps its page number; citations open the PDF at that page (`#page=N`).
* **OCR** only runs on pages whose text layer fails the quality check (no text, broken glyphs, garbled words,
  stacked layers): `SAARTHI_OCR_BACKEND=auto|rapidocr|vlm|textract|none`. `rapidocr` = PaddleOCR PP-OCRv5 (English
  and Devanagari, Apache-2.0, GPU or CPU, `uv sync --extra ocr`); `vlm` = any OpenAI-compatible vision model;
  `textract` = AWS Textract (English). OCR misreads "₹" as "7" now and then, so OCR'd pages are reported to the
  admin (crawl events `pdf_ocr`, `pdf_needs_ocr`) for a check.
* **Blogs** (`blog-sitemap.xml`) are indexed as explanations: for rates, fees and limits product pages and PDFs
  rank first, answers say when a figure comes from a blog and its date, and a blog that disagrees with a product
  page shows up in the conflict radar for the content team.

## Local search speed
Embedded Qdrant (no server) scores BM25 in pure Python, about 2 s per query at 40k passages. In local mode the
API keeps an in-memory copy of the active index (numpy for dense vectors, a scipy sparse matrix for BM25, fused
with RRF like the server): about 15 ms per query, built once at the first question (~30 s) and after any write.
Deployed environments use the Qdrant server directly.
