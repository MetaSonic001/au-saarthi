"""Deep links to a cited sentence on AU's page."""

from __future__ import annotations

import re
from urllib.parse import quote


def highlight_url(url: str, anchor: str, sentence_id: str, page: int = 0) -> str:
    """Deep link that highlights the sentence: a W3C text fragment (Chrome, Edge, Safari) plus a
    `#saarthi=` marker the widget uses to highlight on browsers without text-fragment support.
    PDFs can't be highlighted by the browser: link to the page instead (`#page=N`, honoured by built-in PDF viewers)."""
    if url.lower().split("?")[0].endswith(".pdf"):
        return f"{url}#page={page}" if page else url
    text = re.sub(r"\s+", " ", anchor).strip()
    words = text.split(" ")

    def enc(s: str) -> str:
        return quote(s, safe="").replace("-", "%2D")

    frag = enc(text) if len(words) <= 12 else f"{enc(' '.join(words[:5]))},{enc(' '.join(words[-5:]))}"
    return f"{url}#saarthi={quote(sentence_id, safe='')}:~:text={frag}"
