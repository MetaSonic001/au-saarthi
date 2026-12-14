"""PDF documents: which ones to index, and how to read them into the same blocks as web pages.

Selection (``select_pdfs``): AU links ~4,000 PDFs. Customers ask about charges, terms, key facts, policies and forms;
they rarely ask about stock-exchange filings. Only PDFs that are (1) on AU's own domain, (2) linked from a page we
index, (3) not superseded (``/old/`` folders, older dated copies of the same document) and (4) the English version
when the same document exists in several languages are indexed. The rules live in site.yaml (``pdfs:``).

Reading (``extract_pdf``): born-digital text first (pdfplumber), with
* duplicate glyphs removed (fake-bold printing repeats every character),
* tables turned into self-contained rows "Label | Column: value" like HTML tables; tables whose cells are merged into
  tall blobs are rebuilt from word positions (column by x, row by y) so each charge keeps its account variant,
* headings from font size, two-column layouts read column by column,
* a quality check per page (replacement glyphs, cid codes, repeated letters, unknown-word ratio); failing pages go to
  OCR (ocr.py) when a backend is available, otherwise they are reported.
Each block carries its page number so citations can open the PDF at that page.
"""

from __future__ import annotations

import io
import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from statistics import median
from urllib.parse import unquote, urljoin, urlparse

import structlog

from saarthi.domain import Block
from saarthi.ingest.extract import ExtractedPage
from saarthi.ingest.ocr import OcrEngine, lines_to_text

log = structlog.get_logger()

_WS = re.compile(r"\s+")
_LANG_WORDS = (
    "hindi|bengali|bangla|gujarati|malayalam|marathi|oriya|odia|punjabi|panjabi|tamil|telugu|urdu|assamese|kannada|konkani|"
    "kashmiri|sindhi|nepali|manipuri|bodo|dogri|maithili|santhali|sanskrit"
)
_LANG_RE = re.compile(rf"(^|[\W_])({_LANG_WORDS})($|[\W_])", re.I)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


# --------------------------------------------------------------------------------------------- selection
@dataclass
class PdfPolicy:
    exclude_patterns: list[str] = field(default_factory=list)
    english_only: bool = True
    newest_only: bool = True
    max_docs: int = 1500

    @classmethod
    def from_config(cls, cfg: dict | None) -> PdfPolicy:
        cfg = cfg or {}
        return cls(
            exclude_patterns=list(cfg.get("exclude_patterns", [])),
            english_only=bool(cfg.get("english_only", True)),
            newest_only=bool(cfg.get("newest_only", True)),
            max_docs=int(cfg.get("max_docs", 1500)),
        )


@dataclass
class PdfCandidate:
    url: str
    parents: list[str]
    family: str
    doc_date: date | None
    reason: str = "selected"


def language_of(url: str) -> str | None:
    m = _LANG_RE.search(unquote(urlparse(url).path).lower())
    return m.group(2).lower() if m else None


def _doc_date(name: str) -> date | None:
    n = name.lower()
    if m := re.search(r"(\d{1,2})[-_.](\d{1,2})[-_.](20\d{2})", n):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return date(y, mo, d)
    if m := re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_ ]?'?(20)?(\d{2})(?!\d)", n):
        return date(2000 + int(m.group(3)), _MONTHS[m.group(1)], 1)
    if m := re.search(r"(?<!\d)(20[12]\d)(?!\d)", n):
        return date(int(m.group(1)), 1, 1)
    return None


