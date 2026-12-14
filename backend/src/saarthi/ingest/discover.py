"""Discovery: robots.txt and sitemaps (index, nested, gzipped)."""

from __future__ import annotations

import gzip
from dataclasses import dataclass
from datetime import datetime
from urllib.robotparser import RobotFileParser

import httpx
import structlog
from lxml import etree

from saarthi.ingest.site import SiteRules

log = structlog.get_logger(__name__)

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@dataclass
class SitemapEntry:
    url: str
    lastmod: datetime | None
    source: str


def parse_sitemap(xml: bytes) -> tuple[list[str], list[tuple[str, datetime | None]]]:
    """Return (child sitemaps, urls with lastmod)."""
    if xml[:2] == b"\x1f\x8b":
        xml = gzip.decompress(xml)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, recover=True)
    root = etree.fromstring(xml, parser=parser)
    if root is None:
        return [], []
    tag = etree.QName(root).localname
    if tag == "sitemapindex":
        return [loc.text.strip() for loc in root.iterfind(".//sm:sitemap/sm:loc", _NS) if loc.text], []
    urls: list[tuple[str, datetime | None]] = []
    for node in root.iterfind(".//sm:url", _NS):
        loc = node.findtext("sm:loc", namespaces=_NS)
        if not loc:
            continue
        lm = node.findtext("sm:lastmod", namespaces=_NS)
        urls.append((loc.strip(), _parse_date(lm)))
    return [], urls


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


class Discoverer:
    def __init__(self, rules: SiteRules, client: httpx.AsyncClient, user_agent: str) -> None:
        self.rules = rules
        self.client = client
        self.user_agent = user_agent
        self.robots = RobotFileParser()
        self.robots_loaded = False
        self.errors: list[str] = []

    async def load_robots(self) -> list[str]:
        """Load robots.txt; return extra sitemap URLs it lists."""
        try:
            r = await self.client.get(self.rules.robots_url)
            if r.status_code == 200 and "text" in r.headers.get("content-type", "text"):
                self.robots.parse(r.text.splitlines())
                self.robots_loaded = True
                return [line.split(":", 1)[1].strip() for line in r.text.splitlines() if line.lower().startswith("sitemap:")]
            self.errors.append(f"robots.txt HTTP {r.status_code}")
        except httpx.HTTPError as exc:
            self.errors.append(f"robots.txt {exc!r}")
        return []

    def can_fetch(self, url: str) -> bool:
        return (not self.robots_loaded) or self.robots.can_fetch(self.user_agent, url)

    async def discover(self, max_urls: int = 10_000) -> list[SitemapEntry]:
        queue = list(dict.fromkeys(self.rules.sitemaps + await self.load_robots()))
        seen_maps: set[str] = set()
        out: dict[str, SitemapEntry] = {}
        while queue and len(seen_maps) < 200:
            sm = queue.pop(0)
            if sm in seen_maps:
                continue
            seen_maps.add(sm)
            try:
                r = await self.client.get(sm)
            except httpx.HTTPError as exc:
                self.errors.append(f"{sm}: {exc!r}")
                continue
            if r.status_code != 200 or (b"<" not in r.content[:200] and r.content[:2] != b"\x1f\x8b"):
                self.errors.append(f"{sm}: HTTP {r.status_code}" + (" (bot challenge)" if is_challenge(r) else ""))
                continue
            children, urls = parse_sitemap(r.content)
            queue.extend(c for c in children if c not in seen_maps)
            for url, lastmod in urls:
                norm = self.rules.normalize(url)
                if norm not in out:
                    out[norm] = SitemapEntry(norm, lastmod, sm)
                if len(out) >= max_urls:
                    return list(out.values())
        log.info("discover.done", sitemaps=len(seen_maps), urls=len(out), errors=len(self.errors))
        return list(out.values())


def is_challenge(r: httpx.Response) -> bool:
    """Bot-protection interstitials (e.g. Cloudflare). We report them; we never try to defeat them."""
    if r.status_code in (403, 429, 503):
        body = r.text[:3000].lower()
        return "just a moment" in body or "challenge" in body or "cf-chl" in body or "captcha" in body
    return False
