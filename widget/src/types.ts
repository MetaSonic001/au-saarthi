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

export interface Card {
  type: "rate_highlight" | "fd_calculator" | "rd_calculator" | "comparison" | "checklist" | "steps" | "channels" | "eligibility" | "sources" | "journey" | "journeys" | "products" | "chooser" | "table" | "calculation" | "conditions";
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
  journeys?: { id: string; title: string }[];
  notices: string[];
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
  /** Arrived in this view (revealed sentence by sentence); false for replies restored from earlier. */
  fresh?: boolean;
  id: string;
  role: "user" | "assistant";
  text: string;
  answer?: Answer;
  pending?: string; // status stage while working
  reading?: SourcePreview[]; // pages being read while the answer is checked
  speak?: boolean; // read this reply aloud when it arrives
  error?: string;
  /** A one-off note shown on this reply only (e.g. "we removed your OTP before sending"). */
  notice?: string;
}