def title_version(title: str) -> tuple[str, tuple[int, ...], date | None] | None:
    """A re-issued document's title carries a version and/or date ("Letter MITC_V-2.23_1st Dec26"): return the
    title without them, the version and the date, or None when the title has neither (nothing to compare)."""
    t = title.lower()
    ver = re.search(r"(?<![a-z])v(?:er(?:sion)?)?[-_. ]?(\d+(?:\.\d+)*)", t)
    when = _doc_date(t)
    if not ver and not when:
        return None
    stem = re.sub(r"(?<![a-z])v(?:er(?:sion)?)?[-_. ]?\d+(?:\.\d+)*", " ", t)
    stem = re.sub(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_ ]?'?(20)?\d{2}(?!\d)", " ", stem)
    stem = re.sub(r"\d{1,2}[-_.]\d{1,2}[-_.]20\d{2}|20[12]\d|(?<![a-z0-9])\d{1,2}(st|nd|rd|th)?(?![a-z0-9])", " ", stem)
    words = [w for w in re.split(r"[\W_]+", stem) if w]
    if len(words) < 2:
        return None
    version = tuple(int(x) for x in ver.group(1).split(".")) if ver else ()
    return " ".join(words), version, when


def _family(url: str) -> str:
    """Documents re-issued under slightly different names share a family: strip dates, copies and version tags."""
    path = unquote(urlparse(url).path).lower()
    folder, _, name = path.rpartition("/")
    folder = folder.replace("/old", "")
    stem = name.rsplit(".", 1)[0]
    stem = re.sub(r"\(\d+\)|copy|[-_ ]new\b|[-_ ]v\d+\b|[-_ ]final\b|[-_ ]updated\b|[-_]\d\b", " ", stem)
    stem = re.sub(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_ ]?'?(20)?\d{2}(?!\d)", " ", stem)
    stem = re.sub(r"\d{1,2}[-_.]\d{1,2}[-_.]20\d{2}|20[12]\d|effective|first", " ", stem)
    words = [w for w in re.split(r"[\W_]+", stem) if w and not w.isdigit()]
    # Names often repeat themselves ("soc-homeloan-home-loan-soc"): keep the distinct words, in order.
    seen: list[str] = []
    for w in words:
        if w not in seen:
            seen.append(w)
    return folder + "/" + "-".join(seen)


def pdf_links_of(page_url: str, hrefs: list[str]) -> list[str]:
    out = []
    for h in hrefs:
        h = (h or "").strip().replace("&amp;", "&")
        if not h or h.startswith(("mailto:", "tel:", "javascript:")):
            continue
        u = urljoin(page_url, h).split("#")[0]
        if urlparse(u).path.lower().endswith(".pdf"):
            out.append(u)
    return out


def select_pdfs(links: dict[str, set[str]], *, host: str, policy: PdfPolicy) -> tuple[list[PdfCandidate], Counter[str]]:
    """links: pdf url → pages that link to it. Returns the PDFs to index and a count of why the others were skipped."""
    skipped: Counter[str] = Counter()
    pats = [re.compile(p, re.I) for p in policy.exclude_patterns]
    kept: list[PdfCandidate] = []
    for url, parents in links.items():
        u = urlparse(url)
        if u.scheme != "https" or u.netloc.lower() != host.lower():
            skipped["other_domain"] += 1
            continue
        path = unquote(u.path)
        if re.search(r"/old/", path, re.I):
            skipped["superseded_old_folder"] += 1
            continue
        if any(p.search(path) for p in pats):
            skipped["excluded_by_rule"] += 1
            continue
        lang = language_of(url)
        if policy.english_only and lang:
            skipped[f"translation_{lang}"] += 1
            continue
        kept.append(PdfCandidate(url=url, parents=sorted(parents), family=_family(url), doc_date=_doc_date(path.rsplit("/", 1)[-1])))
    if policy.newest_only:
        fam: dict[str, list[PdfCandidate]] = {}
        for c in kept:
            fam.setdefault(c.family, []).append(c)
        newest: list[PdfCandidate] = []
        for group in fam.values():
            dated = [c for c in group if c.doc_date]
            if len(group) > 1 and dated:
                best = max(dated, key=lambda c: c.doc_date or date.min)
                newest.append(best)
                skipped["older_version"] += len(group) - 1
            else:
                newest.extend(group)
        kept = newest
    kept.sort(key=lambda c: (-len(c.parents), c.url))
    if len(kept) > policy.max_docs:
        skipped["over_limit"] += len(kept) - policy.max_docs
        kept = kept[: policy.max_docs]
    return kept, skipped


