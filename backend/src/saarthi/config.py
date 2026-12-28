"""Runtime configuration. Every external dependency is chosen here, so code never hard-wires a vendor."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SAARTHI_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "staging", "prod"] = "dev"
    data_dir: Path = Path("./var")

    # ---- LLM (Groq for development, OpenAI, any OpenAI-compatible endpoint such as vLLM, or Amazon Bedrock) ----
    # auto: the provider follows the key you give (see providers/presets.py). Set a provider's own key
    # (SAARTHI_GROQ_API_KEY, SAARTHI_OPENAI_API_KEY), or
    # SAARTHI_LLM_API_KEY (+ SAARTHI_LLM_BASE_URL), or no key with AWS credentials for Bedrock. Its URL, models and
    # reasoning setting are filled in; any SAARTHI_LLM_* value you set yourself wins.
    llm_provider: Literal["auto", "openai_compat", "bedrock", "fake"] = "auto"
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    llm_vendor: str = ""  # resolved at start-up: groq | openai | bedrock | custom | fake | none
    # Extra keys for the same endpoint, comma-separated. Requests rotate across all keys, and a key that hits its
    # rate limit rests until its reset time while the others carry on (spreads free-tier per-key limits).
    llm_api_keys: SecretStr | None = None
    llm_model_answer: str = "openai/gpt-oss-120b"
    llm_model_fast: str = "openai/gpt-oss-20b"
    llm_reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = "low"
    # Offline judge: a different model family from the answer model (no self-grading). Empty → llm_model_fast.
    llm_model_judge: str | None = "qwen/qwen3.8-27b"
    llm_model_guard: str | None = "meta-llama/llama-prompt-guard-2-86m"
    llm_timeout_s: float = 20.0
    llm_max_concurrency: int = 16
    bedrock_region: str = "ap-south-1"
    # USD per 1M tokens: (input, output) or (input, output, cached input). Used for the spend cap and cost per question.
    # OpenAI's from its published price list, standard tier: https://developers.openai.com/api/docs/pricing
    llm_prices: dict[str, tuple[float, float] | tuple[float, float, float]] = Field(
        default_factory=lambda: {
            "openai/gpt-oss-120b": (0.10, 0.50),
            "openai/gpt-oss-20b": (0.075, 0.30),
            "llama-3.1-8b-instant": (0.05, 0.08),
            "gpt-luna": (0.10, 0.80),
            "gpt-6-luna": (0.10, 0.50, 0.01),
            "gpt-5.6-luna": (0.20, 1.20, 0.02),
            "gpt-5.4-mini": (0.75, 4.50, 0.075),
        }
    )

    # ---- Speech to text ----
    stt_provider: Literal["openai_compat", "disabled"] = "openai_compat"
    stt_base_url: str | None = None  # defaults to llm_base_url
    stt_api_key: SecretStr | None = None  # defaults to llm_api_key
    stt_model: str = "whisper-large-v3-turbo"
    stt_max_bytes: int = 4_000_000

    # ---- Retrieval models ----
    embedder: Literal["fastembed", "hashing"] = "fastembed"
    dense_model: str = "intfloat/multilingual-e5-large"
    sparse_model: str = "Qdrant/bm25"
    # fast: stored e5 vectors + lexical coverage (~1 ms, CPU-friendly default).
    # cross_encoder: bge-reranker-v2-m3 (most accurate; ~3-7 s on 2 vCPU, use with more CPU or a GPU endpoint).
    # lexical: token overlap only (tests).
    reranker: Literal["fast", "cross_encoder", "lexical", "fastembed", "none"] = "fast"
    rerank_model: str = "BAAI/bge-reranker-v2-m3-int8"
    model_cache_dir: Path | None = None
    # Where to run the local models: auto = CUDA GPU if the GPU runtime (onnxruntime-gpu) and a GPU are present, else CPU.
    embed_device: Literal["auto", "cuda", "cpu"] = "auto"
    embed_batch: int = 32
    model_threads: int = 0  # CPU threads per local model call; 0 = two, with as many calls at once as the cores allow
    pii_model: bool = True  # load the name and address finder when its files are there (`saarthi models`)
    pii_model_dir: Path | None = None  # None → data_dir/models/pii
    max_asking: int = 48  # questions worked on at once by one server; past this a customer is asked to retry in a moment
    retrieve_k: int = 40
    rerank_k: int = 24
    context_k: int = 6
    max_chunks_per_page: int = 3
    min_rerank_score: float = -4.0  # cross-encoder gate: best chunk below this → "not found" without calling the LLM
    min_fast_score: float = 1.0  # calibrated on 35 live AU pages: answerable >= 1.21, off-site <= 0.85 (scripts/calibrate_gate.py)
    min_hybrid_score: float = 0.0

    # ---- Storage ----
    database_url: str = "sqlite+aiosqlite:///./var/saarthi.db"
    # On AWS the URL is assembled from parts so the RDS-managed (rotated) password never sits in a URL env var.
    db_host: str | None = None
    db_port: int = 5432
    db_name: str = "saarthi"
    db_user: str | None = None
    db_password: SecretStr | None = None
    db_ssl: str = "require"
    qdrant_url: str | None = None  # None → embedded Qdrant in data_dir/qdrant
    qdrant_api_key: SecretStr | None = None
    redis_url: str | None = None  # None → in-process cache
    blob_store: Literal["local", "s3"] = "local"
    s3_bucket: str | None = None

    # ---- Crawl ----
    site_config: Path = DATA_DIR / "site.yaml"
    # Polite by default: AU's CDN rate-limits after a handful of quick requests, so one request at a time, a few
    # seconds apart, rate and charges pages first. After repeated blocks the run stops fetching (no hammering).
    crawl_concurrency: int = 1
    crawl_delay_s: float = 3.0
    crawl_timeout_s: float = 30.0
    crawl_block_limit: int = 3  # consecutive blocked responses before the run stops fetching and uses saved copies
    # Identify the indexer honestly. The contact is the operator's own (set SAARTHI_CRAWL_CONTACT); never the bank's.
    crawl_contact: str = ""
    crawl_user_agent: str = "AU-Saarthi-Indexer/1.0 (pilot site assistant)"
    crawl_max_pages: int = 5000
    # Updates run beside customers (ingest/job.py). They wait while a question is being answered or the machine is
    # busy, and end at these limits; the rest is picked up by the next update.
    crawl_max_cpu_pct: float = 75.0
    crawl_max_memory_pct: float = 90.0
    crawl_max_lag_ms: float = 250.0
    crawl_max_wait_minutes: int = 20
    crawl_max_minutes: int = 120
    crawl_max_update_pages: int = 600
    crawl_embed_batch: int = 4
    crawl_rest_ratio: float = 1.0  # rest as long as each embedding batch took
    # Rebuild the whole index inside the API process: only for a machine no customer is using.
    crawl_full_in_api: bool = False
    # Let the console's Tests page run the tests here: only on a test machine (they use CPU and the model key).
    test_runs: bool = False
    # ---- PDFs ----
    pdf_enabled: bool = True
    pdf_max_mb: float = 60.0
    pdf_max_pages: int = 60  # longer documents are usually annual reports / filings, not customer documents
    # OCR for PDF pages whose text layer is missing or unreadable: auto = rapidocr if installed, else none.
    ocr_backend: Literal["auto", "rapidocr", "vlm", "textract", "none"] = "auto"
    ocr_vlm_model: str = "gpt-luna-vision"
    ocr_vlm_base_url: str | None = None  # defaults to llm_base_url
    ocr_vlm_api_key: SecretStr | None = None  # defaults to llm_api_key
    ocr_max_pages_per_run: int = 300  # cost / time guard
    aws_region: str = "ap-south-1"
    crawl_schedule_cron: str = "30 20 * * *"  # 02:00 IST daily

    # ---- API & security ----
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://localhost:8000"])
    # Browser-extension pages (the AU Saarthi extension relays the widget's calls from its worker). Public API only:
    # admin routes still need the admin key. Set to "" to refuse extensions.
    allowed_origin_regex: str = r"^chrome-extension://[a-p]{32}$"
    admin_api_key: SecretStr | None = None  # local; prod uses OIDC
    admin_oidc_issuer: str | None = None
    admin_oidc_audience: str | None = None
    # Proof-of-concept sign-in for the admin console: one account, password stored only as a scrypt hash
    # (`saarthi admin-password` makes one). Production replaces it with the bank's SSO (the OIDC settings above).
    admin_username: str = "au-admin"
    admin_password_hash: SecretStr | None = None
    admin_session_hours: int = 8
    # Questions (chat, voice, journeys) per chat session per minute; per address per minute and per day. The address
    # limits are wider because offices and mobile carriers put many people behind one address.
    rate_limit_per_minute: int = 10
    rate_limit_ip_per_minute: int = 40
    rate_limit_ip_per_day: int = 600
    # Model spend guard: once the day's estimated LLM cost (India day) reaches this, answers switch to search-only
    # (sources and quotes, no model) until midnight IST. 0 turns the cap off.
    llm_daily_budget_usd: float = 3.0
    # Origin lock: when set, every request must carry `x-origin-verify: <secret>` (CloudFront adds it as a custom
    # origin header), so nobody can reach the server directly and skip CloudFront. Local calls on the box are exempt.
    origin_secret: SecretStr | None = None
    # Admin console spend view: AWS month-to-date cost from Cost Explorer (needs ce:GetCostAndUsage; $0.01 a call,
    # cached 6 h). Optional tag filter, e.g. Project=au-saarthi.
    aws_cost_explorer: bool = False
    aws_cost_tag_key: str = ""
    aws_cost_tag_value: str = ""
    max_question_chars: int = 1000
    session_ttl_s: int = 14400  # a chat is remembered for four hours after its last message
    answer_cache_ttl_s: int = 6 * 3600
    log_retention_days: int = 30
    request_timeout_s: float = 45.0
    # One question's share of the model, whichever stages it goes through (ops/calls.py). A call past either limit is
    # not made: the answer comes from what is already found and checked.
    ask_max_calls: int = 7
    ask_deadline_s: float = 20.0
    trace_detail_days: int = 3  # prompts and passages of a console test session; timings are kept with the log

    # ---- Feature flags (runtime values live in the versioned config; these are boot defaults) ----
    kill_switch: bool = False
    capture_token: SecretStr | None = None  # narrow token: may only upload browser captures (local corpus building)
    # ---- Data snapshots (share the corpus with teammates; see `saarthi snapshot`) ----
    snapshot_auto_export: bool = True  # after a crawl that changed the index (embedded Qdrant only)
    snapshot_auto_full: bool = False  # include raw captures in the automatic export (~1.6 GB more)
    snapshot_auto_publish: bool = False  # also upload it as a GitHub release (needs `gh auth login`)
    snapshot_keep: int = 2  # local snapshots kept in data_dir/snapshots
    scheduler_enabled: bool = False  # in-process nightly crawl (dev); AWS uses EventBridge → ECS task
    expose_metrics: bool = True
    trusted_proxies: int = 1  # number of proxies (ALB/CloudFront) in front, for client IP

    @model_validator(mode="after")
    def _llm_from_key(self) -> Settings:
        from saarthi.providers.presets import resolve

        resolve(self)
        return self

    @model_validator(mode="after")
    def _db_from_parts(self) -> Settings:
        if self.db_host and self.db_user and self.db_password:
            pw = quote(self.db_password.get_secret_value(), safe="")
            self.database_url = f"postgresql+asyncpg://{quote(self.db_user, safe='')}:{pw}@{self.db_host}:{self.db_port}/{self.db_name}?ssl={self.db_ssl}"
        return self

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def qdrant_path(self) -> Path:
        return self.data_dir / "qdrant"


@lru_cache
def get_settings() -> Settings:
    return Settings()
