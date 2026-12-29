"""Evidence ledger unifying retrieved source sentences ([S#]) and deterministic tool outputs ([T#])."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from saarthi.calculators.schemas import CalcResult
from saarthi.domain import Card, Chunk, Citation, Sentence, source_kind
from saarthi.rag.links import highlight_url
from saarthi.rag.verify import number_values


@dataclass
class ToolEvidence:
    """One executed tool call recorded under a [T#] citation id."""

    tid: str  # e.g. "T1"
    tool: str
    args: dict[str, Any]
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    calc_result: CalcResult | None = None
    verified_numbers: set[float] = field(default_factory=set)
    source_ids: list[str] = field(default_factory=list)
    card: Card | None = None
    deduped: bool = False
    error: str | None = None


class EvidenceLedger:
    """Tracks every [S#] sentence and [T#] tool output seen during one agent turn."""

    def __init__(
        self,
        *,
        sources: list[dict[str, Any]] | None = None,
        sid_map: dict[str, dict[str, Any]] | None = None,
        neighbours: dict[str, list[str]] | None = None,
    ) -> None:
        self.sid_map: dict[str, dict[str, Any]] = dict(sid_map or {})
        self.neighbours: dict[str, list[str]] = dict(neighbours or {})
        self.sources: list[dict[str, Any]] = list(sources or [])
        self._s_by_sentence_id: dict[str, str] = {
            v["sentence"].id: sid for sid, v in self.sid_map.items() if "sentence" in v and getattr(v["sentence"], "id", None)
        }
        self._next_s = len(self.sid_map)
        self._next_t = 0
        self.tools: dict[str, ToolEvidence] = {}
        self.tool_order: list[str] = []

    def add_source(self, sentence: Sentence, chunk: Chunk, *, effective: str | None = None) -> str:
        """Register a source sentence (idempotent by sentence.id) and return its [S#] id."""
        if sentence.id in self._s_by_sentence_id:
            sid = self._s_by_sentence_id[sentence.id]
            if effective and not self.sid_map[sid].get("effective"):
                self.sid_map[sid]["effective"] = effective
            return sid
        self._next_s += 1
        sid = f"S{self._next_s}"
        self._s_by_sentence_id[sentence.id] = sid
        self.sid_map[sid] = {
            "text": sentence.text,
            "sentence": sentence,
            "chunk": chunk,
            "effective": effective,
        }
        self.neighbours.setdefault(sid, [])
        return sid

    def add_tool(
        self,
        tool: str,
        args: dict[str, Any],
        summary: str,
        *,
        data: dict[str, Any] | None = None,
        calc_result: CalcResult | None = None,
        verified_numbers: set[float] | None = None,
        source_ids: list[str] | None = None,
        card: Card | None = None,
        deduped: bool = False,
        error: str | None = None,
    ) -> ToolEvidence:
        """Register a tool invocation output and return its ToolEvidence with [T#] id."""
        self._next_t += 1
        tid = f"T{self._next_t}"
        ev = ToolEvidence(
            tid=tid,
            tool=tool,
            args=dict(args),
            summary=summary,
            data=dict(data or {}),
            calc_result=calc_result,
            verified_numbers=set(verified_numbers or ()),
            source_ids=list(dict.fromkeys(source_ids or [])),
            card=card,
            deduped=deduped,
            error=error,
        )
        self.tools[tid] = ev
        self.tool_order.append(tid)
        return ev

    def tool_numbers_map(self) -> dict[str, set[float]]:
        """Map each [T#] id to the exact numbers that citation authorizes."""
        out = {}
        for tid, ev in self.tools.items():
            if not ev.error:
                # its results, the inputs it accepted, and the figures in the one-line summary it returned (dates, range)
                given = {float(v) for v in ev.args.values() if isinstance(v, (int, float)) and not isinstance(v, bool)}
                out[tid] = ev.verified_numbers | given | set().union(*number_values(ev.summary))
        return out

    def sources_text_map(self) -> dict[str, str]:
        return {sid: str(v["text"]) for sid, v in self.sid_map.items()}

    def context_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for sid, v in self.sid_map.items():
            c: Chunk = v["chunk"]
            out[sid] = f"{c.title} {c.section} {unquote(c.url)}"
        return out

    def cards(self) -> list[Card]:
        """All verified cards emitted by tool calls in execution order (drops helper `expression` cards if a primary card exists)."""
        made = [card for tid in self.tool_order if not self.tools[tid].error and (card := self.tools[tid].card) is not None]
        all_cards: list[Card] = [c for i, c in enumerate(made) if not any(c.title == x.title and c.data == x.data for x in made[:i])]
        has_primary = any(c.type == "calc_result" and c.data.get("calculator") != "expression" for c in all_cards)
        if has_primary:
            return [c for c in all_cards if not (c.type == "calc_result" and c.data.get("calculator") == "expression")]
        return all_cards

    def build_citations(self, cited_sids: list[str]) -> tuple[list[Citation], dict[str, int]]:
        """Build ordered Citation objects for `[S#]` ids (including any rate citations backing cited tools)."""
        order: dict[str, int] = {}
        for sid in cited_sids:
            if sid in self.sid_map and sid not in order:
                order[sid] = len(order) + 1
        citations: list[Citation] = []
        for sid, n in order.items():
            v = self.sid_map[sid]
            s: Sentence = v["sentence"]
            c: Chunk = v["chunk"]
            citations.append(
                Citation(
                    n=n,
                    sentence_id=s.id,
                    url=c.url,
                    title=c.title,
                    section=c.section,
                    quote=s.text,
                    last_crawled=c.crawled_at,
                    highlight_url=highlight_url(c.url, s.anchor or s.text, s.id, s.page),
                    kind=source_kind(c.url),
                    pdf_page=s.page,
                    published=c.last_modified if source_kind(c.url) == "blog" else None,
                    effective=v.get("effective"),
                )
            )
        return citations, order