# --------------------------------------------------------------------------------------------- quality
@dataclass
class PageQuality:
    ok: bool
    reason: str = ""
    chars: int = 0


_TOKEN = re.compile(r"[A-Za-z]{4,}")


def stacking(page) -> float:  # type: ignore[no-untyped-def]
    """Total glyph area / area covered by glyphs. Normal text ≈ 1.1-1.2; text layers hidden behind each other (clipped
    frames, white-on-white) push it up, and then the text layer is not what a reader sees."""
    import numpy as np

    x0b, y0b, x1b, y1b = page.bbox
    w, h = int(x1b - x0b) + 2, int(y1b - y0b) + 2
    g = np.zeros((h, w), dtype=np.int32)
    tot = 0
    for c in page.chars:
        if not c["text"].strip():
            continue
        a, b = max(0, int(c["x0"] - x0b)), min(w, int(c["x1"] - x0b) + 1)
        t, u = max(0, int(c["top"] - y0b)), min(h, int(c["bottom"] - y0b) + 1)
        if b > a and u > t:
            g[t:u, a:b] += 1
            tot += (b - a) * (u - t)
    covered = int((g > 0).sum())
    return tot / covered if covered else 0.0


def text_quality(text: str, vocab: set[str] | None = None, has_images: bool = False) -> PageQuality:
    t = text.strip()
    n = len(t)
    if n < 40:
        return PageQuality(not has_images, "no_text_layer" if has_images else "", n)
    if t.count("�") / n > 0.003:
        return PageQuality(False, "replacement_glyphs", n)
    if len(re.findall(r"\(cid:\d+\)", t)) > 3:
        return PageQuality(False, "cid_codes", n)
    if len(re.findall(r"([A-Za-z])\1{3,}", t)) > 5:
        return PageQuality(False, "repeated_glyphs", n)
    if vocab:
        raw = _TOKEN.findall(t)
        # Unknown capitalised words are names (branches, cities, people): lists of them are not garbled text.
        toks = [w.lower() for w in raw if w.lower() in vocab or not w[0].isupper()]
        if len(toks) >= 30:
            known = sum(1 for w in toks if w in vocab) / len(toks)
            if known < 0.55:
                return PageQuality(False, f"garbled_text({known:.0%} known words)", n)
    return PageQuality(True, "", n)


# --------------------------------------------------------------------------------------------- reading
@dataclass
class PdfStats:
    pages: int = 0
    ocr_pages: int = 0
    bad_pages: list[tuple[int, str]] = field(default_factory=list)
    tables: int = 0


