"""Evidence layer: complete source tables rebuilt from the index, so an answer is never written from a few stray rows.

The extractor stores every HTML table row as one sentence, "Column: value | Column: value", and the chunker splits
long tables across chunks. Retrieval then returns whichever chunks rank highest (often the page's promotional intro,
"up to 7% p.a."), at most `max_chunks_per_page` per page, so a table of eight slabs can reach the model as two rows or
none. This module puts the table back together:

* `discover_tables(chunks)` finds every table on a page from its rows alone: consecutive row sentences in one section
  that share the same column labels. Nothing about any particular table (heading, product, columns) is in the code.
* Each table keeps its section path, column labels, rows (each row is still its own citable sentence), the "w.e.f." /
  "effective from" date stated in its section, and the section's other short sentences as notes (footnotes such as
  "*flat rate shall be applicable…", methodology such as "calculated on a daily basis & paid monthly").
* A column whose cells are long running text (the same methodology paragraph repeated on every row) is moved out of
  the grid into the notes, once, so the table stays readable.
* `select_tables(...)` picks the tables that matter for the question: tables the retriever already touched, then
  tables on the retrieved pages whose heading and columns share terms with the question. The answer model receives
  them whole (TABLES in the prompt), and table blocks in the answer are rendered from this data, never from numbers
  the model typed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import structlog

from saarthi.domain import Chunk, RetrievedChunk, Sentence
from saarthi.lang import content_terms
from saarthi.rag.rate_tables import effective_date

log = structlog.get_logger(__name__)

_ROW = re.compile(r"^[^|]{1,160}:\s*[^|]*(\s\|\s[^|]{1,160}:\s*[^|]*)+$")
_LONG = 90  # characters: a cell this long is prose, not a table value
_NOTE_MAX = 400
_JUNK_NOTE = re.compile(r"^(please note:?|note:?|\d+\.|open account|apply now|know more|click here.*)$", re.I)


@dataclass
class Row:
    sentence: Sentence
    chunk: Chunk
    cells: list[str]  # values in column order ("" when the row lacks that column)


@dataclass
class SourceTable:
    """One table on one page, as published."""

    url: str
    title: str
    section: str
    columns: list[str]
    rows: list[Row]
    effective: str | None = None
    effective_ref: tuple[Sentence, Chunk] | None = None
    notes: list[tuple[Sentence, Chunk]] = field(default_factory=list)
    id: str = ""  # T1, T2 … within one answer

    @property
    def heading(self) -> str:
        return re.sub(r"^\s*[\w.]{1,4}[.)]\s+|\*+", "", self.section.split("›")[-1]).strip() or self.title

    def column(self, pattern: str) -> int | None:
        """Index of the first column whose label matches `pattern` (case-insensitive)."""
        rx = re.compile(pattern, re.I)
        return next((i for i, c in enumerate(self.columns) if rx.search(c)), None)

    def text_for_terms(self) -> str:
        return f"{self.title} {self.section} {' '.join(self.columns)} {' '.join(r.cells[0] for r in self.rows[:40] if r.cells)}"


def _cells(text: str) -> list[tuple[str, str]]:
    out = []
    for part in text.split(" | "):
        if ":" not in part:
            return []
        lab, val = part.split(":", 1)
        out.append((lab.strip().strip("*").strip(), val.strip()))
    return out


def is_row(text: str) -> bool:
    return bool(_ROW.match(text.strip()))


def discover_tables(chunks: list[Chunk]) -> list[SourceTable]:
    """Every table on a page (≥ 2 rows sharing column labels), with its effective date and notes."""
    by_section: dict[str, list[tuple[Sentence, Chunk]]] = {}
    for c in sorted(chunks, key=lambda c: c.position):
        by_section.setdefault(c.section or c.title, []).extend((s, c) for s in c.sentences)
    tables: list[SourceTable] = []
    for section, sents in by_section.items():
        groups: list[dict[str, Any]] = []
        eff: tuple[str, Sentence, Chunk] | None = None
        prose: list[tuple[Sentence, Chunk]] = []
        for s, c in sents:
            if eff is None and (d := effective_date(s.text)):
                eff = (d, s, c)
                continue
            cells = _cells(s.text) if is_row(s.text) else []
            if len(cells) < 2:
                prose.append((s, c))
                continue
            labels = tuple(lab for lab, _ in cells)
            # Rows of one table share their first column label; later columns may be missing on some rows.
            g = next((g for g in groups if g["labels"][0] == labels[0]), None)
            if g is None:
                g = {"labels": list(labels), "rows": []}
                groups.append(g)
            for lab in labels:
                if lab not in g["labels"]:
                    g["labels"].append(lab)
            g["rows"].append((s, c, dict(cells)))
        if not groups:
            continue
        notes = [(s, c) for s, c in prose if 12 <= len(s.text) <= _NOTE_MAX and not _JUNK_NOTE.match(s.text.strip()) and not effective_date(s.text)]
        for g in groups:
            if len(g["rows"]) < 2:
                continue
            col_labels: list[str] = g["labels"]
            rows = [Row(s, c, [vals.get(lab, "") for lab in col_labels]) for s, c, vals in g["rows"]]

            # Long prose columns (methodology repeated on every row) leave the grid and become notes, once each.
            def is_prose_col(i: int, col_rows: list[Row] = rows) -> bool:
                vals = [r.cells[i] for r in col_rows if r.cells[i]]
                # long running text, or one sentence repeated on every row (a methodology column)
                return bool(vals) and (all(len(v) > _LONG for v in vals) or (len(set(vals)) == 1 and len(vals) == len(col_rows) and len(vals[0]) > 40))

            keep = [i for i, _ in enumerate(col_labels) if i == 0 or not is_prose_col(i)]
            moved: list[str] = []
            for i in range(len(col_labels)):
                if i in keep:
                    continue
                for r in rows:
                    v = r.cells[i]
                    if v and v not in moved:
                        moved.append(v)
            t = SourceTable(
                url=sents[0][1].url,
                title=sents[0][1].title,
                section=section,
                columns=[col_labels[i] for i in keep],
                rows=[Row(r.sentence, r.chunk, [r.cells[i] for i in keep]) for r in rows],
                effective=eff[0] if eff else None,
                effective_ref=(eff[1], eff[2]) if eff else None,
                notes=list(notes),
            )
            # The moved prose is cited through the first row that carries it (the row sentence holds the full text).
            t.moved_text = moved  # type: ignore[attr-defined]
            tables.append(t)
    return tables


# Words every rate question and every rate table share; they say nothing about which product a table is for.
_GENERIC = content_terms(
    "what which current latest rate rates interest interests return returns p.a. per annum annum percent au bank "
    "small finance month months year years day days tenure tenures different all show tell me get earn give"
)


def subject_match(question: str, table: SourceTable) -> bool:
    """Does the table's own title, section or header name what the question is about? "MCLR rates for 1 month"
    shares "rate" and "month" with an RD table, but its subject, MCLR, is nowhere in that table."""
    subject = {t for t in content_terms(question) if not re.fullmatch(r"[\d.%]+", t)} - _GENERIC
    if not subject:
        return True
    head = content_terms(f"{table.title} {table.section} {' '.join(table.columns)}")
    return bool(subject & head)


def _overlap(terms: set[str], text: str) -> float:
    if not terms:
        return 0.0
    return len(terms & content_terms(text)) / len(terms)


_SPECIAL = re.compile(
    r"non[- ]?callable|\bbulk\b|>=|≥|\bgreen\b|\bfcnr\b|\brfc\b|\b1\s*crore\b|crore 1 thousand"
    r"|greater\s+than\s+or\s+equal\s+to|crores?\s*(?:and|&)\s+above",
    re.I,
)
# A special-variant table is wanted only when the customer names the variant or a crore amount. (The ask side cannot use
# `_SPECIAL`: the regular table heading itself says "for amounts less than INR 3 Crore".)
_SPECIAL_ASK = re.compile(r"non[- ]?callable|\bbulk\b|>=|≥|\bgreen\b|\bfcnr\b|\brfc\b|crores?\b", re.I)


async def select_tables(
    reader: Any,
    chunks: list[RetrievedChunk],
    question: str,
    search_query: str,
    *,
    max_pages: int = 3,
    max_tables: int = 3,
    max_rows: int = 40,
    max_cells: int = 160,
) -> list[SourceTable]:
    """The tables an answer to this question may need, most relevant first.

    A table qualifies when the retriever returned one of its rows, or when it sits on one of the top retrieved pages
    and its heading/columns/first cells share terms with the question. Special-variant tables (non-callable, bulk,
    ≥ ₹1 crore) are left out unless the question names the variant or a crore amount.
    """
    terms = content_terms(f"{question} {search_query}")
    pages: list[str] = []
    touched: set[str] = set()
    for rc in chunks:
        if rc.chunk.url not in pages:
            pages.append(rc.chunk.url)
        for s in rc.chunk.sentences:
            if is_row(s.text):
                touched.add(s.id)
    scored: list[tuple[float, int, SourceTable]] = []
    for pi, url in enumerate(pages[:max_pages]):
        try:
            page_chunks = await reader.chunks(url)
        except Exception as exc:
            log.warning("evidence.chunks_failed", url=url, error=repr(exc))
            continue
        for t in discover_tables(page_chunks):
            hit = any(r.sentence.id in touched for r in t.rows)
            ov = _overlap(terms, t.text_for_terms())
            if _SPECIAL.search(f"{t.title} {t.section} {t.url}") and not _SPECIAL_ASK.search(f"{question} {search_query}"):
                continue  # a bulk/non-callable/≥ ₹1 crore table only for a question about that variant
            score = (2.0 if hit else 0.0) + 3.0 * ov - 0.3 * pi
            if hit or ov >= 0.25:
                t.hit, t.overlap = hit, ov  # type: ignore[attr-defined]
                scored.append((score, pi, t))
    scored.sort(key=lambda x: -x[0])
    out: list[SourceTable] = []
    seen: set[tuple[str, str, str]] = set()
    budget = max_cells  # cells across all tables: keeps the prompt inside the provider's request limits
    for score, _, t in scored:
        key = (t.url, t.section, t.columns[0] if t.columns else "")
        if key in seen:
            continue
        seen.add(key)
        cells = len(t.rows) * max(1, len(t.columns))
        if out and (cells > budget or score < 0.5):
            continue  # a lower-ranked table that doesn't fit (or barely relates) stays out; the best one always goes in
        if len(t.rows) > max_rows:
            t.rows = t.rows[:max_rows]
            t.truncated = True  # type: ignore[attr-defined]
        out.append(t)
        budget -= cells
        if len(out) >= max_tables:
            break
    for i, t in enumerate(out, 1):
        t.id = f"T{i}"
    return out
