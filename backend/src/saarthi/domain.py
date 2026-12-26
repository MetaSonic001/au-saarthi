"""Core data shapes shared across ingestion, retrieval, generation and the API."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Lang(StrEnum):
    EN = "en"
    HI = "hi"  # Devanagari Hindi
    HINGLISH = "hinglish"  # Hindi in Roman script, often mixed with English


class Intent(StrEnum):
    INFORMATION = "information"
    SECURE_CHANNEL = "secure_channel"  # needs login / official channel (block card, balance, fraud)
    HUMAN = "human"  # wants a person / complaint
    OUT_OF_SCOPE = "out_of_scope"
    ATTACK = "attack"  # prompt injection, jailbreak, data exfiltration
    GREETING = "greeting"
    JOURNEY = "journey"  # guided, goal-based flow (deterministic; no model call)


class Block(BaseModel):
    """One structural unit extracted from a page."""

    kind: Literal["heading", "text", "list", "table"]
    text: str
    level: int = 0  # heading level
    page: int = 0  # PDF page number (1-based); 0 for web pages


class Sentence(BaseModel):
    id: str
    text: str
    anchor: str = ""  # verbatim on-page text used to locate/highlight it (table rows: first cell)
    page: int = 0  # PDF page number (1-based) when the source is a PDF


class Chunk(BaseModel):
    id: str
    page_id: str
    url: str
    title: str
    section: str  # heading path, e.g. "AU Fixed Deposits › Senior citizens"
    text: str
    sentences: list[Sentence]
    lang: Lang = Lang.EN
    page_type: str = "product"
    authority: float = 0.0
    last_modified: datetime | None = None
    crawled_at: datetime | None = None
    content_hash: str = ""
    position: int = 0  # order of the chunk on its page

    def embed_text(self) -> str:
        """Context header + body: cheap contextual retrieval."""
        head = f"{self.title}. {self.section}".strip(". ")
        return f"{head}\n{self.text}" if head else self.text


class RetrievedChunk(BaseModel):
    chunk: Chunk
    score: float  # fused / reranked score
    rerank_score: float | None = None


def source_kind(url: str) -> Literal["page", "pdf", "blog"]:
    path = url.split("://", 1)[-1].split("/", 1)[-1].lower().split("?")[0]
    if path.endswith(".pdf"):
        return "pdf"
    if path.startswith("blog"):
        return "blog"
    return "page"


class Citation(BaseModel):
    n: int  # display number 1..k
    sentence_id: str
    url: str
    title: str
    section: str
    quote: str  # exact sentence, used for on-page highlight
    last_crawled: datetime | None = None
    highlight_url: str  # url with #:~:text= fragment + saarthi_hl marker (PDFs: #page=N)
    kind: Literal["page", "pdf", "blog"] = "page"
    pdf_page: int = 0
    published: datetime | None = None  # blogs: when the post was last updated (shown so old numbers are visible as old)
    effective: str | None = None  # "w.e.f." date the cited table or notice gives itself, e.g. "16 December 2026"


class ActionButton(BaseModel):
    id: str
    label: str
    url: str
    kind: Literal["primary", "secondary", "channel"] = "primary"
    description: str = ""
    role: Literal["start", "learn", ""] = ""  # start = opens AU's own application journey; learn = an AU information page
    product: str = ""  # product id the button leads to (for click-through by product)


class Card(BaseModel):
    type: Literal[
        "rate_highlight",
        "fd_calculator",
        "rd_calculator",
        "comparison",
        "checklist",
        "steps",
        "channels",
        "eligibility",
        "sources",
        "journey",
        "journeys",
        "chooser",
        "products",
        "calc_result",
        "table",
        "conditions",  # conditions that change the answer, each cited
    ]
    title: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class Suggestion(BaseModel):
    text: str
    citation_n: int | None = None
    action: ActionButton | None = None


class PageHit(BaseModel):
    """One page that is about the question, in ranked order. Lets the user pick another page if ours is wrong."""

    rank: int
    url: str
    title: str
    section: str = ""
    snippet: str = ""
    sentence_id: str = ""
    highlight_url: str
    score: float = 0.0
    cited: bool = False
    pinned: bool = False  # ranked up by an admin-approved fix
    kind: Literal["page", "pdf", "blog"] = "page"
    pdf_page: int = 0


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    NOT_FOUND = "not_found"  # "I couldn't find this reliably"
    REDIRECTED = "redirected"  # secure channel / human
    REFUSED = "refused"  # attack / out of scope
    SEARCH_ONLY = "search_only"  # kill switch or degraded mode


class Answer(BaseModel):
    status: AnswerStatus
    intent: Intent
    lang: Lang
    text: str  # answer text with [n] markers
    simple: str | None = None  # "explain simply" line
    citations: list[Citation] = Field(default_factory=list)
    cards: list[Card] = Field(default_factory=list)
    actions: list[ActionButton] = Field(default_factory=list)
    suggestion: Suggestion | None = None
    followups: list[str] = Field(default_factory=list)
    # guided journeys offered as a next step: {id, title, known: the steps the customer has already answered}
    journeys: list[dict[str, Any]] = Field(default_factory=list)
    offer: dict[str, Any] | None = Field(default=None, exclude=True)  # internal: the next step the agent chose ({} = none fits)
    notices: list[str] = Field(default_factory=list)  # e.g. masked-credential warning
    question_masked: str | None = None  # set only when something was hidden here: the question as it was kept
    search_results: list[dict[str, str]] = Field(default_factory=list)
    pages: list[PageHit] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    interaction_id: str = ""
    verified: bool = False
    timings_ms: dict[str, float] = Field(default_factory=dict)
    cost_usd: float = Field(default=0.0, exclude=True)  # internal: logged, never sent to the browser
    search_query: str | None = Field(default=None, exclude=True)  # internal: logged, never sent to the browser