def _dedupe(page):  # type: ignore[no-untyped-def]
    """Clean the text layer in linear-ish time.

    * Repeated glyphs (fake-bold printing draws each character 2-4 times at almost the same spot) are dropped.
    * Overlays: a run of text printed across another run on almost the same baseline (a version stamp over a table
      row, two layers on top of each other) makes both unreadable when extracted together. The shorter run is lifted
      out and returned separately as its own line.

    Returns (page, overlay lines)."""
    bx0, by0, bx1, by1 = page.bbox
    drop: set[int] = set()
    chars = []
    for c in page.chars:
        cx, cy = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
        if not (bx0 <= cx <= bx1 and by0 <= cy <= by1):
            drop.add(id(c))  # off the page (print spreads keep the facing pages' text outside the crop box)
        elif c["text"].strip():
            chars.append(c)
    if not chars:
        return (page.filter(lambda o: o.get("object_type") != "char" or id(o) not in drop) if drop else page), []
    seen: set[tuple] = set()
    for c in chars:
        key = (c["text"], round(c["x0"]), round(c["top"]))
        if key in seen or (c["text"], round(c["x0"]) + 1, round(c["top"])) in seen or (c["text"], round(c["x0"]) - 1, round(c["top"])) in seen:
            drop.add(id(c))
        else:
            seen.add(key)
    # runs: chars on the same exact baseline, split at big gaps
    by_top: dict[float, list[dict]] = {}
    for c in chars:
        if id(c) not in drop:
            by_top.setdefault(round(c["top"], 1), []).append(c)
    runs: list[tuple[float, float, float, list[dict]]] = []  # top, x0, x1, chars
    for top, cs in by_top.items():
        cs.sort(key=lambda c: c["x0"])
        cur = [cs[0]]
        for c in cs[1:]:
            if c["x0"] - cur[-1]["x1"] > 2.5 * max(1.0, c["size"]):
                runs.append((top, cur[0]["x0"], cur[-1]["x1"], cur))
                cur = []
            cur.append(c)
        runs.append((top, cur[0]["x0"], cur[-1]["x1"], cur))
    runs.sort()
    overlay: list[str] = []
    lifted: set[int] = set()
    for i, (t1, a1, b1, c1) in enumerate(runs):
        for t2, a2, b2, c2 in runs[i + 1 :]:
            if t2 - t1 >= min(c1[0]["size"], c2[0]["size"]) * 0.6:
                break
            if t2 - t1 < 0.3 or min(b1, b2) - max(a1, a2) <= 2:
                continue
            short = c1 if len(c1) < len(c2) else c2
            if id(short[0]) not in lifted:
                lifted.update(id(c) for c in short)
                overlay.append("".join(c["text"] if c["text"] != " " else " " for c in short))
    drop |= lifted
    if not drop:
        return page, []
    return page.filter(lambda o: o.get("object_type") != "char" or id(o) not in drop), [_clean(t) for t in overlay if _clean(t)]


def _clean(s: str | None) -> str:
    return _WS.sub(" ", (s or "").replace(" ", " ")).strip()


def _spans(row: list[str | None]) -> list[tuple[int, int, str]]:
    """pdfplumber marks the extra columns of a merged cell as None: turn a row into (start, end, text) spans."""
    out: list[tuple[int, int, str]] = []
    for i, c in enumerate(row):
        if c is None and out:
            s0, _, t = out[-1]
            out[-1] = (s0, i + 1, t)
        else:
            out.append((i, i + 1, _clean(c)))
    return out


def _is_junk_table(rows: list[list[str | None]]) -> bool:
    cells = [_clean(c) for r in rows for c in r if c and _clean(c)]
    return not cells or sum(len(c) <= 2 for c in cells) / len(cells) > 0.6


def _rows_with_headers(rows: list[list[str | None]]) -> list[str]:
    """Rows of a well-formed table → "Label | Header: value | Header: value" sentences.

    Headers are matched to values by column span (merged cells), serial-number columns are dropped and a first cell
    that spans several rows is carried down."""
    rows = [r for r in rows if any(_clean(c) for c in r if c)]
    if len(rows) < 1:
        return []
    header_spans = _spans(rows[0])
    head_text = [t for _, _, t in header_spans if t]
    numeric = sum(bool(re.search(r"\d", t)) for t in head_text)
    has_header = len(rows) > 1 and len(head_text) >= 2 and numeric <= len(head_text) // 2

    def header_for(a: int, b: int) -> str:
        for s0, s1, t in header_spans:
            if t and s0 < b and a < s1:  # overlapping spans
                return t
        return ""

    body = rows[1:] if has_header else rows
    out = []
    last_first = ""
    for r in body:
        spans = [sp for sp in _spans(r) if sp[2] or sp[0] == 0]
        cells = [(a, b, t) for a, b, t in spans]
        # drop a leading serial number ("1", "2.", "iv)")
        if len(cells) > 2 and re.fullmatch(r"\(?[0-9ivx]{1,4}[.)]?", cells[0][2] or "", re.I):
            cells = cells[1:]
        if not cells:
            continue
        _, _, first = cells[0]
        if not first and last_first:
            first = last_first
        last_first = first or last_first
        parts = [first] if first else []
        for a, b, t in cells[1:]:
            if not t:
                continue
            h = header_for(a, b) if has_header else ""
            parts.append(f"{h}: {t}" if h and h != t else t)
        if len(parts) >= 2 or (parts and len(parts[0]) > 20):
            out.append(" | ".join(parts))
    return out


