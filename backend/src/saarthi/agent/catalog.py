"""AU's products as a tree (data/product_tree.yaml): what a question is about, and which pages belong to a product."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml  # type: ignore[import-untyped]

BASE = "https://www.au.bank.in"
_FILE = Path(__file__).resolve().parent.parent / "data" / "product_tree.yaml"


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    department: str
    department_name: str
    area: str
    page: str  # full URL, "" when AU has no page for it
    urls: tuple[str, ...]
    pattern: re.Pattern[str]
    rate: str = ""  # row of AU's loan-rate table (rate_tables.loans_roi), when there is one


@lru_cache(maxsize=1)
def products() -> tuple[Product, ...]:
    raw = yaml.safe_load(_FILE.read_text(encoding="utf-8"))
    return tuple(
        Product(
            id=p["id"],
            name=p["name"],
            department=d["id"],
            department_name=d["name"],
            area=p.get("area") or d["area"],
            page=BASE + p["page"] if p.get("page") else "",
            urls=tuple(u.lower() for u in p.get("urls", [])),
            pattern=re.compile(p["match"], re.I),
            rate=p.get("rate", ""),
        )
        for d in raw["departments"]
        for p in d["products"]
    )


def get(product_id: str) -> Product | None:
    return next((p for p in products() if p.id == product_id), None)


def find(text: str) -> list[Product]:
    """Products named in an English text, longest wording first ("nri credit card" before "credit card")."""
    hits = [(max(m.end() - m.start() for m in ms), p) for p in products() if (ms := list(p.pattern.finditer(text or "")))]
    return [p for _, p in sorted(hits, key=lambda x: -x[0])]


def for_url(url: str) -> Product | None:
    """The product a page belongs to: the longest matching path prefix."""
    path = urlsplit(url).path.rstrip("/").lower()
    best: tuple[int, Product] | None = None
    for p in products():
        for u in p.urls:
            # a prefix ends at a path boundary; document folders (…/schedule-of-charges-education…) match by text
            if (path == u or path.startswith(u + "/") or (u.startswith("/content-") and u in path)) and (best is None or len(u) > best[0]):
                best = (len(u), p)
    return best[1] if best else None


def in_area(area: str) -> list[Product]:
    return [p for p in products() if p.area == area]


def tree() -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in products():
        d = out.setdefault(p.department, {"id": p.department, "name": p.department_name, "products": []})
        d["products"].append(p)
    return list(out.values())
