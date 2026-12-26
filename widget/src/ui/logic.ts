/** Small, pure helpers for the answer layout and calculator math (unit-testable without DOM). */
import type { ActionButton, Answer, Citation, JourneyOffer, Lang, PageHit, ScheduleRow, Suggestion } from "../types";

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
  journey: JourneyOffer | null;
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

/** The first step of a journey still to be asked; the number of steps when everything is known. */
export function nextStep(steps: { id: string }[], answers: Record<string, string>): number {
  const i = steps.findIndex((s) => !answers[s.id]);
  return i < 0 ? steps.length : i;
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

export type TextBlock =
  | { kind: "p"; text: string }
  | { kind: "h"; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "quote"; text: string }
  | { kind: "code"; text: string }
  | { kind: "hr" }
  | { kind: "table"; headers: string[]; rows: string[][] };

function isSepRow(line: string): boolean {
  const t = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells = t.split("|").map((c) => c.trim());
  return cells.length >= 2 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function splitPipeRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

/**
 * Answer text as structured blocks: paragraphs, headings, unordered/ordered lists, blockquotes,
 * fenced code blocks, horizontal rules, and inline markdown tables. Preserves valid inline markdown
 * (**bold**, *italic*, _italic_, __bold__, `code`, ~~strike~~, [label](url)) for renderInline.
 */
export function textBlocks(text: string): TextBlock[] {
  const out: TextBlock[] = [];
  const normLine = (s: string) => s.replace(/\s{2,}/g, " ").trim();
  // Models sometimes put bullets on one line ("…rate [1]. - The penalty…"): give each its own line.
  const src = String(text ?? "")
    .replace(/\r\n/g, "\n")
    .replace(/([.!?।\]:])[ \t]+[-•][ \t]+(?=\S)/g, "$1\n- ");
  const lines = src.split("\n");
  let para: string[] = [];
  let ul: string[] = [];
  let ol: string[] = [];
  let quote: string[] = [];
  const flushP = () => {
    if (para.length) out.push({ kind: "p", text: normLine(para.join(" ")) });
    para = [];
  };
  const flushUl = () => {
    if (ul.length) out.push({ kind: "ul", items: ul });
    ul = [];
  };
  const flushOl = () => {
    if (ol.length) out.push({ kind: "ol", items: ol });
    ol = [];
  };
  const flushQuote = () => {
    if (quote.length) out.push({ kind: "quote", text: normLine(quote.join(" ")) });
    quote = [];
  };
  const flushAll = () => {
    flushP();
    flushUl();
    flushOl();
    flushQuote();
  };

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const line = raw.trim();
    if (!line) {
      flushAll();
      continue;
    }
    // Fenced code block.
    if (line.startsWith("```")) {
      flushAll();
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        body.push(lines[i]);
        i += 1;
      }
      const code = body.join("\n").trimEnd();
      if (code) out.push({ kind: "code", text: code });
      continue;
    }
    // Horizontal rule.
    if (/^(?:---+|\*\*\*+|___+)$/.test(line)) {
      flushAll();
      out.push({ kind: "hr" });
      continue;
    }
    // Heading (even mid-paragraph).
    const mh = /^#{1,6}\s+(.+)$/.exec(line);
    if (mh) {
      flushAll();
      const htxt = normLine(mh[1].replace(/\s+#+$/, ""));
      if (htxt) out.push({ kind: "h", text: htxt });
      continue;
    }
    // Markdown pipe table detection: header line + separator line (|---|---|) + body rows.
    if (line.includes("|") && i + 1 < lines.length && isSepRow(lines[i + 1])) {
      flushAll();
      const headers = splitPipeRow(line).map(normLine);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length) {
        const rl = lines[i].trim();
        if (!rl || !rl.includes("|")) {
          i -= 1;
          break;
        }
        rows.push(splitPipeRow(rl).map(normLine));
        i += 1;
      }
      if (headers.length && rows.length) out.push({ kind: "table", headers, rows });
      continue;
    }
    // Blockquote.
    const mq = /^>\s?(.*)$/.exec(line);
    if (mq) {
      flushP();
      flushUl();
      flushOl();
      if (mq[1].trim()) quote.push(mq[1].trim());
      continue;
    }
    // Ordered list item (allows indentation).
    const mo = /^\s*\d{1,2}[.)]\s+(.*)$/.exec(raw);
    if (mo) {
      flushP();
      flushUl();
      flushQuote();
      ol.push(normLine(mo[1]));
      continue;
    }
    // Unordered list item (allows indentation).
    const mu = /^\s*[-•*·–]\s+(.*)$/.exec(raw);
    if (mu) {
      flushP();
      flushOl();
      flushQuote();
      ul.push(normLine(mu[1]));
      continue;
    }
    flushUl();
    flushOl();
    flushQuote();
    para.push(line);
  }
  flushAll();

  return out.filter((b) => {
    if (b.kind === "p" || b.kind === "h" || b.kind === "quote" || b.kind === "code") return !!b.text;
    if (b.kind === "table") return b.headers.length > 0 && b.rows.length > 0;
    if (b.kind === "hr") return true;
    return b.items.length > 0;
  });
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
 * (per annum): 3.50%"; shown as "7 Days to 1 Month · Interest Rates (per annum) 3.50%".
 */