def _is_blob_table(rows: list[list[str | None]]) -> bool:
    cells = [c for r in rows for c in r if c]
    return bool(cells) and sum(c.count("\n") >= 6 for c in cells) >= 2


def _grid_rows(page, table) -> list[str]:  # type: ignore[no-untyped-def]
    """Rebuild a table whose cells are merged into tall blobs: assign words to columns by x and to visual rows by y."""
    xs = sorted({round(c[0]) for c in table.cells} | {round(c[2]) for c in table.cells})
    cols: list[tuple[float, float]] = []
    for a, b in itertools.pairwise(xs):
        if b - a > 25:
            cols.append((a, b))
    if len(cols) < 2:
        return []
    x0, top, x1, bottom = table.bbox
    bbox = (max(x0, page.bbox[0]), max(top, page.bbox[1]), min(x1, page.bbox[2]), min(bottom, page.bbox[3]))
    words = page.within_bbox(bbox).extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)

    def col_of(w: dict) -> int:
        cx = (w["x0"] + w["x1"]) / 2
        for i, (a, b) in enumerate(cols):
            if a <= cx < b:
                return i
        return len(cols) - 1

    # lines per column
    per_col: dict[int, list[tuple[float, str]]] = {}
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        ci = col_of(w)
        lines = per_col.setdefault(ci, [])
        if lines and abs(lines[-1][0] - w["top"]) < 3:
            lines[-1] = (lines[-1][0], lines[-1][1] + " " + w["text"])
        else:
            lines.append((w["top"], w["text"]))

    # label column: the column with the most non-numeric lines
    def labelish(ci: int) -> int:
        return sum(1 for _, t in per_col.get(ci, []) if not re.search(r"\d", t) and len(t) > 3)

    label_ci = max(range(len(cols)), key=labelish)
    label_lines = per_col.get(label_ci, [])
    if len(label_lines) < 4:
        return []
    heights = [b[0] - a[0] for a, b in itertools.pairwise(label_lines) if b[0] - a[0] > 0]
    lh = median(heights) if heights else 8.0
    # group label lines into logical rows: a gap larger than 1.5 line heights starts a new row
    starts: list[tuple[float, str]] = []
    prev_top = 0.0
    for top, text in label_lines:
        if starts and top - prev_top <= lh * 1.5:
            starts[-1] = (starts[-1][0], starts[-1][1] + " " + text)
        else:
            starts.append((top, text))
        prev_top = top
    value_cols = [ci for ci in range(len(cols)) if ci != label_ci and per_col.get(ci)]
    # column header: the first line of each value column that sits above the first label row
    first_top = starts[0][0]
    headers = {}
    for ci in value_cols:
        above = [t for top, t in per_col[ci] if top < first_top - 1]
        headers[ci] = " ".join(above)[:80] if above else ""
    out = []
    bounds = [s[0] for s in starts] + [float("inf")]
    for k, (top, label) in enumerate(starts):
        lo, hi = top - 2, bounds[k + 1] - 2
        vals = []
        for ci in value_cols:
            txt = " ".join(t for t0, t in per_col[ci] if lo <= t0 < hi)
            if txt:
                vals.append(f"{headers[ci]}: {txt}" if headers[ci] else txt)
        label = _clean(label)
        if vals:
            out.append(" | ".join([label, *[_clean(v) for v in vals]]))
        elif label.isupper() and len(label.split()) <= 8:
            out.append(f"## {label}")  # section heading inside the table
    return out


