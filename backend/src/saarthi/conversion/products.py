"""Next steps after a reply: which AU product it is about, and the buttons that lead to it.

Product detection is deterministic: patterns on the question and the pages the answer cites, never the model. The
"start" button opens AU's own online journey (account opening, application); the "learn" button opens the product
page. Safeguards (RBI dark-pattern guidance): nothing is pre-selected, "Not now" is honoured for the session, a start
button is repeated at most a few times per session, and no product buttons appear for minors, secure-channel, fraud,
complaint or human hand-offs, or when AU's pages disagree on the figures.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from saarthi.domain import ActionButton


def localize(value: Any, lang: str) -> str:
    """Config text is either a plain string or {en, hi, hinglish}."""
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("en") or next(iter(value.values()), ""))
    return str(value or "")


def with_tracking(url: str, cfg: dict[str, Any], product: str | None, action_id: str) -> str:
    """Add campaign tags so AU can attribute applications to the assistant. Only fixed values: never user data."""
    t = cfg.get("tracking") or {}
    if not t.get("utm_source"):
        return url
    base, _, frag = url.partition("#")
    parts = urlsplit(base)
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    q += [
        ("utm_source", str(t["utm_source"])),
        ("utm_medium", str(t.get("utm_medium", "chat"))),
        ("utm_campaign", product or "general"),
        ("utm_content", action_id),
    ]
    out = urlunsplit(parts._replace(query=urlencode(q)))
    return f"{out}#{frag}" if frag else out


def button(cfg: dict[str, Any], action_id: str, lang: str, *, kind: str = "secondary", product: str | None = None) -> ActionButton | None:
    a = next((x for x in cfg.get("actions", []) if x["id"] == action_id), None)
    if not a:
        return None
    return ActionButton(
        id=action_id,
        label=localize(a["label"], lang),
        url=with_tracking(a["url"], cfg, product, action_id),
        kind=kind,  # type: ignore[arg-type]
        role="start" if a.get("kind") == "start" else "learn",
        product=product or "",
    )


def detect_product(cfg: dict[str, Any], question: str, rewritten: str = "", urls: list[str] | None = None) -> tuple[str | None, float]:
    """(product id, score). The question counts most, then the cited pages in order. Longer (more specific)
    matches win ties, so "kids savings account" is the kids account, not savings accounts in general; a page
    counts only for the product whose URL pattern fits it best; and a product named in the question beats the
    products listed in its `beats` ("NRI savings account" is the NRI account)."""
    products = cfg.get("products") or {}
    scores: dict[str, float] = {}
    named: set[str] = set()
    for pid, p in products.items():
        for text, weight in ((question, 3.0), (rewritten, 2.0)):
            hit = max((m.end() - m.start() for pat in p.get("match", []) for m in [re.search(pat, text or "", re.I)] if m), default=0)
            if hit:
                scores[pid] = scores.get(pid, 0.0) + weight + hit / 100
                if weight == 3.0:
                    named.add(pid)
                break
    for i, u in enumerate((urls or [])[:4]):
        path = urlsplit(u).path.lower()
        hits = {pid: max((len(x) for x in p.get("urls", []) if x.lower() in path), default=0) for pid, p in products.items()}
        top = max(hits.values(), default=0)
        for pid, hit in hits.items():
            if hit and hit == top:
                scores[pid] = scores.get(pid, 0.0) + (2.0 if i == 0 else 1.0) + hit / 100
    if not scores:
        return None, 0.0
    # A product the customer names outranks one that only appears in the cited pages.
    pool = named or set(scores)
    best = max(pool, key=lambda k: scores[k])
    over = [pid for pid in named if best in (products[pid].get("beats") or [])]
    if over:
        best = max(over, key=lambda k: scores[k])
    return (best, scores[best]) if scores[best] >= 2.0 else (None, scores[best])


def named_in(cfg: dict[str, Any], text: str) -> set[str]:
    """Every product the text names."""
    return {pid for pid, p in (cfg.get("products") or {}).items() if any(re.search(pat, text or "", re.I) for pat in p.get("match", []))}


def meant_by(cfg: dict[str, Any], name: str) -> set[str]:
    """The products a customer means by a name of their own: "credit card" is one, "loan" is all of them."""
    kinds = {pid for pid, p in (cfg.get("products") or {}).items() if re.search(rf"\b{re.escape(name)}s?\b", localize(p.get("name"), "en"), re.I)}
    return named_in(cfg, name) | kinds


def buttons_of(cfg: dict[str, Any], pids: set[str]) -> set[str]:
    """Buttons that lead only to these products."""
    ids = {pid: {p.get("start"), p.get("learn")} - {None} for pid, p in (cfg.get("products") or {}).items()}
    mine: set[str] = set().union(*(v for k, v in ids.items() if k in pids))
    return mine - set().union(*(v for k, v in ids.items() if k not in pids))


def without(cfg: dict[str, Any], text: str, refused: set[str]) -> str:
    """The text without the names of products the customer does not want: "FDs, no credit cards" is about FDs."""
    for pid in refused:
        for pat in ((cfg.get("products") or {}).get(pid) or {}).get("match", []):
            text = re.sub(pat, " ", text or "", flags=re.I)
    return text


def first_named_product(cfg: dict[str, Any], text: str) -> str | None:
    """The product named first in the text: in "book an FD from my savings account" the FD is the one acted on."""
    found = []
    for pid, p in (cfg.get("products") or {}).items():
        ms = [m for pat in p.get("match", []) for m in [re.search(pat, text or "", re.I)] if m]
        if ms:
            first = min(ms, key=lambda m: (m.start(), -(m.end() - m.start())))
            found.append((first.start(), -(first.end() - first.start()), pid))
    return min(found)[2] if found else None


def next_steps(
    cfg: dict[str, Any],
    product: str | None,
    lang: str,
    *,
    suppressed: set[str],
    allow_start: bool = True,
    picked: list[ActionButton] | None = None,
    limit: int = 2,
    learn_first: bool = False,
) -> list[ActionButton]:
    """Start button first (AU's online journey), then the product page or the model's approved pick. With
    learn_first (the answer was not found on AU's pages) the product page leads and the start button follows."""
    out: list[ActionButton] = []
    p = (cfg.get("products") or {}).get(product or "")
    if p:
        if allow_start and p.get("start") and p["start"] not in suppressed:
            b = button(cfg, p["start"], lang, kind="primary", product=product)
            if b:
                out.append(b)
        if p.get("learn") and p["learn"] not in suppressed:
            b = button(cfg, p["learn"], lang, kind="secondary" if out else "primary", product=product)
            if b:
                out.append(b)
    if learn_first and len(out) == 2 and out[0].role == "start":
        out = [out[1].model_copy(update={"kind": "primary"}), out[0].model_copy(update={"kind": "secondary"})]
    for b in picked or []:
        if len(out) >= limit:
            break
        if b.id in suppressed or any(x.id == b.id for x in out):
            continue
        if b.role == "start" and not allow_start:
            continue
        out.append(b.model_copy(update={"kind": "secondary" if out else "primary"}))
    return out[:limit]


def journey_offer(cfg: dict[str, Any], journey_id: str | None, lang: str) -> dict[str, str] | None:
    j = next((x for x in cfg.get("journeys", []) if x["id"] == journey_id), None)
    if not j:
        return None
    return {"id": j["id"], "title": localize(j["title"], lang)}


GOALS_TITLE = {
    "en": "Find the right product for my goal",
    "hi": "अपने लक्ष्य के लिए सही प्रोडक्ट खोजें",
    "hinglish": "Apne goal ke liye sahi product dhoondhein",
}
