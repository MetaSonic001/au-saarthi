"""Guided, goal-based journeys: a few taps → AU products the person may be eligible for, with sources.

Everything is deterministic and grounded: product names and links come from approved config, rates are read from a
row of AU's rate table (cited), eligibility / document / how-to-apply lists are sentences from the product page's own
sections (cited), and the calculator uses the cited rate. No model call, no free text, no personal data: answers are
coarse bands sent with each request and never stored against the person.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from saarthi.conversion.products import button, localize, with_tracking
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Chunk, Citation, Intent, Lang, Sentence, source_kind
from saarthi.rag.links import highlight_url
from saarthi.rag.tenure import _duration

# ---------------------------------------------------------------------------------------------------- page access


class PageReader:
    """Indexed chunks of a page, in page order, cached for a few minutes (cleared when content changes)."""

    def __init__(self, rt: Any, ttl_s: float = 600) -> None:
        self.rt = rt
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, list[Chunk]]] = {}

    def clear(self) -> None:
        self._cache.clear()

    async def chunks(self, url: str) -> list[Chunk]:
        from saarthi.ingest.pipeline import page_id

        norm = self.rt.rules.normalize(url)
        hit = self._cache.get(norm)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        cs = sorted(await self.rt.vectors.scroll_page(page_id(norm)), key=lambda c: c.position)
        self._cache[norm] = (time.monotonic(), cs)
        return cs


class Cites:
    """Numbered citations in order of first use (same shape as answer citations, so the widget shows them alike)."""

    def __init__(self) -> None:
        self.items: list[Citation] = []

    def add(self, s: Sentence, c: Chunk) -> int:
        for x in self.items:
            if x.sentence_id == s.id:
                return x.n
        n = len(self.items) + 1
        self.items.append(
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
            )
        )
        return n


# ---------------------------------------------------------------------------------------------------- rate tables

_PCT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")
_RANGE = re.compile(r"^(.*?)\s+to\s+(less than\s+|upto\s+|up to\s+)?(.*)$", re.I)


def parse_band(cell: str) -> tuple[float, float] | None:
    """Months covered by a tenure cell: "Tenures: 6 Months 1 Day to 12 Months" → (6.03, 12); "…: 3 Months" → (3, 3)."""
    text = cell.split(":", 1)[1] if ":" in cell else cell
    text = text.strip()
    m = _RANGE.match(text)
    if m:
        lo, hi = _duration(m.group(1)), _duration(m.group(3))
        if lo is None or hi is None or hi < lo:
            return None
        if m.group(2) and "less" in m.group(2).lower():
            hi -= 1e-3
        return lo, hi
    v = _duration(text)
    return (v, v) if v is not None else None


@dataclass
class RateRow:
    sentence: Sentence
    chunk: Chunk
    band: tuple[float, float]
    rate: float
    rate_text: str
    tenure: str


def table_rows(chunks: list[Chunk], section: str, column: str) -> list[RateRow]:
    """Every row of the chosen table (section) that has a tenure band and a rate in the chosen column, in page order."""
    out: list[RateRow] = []
    for c in chunks:
        if not re.search(section, c.section or "", re.I):
            continue
        for s in c.sentences:
            parts = [p.strip() for p in s.text.split(" | ")]
            if len(parts) < 2:
                continue
            band = parse_band(parts[0])
            if not band:
                continue
            for p in parts[1:]:
                if ":" not in p:
                    continue
                label, val = p.split(":", 1)
                m = _PCT.search(val)
                if m and re.search(column, label.strip(), re.I):
                    tenure = parts[0].split(":", 1)[1].strip() if ":" in parts[0] else parts[0]
                    out.append(RateRow(s, c, band, float(m.group(1)), m.group(0), tenure))
                    break
    return out


def find_rate(chunks: list[Chunk], section: str, column: str, months: float) -> RateRow | None:
    """The row of the chosen table whose tenure band contains `months`, and the rate in the chosen column."""
    for r in table_rows(chunks, section, column):
        if r.band[0] - 1e-6 <= months <= r.band[1] + 1e-6:
            return r
    return None


# ---------------------------------------------------------------------------------------------------- page sections

SECTION_KINDS = {
    "eligibility": r"(?:^|›)\s*(eligibility(?: criteria)?|who can (?:open|apply)[^›]*)\s*$",
    "documents": r"(?:^|›)[^›]*(documents? (?:required|needed)|documentation requirement|what documents)[^›]*$",
    "steps": r"(?:^|›)\s*(how to (?:apply|open)[^›]*|how do i apply[^›]*)\s*$",
}
_JUNK = re.compile(
    r"^(enter a valid mobile number|already applied\??|track application|personal assistance|no spam|customer support|"
    r"\d+ min read|[A-Z][a-z]{2} \d{1,2}, \d{4}|.*\bMPIN\b.*|download .*|pay loan emi|click here.*)$",
    re.I,
)


def section_items(chunks: list[Chunk], kind: str, limit: int = 5) -> list[tuple[Sentence, Chunk]]:
    """Sentences of the first section of this kind on the page (headings, UI fragments and lead-ins dropped)."""
    pat = re.compile(SECTION_KINDS[kind], re.I)
    target = next((c.section for c in chunks if pat.search(c.section or "")), None)
    if not target:
        return []
    head = target.split("›")[-1].strip().lower().rstrip("?: ")
    out: list[tuple[Sentence, Chunk]] = []
    for c in chunks:
        if c.section != target:
            continue
        for s in c.sentences:
            t = s.text.strip()
            if len(t) < 12 or t.lower().rstrip("?: ") == head or _JUNK.match(t) or (t.endswith(":") and len(t) < 80):
                continue
            out.append((s, c))
    return out[:limit]


def first_sentence(chunks: list[Chunk], pattern: str) -> tuple[Sentence, Chunk] | None:
    rx = re.compile(pattern, re.I)
    for c in chunks:
        for s in c.sentences:
            if rx.search(s.text):
                return s, c
    return None


def highlight_sentence(chunks: list[Chunk]) -> tuple[Sentence, Chunk] | None:
    """A short description of the product from its benefits / features section (or the page's first real sentence)."""
    for c in chunks:
        if re.search(r"benefit|feature|highlight", c.section or "", re.I):
            for s in c.sentences:
                t = s.text.strip()
                if 20 <= len(t) <= 220 and not _JUNK.match(t) and not t.endswith(":"):
                    return s, c
    for c in chunks:
        for s in c.sentences:
            t = s.text.strip()
            if 30 <= len(t) <= 220 and not _JUNK.match(t) and not t.endswith(":"):
                return s, c
    return None


def clean_title(title: str) -> str:
    t = re.split(r"\s+[–|-]\s+|\s*\|\s*", title or "")[0]
    t = re.sub(r"^apply(\s+online)?(\s+for)?(\s+the)?\s+", "", t, flags=re.I)
    t = re.sub(r"\s+online(\s+instantly)?$", "", t, flags=re.I)
    return t.strip() or title


# ---------------------------------------------------------------------------------------------------- wording

T = {
    "result": {
        "en": "Based on your answers, these are AU options you may be eligible for. Rates and details are quoted from AU's pages (see sources).",
        "hi": "आपके जवाबों के आधार पर, ये AU के विकल्प हैं जिनके लिए आप पात्र हो सकते हैं। दरें और जानकारी AU के पेजों से ली गई हैं (स्रोत देखें)।",
        "hinglish": "Aapke jawabon ke basis par, ye AU ke options hain jinke liye aap eligible ho sakte hain. Rates aur details AU ke pages se li gayi hain (sources dekhein).",
    },
    "rate_line": {
        "en": "AU's current rate for {tenure}: **{rate}** p.a. [{n}].",
        "hi": "{tenure} के लिए AU की मौजूदा दर: **{rate}** प्रति वर्ष [{n}]।",
        "hinglish": "{tenure} ke liye AU ki current rate: **{rate}** p.a. [{n}].",
    },
    "none": {
        "en": "I couldn't find a matching AU product for these answers. You can compare all options on AU's site or talk to AU's team.",
        "hi": "इन जवाबों के लिए AU का कोई मेल खाता प्रोडक्ट नहीं मिला। आप AU की साइट पर सभी विकल्प देख सकते हैं या AU की टीम से बात कर सकते हैं।",
        "hinglish": "In jawabon ke liye AU ka koi matching product nahi mila. Aap AU ki site par saare options dekh sakte hain ya AU ki team se baat kar sakte hain.",
    },
    "minor": {
        "en": "For under-18s I only show information: an account for a minor is opened with a parent or guardian. No offers are shown.",
        "hi": "18 से कम उम्र के लिए मैं केवल जानकारी दिखाता हूँ: नाबालिग का खाता माता-पिता या अभिभावक के साथ खुलता है। कोई ऑफ़र नहीं दिखाया जाता।",
        "hinglish": "18 se kam umar ke liye main sirf jaankari dikhata hoon: minor ka account parent ya guardian ke saath khulta hai. Koi offer nahi dikhaya jata.",
    },
    "note": {
        "en": "General information, not personalised advice. AU decides final eligibility, rates and terms when you apply.",
        "hi": "यह सामान्य जानकारी है, व्यक्तिगत सलाह नहीं। अंतिम पात्रता, दरें और शर्तें आवेदन के समय AU तय करता है।",
        "hinglish": "Ye general information hai, personal advice nahi. Final eligibility, rates aur terms apply karne par AU decide karta hai.",
    },
    "products": {"en": "Options you may be eligible for", "hi": "विकल्प जिनके लिए आप पात्र हो सकते हैं", "hinglish": "Options jinke liye aap eligible ho sakte hain"},
    "eligibility": {"en": "Who can apply", "hi": "कौन आवेदन कर सकता है", "hinglish": "Kaun apply kar sakta hai"},
    "documents": {"en": "Documents you'll need", "hi": "ज़रूरी दस्तावेज़", "hinglish": "Zaroori documents"},
    "steps": {"en": "How to apply", "hi": "आवेदन कैसे करें", "hinglish": "Apply kaise karein"},
    "facts": {"en": "Good to know", "hi": "जानने योग्य बातें", "hinglish": "Jaanne layak baatein"},
    "min_balance": {"en": "Minimum balance", "hi": "न्यूनतम बैलेंस", "hinglish": "Minimum balance"},
    "fd_title": {"en": "FD returns · illustration", "hi": "FD रिटर्न · उदाहरण", "hinglish": "FD returns · illustration"},
    "fd_monthly_title": {"en": "Monthly payout · illustration", "hi": "मासिक भुगतान · उदाहरण", "hinglish": "Monthly payout · illustration"},
    "rd_title": {"en": "RD savings · illustration", "hi": "RD बचत · उदाहरण", "hinglish": "RD savings · illustration"},
    "rd_goal_title": {
        "en": "Monthly saving for your goal · illustration",
        "hi": "लक्ष्य के लिए मासिक बचत · उदाहरण",
        "hinglish": "Goal ke liye monthly saving · illustration",
    },
    "fd_disclaimer": {
        "en": "Illustration only, at the cited rate with quarterly compounding. Actual maturity, TDS and premature-withdrawal rules are as per AU's terms.",
        "hi": "केवल उदाहरण: दी गई दर पर तिमाही चक्रवृद्धि। वास्तविक परिपक्वता राशि, TDS और समय से पहले निकासी के नियम AU की शर्तों के अनुसार।",
        "hinglish": "Sirf illustration: di gayi rate par quarterly compounding. Asli maturity, TDS aur premature withdrawal rules AU ki terms ke hisaab se.",
    },
    "monthly_disclaimer": {
        "en": "Illustration only: monthly interest at the cited monthly-payout rate. Actual payouts and TDS are as per AU's terms.",
        "hi": "केवल उदाहरण: दी गई मासिक-भुगतान दर पर मासिक ब्याज। वास्तविक भुगतान और TDS AU की शर्तों के अनुसार।",
        "hinglish": "Sirf illustration: di gayi monthly-payout rate par monthly interest. Asli payout aur TDS AU ki terms ke hisaab se.",
    },
    "rd_disclaimer": {
        "en": "Illustration only, at the cited rate compounded quarterly (as AU's RD terms state). Actual maturity and TDS are as per AU's terms.",
        "hi": "केवल उदाहरण: दी गई दर पर तिमाही चक्रवृद्धि (AU की RD शर्तों के अनुसार)। वास्तविक परिपक्वता और TDS AU की शर्तों के अनुसार।",
        "hinglish": "Sirf illustration: di gayi rate par quarterly compounding (AU ki RD terms ke hisaab se). Asli maturity aur TDS AU ki terms ke hisaab se.",
    },
}


def tr(key: str, lang: str) -> str:
    return T[key].get(lang) or T[key]["en"]


# ---------------------------------------------------------------------------------------------------- config helpers


def journeys(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return cfg.get("journeys") or []


def get(cfg: dict[str, Any], jid: str) -> dict[str, Any] | None:
    return next((j for j in journeys(cfg) if j["id"] == jid), None)


def listing(cfg: dict[str, Any], lang: str) -> list[dict[str, str]]:
    return [{"id": j["id"], "title": localize(j["title"], lang)} for j in journeys(cfg)]


def card(cfg: dict[str, Any], jid: str, lang: str) -> Card | None:
    j = get(cfg, jid)
    if not j:
        return None
    steps = [
        {"id": s["id"], "label": localize(s["label"], lang), "options": [{"id": str(o["id"]), "label": localize(o["label"], lang)} for o in s["options"]]}
        for s in j["steps"]
    ]
    return Card(type="journey", title=localize(j["title"], lang), data={"id": jid, "intro": localize(j.get("intro", ""), lang), "steps": steps})


def list_card(cfg: dict[str, Any], lang: str) -> Card:
    return Card(
        type="journeys",
        title={"hi": "आप क्या करना चाहते हैं?", "hinglish": "Aap kya karna chahte hain?"}.get(lang, "What would you like to do?"),
        data={"items": listing(cfg, lang)},
    )


def validate(j: dict[str, Any], answers: dict[str, str]) -> str | None:
    opts = {s["id"]: {str(o["id"]) for o in s["options"]} for s in j["steps"]}
    for k, v in answers.items():
        if k not in opts or v not in opts[k]:
            return f"unknown answer {k}"
    missing = [k for k in opts if k not in answers]
    return f"missing answer {missing[0]}" if missing else None


def _option(j: dict[str, Any], step: str, value: str) -> dict[str, Any]:
    s = next((x for x in j["steps"] if x["id"] == step), None)
    return next((o for o in (s or {}).get("options", []) if str(o["id"]) == value), {})


def matched_outcomes(j: dict[str, Any], answers: dict[str, str]) -> list[dict[str, Any]]:
    return [o for o in j.get("outcomes", []) if all(answers.get(k) in [str(x) for x in v] for k, v in (o.get("when") or {}).items())]


def flags(j: dict[str, Any], answers: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {"senior": False, "minor": False, "months": None, "amount": None}
    for step, val in answers.items():
        o = _option(j, step, val)
        out["senior"] = out["senior"] or bool(o.get("senior"))
        out["minor"] = out["minor"] or bool(o.get("minor"))
        if o.get("months"):
            out["months"] = float(o["months"])
        if o.get("amount"):
            out["amount"] = float(o["amount"])
    return out


def match_eligibility(cfg: dict[str, Any], answers: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    for p in cfg.get("eligibility", {}).get("products", []):
        match = p.get("match", {})
        ok = all(answers.get(k) in v for k, v in match.items() if k in answers)
        reasons = [k for k, v in match.items() if answers.get(k) in v]
        if ok and reasons:
            out.append(p)
    return out


# ---------------------------------------------------------------------------------------------------- resolve


@dataclass
class Tile:
    name: str
    url: str
    product: str


async def resolve(
    cfg: dict[str, Any], reader: PageReader, facts_for: Any, jid: str, answers: dict[str, str], lang: str, *, minor_session: bool = False
) -> Answer:
    """Build the journey result. `facts_for(url)` returns stored facts rows (min balance etc.) for a page."""
    j = get(cfg, jid)
    if j is None:
        raise KeyError(jid)
    L = Lang(lang)
    fl = flags(j, answers)
    minor = minor_session or fl["minor"]
    outcomes = matched_outcomes(j, answers)
    products_cfg = cfg.get("products") or {}
    cites = Cites()
    cards: list[Card] = []
    text_lines: list[str] = []

    # 1. product tiles
    tiles: list[Tile] = []
    for o in outcomes:
        if o.get("products_from") == "eligibility":
            for p in match_eligibility(cfg, answers)[:4]:
                tiles.append(Tile(p["name"], p["url"], p.get("product", "")))
        for pid in o.get("products") or []:
            p = products_cfg.get(pid)
            learn = next((a for a in cfg.get("actions", []) if a["id"] == (p or {}).get("learn")), None)
            if p and learn:
                tiles.append(Tile(localize(p["name"], lang), learn["url"], pid))
        for it in o.get("items") or []:
            tiles.append(Tile(it.get("name", ""), it["url"], it.get("product", "")))
    seen: set[str] = set()
    tiles = [t for t in tiles if not (t.url in seen or seen.add(t.url))]  # type: ignore[func-returns-value]

    items = []
    for t in tiles:
        chunks = await reader.chunks(t.url)
        name = t.name or clean_title(chunks[0].title if chunks else t.url.rsplit("/", 1)[-1].replace("-", " ").title())
        facts: list[dict[str, Any]] = []
        hl = highlight_sentence(chunks)
        if hl:
            facts.append({"label": "", "text": hl[0].text, "cite": cites.add(*hl)})
        for f in await facts_for(t.url):
            if f.attribute == "min_balance":
                ss = next(((s, c) for c in chunks for s in c.sentences if s.id == f.sentence_id), None)
                if ss:
                    facts.append({"label": tr("min_balance", lang), "text": f.value, "cite": cites.add(*ss)})
                break
        p = products_cfg.get(t.product) or {}
        start = button(cfg, p["start"], lang, kind="primary", product=t.product) if p.get("start") and not minor else None
        learn = ActionButton(
            id=f"page:{t.product or 'product'}",
            label=name,
            url=with_tracking(t.url, cfg, t.product or None, "tile"),
            kind="secondary",
            role="learn",
            product=t.product,
        )
        items.append(
            {"name": name, "url": t.url, "product": t.product, "facts": facts, "start": start.model_dump() if start else None, "learn": learn.model_dump()}
        )
    if items:
        cards.append(Card(type="products", title=tr("products", lang), data={"items": items, "note": tr("note", lang)}))

    # 2. calculator seeded with the cited rate row
    for o in outcomes:
        calc = o.get("calculator")
        if not calc:
            continue
        table_id = calc["senior_table"] if fl["senior"] and calc.get("senior_table") else calc["table"]
        table = (cfg.get("rate_tables") or {}).get(table_id)
        months = float(calc.get("months") or fl["months"] or 12)
        if not table:
            continue
        row = find_rate(await reader.chunks(table["url"]), table["section"], table["column"], months)
        if not row:
            continue
        n = cites.add(row.sentence, row.chunk)
        text_lines.append(tr("rate_line", lang).format(tenure=row.tenure, rate=row.rate_text, n=n))
        base = {"rate": row.rate, "rate_text": row.rate_text, "citation_n": n, "quote": row.sentence.text, "tenure": row.tenure, "months": months}
        if calc["kind"] == "fd":
            mode = calc.get("mode", "cumulative")
            cards.append(
                Card(
                    type="fd_calculator",
                    title=tr("fd_monthly_title" if mode == "monthly" else "fd_title", lang),
                    data={
                        **base,
                        "mode": mode,
                        "amount": int(fl["amount"] or (500000 if mode == "monthly" else 100000)),
                        "years": round(months / 12, 2),
                        "compounding": 4,
                        "disclaimer": tr("monthly_disclaimer" if mode == "monthly" else "fd_disclaimer", lang),
                    },
                )
            )
        else:
            mode = calc.get("mode", "save")
            cards.append(
                Card(
                    type="rd_calculator",
                    title=tr("rd_goal_title" if mode == "goal" else "rd_title", lang),
                    data={**base, "mode": mode, "monthly": 5000, "target": int(fl["amount"] or 100000), "disclaimer": tr("rd_disclaimer", lang)},
                )
            )

    # 3. eligibility / documents / how-to-apply lists from the product page itself
    shown_kinds: set[str] = set()
    for o in outcomes:
        d = o.get("details")
        if not d:
            continue
        p = products_cfg.get(d["product"]) or {}
        learn = next((a for a in cfg.get("actions", []) if a["id"] == p.get("learn")), None)
        if not learn:
            continue
        chunks = await reader.chunks(learn["url"])
        for kind in d.get("kinds", []):
            if kind in shown_kinds:
                continue
            found = section_items(chunks, kind)
            if not found:
                continue
            shown_kinds.add(kind)
            cards.append(
                Card(
                    type="steps" if kind == "steps" else "checklist",
                    title=tr(kind, lang),
                    data={"items": [{"text": s.text, "cite": cites.add(s, c)} for s, c in found]},
                )
            )

    # 4. good-to-know sentences named in config
    good = []
    for o in outcomes:
        for f in o.get("facts") or []:
            hit = first_sentence(await reader.chunks(f["url"]), f["pattern"])
            if hit:
                good.append({"text": hit[0].text, "cite": cites.add(*hit)})
    if good:
        cards.append(Card(type="checklist", title=tr("facts", lang), data={"items": good}))

    # 5. one official next step (plus any extra AU tools the outcome names)
    actions: list[ActionButton] = []
    if not minor:
        first = next((it for it in items if it["start"]), None)
        if first:
            actions.append(ActionButton.model_validate(first["start"]))
    for o in outcomes if not minor else []:
        for aid in o.get("extra_actions") or []:
            b = button(cfg, aid, lang, kind="secondary", product=(tiles[0].product if tiles else None))
            if b and not any(x.id == b.id for x in actions):
                actions.append(b)
    if not actions and tiles and not minor:
        p = products_cfg.get(tiles[0].product) or {}
        b = button(cfg, p.get("learn", ""), lang, kind="primary", product=tiles[0].product) if p.get("learn") else None
        if b:
            actions.append(b)

    if not items:
        body = tr("none", lang)
        b = button(cfg, "savings_accounts" if jid == "open_account" else "credit_cards" if jid == "credit_card" else "branch_locator", lang, kind="primary")
        actions = [b] if b and not minor else []
    else:
        body = tr("result", lang)
    if minor:
        body = tr("minor", lang) + "\n\n" + body
    text = "\n\n".join([body, *text_lines])
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.JOURNEY,
        lang=L,
        text=text,
        citations=cites.items,
        cards=cards,
        actions=actions[:2],
        verified=True,
    )