def _gutter(words: list[dict], width: float) -> float | None:
    """x of the empty band between two columns of prose, or None. Only prose (long lines) is split: rule-less tables
    also have empty bands between columns, and splitting those would separate labels from their values."""
    if len(words) < 80:
        return None
    bins = [0] * (int(width) + 2)
    for wd in words:
        for x in range(max(0, int(wd["x0"])), min(len(bins), int(wd["x1"]) + 1)):
            bins[x] += 1
    best = None
    lo, hi = int(width * 0.3), int(width * 0.7)
    x = lo
    while x < hi:
        if bins[x] == 0:
            y = x
            while y < hi and bins[y] == 0:
                y += 1
            if y - x >= 6 and (best is None or y - x > best[1] - best[0]):
                best = (x, y)
            x = y
        x += 1
    if best is None:
        return None
    gx = (best[0] + best[1]) / 2
    left = [wd for wd in words if wd["x1"] <= gx]
    right = [wd for wd in words if wd["x0"] >= gx]

    def words_per_line(ws: list[dict]) -> float:
        lines = {round(wd["top"] / 3) for wd in ws}
        return len(ws) / max(1, len(lines))

    if len(left) > 40 and len(right) > 40 and words_per_line(left) >= 6 and words_per_line(right) >= 6:
        return gx
    return None


def _text_blocks(page, page_no: int, exclude_bboxes: list[tuple]) -> list[Block]:  # type: ignore[no-untyped-def]
    """Non-table text: lines → paragraphs, big or all-caps short lines → headings; two-column pages read per column."""

    def outside(obj: dict) -> bool:
        cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
        return not any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in exclude_bboxes)

    p = page.filter(lambda o: o.get("object_type") != "char" or outside(o))
    w = float(page.width)
    words = p.extract_words(use_text_flow=False, extra_attrs=["size"])
    if not words:
        return []
    regions = [p]
    gx = _gutter(words, w)
    if gx is not None:
        x0, top, x1, bottom = page.bbox
        regions = [p.crop((x0, top, gx, bottom)), p.crop((gx, top, x1, bottom))]
    sizes = [x["size"] for x in words]
    body = median(sizes) if sizes else 10
    blocks: list[Block] = []
    for region in regions:
        lines = region.extract_text_lines(strip=True, return_chars=True)
        para: list[str] = []
        last_bottom = None

        def flush(para: list[str] = para) -> None:
            if para:
                blocks.append(Block(kind="text", text=_clean(" ".join(para)), page=page_no))
                para.clear()

        for ln in lines:
            text = _clean(ln["text"])
            if not text:
                continue
            size = median([c["size"] for c in ln["chars"]]) if ln.get("chars") else body
            is_heading = (size >= body * 1.25 and len(text.split()) <= 14) or (
                text.isupper() and 1 < len(text.split()) <= 10 and not re.search(r"\d{3,}", text)
            )
            if is_heading:
                flush()
                blocks.append(Block(kind="heading", text=text.title() if text.isupper() else text, level=2 if size >= body * 1.5 else 3, page=page_no))
                last_bottom = ln["bottom"]
                continue
            gap = (ln["top"] - last_bottom) if last_bottom is not None else 0
            if para and (gap > body * 0.9 or re.match(r"^(\d+[.)]|[•\-–▪●]|\(?[a-z]\))\s", text)):
                flush()
            para.append(text)
            last_bottom = ln["bottom"]
        flush()
    return blocks


def _blocks_from_ocr_lines(texts: list[str], page_no: int) -> list[Block]:
    blocks: list[Block] = []
    md_header: list[str] | None = None
    for t in texts:
        if t.startswith("#"):
            blocks.append(Block(kind="heading", text=t.lstrip("# ").strip(), level=2, page=page_no))
            md_header = None
            continue
        if t.startswith("|") and t.endswith("|"):
            cells = [_clean(c) for c in t.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            if md_header is None:
                md_header = cells
                continue
            parts = [cells[0]] + [f"{md_header[i] if i < len(md_header) else ''}: {c}".lstrip(": ") for i, c in enumerate(cells[1:], start=1) if c]
            blocks.append(Block(kind="table", text=" | ".join(p for p in parts if p), page=page_no))
            continue
        md_header = None
        blocks.append(Block(kind="text", text=t, page=page_no))
    return blocks


def _title(meta: dict, blocks: list[Block], url: str) -> str:
    t = _clean(str(meta.get("Title") or ""))
    if t and not re.match(r"(untitled|microsoft word|document\d*|slide \d+|^[\w-]+\.(docx?|pdf|indd)$)", t, re.I) and len(t) > 4:
        return t
    for b in blocks:
        if b.kind == "heading" and 4 < len(b.text) < 120:
            return b.text
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1]).rsplit(".", 1)[0]
    words = _clean(re.sub(r"[-_]+", " ", name)).split()
    half = len(words) // 2
    if half and len(words) % 2 == 0 and [w.lower() for w in words[:half]] == [w.lower() for w in words[half:]]:
        words = words[:half]  # CMS file names repeat themselves: "soc-locker-soc-locker"
    return " ".join(words).title()


