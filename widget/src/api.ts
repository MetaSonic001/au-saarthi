import type { Answer, Card, Lang, SourcePreview, WidgetConfig } from "./types";

export interface AskOptions {
  question: string;
  sessionId: string;
  lang: Lang | "auto";
  pageUrl?: string;
  simple?: boolean;
  onStatus?: (stage: string) => void;
  /** The pages being read, sent before the answer is checked. */
  onSources?: (pages: SourcePreview[]) => void;
  signal?: AbortSignal;
}

/** Thin client for the versioned public API (/v1). */
export type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export class SaarthiApi {
  private fetch: FetchLike;

  /** `fetchImpl` lets a host route requests elsewhere, e.g. the demo extension's background worker. */
  constructor(public base: string, fetchImpl?: FetchLike) {
    this.base = base.replace(/\/$/, "");
    this.fetch = fetchImpl ?? ((u, i) => fetch(u, i));
  }

  private url(path: string) {
    return `${this.base}${path}`;
  }

  async config(pageUrl?: string): Promise<WidgetConfig> {
    const q = pageUrl ? `?page_url=${encodeURIComponent(pageUrl)}` : "";
    const r = await this.fetch(this.url(`/v1/widget/config${q}`), { credentials: "omit" });
    if (!r.ok) throw new Error(`config ${r.status}`);
    return r.json();
  }

  /** Streams status events, resolves with the verified answer. Falls back to plain JSON if streaming fails. */
  async ask(o: AskOptions): Promise<Answer> {
    const body = JSON.stringify({ question: o.question, session_id: o.sessionId, lang: o.lang, page_url: o.pageUrl, simple: !!o.simple });
    const r = await this.fetch(this.url("/v1/chat/stream"), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
      signal: o.signal,
      credentials: "omit",
    });
    if (r.status === 429) throw new ApiError("Too many questions in a short time. Please wait a moment.", 429);
    if (!r.ok || !r.body) throw new ApiError("Saarthi couldn't answer right now. Please try again.", r.status);
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, i);
        buf = buf.slice(i + 2);
        const ev = parseSse(raw);
        if (!ev) continue;
        if (ev.type === "status") o.onStatus?.(ev.stage);
        else if (ev.type === "sources") o.onSources?.((ev.pages || []) as SourcePreview[]);
        else if (ev.type === "answer") return ev.answer as Answer;
        else if (ev.type === "error") throw new ApiError(ev.message || "Something went wrong.", 500);
      }
    }
    throw new ApiError("The connection closed before the answer arrived.", 0);
  }

  /** "Wrong page": the user picks another page we listed (or none). Reviewed by AU's team before anything changes. */
  async pageFeedback(interactionId: string, chosenUrl: string | null) {
    return this.post("/v1/feedback/page", { interaction_id: interactionId, chosen_url: chosenUrl });
  }

  async feedback(interactionId: string, rating: 1 | -1, note?: string) {
    await this.post("/v1/feedback", { interaction_id: interactionId, rating, note });
  }

  async event(type: "click" | "not_now" | "citation_open" | "highlight" | "journey_start", interactionId: string, sessionId: string, actionId?: string) {
    await this.post("/v1/events", { type, interaction_id: interactionId, action_id: actionId, session_id: sessionId }).catch(() => undefined);
  }

  /** The steps (questions and tap options) of a guided journey. */
  async journeyCard(id: string, lang: Lang): Promise<Card> {
    const r = await this.fetch(this.url(`/v1/journeys/${encodeURIComponent(id)}?lang=${lang}`), { credentials: "omit" });
    if (!r.ok) throw new ApiError("This guided journey isn't available right now.", r.status);
    return r.json();
  }

  /** Result of a guided journey: a regular answer with product, calculator and checklist cards. */
  async journey(id: string, answers: Record<string, string>, lang: Lang, sessionId: string): Promise<Answer> {
    return this.post("/v1/journey", { id, answers, lang, session_id: sessionId });
  }

  async eligibility(answers: Record<string, string>, lang: Lang, sessionId: string) {
    return this.post("/v1/eligibility", { answers, lang, session_id: sessionId });
  }

  async source(sentenceId: string): Promise<{ url: string; title: string; section: string; crawled_at: string; sentences: { id: string; text: string; cited: boolean }[] }> {
    const r = await this.fetch(this.url(`/v1/sources/${encodeURIComponent(sentenceId)}`), { credentials: "omit" });
    if (!r.ok) throw new Error(`source ${r.status}`);
    return r.json();
  }

  async transcribe(audio: Blob, lang: Lang | "auto", sessionId: string): Promise<{ text: string; masked: string[] }> {
    const fd = new FormData();
    fd.append("audio", audio, "speech.webm");
    fd.append("lang", lang);
    fd.append("session_id", sessionId);
    const r = await this.fetch(this.url("/v1/voice/transcribe"), { method: "POST", body: fd, credentials: "omit" });
    if (!r.ok) throw new ApiError("Couldn't understand the audio. Please try again or type.", r.status);
    return r.json();
  }

  private async post(path: string, data: unknown) {
    const r = await this.fetch(this.url(path), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data), credentials: "omit" });
    if (!r.ok) throw new ApiError(`request failed (${r.status})`, r.status);
    return r.json();
  }
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

export function parseSse(raw: string): any | null {
  const data = raw
    .split("\n")
    .filter((l) => l.startsWith("data:"))
    .map((l) => l.slice(5).trimStart())
    .join("\n");
  if (!data) return null;
  try {
    return JSON.parse(data);
  } catch {
    return null;
  }
}

/** Anonymous, per-tab session id. No cookies, nothing personal. */
export function newSessionId(): string {
  const k = "au-saarthi-sid";
  let v: string;
  try {
    v = crypto.randomUUID().replace(/-/g, "");
    sessionStorage.setItem(k, v);
    return v;
  } catch {
    return Math.random().toString(36).slice(2);
  }
}

export function sessionId(): string {
  const k = "au-saarthi-sid";
  try {
    let v = sessionStorage.getItem(k);
    if (!v) {
      v = crypto.randomUUID().replace(/-/g, "");
      sessionStorage.setItem(k, v);
    }
    return v;
  } catch {
    return Math.random().toString(36).slice(2);
  }
}
