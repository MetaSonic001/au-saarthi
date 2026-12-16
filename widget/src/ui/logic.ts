/** Small, pure helpers for the answer layout (kept apart from the components so they can be unit-tested). */
import type { ActionButton, Answer, Citation, PageHit, Suggestion } from "../types";

/** Raw model source ids ("[S12]", "[S4, S7]") must never reach the customer. */
export function stripSourceIds(s: unknown): string {
  return String(s ?? "")
    .replace(/\s*\[\s*S\d+(?:\s*[,;]\s*S?\d+)*\s*\]/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

export interface OfferPlan {
  /** The one main button under the answer (AU's start page or product page). */
  primary: ActionButton | null;
  suggestion: Suggestion | null;
  journey: { id: string; title: string } | null;
}

/**
 * At most one offer per answer: the main button if there is one; otherwise a suggestion; otherwise a guided
 * journey chip. Channel buttons (official help lines) are not offers and are handled separately.
 */
export function offerPlan(a: Pick<Answer, "actions" | "suggestion" | "journeys">, dismissed: Set<string> = new Set()): OfferPlan {
  const primary = a.actions.find((b) => b.kind !== "channel" && !dismissed.has(b.id)) ?? null;
  if (primary) return { primary, suggestion: null, journey: null };
  const sug = a.suggestion && !(a.suggestion.action && dismissed.has(a.suggestion.action.id)) ? a.suggestion : null;
  if (sug) return { primary: null, suggestion: sug, journey: null };
  const journey = (a.journeys ?? []).find((o) => !dismissed.has(`journey:${o.id}`)) ?? null;
  return { primary: null, suggestion: null, journey };
}

/** A suggestion is shown once per chat: later answers carrying the same text drop it. */
export function dedupeSuggestion(a: Answer, seen: Set<string>): Answer {
  const key = a.suggestion ? a.suggestion.action?.id || a.suggestion.text.trim().toLowerCase() : "";
  if (!key) return a;
  if (seen.has(key)) return { ...a, suggestion: null };
  seen.add(key);
  return a;
}

/** Pages behind the "Sources (N)" row: cited pages count once; other pages are those not already cited. */
export function sourcePages(citations: Citation[], pages: PageHit[] = []): { count: number; extra: PageHit[] } {
  const cited = new Set(citations.map((c) => c.url));
  const extra: PageHit[] = [];
  const seen = new Set<string>();
  for (const p of pages) {
    if (cited.has(p.url) || seen.has(p.url)) continue;
    seen.add(p.url);
    extra.push(p);
  }
  return { count: cited.size + extra.length, extra };
}

/**
 * Scroll position that puts a turn at the top of the message log (ChatGPT-style), and the spacer height the
 * log needs below its content so that position is reachable even when the answer is short.
 */
export function scrollToTurn(log: { clientHeight: number; scrollHeight: number }, turnTop: number, spacer: number, gap = 8) {
  const top = Math.max(0, turnTop - gap);
  const contentBelow = log.scrollHeight - spacer - top;
  return { top, spacer: Math.max(0, log.clientHeight - contentBelow) };
}

export type TextBlock = { kind: "p"; text: string } | { kind: "ul"; items: string[] };

/**
 * Answer text as blocks the widget renders: paragraphs and bullet lists only. "- ", "•", "*" and "1." / "1)"
 * line starts become list items; stray markdown ("#", single "*", backticks) is dropped so it never shows raw.
 */
export function textBlocks(text: string): TextBlock[] {
  const out: TextBlock[] = [];
  const clean = (s: string) =>
    s
      .replace(/^#{1,6}\s*/, "")
      .replace(/(\*\*[^*\n]+?\*\*)|[*`]/g, (_m, bold) => bold ?? "")
      .replace(/\s{2,}/g, " ")
      .trim();
  // Models sometimes put bullets on one line ("…rate [1]. - The penalty…"): give each its own line.
  const src = String(text ?? "").replace(/([.!?।\]])[ \t]+[-•][ \t]+(?=\S)/g, "$1\n- ");
  for (const block of src.split(/\n{2,}/)) {
    let para: string[] = [];
    let items: string[] = [];
    const flushP = () => {
      if (para.length) out.push({ kind: "p", text: clean(para.join(" ")) });
      para = [];
    };
    const flushL = () => {
      if (items.length) out.push({ kind: "ul", items });
      items = [];
    };
    for (const raw of block.split("\n")) {
      const line = raw.trim();
      if (!line) continue;
      const m = /^(?:[-•*·–]|\d{1,2}[.)])\s+(.*)$/.exec(line);
      if (m) {
        flushP();
        items.push(clean(m[1]));
      } else {
        flushL();
        para.push(line);
      }
    }
    flushP();
    flushL();
  }
  return out.filter((b) => (b.kind === "p" ? b.text : b.items.length));
}

/** Citations grouped by page, in order of first use: one compact row per page, its quoted lines under it. */
export function citationsByPage(
  citations: Citation[],
): { url: string; title: string; kind?: string; updated?: string | null; effective?: string | null; items: Citation[] }[] {
  const groups = new Map<string, { url: string; title: string; kind?: string; updated?: string | null; effective?: string | null; items: Citation[] }>();
  for (const c of citations) {
    const g = groups.get(c.url) ?? { url: c.url, title: c.title, kind: c.kind, updated: c.last_crawled, effective: c.effective, items: [] };
    g.items.push(c);
    groups.set(c.url, g);
  }
  return [...groups.values()];
}

/**
 * A quoted source line as a person reads it. Table rows are indexed as "Tenures: 7 Days to 1 Month | Interest Rates
 * (per annum): 3.50%"; shown as "7 Days to 1 Month · Interest Rates (per annum) 3.50%". Display only: the quote
 * used for highlighting on AU's page is unchanged.
 */
export function readableQuote(q: string): string {
  if (!q.includes(" | ")) return q;
  const cells = q.split(" | ").map((c) => c.trim());
  const first = cells[0].includes(":") ? cells[0].split(":").slice(1).join(":").trim() : cells[0];
  return [first, ...cells.slice(1).map((c) => c.replace(/:\s*/, " "))].join(" · ");
}

/** One row of an AU rate table as the server sends it for the calculator (tenure band in months). */
export interface RateBand {
  lo: number;
  hi: number;
  rate: number;
  rate_text: string;
  tenure: string;
  n: number; // compounding periods a year implied by AU's annualized yield; 0 = simple interest
  cite?: number | null;
}

/** The band that holds `months` (a band's upper end belongs to it, as in "6 Months 1 Day to 12 Months"). */
export function bandFor(table: RateBand[] | undefined, months: number): RateBand | null {
  if (!table?.length) return null;
  return table.find((r) => months >= r.lo - 1e-6 && months <= r.hi + 1e-6) ?? null;
}

/** The highest-rate band (the "best rate" chip). */
export function bestBand(table: RateBand[] | undefined): RateBand | null {
  if (!table?.length) return null;
  return table.reduce((a, b) => (b.rate > a.rate ? b : a));
}

/** Maturity of a lump sum, as the backend computes it: whole compounding periods compound, any part-period is simple. */
export function fdMaturity(amount: number, rate: number, months: number, n: number): number {
  const years = months / 12;
  if (!n) return amount * (1 + (rate / 100) * years);
  const periods = Math.floor(years * n + 1e-9);
  const grown = amount * Math.pow(1 + rate / 100 / n, periods);
  return grown * (1 + (rate / 100) * (years - periods / n));
}

export interface Claim {
  text: string;
  cites: number[];
}

// "p.a." / "Rs." / "e.g." end with a dot but don't end a sentence.
const ABBREV = /(?:\bp\.a|\bRs|\be\.g|\bi\.e|\bapprox|\bNo|\bnos|\bvs|\betc|\bSr|\bMr|\bMs|\bDr|\bSt)\.$/i;

/** Where the first sentence of `s` ends (index after its punctuation), or -1. */
function sentenceEnd(s: string): number {
  const re = /[.!?।]["')*\]]*(?=\s|$)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(s))) {
    const upto = s.slice(0, m.index + 1);
    if (ABBREV.test(upto)) continue;
    return m.index + m[0].length;
  }
  return -1;
}

function endsSentence(s: string): boolean {
  const t = s.trimEnd();
  const m = /[.!?।]["')*\]]*$/.exec(t);
  return !!m && !ABBREV.test(t.slice(0, m.index + 1));
}

/**
 * One paragraph or bullet as claims: each sentence with the sources the model cited for it. A citation always ends
 * up after its sentence's closing punctuation, never between words or right after a number mid-sentence ("7.25% [1]
 * p.a." shows the chip after "p.a. … ."), so the sentence reads without interruption and the chip stays beside it.
 */
export function claims(block: string): Claim[] {
  const out: Claim[] = [];
  let buf = "";
  let pending: number[] = [];
  const flush = () => {
    if (buf.trim() || pending.length) out.push({ text: buf.trim(), cites: [...new Set(pending)] });
    buf = "";
    pending = [];
  };
  // Plain text between citation groups: close the waiting claim at the first sentence end.
  const addText = (s: string) => {
    while (pending.length && s) {
      const end = sentenceEnd(s);
      if (end < 0) break;
      buf += s.slice(0, end);
      s = s.slice(end);
      flush();
    }
    buf += s;
  };
  const re = /(?:\s*\[\d+\])+/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(block))) {
    addText(block.slice(last, m.index));
    const ns = [...m[0].matchAll(/\d+/g)].map((x) => Number(x[0]));
    last = m.index + m[0].length;
    // "rate [1]." → the punctuation belongs to the sentence, before the chip.
    const punct = /^[.!?।,;:]+/.exec(block.slice(last));
    if (punct) {
      buf += punct[0];
      last += punct[0].length;
    }
    pending.push(...ns);
    if (endsSentence(buf)) flush();
  }
  addText(block.slice(last));
  flush();
  return out.filter((c) => c.text || c.cites.length);
}

/** Show at most `max` citation numbers for one claim; the rest collapse into "+N". */
export function capCites(ns: number[], max = 2): { shown: number[]; more: number } {
  const uniq = [...new Set(ns)];
  return { shown: uniq.slice(0, max), more: Math.max(0, uniq.length - max) };
}

/**
 * Where the answer may pause while it is revealed: after each sentence (and each line), never inside "[1]" or a
 * number like "7.25%". The last step is the whole text.
 */
export function revealSteps(text: string): number[] {
  const out: number[] = [];
  const re = /[.!?।](?:\s*\[\d+\])*(?=\s|$)|\n/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) out.push(m.index + m[0].length);
  if (!out.length || out[out.length - 1] < text.length) out.push(text.length);
  return out;
}
