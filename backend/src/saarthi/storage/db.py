"""Relational store: pages, crawl runs, facts, conflicts, config versions, audit, masked interactions.

SQLite locally, PostgreSQL (RDS) in AWS — same models via SQLAlchemy 2 async.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class Page(Base):
    __tablename__ = "pages"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    url: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    final_url: Mapped[str | None] = mapped_column(String(1024))
    canonical_url: Mapped[str | None] = mapped_column(String(1024))
    duplicate_of: Mapped[str | None] = mapped_column(String(1024))
    near_duplicate_of: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    http_status: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(512), default="")
    page_type: Mapped[str] = mapped_column(String(32), default="product")
    sitemap_lastmod: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    etag: Mapped[str | None] = mapped_column(String(256))
    last_modified_header: Mapped[str | None] = mapped_column(String(128))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_crawled: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_changed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    raw_key: Mapped[str | None] = mapped_column(String(512))


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(512), default="all")
    status: Mapped[str] = mapped_column(String(32), default="running")
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    errors: Mapped[list[Any]] = mapped_column(JSON, default=list)


class CrawlEvent(Base):
    __tablename__ = "crawl_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    url: Mapped[str] = mapped_column(String(1024))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactRow(Base):
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(512), index=True)
    attribute: Mapped[str] = mapped_column(String(64))
    value: Mapped[str] = mapped_column(String(128))
    number: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16))
    url: Mapped[str] = mapped_column(String(1024), index=True)
    sentence_id: Mapped[str] = mapped_column(String(64))
    sentence: Mapped[str] = mapped_column(Text)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConflictRow(Base):
    __tablename__ = "conflicts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    key: Mapped[str] = mapped_column(String(512))
    values: Mapped[list[Any]] = mapped_column(JSON)
    severity: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="open")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StaleItem(Base):
    __tablename__ = "stale_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(1024), index=True)
    sentence_id: Mapped[str | None] = mapped_column(String(64))
    sentence: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConfigVersion(Base):
    __tablename__ = "config_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    author: Mapped[str] = mapped_column(String(128))
    note: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Interaction(Base):
    """Masked record of one question/answer. Retained for `log_retention_days` only."""

    __tablename__ = "interactions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_hash: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    lang: Mapped[str] = mapped_column(String(16))
    intent: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), index=True)
    question_masked: Mapped[str] = mapped_column(Text)
    answer_text: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list[Any]] = mapped_column(JSON, default=list)
    actions: Mapped[list[Any]] = mapped_column(JSON, default=list)
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    latency_ms: Mapped[float] = mapped_column(Float, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0)
    tokens: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    page_url: Mapped[str | None] = mapped_column(String(1024))
    feedback: Mapped[int | None] = mapped_column(Integer)  # +1 / -1
    feedback_note: Mapped[str | None] = mapped_column(Text)
    search_query: Mapped[str | None] = mapped_column(Text)  # rewritten query (masked input → no PII)
    pages: Mapped[list[Any] | None] = mapped_column(JSON)  # ranked page list shown to the user
    evidence: Mapped[list[Any] | None] = mapped_column(JSON)  # cited quotes, for the offline judge
    judged: Mapped[float | None] = mapped_column(Float)  # offline judge score, once judged
    # What produced this answer (RBI RAAI audit trail): config version, prompt revision, index, content revision, models.
    versions: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class RequestTrace(Base):
    """How one question was answered: its steps, model calls and times (no text). `detail` holds prompts and passages,
    only for a test session started in the console, and only for `trace_detail_days`."""

    __tablename__ = "request_traces"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # the interaction's id
    request_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    test: Mapped[str] = mapped_column(String(16), default="", index=True)  # the test session it was asked in
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    status: Mapped[str] = mapped_column(String(32))
    total_ms: Mapped[float] = mapped_column(Float, default=0)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    detail: Mapped[list[Any] | None] = mapped_column(JSON)
    score: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # the judge's marks, once scored


class PageFeedback(Base):
    """A "wrong page" signal: from a user picking another page, or from the offline judge.

    Nothing here changes ranking by itself. An admin approves it, which creates a RankingPin.
    """

    __tablename__ = "page_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    source: Mapped[str] = mapped_column(String(16), default="user")  # user | judge
    interaction_id: Mapped[str] = mapped_column(String(40), index=True)
    question_masked: Mapped[str] = mapped_column(Text, default="")
    search_query: Mapped[str] = mapped_column(Text, default="")
    lang: Mapped[str] = mapped_column(String(16), default="en")
    shown_url: Mapped[str | None] = mapped_column(String(1024))  # what Saarthi ranked first / cited
    chosen_url: Mapped[str | None] = mapped_column(String(1024))  # None = "none of these pages"
    chosen_rank: Mapped[int | None] = mapped_column(Integer)
    score: Mapped[float | None] = mapped_column(Float)  # judge score 0..1
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | approved | rejected
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RankingPin(Base):
    """Admin-approved fix: for questions matching `terms`, rank `url` higher. Logged, reversible."""

    __tablename__ = "ranking_pins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(128))
    query: Mapped[str] = mapped_column(Text)
    terms: Mapped[list[Any]] = mapped_column(JSON, default=list)
    url: Mapped[str] = mapped_column(String(1024))
    boost: Mapped[float] = mapped_column(Float, default=1.5)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    feedback_id: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")


class NudgeLog(Base):
    """Every button and suggestion shown, for interface (dark-pattern) audits."""

    __tablename__ = "nudge_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    interaction_id: Mapped[str] = mapped_column(String(40), index=True)
    action_id: Mapped[str] = mapped_column(String(64))
    slot: Mapped[str] = mapped_column(String(16))  # primary / suggestion / channel
    trigger: Mapped[str] = mapped_column(String(128), default="")
    lang: Mapped[str] = mapped_column(String(16))
    shown_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    clicked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(32))  # clicked / dismissed / not_now


class IndexVersion(Base):
    __tablename__ = "index_versions"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")


class Database:
    def __init__(self, url: str) -> None:
        kwargs: dict[str, Any] = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs = {"connect_args": {"timeout": 30}}
        else:
            kwargs.update(pool_size=10, max_overflow=20, pool_recycle=1800)
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def create_all(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_add_missing_columns)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessions() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    async def audit(self, actor: str, action: str, **detail: Any) -> None:
        async with self.session() as s:
            s.add(AuditLog(actor=actor, action=action, detail=detail))

    async def count(self, model: type[Base], *where: Any) -> int:
        async with self.session() as s:
            return int((await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one())

    async def close(self) -> None:
        await self.engine.dispose()


def _add_missing_columns(conn: Any) -> None:
    """Additive schema upgrade: new nullable columns on existing tables (no destructive migrations at runtime)."""
    from sqlalchemy import inspect, text

    insp = inspect(conn)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have or not col.nullable:
                continue
            ddl = col.type.compile(dialect=conn.dialect)
            conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}'))