export function readableQuote(q: string): string {
  if (!q.includes(" | ")) return q;
  const cells = q.split(" | ").map((c) => c.trim());
  const first = cells[0].includes(":") ? cells[0].split(":").slice(1).join(":").trim() : cells[0];
  return [first, ...cells.slice(1).map((c) => c.replace(/:\s*/, " "))].join(" · ");
}

/** Clean SEO page titles for display ("Get High Savings Account Interest Rates In 2026" → "Savings Account Interest Rates"). */
export function cleanTitle(title: string): string {
  const t = String(title ?? "").trim();
  const cleaned = t
    .replace(/^(?:get|earn|find|check|explore|know|open|apply for)\s+(?:high|best|latest|top|attractive|highest)?\s*/i, "")
    .replace(/\s+(?:in|for)\s+20\d{2}(?:\s*[-–]\s*\d{2,4})?\s*$/i, "")
    .replace(/\s*\|\s*AU\s+Small\s+Finance\s+Bank.*$/i, "")
    .replace(/\s*[-–—]\s*AU\s+Small\s+Finance\s+Bank.*$/i, "")
    .trim();
  return cleaned.length >= 6 ? cleaned : t;
}

const STOP_SECTIONS = new Set(["the", "and", "page", "home", "contents", "index", "table", "menu", "info"]);

/** Hide trivial or stopword section labels like "the" (UX-14). */
export function cleanSectionLabel(section: string | undefined): string {
  const last = (section || "").split(/[›>]/).map((s) => s.trim()).filter(Boolean).slice(-1)[0] || "";
  const cleaned = last
    .replace(/^\s*[\w.]{1,4}[.)]\s+/, "")
    .replace(/\*+/g, "")
    .replace(/\s*\(.*$/, "")
    .trim();
  if (cleaned.length < 4 || STOP_SECTIONS.has(cleaned.toLowerCase())) return "";
  return cleaned;
}

/** Fix ungrammatical "1 days"/"1 months"/"1 years" and localize tenure bands cleanly for Hindi. */
export function localizeTenure(tenure: string, lang: Lang): string {
  let s = String(tenure ?? "").trim();
  if (!s) return "";
  // Fix singular/plural grammar from source tables ("1 days" → "1 day").
  s = s
    .replace(/\b1\s+days\b/gi, "1 day")
    .replace(/\b1\s+months\b/gi, "1 month")
    .replace(/\b1\s+years\b/gi, "1 year");
  if (lang === "hi") {
    s = s
      .replace(/\b(\d+)\s+years?\b/gi, "$1 वर्ष")
      .replace(/\b(\d+)\s+months?\b/gi, "$1 महीने")
      .replace(/\b(\d+)\s+days?\b/gi, "$1 दिन")
      .replace(/\b1\s+महीने\b/g, "1 महीना")
      .replace(/\bto\b/gi, "से")
      .replace(/\band above\b/gi, "और अधिक")
      .replace(/\bbelow\b/gi, "से कम")
      .replace(/\bless than\b/gi, "से कम");
  }
  return s;
}

/** Format an effective date string in natural order ("10 Jun 2026 से लागू" for Hindi, "w.e.f. 10 Jun 2026" for EN). */
export function formatEffective(eff: string | null | undefined, lang: Lang): string {
  if (!eff) return "";
  const trimmed = String(eff).trim();
  if (!trimmed) return "";
  if (lang === "hi") return `${trimmed} से लागू`;
  return `w.e.f. ${trimmed}`;
}

/** Locale-aware short date formatting. */
export function formatDate(iso: string | null | undefined, lang: Lang): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { day: "numeric", month: "short" });
}

