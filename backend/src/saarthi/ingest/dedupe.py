"""Duplicate handling: canonical tags, exact content hashes and MinHash near-duplicates."""

from __future__ import annotations

import re
from dataclasses import dataclass

from datasketch import MinHash, MinHashLSH


def shingles(text: str, k: int = 5) -> set[str]:
    words = re.findall(r"\w+", text.lower())
    return {" ".join(words[i : i + k]) for i in range(max(1, len(words) - k + 1))}


def minhash(text: str, num_perm: int = 64) -> MinHash:
    m = MinHash(num_perm=num_perm)
    for s in shingles(text):
        m.update(s.encode())
    return m


@dataclass
class DupDecision:
    url: str
    duplicate_of: str | None
    reason: str = ""


def resolve_duplicates(pages: dict[str, tuple[str, str]], threshold: float = 0.92) -> dict[str, DupDecision]:
    """pages: url -> (content_hash, text). Keeps the shortest URL of each group as primary."""
    by_hash: dict[str, list[str]] = {}
    for url, (h, _) in pages.items():
        by_hash.setdefault(h, []).append(url)
    out: dict[str, DupDecision] = {}
    primaries: list[str] = []
    for _, urls in by_hash.items():
        urls.sort(key=lambda u: (len(u), u))
        primaries.append(urls[0])
        out[urls[0]] = DupDecision(urls[0], None)
        for u in urls[1:]:
            out[u] = DupDecision(u, urls[0], "exact_content")

    lsh = MinHashLSH(threshold=threshold, num_perm=64)
    hashes = {}
    for url in sorted(primaries, key=lambda u: (len(u), u)):
        text = pages[url][1]
        if len(text.split()) < 40:
            continue
        mh = minhash(text)
        near = lsh.query(mh)
        if near:
            primary = sorted(near, key=lambda u: (len(u), u))[0]
            out[url] = DupDecision(url, primary, "near_duplicate")
        else:
            lsh.insert(url, mh)
            hashes[url] = mh
    return out
