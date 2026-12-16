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
  for (const block of String(text ?? "").split(/\n{2,}/)) {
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
export function citationsByPage(citations: Citation[]): { url: string; title: string; kind?: string; updated?: string | null; items: Citation[] }[] {
  const groups = new Map<string, { url: string; title: string; kind?: string; updated?: string | null; items: Citation[] }>();
  for (const c of citations) {
    const g = groups.get(c.url) ?? { url: c.url, title: c.title, kind: c.kind, updated: c.last_crawled, items: [] };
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
