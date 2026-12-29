# AU Saarthi API + nightly indexer (same image; the command differs).
# CPU only, ARM64 (Graviton) or x86_64. Models are baked in so tasks start without internet egress to model hubs.
#   docker build -t au-saarthi .
#   docker run -p 8000:8000 --env-file backend/.env au-saarthi            # API
#   docker run --env-file backend/.env au-saarthi saarthi crawl           # nightly job

# ---------- widget (web component, loader, admin console) ----------
FROM node:22-alpine AS widget
WORKDIR /w
COPY widget/package.json widget/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY widget/ ./
RUN npm run build

# ---------- python dependencies ----------
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
# The venv lives at its runtime path (/app/.venv): console scripts hard-code their interpreter path.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --frozen --no-dev --extra aws --no-install-project
# Pre-download the ONNX models (multilingual-e5-large, BM25, the name and address finder; the optional cross-encoder is fetched only if enabled).
# Before our own code is copied, so a code change does not download, push or pull these 2.5 GB again.
COPY backend/src/saarthi/privacy/model.py /tmp/fetch_pii/pii_model.py
ENV SAARTHI_MODEL_CACHE_DIR=/models
RUN /app/.venv/bin/python -c "\
from fastembed import TextEmbedding, SparseTextEmbedding; \
TextEmbedding('intfloat/multilingual-e5-large', cache_dir='/models'); \
SparseTextEmbedding('Qdrant/bm25', cache_dir='/models'); \
import sys; sys.path.insert(0, '/tmp/fetch_pii'); \
from pathlib import Path; from pii_model import fetch; fetch(Path('/models/pii'))"
COPY backend/src ./src
RUN uv sync --frozen --no-dev --extra aws --no-editable

# ---------- runtime ----------
FROM python:3.12-slim-bookworm
RUN groupadd --system --gid 10001 saarthi && useradd --system --uid 10001 --gid saarthi --home /app saarthi \
 && apt-get update && apt-get install -y --no-install-recommends ca-certificates tini && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build --chown=saarthi:saarthi /models /models
COPY --from=build --chown=saarthi:saarthi /app/.venv /app/.venv
COPY --from=widget --chown=saarthi:saarthi /w/dist /app/widget
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SAARTHI_ENV=prod \
    SAARTHI_MODEL_CACHE_DIR=/models \
    SAARTHI_PII_MODEL_DIR=/models/pii \
    SAARTHI_WIDGET_DIR=/app/widget \
    SAARTHI_DATA_DIR=/data \
    SAARTHI_DATABASE_URL=sqlite+aiosqlite:////data/saarthi.db \
    HF_HUB_OFFLINE=1
RUN mkdir -p /data && chown saarthi:saarthi /data
USER saarthi
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4).status==200 else 1)"
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["saarthi", "serve", "--host", "0.0.0.0", "--port", "8000"]