def extract_pdf(
    data: bytes, url: str = "", *, ocr: OcrEngine | None = None, vocab: set[str] | None = None, max_pages: int = 60
) -> tuple[ExtractedPage, PdfStats]:
    import pdfplumber

    stats = PdfStats()
    blocks: list[Block] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        meta = pdf.metadata or {}
        stats.pages = len(pdf.pages)
        for i, raw in enumerate(pdf.pages[:max_pages], start=1):
            page, overlay = _dedupe(raw)
            page_text = page.extract_text() or ""
            q = text_quality(page_text, vocab, has_images=bool(raw.images))
            if q.ok and q.chars > 200 and (st_ratio := stacking(page)) > 1.6:
                q = PageQuality(False, f"stacked_text_layers({st_ratio:.1f}x)", q.chars)
            if not q.ok:
                stats.bad_pages.append((i, q.reason))
                if ocr is not None:
                    try:
                        png = _render(data, i - 1)
                        lang = "hi" if q.reason == "replacement_glyphs" and re.search(r"[ऀ-ॿ]", page_text) else "en"
                        lines = ocr.page_lines(png, lang=lang)
                        texts = lines_to_text(lines, page_width=max((ln.x1 for ln in lines), default=1000)) if ocr.name != "vlm" else [ln.text for ln in lines]
                        blocks.extend(_blocks_from_ocr_lines(texts, i))
                        stats.ocr_pages += 1
                    except Exception as exc:
                        log.warning("pdf.ocr_failed", url=url, page=i, error=repr(exc)[:200])
                continue
            tables = page.find_tables()
            bboxes = [t.bbox for t in tables]
            table_blocks: list[Block] = []
            for t in sorted(tables, key=lambda t: t.bbox[1]):
                rows = t.extract()
                if _is_junk_table(rows):
                    continue
                if any(len(c or "") > 400 for r in rows for c in r):
                    # Poster-style layout drawn as one giant table: reading it as text lines keeps each label with
                    # its values; cell extraction would glue unrelated columns together.
                    bboxes.remove(t.bbox)
                    continue
                lines = _grid_rows(page, t) if _is_blob_table(rows) else _rows_with_headers(rows)  # type: ignore[arg-type]
                if not lines:
                    continue
                stats.tables += 1
                tblocks = [
                    Block(kind="heading", text=ln[3:], level=3, page=i) if ln.startswith("## ") else Block(kind="table", text=ln, page=i) for ln in lines
                ]
                table_blocks.extend(tblocks)
            blocks.extend(_text_blocks(page, i, bboxes))
            blocks.extend(table_blocks)
            blocks.extend(Block(kind="text", text=t, page=i) for t in dict.fromkeys(overlay) if len(t) > 3)
    lang = "hi" if sum(len(re.findall(r"[ऀ-ॿ]", b.text)) for b in blocks) > 0.3 * max(1, sum(len(b.text) for b in blocks)) else "en"
    ex = ExtractedPage(title=_title(meta, blocks, url), canonical=None, lang=lang, noindex=False, blocks=blocks)
    return ex, stats


def _render(data: bytes, index: int, scale: float = 2.0) -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        img = doc[index].render(scale=scale).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    finally:
        doc.close()
