"""Writes src/saarthi/data/known_words.txt: the English words AU's own pages use, so that spelling correction leaves them alone.

    uv run --no-sync python scripts/known_words.py        (the API must be stopped: it holds the local index)

AU's pages have typos too ("eligibilty"). A word that is one or two letters away from a banking word, and much rarer than
it, is left out, so it is still corrected."""

from __future__ import annotations

import collections
import re

from qdrant_client import QdrantClient
from rapidfuzz import fuzz, process

from saarthi.config import DATA_DIR, get_settings
from saarthi.lang import _banking_vocab

MIN_PASSAGES = 8

if __name__ == "__main__":
    client = QdrantClient(path=str(get_settings().qdrant_path))
    newest = max((c.name for c in client.get_collections().collections), key=lambda n: int(re.sub(r"\D", "", n) or 0))
    count: collections.Counter[str] = collections.Counter()
    offset = None
    while True:
        points, offset = client.scroll(newest, limit=2000, offset=offset, with_payload=["text"])
        for p in points:
            count.update(set(re.findall(r"[a-z]{4,}", str((p.payload or {}).get("text") or "").lower())))
        if offset is None:
            break
    client.close()
    vocab = _banking_vocab()

    def typo(word: str) -> bool:
        like = process.extractOne(word, vocab, scorer=fuzz.ratio, score_cutoff=90)
        return bool(like) and like[0] != word and count[like[0]] >= 3 * count[word]

    words = sorted(w for w, n in count.items() if n >= MIN_PASSAGES and not typo(w))
    (DATA_DIR / "known_words.txt").write_text("\n".join(words) + "\n", encoding="utf-8", newline="\n")
    print(len(words), "words")
