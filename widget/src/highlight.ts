/**
 * On-page highlighting. When the widget runs on the cited page itself (installed on AU's site), it finds the
 * quoted sentence in the live DOM and marks it. Browsers with Text Fragments support also highlight natively
 * via the `:~:text=` part of the link; this covers the rest and lets us style + scroll consistently.
 */

const MARK_ATTR = "data-saarthi-mark";

function norm(s: string): string {
  return s.replace(/\s+/g, " ").replace(/[‘’]/g, "'").replace(/[“”]/g, '"').trim().toLowerCase();
}

/** Find the text of `quote` (or its first ~8 words for long sentences / table rows) in `root`. */
export function findRange(root: Node, quote: string, doc: Document = document): Range | null {
  const target = norm(quote);
  if (!target) return null;
  const candidates = [target, target.split(" ").slice(0, 8).join(" ")].filter((x) => x.length >= 6);
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      const p = (n as Text).parentElement;
      if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(p.tagName) || p.closest("au-saarthi")) return NodeFilter.FILTER_REJECT;
      return n.nodeValue && n.nodeValue.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
    },
  });
  const nodes: Text[] = [];
  const starts: number[] = [];
  let flat = "";
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n as Text;
    const piece = norm(t.nodeValue || "");
    if (!piece) continue;
    if (flat) flat += " ";
    starts.push(flat.length);
    nodes.push(t);
    flat += piece;
  }
  for (const c of candidates) {
    const at = flat.indexOf(c);
    if (at < 0) continue;
    const end = at + c.length;
    const locate = (pos: number, isEnd: boolean): [Text, number] => {
      let i = starts.length - 1;
      while (i > 0 && starts[i] > pos - (isEnd ? 1 : 0)) i--;
      const node = nodes[i];
      const local = Math.min(pos - starts[i], (node.nodeValue || "").length);
      return [node, mapOffset(node.nodeValue || "", local)];
    };
    const [sn, so] = locate(at, false);
    const [en, eo] = locate(end, true);
    const r = doc.createRange();
    r.setStart(sn, so);
    r.setEnd(en, Math.max(eo, en === sn ? so + 1 : 0));
    return r;
  }
  return null;
}

/** Map an offset in whitespace-collapsed text back to the raw text node offset. */
function mapOffset(raw: string, collapsedOffset: number): number {
  let seen = 0;
  let i = 0;
  while (i < raw.length && /\s/.test(raw[i])) i++;
  let prevSpace = false;
  for (; i < raw.length; i++) {
    if (seen >= collapsedOffset) return i;
    const sp = /\s/.test(raw[i]);
    if (sp && prevSpace) continue;
    prevSpace = sp;
    seen++;
  }
  return raw.length;
}

const OPENED_ATTR = "data-saarthi-opened";

/**
 * The cited line may sit in a collapsed FAQ answer, a closed <details>, an inactive tab or behind "See all".
 * Open each hidden ancestor (inline styles, remembered so clearHighlights can put the page back).
 */
/**
 * Scroll the line to the middle of the screen, and once more if the page moved it afterwards (an opened FAQ,
 * lazy images or a sticky header shifting the layout while the smooth scroll ran).
 */
function bringIntoView(el: Element) {
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  const win = el.ownerDocument.defaultView || window;
  win.setTimeout(() => {
    const r = el.getBoundingClientRect();
    if (r.top < 60 || r.bottom > win.innerHeight - 20) el.scrollIntoView({ behavior: "smooth", block: "center" });
  }, 700);
}

export function reveal(el: Element) {
  const win = el.ownerDocument.defaultView || window;
  for (let e: Element | null = el; e && e !== el.ownerDocument.body; e = e.parentElement) {
    if (e instanceof HTMLDetailsElement && !e.open) {
      e.setAttribute(OPENED_ATTR, "details");
      e.open = true;
      continue;
    }
    const h = e as HTMLElement;
    const cs = win.getComputedStyle(h);
    const collapsed = cs.display === "none" || cs.visibility === "hidden" || h.hidden || ((cs.overflow !== "visible" || cs.overflowY !== "visible") && h.offsetHeight === 0 && h.scrollHeight > 0) || (parseFloat(cs.maxHeight) === 0);
    if (!collapsed) continue;
    if (!h.hasAttribute(OPENED_ATTR)) h.setAttribute(OPENED_ATTR, h.style.cssText);
    h.hidden = false;
    h.removeAttribute("aria-hidden");
    if (cs.display === "none") h.style.setProperty("display", h.tagName === "SPAN" ? "inline" : "block", "important");
    if (cs.visibility === "hidden") h.style.setProperty("visibility", "visible", "important");
    h.style.setProperty("height", "auto", "important");
    h.style.setProperty("max-height", "none", "important");
    h.style.setProperty("opacity", "1", "important");
  }
}

