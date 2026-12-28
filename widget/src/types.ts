export type Lang = "en" | "hi" | "hinglish";
export type Status = "answered" | "not_found" | "redirected" | "refused" | "search_only";

export interface Citation {
  n: number;
  sentence_id: string;
  url: string;
  title: string;
  section: string;
  quote: string;
  last_crawled: string | null;
  highlight_url: string;
  kind?: "page" | "pdf" | "blog";
  pdf_page?: number;
  published?: string | null;
  /** The "w.e.f." date the cited rate table gives itself. */
  effective?: string | null;
}

export interface CitationRef {
  n: number;
  url: string;
  title: string;
  section?: string;
  quote: string;
  effective?: string | null;
  highlight_url?: string;
}

export interface ScheduleRow {
  period: number | string;
  label?: string;
  opening?: number | null;
  deposit_or_emi?: number | null;
  principal?: number | null;
  interest: number;
  closing?: number | null;
  rate_pct?: number | null;
  note?: string;
}

export interface CalcRateUsed {
  value: number;
  text: string;
  tenure_band?: string;
  compounding?: number;
  effective?: string | null;
  source?: CitationRef | null;
}

export interface CalcTaxAndSafety {
  estimated_tds?: number | null;
  tds_threshold?: number | null;
  tds_rate?: number | null;
  form_15gh_eligible_note?: string | null;
  dicgc_covered?: boolean | null;
  dicgc_excess?: number | null;
  note?: string | null;
}

export interface CalcAlternative {
  label: string;
  detail: string;
  gain?: string | number | null;
  months?: number;
  rate_pct?: number;
  years?: number; // the same loan over another tenure
}

export interface CalcInteractive {
  kind: "fd" | "rd" | "emi" | "savings" | string;
  mode?: string;
  amount?: number;
  monthly?: number;
  target?: number;
  months?: number;
  rate?: number;
  rate_text?: string;
  rate_min?: number;
  rate_max?: number;
  category?: string;
  max_amount?: number;
  min_amount?: number;
  compounding?: number;
  table?: { lo: number; hi: number; rate: number; rate_text: string; tenure: string; n: number; cite?: number | null }[];
  table_senior?: { lo: number; hi: number; rate: number; rate_text: string; tenure: string; n: number; cite?: number | null }[];
  table_monthly?: { lo: number; hi: number; rate: number; rate_text: string; tenure: string; n: number; cite?: number | null }[];
  slabs?: { lo: number; hi: number | null; rate: number; label?: string; flat_above?: boolean }[];
  [k: string]: any;
}

export type CalculatorKind =
  | "fd_cumulative"
  | "fd_payout"
  | "rd"
  | "rd_goal"
  | "emi"
  | "loan_eligibility"
  | "savings_interest"
  | "goal_planner"
  | "fd_vs_rd"
  | "maturity_date"
  | "fd_ladder"
  | "premature_withdrawal"
  | "tds"
  | "expression"
  | "loan_prepayment"
  | "post_tax_return"
  | "effective_yield"
  | "real_return"
  | "simple_compound"
  | "loan_budget"
  | "purchase_plan"
  | "loan_options"
  | "gold_loan"
  | "study_loan"
  | "sip";

/** Unified calculator output contract mirroring backend/src/saarthi/calculators/schemas.py (audit 02 §6.2). */
export interface CalcResult {
  calculator: CalculatorKind;
  title: string;
  inputs: Record<string, any>;
  rate_used?: CalcRateUsed | null;
  summary: Record<string, any>;
  schedule?: ScheduleRow[];
  tax_and_safety?: CalcTaxAndSafety;
  alternatives?: CalcAlternative[];
  assumptions?: string[];
  disclaimer: string;
  citations?: CitationRef[];
  interactive?: CalcInteractive | null;
  /** Headline figures already labelled in each language (planning tools). */
  kpis?: { label: Partial<Record<Lang, string>> & { en: string }; value: string }[];
}

