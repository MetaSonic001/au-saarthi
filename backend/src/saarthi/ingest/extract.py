"""Turn an HTML page into structural blocks (headings, text, list items, table rows).

Tuned for AU's AEM pages but generic: chrome (header/footer/nav/menus/search overlays/modals) is removed
by tag and class, then site-wide boilerplate is removed later by block frequency across all pages.
Table rows keep their column headers ("Tenure: 30 Months 1 Day to 36 Months | Interest Rates (per annum):
7.40%") so a single row is a self-contained, citable sentence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser, LexborNode

from saarthi.domain import Block

_DROP_TAGS = [
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "iframe",
    "form",
    "header",
    "footer",
    "nav",
    "button",
    "input",
    "select",
    "textarea",
    "picture",
    "video",
    "audio",
    "canvas",
]
_DROP_CLASS = re.compile(
    r"(^|[\s_-])(header|footer|megamenu|mega-menu|menu-wrapper|breadcrumb|search|cookie|modal|popup|overlay|drawer|sidebar|"
    r"experiencefragment|social|share|skip-link|back-to-top|download-app|app-download|toast|sticky-cta|chatbot|lang-switch)($|[\s_-])",
    re.I,
)
# Classes that match the words above but hold what the page is about: "know more" pop-ups with a benefit's details,
# the question of an FAQ card, titles of notices and reports.
_CONTENT_CLASS = frozenset(
    {
        "popup-wrapper",
        "popup-container",
        "popup-content",
        "features-with-details-popup",
        "inserted-popup-container",
        "one-card-popup",
        "faqcard-header",
        "row-header",
        "report-header",
        "header-content",
    }
)


def _is_chrome(cls: str) -> bool:
    """Site furniture (menus, footer, search), judged by the component an element belongs to. In "benefitscard__header"
    the component is a benefits card and the header is that card's title: content, not the site's header."""
    return any(t not in _CONTENT_CLASS and _DROP_CLASS.search(t.split("__")[0]) for t in cls.split())


_BLOCK_TAGS = {"p", "li", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "figcaption", "summary"}
_WS = re.compile(r"\s+")
# AU's pages sometimes type the letter O for a zero ("O.99%", "INR 1,OOO"): nobody searching for 0.99% would find it.
_O_FOR_ZERO = re.compile(r"(?<![\w.,-])(?=[Oo.,]*\d)[\dOo](?:[\dOo,.]*[\dOo])?(?![\w-])")


@dataclass
class ExtractedPage:
    title: str
    canonical: str | None
    lang: str
    noindex: bool
    blocks: list[Block] = field(default_factory=list)
    description: str = ""
    pdf_links: list[str] = field(default_factory=list)


def _text(node: LexborNode) -> str:
    text = _WS.sub(" ", node.text(separator=" ", strip=True)).strip()
    return _O_FOR_ZERO.sub(lambda m: re.sub("[Oo]", "0", m[0]), text)


_NUMERIC = re.compile(r"\d+(?:\.\d+)?\s*%|₹|\brs\.?\s*\d|\d{3,}|^\s*\d+(?:\.\d+)?\s*$", re.I)


def _grid(table: LexborNode) -> list[tuple[list[str], bool]]:
    """Expand rowspan/colspan into a rectangular grid: [(cells, row_is_all_th)]."""
    grid: list[tuple[list[str], bool]] = []
    carry: dict[int, tuple[str, int]] = {}  # column -> (text, rows remaining)
    for tr in table.css("tr"):
        tds = tr.css("th,td")
        if not tds:
            continue
        row: list[str] = []
        col = 0
        queue = list(tds)
        while queue or col in carry:
            if col in carry:
                text, left = carry[col]
                row.append(text)
                if left <= 1:
                    del carry[col]
                else:
                    carry[col] = (text, left - 1)
                col += 1
                continue
            c = queue.pop(0)
            text = _text(c)
            try:
                cs = max(1, min(20, int(c.attributes.get("colspan") or 1)))
                rs = max(1, min(50, int(c.attributes.get("rowspan") or 1)))
            except ValueError:
                cs, rs = 1, 1
            for _ in range(cs):
                if rs > 1:
                    carry[col] = (text, rs - 1)
                row.append(text)
                col += 1
        grid.append((row, all(c.tag == "th" for c in tds)))
    return grid


def _table_rows(table: LexborNode) -> list[str]:
    """Each data row becomes "Header: value | Header: value". Handles CMS tables that mark headers with <td>,
    stacked title/date rows above the real header, and merged cells."""
    grid = _grid(table)
    if not grid:
        return []
    width = max(len(r) for r, _ in grid)
    headers: list[str] = []
    captions: list[str] = []
    out: list[str] = []
    for cells, all_th in grid:
        if not any(cells):
            continue
        distinct = [c for c in dict.fromkeys(cells) if c]
        labelish = all(c and len(c) <= 80 and not _NUMERIC.search(c) for c in cells)
        if not out and (all_th or (labelish and not headers)):
            if len(distinct) >= 2 and len(cells) == width and (all_th or not any(_NUMERIC.search(c) for c in cells)):
                if headers:  # stacked header rows: the last one labels the columns, earlier ones are captions
                    captions.append(" ".join(dict.fromkeys(h for h in headers if h)))
                headers = cells
            elif not headers or len(distinct) < 2:
                captions.append(" ".join(distinct))
            else:
                captions.append(" ".join(dict.fromkeys(h for h in headers if h)))
                headers = cells
            continue
        if headers and len(headers) == len(cells):
            parts = [f"{h}: {c}" if h and h != c else c for h, c in zip(headers, cells, strict=False) if c and c not in ("-", "–", "NA", "N/A")]
            row = " | ".join(parts)
        else:
            row = " | ".join(c for c in cells if c and c not in ("-", "–"))
        out.append(row)
    if captions and out:
        out.insert(0, " · ".join(captions))
    if headers and not out:
        out.append(" | ".join(headers))
    return out


def extract(html: str, url: str = "") -> ExtractedPage:
    tree = LexborHTMLParser(html)
    title = ""
    if (t := tree.css_first("title")) is not None:
        title = _text(t)
    title = re.sub(r"\s*\|\s*AU Small Finance Bank\s*$", "", title).strip()
    canonical = None
    if (c := tree.css_first('link[rel="canonical"]')) is not None:
        canonical = c.attributes.get("href")
    robots = tree.css_first('meta[name="robots"]') or None
    noindex = bool(robots and "noindex" in (robots.attributes.get("content") or "").lower())
    desc_node = tree.css_first('meta[name="description"]')
    description = (desc_node.attributes.get("content") or "") if desc_node else ""
    html_node = tree.css_first("html")
    lang = (html_node.attributes.get("lang") or "en") if html_node else "en"

    root = tree.css_first("main") or tree.body
    page = ExtractedPage(title=title, canonical=canonical, lang=lang, noindex=noindex, description=description)
    if root is None:
        return page

    page.pdf_links = [a.attributes.get("href") or "" for a in root.css('a[href$=".pdf"]')]

    for tag in _DROP_TAGS:
        for n in root.css(tag):
            n.decompose()
    for n in root.css("[class]"):
        cls = n.attributes.get("class") or ""
        if n.tag in ("table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption"):
            continue  # "table__header" is a column label, not site chrome
        if _is_chrome(cls) or "accordion__mobile-popup" in cls:
            n.decompose()
    for n in root.css('[aria-hidden="true"],[hidden]'):
        if "accordion" not in (n.attributes.get("class") or ""):  # a closed FAQ answer is hidden only until it is opened
            n.decompose()

    seen_tables: set[int] = set()

    def visit(node: LexborNode) -> list[LexborNode]:
        """Take the node's text, or return the children to look at instead."""
        tag = node.tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            txt = _text(node)
            if txt:
                page.blocks.append(Block(kind="heading", text=txt, level=int(tag[1])))
            return []
        if tag == "table":
            if id(node) in seen_tables:
                return []
            seen_tables.add(id(node))
            for row in _table_rows(node):
                page.blocks.append(Block(kind="table", text=row))
            return []
        if tag in ("p", "dt", "dd", "blockquote", "figcaption", "summary"):
            txt = _text(node)
            if txt:
                page.blocks.append(Block(kind="text", text=txt))
            return []
        if tag == "li":
            # A list item may contain nested lists: take own text, then walk children lists.
            nested = node.css_first("ul,ol")
            if nested is None:
                txt = _text(node)
                if txt:
                    page.blocks.append(Block(kind="list", text=txt))
                return []
        # Leaf container with direct text (AEM cards often put text in divs/spans).
        children = [c for c in node.iter() if c.tag != "-text"]
        if not children or all(
            c.tag in ("span", "strong", "b", "em", "i", "a", "br", "sup", "sub", "small", "u") and not c.css_first("p,li,h1,h2,h3,h4,h5,h6,table,div")
            for c in children
        ):
            txt = _text(node)
            if txt and tag not in ("html", "body", "main"):
                page.blocks.append(Block(kind="text", text=txt))
            return []
        return children

    todo = [root]  # not a recursive function: some of AU's pages are nested more than 1,000 deep
    while todo:
        todo.extend(reversed(visit(todo.pop())))
    page.blocks = _merge_fragments(page.blocks)
    return page


def _merge_fragments(blocks: list[Block]) -> list[Block]:
    """Drop empties/duplicates in a row and very short UI fragments ("Learn More", "Apply Now")."""
    ui_noise = re.compile(
        r"^(learn more|know more|apply now|read more|view more|see all.*|click here|download|open fd|check now|explore|get started|submit|next|previous|cancel|close|ok|t&c apply\.?|\*t&c apply)$",
        re.I,
    )
    out: list[Block] = []
    for b in blocks:
        t = b.text.strip()
        if not t or ui_noise.match(t) or (len(t) < 3 and b.kind != "heading"):
            continue
        if out and out[-1].text == t:
            continue
        out.append(Block(kind=b.kind, text=t, level=b.level))
    return out