function unreveal(doc: Document) {
  doc.querySelectorAll(`[${OPENED_ATTR}]`).forEach((e) => {
    const v = e.getAttribute(OPENED_ATTR) || "";
    if (v === "details") (e as HTMLDetailsElement).open = false;
    else (e as HTMLElement).style.cssText = v;
    e.removeAttribute(OPENED_ATTR);
  });
}

export function clearHighlights(doc: Document = document) {
  unreveal(doc);
  doc.querySelectorAll(`mark[${MARK_ATTR}]`).forEach((m) => {
    const parent = m.parentNode;
    if (!parent) return;
    while (m.firstChild) parent.insertBefore(m.firstChild, m);
    parent.removeChild(m);
    parent.normalize();
  });
}

const ROW_ATTR = "data-saarthi-row";

/** Rows are indexed as "Header: value | Header: value"; return the cell values, or null for ordinary sentences. */
export function rowValues(quote: string): string[] | null {
  const parts = quote.split(" | ");
  if (parts.length < 2 || !parts.every((p) => p.includes(":"))) return null;
  return parts.map((p) => norm(p.slice(p.indexOf(":") + 1))).filter((v) => v.length > 0);
}

/** The visible <tr> whose cells contain every value (so "24 months | 7.50% | 7.71%" picks the senior-citizen table). */
export function findRow(quote: string, doc: Document = document): HTMLTableRowElement | null {
  const values = rowValues(quote);
  if (!values) return null;
  let best: HTMLTableRowElement | null = null;
  for (const tr of Array.from(doc.querySelectorAll("tr"))) {
    if (tr.closest("au-saarthi,[data-saarthi-host]")) continue;
    const cells = Array.from(tr.querySelectorAll("th,td")).map((c) => norm(c.textContent || ""));
    if (!values.every((v) => cells.some((c) => c === v || c.includes(v)))) continue;
    const visible = (tr as HTMLElement).getClientRects().length > 0;
    if (visible) return tr;
    best = best || tr;
  }
  return best;
}

function clearRows(doc: Document) {
  doc.querySelectorAll(`[${ROW_ATTR}]`).forEach((el) => {
    (el as HTMLElement).style.cssText = el.getAttribute(ROW_ATTR) || "";
    el.removeAttribute(ROW_ATTR);
  });
}

/** Wrap the range in <mark> elements (one per text node), scroll it into view and focus it for screen readers. */
/** Remove every Saarthi mark and row highlight, so an old citation never stays lit beside a new answer. */
export function clearPage(doc: Document = document) {
  clearHighlights(doc);
  clearRows(doc);
}

export function highlightQuote(quote: string, doc: Document = document): boolean {
  clearHighlights(doc);
  clearRows(doc);
  const row = findRow(quote, doc);
  if (row) {
    row.setAttribute(ROW_ATTR, row.style.cssText);
    row.style.cssText += ";background:#ffe08a;outline:3px solid #f2b705;outline-offset:-1px;scroll-margin:120px;";
    row.setAttribute("tabindex", "-1");
    reveal(row);
    bringIntoView(row);
    row.focus({ preventScroll: true });
    return true;
  }
  const range = rowValues(quote) ? null : findRange(doc.body, quote, doc);
  if (!range) return false;
  const marks: HTMLElement[] = [];
  const walker = doc.createTreeWalker(range.commonAncestorContainer, NodeFilter.SHOW_TEXT);
  const texts: Text[] = [];
  if (range.commonAncestorContainer.nodeType === Node.TEXT_NODE) texts.push(range.commonAncestorContainer as Text);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) if (range.intersectsNode(n)) texts.push(n as Text);
  for (const t of texts) {
    const start = t === range.startContainer ? range.startOffset : 0;
    const end = t === range.endContainer ? range.endOffset : (t.nodeValue || "").length;
    if (end <= start) continue;
    const mid = t.splitText(start);
    mid.splitText(end - start);
    const mark = doc.createElement("mark");
    mark.setAttribute(MARK_ATTR, "");
    mark.setAttribute("tabindex", "-1");
    mark.style.cssText = "background:#ffe08a;color:inherit;border-radius:3px;box-shadow:0 0 0 3px #ffe08a;scroll-margin:120px;";
    mid.parentNode!.insertBefore(mark, mid);
    mark.appendChild(mid);
    marks.push(mark);
  }
  if (!marks.length) return false;
  reveal(marks[0]);
  bringIntoView(marks[0]);
  marks[0].focus({ preventScroll: true });
  return true;
}

/** Same-site link? Then we can highlight in place instead of opening a new tab. */
export function isSamePage(url: string, current: string = location.href): boolean {
  try {
    const u = new URL(url, current);
    const c = new URL(current);
    return u.host === c.host && u.pathname.replace(/\/$/, "") === c.pathname.replace(/\/$/, "");
  } catch {
    return false;
  }
}

/** On page load: `#saarthi=<sentence-id>` means "highlight what the assistant cited". */
export function pendingHighlightId(hash: string = location.hash): string | null {
  const m = /saarthi=([^:&]+)/.exec(hash);
  return m ? decodeURIComponent(m[1]) : null;
}