export interface TableCardSource {
  n?: number | null;
  cite?: number | null;
  title?: string;
  url?: string;
  effective?: string | null;
}

export type TableCell = string | { text: string };

export interface TableObjectRow {
  cells: TableCell[];
  cite?: number | null;
  highlight?: boolean;
}

export type TableNote = string | { text: string; cite?: number | null };

/** Shared table card data contract. */
export interface TableCardData {
  columns: string[];
  rows: string[][] | TableObjectRow[];
  caption?: string;
  source?: TableCardSource | null;
  notes?: TableNote[];
  highlight_row?: number | null;
}

export interface ActionButton {
  id: string;
  label: string;
  url: string;
  kind: "primary" | "secondary" | "channel";
  description?: string;
  /** start = opens AU's own application journey; learn = an AU information page */
  role?: "start" | "learn" | "";
  product?: string;
}

export type CardType =
  | "rate_highlight"
  | "fd_calculator"
  | "rd_calculator"
  | "calc_result"
  | "table"
  | "comparison"
  | "conditions"
  | "checklist"
  | "steps"
  | "channels"
  | "eligibility"
  | "sources"
  | "journey"
  | "journeys"
  | "products"
  | "chooser";

export interface Card {
  type: CardType | (string & {});
  title: string;
  data: any;
}

export interface Suggestion {
  text: string;
  citation_n: number | null;
  action: ActionButton | null;
}

export interface SearchResult {
  title: string;
  url: string;
  snippet: string;
  section: string;
  highlight_url: string;
}

export interface PageHit {
  rank: number;
  url: string;
  title: string;
  section: string;
  snippet: string;
  sentence_id: string;
  highlight_url: string;
  score: number;
  cited: boolean;
  pinned: boolean;
  kind?: "page" | "pdf" | "blog";
  pdf_page?: number;
}

/** A guided journey offered with an answer; `known` holds the steps the conversation has already answered. */
export interface JourneyOffer {
  id: string;
  title: string;
  known?: Record<string, string>;
}

export interface Answer {
  status: Status;
  intent: string;
  lang: Lang;
  text: string;
  simple: string | null;
  citations: Citation[];
  cards: Card[];
  actions: ActionButton[];
  suggestion: Suggestion | null;
  followups: string[];
  /** Guided journeys offered as a next step. "goals" opens the list of all journeys. */
  journeys?: JourneyOffer[];
  notices: string[];
  /** Set only when the server hid something: the question as it was kept. */
  question_masked?: string | null;
  search_results: SearchResult[];
  pages?: PageHit[];
  conflicts: { id: string; key: string; values: { value: string; url: string; sentence: string }[] }[];
  interaction_id: string;
  verified: boolean;
  timings_ms: Record<string, number>;
}

export interface WidgetConfig {
  config_version: number;
  generation: boolean;
  voice_input: boolean;
  voice_output?: boolean;
  server_stt: boolean;
  disclosure: Record<string, string>;
  prompts: string[];
  prompts_by_lang?: Partial<Record<"en" | "hi" | "hinglish", string[]>>;
  journeys?: { id: string; title: Record<string, string> | string }[];
  human: { label: string; url: string };
}

export interface SourcePreview {
  title: string;
  url: string;
  section?: string;
}

export interface Turn {
  /** Arrived in this view (revealed subtly); false for replies restored from earlier. */
  fresh?: boolean;
  id: string;
  role: "user" | "assistant";
  text: string;
  answer?: Answer;
  pending?: string; // status stage while working
  /** The checked part of an answer that is still being written. */
  writing?: string;
  reading?: SourcePreview[]; // pages being read while the answer is checked
  speak?: boolean; // read this reply aloud when it arrives
  error?: string;
  /** Original question that failed so Retry can re-ask it. */
  retryQuestion?: string;
  retryOpts?: { simple?: boolean; voice?: boolean; requestId?: string };
}
