"""Site rules: which URLs are authorised, how they are normalised, and which pages are authoritative."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import yaml


@dataclass
class AuthorityRule:
    pattern: re.Pattern[str]
    topics: list[str]
    weight: float


@dataclass
class SiteRules:
    canonical_host: str
    host_aliases: list[str]
    allowed_hosts: list[str]
    robots_url: str
    sitemaps: list[str]
    exclude: list[re.Pattern[str]]
    drop_params: set[str]
    path_rewrites: list[tuple[re.Pattern[str], str]]
    authority: list[AuthorityRule] = field(default_factory=list)
    page_types: list[tuple[re.Pattern[str], str]] = field(default_factory=list)
    boilerplate_page_share: float = 0.25
    boilerplate_min_pages: int = 5
    pdfs: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> SiteRules:
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(
            canonical_host=d["canonical_host"],
            host_aliases=d.get("host_aliases", []),
            allowed_hosts=d.get("allowed_hosts", [d["canonical_host"]]),
            robots_url=d["robots_url"],
            sitemaps=d.get("sitemaps", []),
            exclude=[re.compile(p, re.I) for p in d.get("exclude_patterns", [])],
            drop_params=set(d.get("drop_params", [])),
            path_rewrites=[(re.compile(a), b) for a, b in d.get("path_rewrites", [])],
            authority=[AuthorityRule(re.compile(a["pattern"], re.I), a.get("topics", []), float(a.get("weight", 0))) for a in d.get("authority", [])],
            page_types=[(re.compile(a, re.I), b) for a, b in d.get("page_types", [])],
            boilerplate_page_share=float(d.get("boilerplate_page_share", 0.25)),
            boilerplate_min_pages=int(d.get("boilerplate_min_pages", 5)),
            pdfs=d.get("pdfs") or {},
        )

    def normalize(self, url: str) -> str:
        """Canonical form used as the page key: https, canonical host, no fragment/tracking/trailing slash."""
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        if host in self.host_aliases or host == self.canonical_host:
            host = self.canonical_host
        path = re.sub(r"/{2,}", "/", parts.path or "/")
        for pat, repl in self.path_rewrites:
            path = pat.sub(repl, path)
        path = re.sub(r"\.html?$", "", path)
        if path.lower().endswith(".pdf"):
            # Document URLs are case-sensitive on AU's server and often contain spaces: keep them as published.
            return urlunsplit(("https", host, quote(unquote(path), safe="/()-_.~!*'"), "", ""))
        if len(path) > 1:
            path = path.rstrip("/")
        path = path or "/"
        query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if k.lower() not in self.drop_params and not k.lower().startswith("utm_")))
        return urlunsplit(("https", host, path, query, ""))

    def is_allowed(self, url: str) -> tuple[bool, str]:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            return False, "scheme"
        if (parts.hostname or "").lower() not in self.allowed_hosts:
            return False, "host_not_allowed"
        for pat in self.exclude:
            if pat.search(parts.path):
                return False, f"excluded:{pat.pattern}"
        return True, ""

    def is_trusted_link(self, url: str) -> bool:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:  # not a link at all ("https://[cybercrime.gov.in"): untrusted, never an error
            return False
        return host in self.allowed_hosts or host in self.host_aliases or host == self.canonical_host

    def authority_for(self, url: str) -> tuple[float, list[str]]:
        path = urlsplit(url).path
        for rule in self.authority:
            if rule.pattern.search(path):
                return rule.weight, rule.topics
        return 0.0, []

    def page_type(self, url: str) -> str:
        path = urlsplit(url).path
        for pat, name in self.page_types:
            if pat.search(path):
                return name
        return "product"


@lru_cache
def load_rules(path: str) -> SiteRules:
    return SiteRules.load(Path(path))
