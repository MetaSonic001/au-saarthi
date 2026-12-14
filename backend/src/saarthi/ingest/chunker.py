"""Heading-aware chunking with sentence ids. Tables stay whole where possible (one row = one sentence)."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable

from saarthi.domain import Block, Chunk, Lang, Sentence
from saarthi.lang import detect_lang, split_sentences

MAX_WORDS = 180
MIN_WORDS = 25


def block_key(text: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()[:16]


def boilerplate_keys(pages_blocks: Iterable[list[Block]], share: float, min_pages: int) -> set[str]:
    """Blocks that appear on too many pages are site chrome ("Why AU", app promos, footers)."""
    counts: Counter[str] = Counter()
    n_pages = 0
    for blocks in pages_blocks:
        n_pages += 1
        counts.update({block_key(b.text) for b in blocks if b.kind != "table"})
    if n_pages < min_pages:
        return set()
    limit = max(min_pages, share * n_pages)
    return {k for k, c in counts.items() if c >= limit}


def chunk_page(
    *,
    page_id: str,
    url: str,
    title: str,
    blocks: list[Block],
    boilerplate: set[str] | None = None,
    page_type: str = "product",
    authority: float = 0.0,
) -> list[Chunk]:
    boilerplate = boilerplate or set()
    blocks = [b for b in blocks if b.kind == "table" or block_key(b.text) not in boilerplate]

    chunks: list[Chunk] = []
    path: list[tuple[int, str]] = []
    buf: list[tuple[str, str, int]] = []  # (sentence text, anchor, pdf page)
    words = 0

    def section() -> str:
        return " › ".join(t for _, t in path)

    def flush() -> None:
        nonlocal buf, words
        if not buf:
            return
        sec = section()
        idx = len(chunks)
        cid = hashlib.sha1(f"{page_id}|{sec}|{idx}|{buf[0][0][:60]}".encode()).hexdigest()[:20]
        sents = [Sentence(id=f"{cid}:{i}", text=t, anchor=a, page=pg) for i, (t, a, pg) in enumerate(buf)]
        text = "\n".join(t for t, _, _ in buf)
        chunks.append(
            Chunk(
                id=cid,
                page_id=page_id,
                url=url,
                title=title,
                section=sec,
                text=text,
                sentences=sents,
                lang=detect_lang(text) if detect_lang(text) == Lang.HI else Lang.EN,
                page_type=page_type,
                authority=authority,
                content_hash=hashlib.sha256(text.encode()).hexdigest()[:24],
                position=idx,
            )
        )
        buf, words = [], 0

    for b in blocks:
        if b.kind == "heading":
            # A heading closes a section only if enough text has accumulated; tiny sections merge forward.
            if words >= MIN_WORDS:
                flush()
            while path and path[-1][0] >= b.level:
                path.pop()
            path.append((b.level, b.text))
            if b.level >= 3:
                # Sub-headings (FAQ questions, card titles) carry meaning: keep them as citable sentences.
                buf.append((b.text, b.text, b.page))
                words += len(b.text.split())
            continue
        if b.kind == "table":
            pieces = [(b.text, b.text.split(" | ")[0].split(": ", 1)[-1])]
        else:
            pieces = [(s, s) for s in split_sentences(b.text)]
        for sent, anchor in pieces:
            w = len(sent.split())
            if words + w > MAX_WORDS and words >= MIN_WORDS:
                flush()
            buf.append((sent, anchor, b.page))
            words += w
    flush()
    return chunks