/** Compact Indian currency helper for slider hints ("₹1 lakh", "₹12.5 lakh", "₹2 Cr"). */
export function compactInrHint(n: number): string {
  if (!Number.isFinite(n)) return "";
  if (n >= 10000000) {
    const cr = n / 10000000;
    return `₹${Number.isInteger(cr) ? cr : cr.toFixed(2).replace(/\.?0+$/, "")} Cr`;
  }
  if (n >= 100000) {
    const l = n / 100000;
    return `₹${Number.isInteger(l) ? l : l.toFixed(2).replace(/\.?0+$/, "")} lakh`;
  }
  return `₹${Math.round(n).toLocaleString("en-IN")}`;
}

/** Exact INR formatting with optional decimals. */
export function formatInr(n: number, decimals = 0): string {
  if (!Number.isFinite(n)) return "—";
  return (
    "₹" +
    (decimals > 0
      ? n.toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
      : Math.round(n).toLocaleString("en-IN"))
  );
}

/** Detect whether a table cell string looks numeric/currency/percentage for right-aligned tabular display. */
export function isNumericCell(s: string): boolean {
  const t = stripSourceIds(s).trim();
  if (!t || t === "—" || t === "-") return false;
  return /^[₹+\-]?\s*[\d,]+(?:\.\d+)?\s*(?:%|p\.a\.|\/mo|\/qtr|\/yr|cr|lakh)?[*^†#]*$/i.test(t);
}

/** Retail FD max allowed on the < ₹3 Crore table (CALC-02). */
export const RETAIL_FD_MAX = 29_999_999;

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

/** Discounted monthly payout rate derived from quarterly compounding rate (audit 02 §6.3). */
export function discountedMonthlyRate(quarterlyRatePct: number): number {
  return 12 * (Math.pow(1 + quarterlyRatePct / 400, 1 / 3) - 1) * 100;
}

/** Periodic FD payout for monthly, quarterly, half-yearly or annual modes. */
export function fdPayout(
  amount: number,
  ratePct: number,
  mode: "monthly" | "quarterly" | "half_yearly" | "annual",
  opts: { isPublishedMonthlyRate?: boolean } = {},
): number {
  if (mode === "monthly") {
    const r = opts.isPublishedMonthlyRate ? ratePct : discountedMonthlyRate(ratePct);
    return (amount * r) / 100 / 12;
  }
  if (mode === "quarterly") return (amount * ratePct) / 400;
  if (mode === "half_yearly") return (amount * ratePct) / 200;
  return (amount * ratePct) / 100;
}

/** Sum over instalments of (1 + r/400)^(months invested / 3): IBA quarterly compounding, as AU's RD terms state. */
export function rdFactor(rate: number, months: number): number {
  const m = Math.max(0, Math.round(months));
  if (!m) return 0;
  let f = 0;
  for (let k = 1; k <= m; k++) f += Math.pow(1 + rate / 400, k / 3);
  return f;
}

export function rdMaturity(monthly: number, rate: number, months: number): { maturity: number; principal: number; interest: number } {
  const m = Math.max(1, Math.round(months));
  const maturity = monthly * rdFactor(rate, m);
  const principal = monthly * m;
  return { maturity, principal, interest: maturity - principal };
}

export function rdGoalMonthly(target: number, rate: number, months: number): { monthly: number; paidIn: number; interest: number } {
  const m = Math.max(1, Math.round(months));
  const f = rdFactor(rate, m);
  const monthly = f > 0 ? target / f : target / m;
  const paidIn = monthly * m;
  return { monthly, paidIn, interest: target - paidIn };
}

/** Reducing-balance EMI + optional amortisation schedule (rolls up yearly when months > 24). */
export function emiCalc(principal: number, annualRatePct: number, months: number): { emi: number; totalPayable: number; totalInterest: number; schedule: ScheduleRow[] } {
  const n = Math.max(1, Math.round(months));
  const i = annualRatePct / 1200;
  const emi = i <= 0 ? principal / n : (principal * i * Math.pow(1 + i, n)) / (Math.pow(1 + i, n) - 1);
  const totalPayable = emi * n;
  const totalInterest = totalPayable - principal;
  const monthly: ScheduleRow[] = [];
  let bal = principal;
  for (let k = 1; k <= n; k++) {
    const interest = bal * i;
    const prin = k === n ? bal : emi - interest;
    const closing = Math.max(0, bal - prin);
    monthly.push({
      period: k,
      label: `Month ${k}`,
      opening: bal,
      deposit_or_emi: prin + interest,
      principal: prin,
      interest,
      closing,
    });
    bal = closing;
  }
  if (n <= 24) {
    return { emi, totalPayable, totalInterest, schedule: monthly };
  }
  const yearly: ScheduleRow[] = [];
  for (let y = 0; y < Math.ceil(n / 12); y++) {
    const slice = monthly.slice(y * 12, (y + 1) * 12);
    if (!slice.length) break;
    yearly.push({
      period: `Y${y + 1}`,
      label: `Year ${y + 1}`,
      opening: slice[0].opening,
      deposit_or_emi: slice.reduce((s, r) => s + (r.deposit_or_emi ?? 0), 0),
      principal: slice.reduce((s, r) => s + (r.principal ?? 0), 0),
      interest: slice.reduce((s, r) => s + r.interest, 0),
      closing: slice[slice.length - 1].closing,
    });
  }
  return { emi, totalPayable, totalInterest, schedule: yearly };
}

export interface SavingsSlab {
  lo: number;
  hi: number | null;
  rate: number;
  label?: string;
}

/** AU's published retail incremental savings account slabs (used as fallback when interactive.slabs is omitted). */
export const DEFAULT_SAVINGS_SLABS: SavingsSlab[] = [
  { lo: 0, hi: 100_000, rate: 2.5, label: "Below ₹1L" },
  { lo: 100_000, hi: 300_000, rate: 2.5, label: "₹1L – ₹3L" },
  { lo: 300_000, hi: 500_000, rate: 2.75, label: "₹3L – ₹5L" },
  { lo: 500_000, hi: 1_000_000, rate: 3.5, label: "₹5L – ₹10L" },
  { lo: 1_000_000, hi: 250_000_000, rate: 6.5, label: "₹10L – ₹25Cr" },
  { lo: 250_000_000, hi: 1_000_000_000, rate: 6.75, label: "₹25Cr – ₹100Cr" },
];

/** Incremental slab savings account interest (daily balance × actual/365, monthly 30-day credit). */
export function savingsInterestCalc(
  balance: number,
  slabs: SavingsSlab[] = DEFAULT_SAVINGS_SLABS,
): { annualInterest: number; monthlyInterest: number; effectiveRate: number; schedule: ScheduleRow[] } {
  const b = Math.max(0, balance);
  let annual = 0;
  const schedule: ScheduleRow[] = [];
  slabs.forEach((s, idx) => {
    const upper = s.hi === null ? b : Math.min(b, s.hi);
    const slice = Math.max(0, upper - s.lo);
    if (slice <= 0) return;
    const interest = (slice * s.rate) / 100;
    annual += interest;
    schedule.push({
      period: idx + 1,
      label: s.label || `${compactInrHint(s.lo)} – ${s.hi ? compactInrHint(s.hi) : "above"}`,
      principal: slice,
      rate_pct: s.rate,
      interest,
    });
  });
  return {
    annualInterest: annual,
    monthlyInterest: (annual * 30) / 365,
    effectiveRate: b > 0 ? (annual / b) * 100 : 0,
    schedule,
  };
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
 * up after its sentence's closing punctuation, never between words or right after a number mid-sentence.
 */
export function claims(block: string): Claim[] {
  const out: Claim[] = [];
  let buf = "";
  let carryBold = false;
  let pending: number[] = [];
  const flush = () => {
    if (buf.trim() || pending.length) {
      let text = buf.replace(/^\*\*\s+/, "**").trim();
      const boldCount = (text.match(/\*\*/g) ?? []).length;
      if (boldCount % 2 === 1) {
        text = `${text}**`;
        carryBold = true;
      }
      out.push({ text, cites: [...new Set(pending)] });
    }
    buf = carryBold ? "**" : "";
    carryBold = false;
    pending = [];
  };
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
  // A table appears whole: half a table is a line of raw "|" marks.
  const inTable = (at: number) => text.slice(0, at).trimEnd().split("\n").pop()!.trim().startsWith("|") && text.slice(at).trimStart().startsWith("|");
  while ((m = re.exec(text))) {
    const at = m.index + m[0].length;
    const line = text.slice(text.lastIndexOf("\n", at - 1) + 1, at).trim();
    if (!inTable(at) && !(line.startsWith("|") && m[0] !== "\n")) out.push(at);
  }
  if (!out.length || out[out.length - 1] < text.length) out.push(text.length);
  return out;
}
