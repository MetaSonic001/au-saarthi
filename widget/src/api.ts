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
  /** The next part of the answer. The server has already checked it; the full answer that follows replaces it all. */
  onText?: (text: string) => void;
  signal?: AbortSignal;
  /** One id per question asked; sent again only to continue the same question. */
  requestId?: string;
}

/** Thin client for the versioned public API (/v1). */
export type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export type ApiErrorCode = "rate_limit" | "timeout" | "network" | "server" | "closed" | "journey" | "voice";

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

  /** Asks once. Streams progress and resolves with the verified answer. Only a lost connection is asked again, as plain
   * JSON and with the same request_id, so the server continues the same run instead of starting a second one. */
  async ask(o: AskOptions): Promise<Answer> {
    const body = JSON.stringify({
      question: o.question,
      session_id: o.sessionId,
      lang: o.lang,
      page_url: o.pageUrl,
      simple: !!o.simple,
      request_id: o.requestId ?? newRequestId(),
      test_session: testSession() || undefined,
    });
    let r: Response;
    try {
      r = await this.fetch(this.url("/v1/chat/stream"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
        signal: o.signal,
        credentials: "omit",
      });
    } catch (err) {
      return await this.askAgain(body, err, o.signal);
    }
    if (r.status === 429) throw new ApiError("Too many questions in a short time. Please wait a moment.", 429, "rate_limit");
    if (r.status === 503) throw new ApiError("Saarthi is busy right now. Please try again in a few seconds.", 503, "server");
    if (!r.ok && r.status < 500) throw new ApiError("Saarthi couldn't answer right now. Please try again.", r.status, "server");
    if (!r.ok || !r.body) return await this.askAgain(body, null, o.signal); // a proxy that does not pass streams

    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      let part: ReadableStreamReadResult<Uint8Array>;
      try {
        part = await reader.read();
      } catch (err) {
        return await this.askAgain(body, err, o.signal);
      }
      if (part.done) return await this.askAgain(body, null, o.signal); // closed before the answer
      buf += dec.decode(part.value, { stream: true });
      let i: number;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const ev = parseSse(buf.slice(0, i));
        buf = buf.slice(i + 2);
        if (ev?.type === "answer") return ev.answer as Answer;
        if (ev?.type === "error") throw new ApiError(ev.message || "Something went wrong.", 500, ev.code === "timeout" ? "timeout" : "server");
        // Progress only: anything unknown is ignored, and a fault in showing it never touches the question.
        if (ev?.type === "status") quietly(() => o.onStatus?.(String(ev.stage)));
        else if (ev?.type === "text") quietly(() => o.onText?.(String(ev.text ?? "")));
        else if (ev?.type === "sources") quietly(() => o.onSources?.((ev.pages || []) as SourcePreview[]));
      }
    }
  }

  private askAgain(body: string, err: unknown, signal?: AbortSignal): Promise<Answer> {
    if (signal?.aborted || (err as Error)?.name === "AbortError") throw err ?? new DOMException("Aborted", "AbortError");
    return this.askJson(body, signal);
  }

  private async askJson(body: string, signal?: AbortSignal): Promise<Answer> {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    let r: Response;
    try {
      r = await this.fetch(this.url("/v1/chat"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
        signal,
        credentials: "omit",
      });
    } catch (err) {
      if ((err as Error)?.name === "AbortError" || signal?.aborted) throw err;
      throw new ApiError("Couldn't reach Saarthi right now. Please try again.", 0, "network");
    }
    if (r.status === 429) throw new ApiError("Too many questions in a short time. Please wait a moment.", 429, "rate_limit");
    if (r.status === 504) throw new ApiError("This is taking longer than usual. Please try again.", 504, "timeout");
    if (!r.ok) throw new ApiError("Saarthi couldn't answer right now. Please try again.", r.status, "server");
    return (await r.json()) as Answer;
  }

  /** "Wrong page": the user picks another page we listed (or none). Reviewed by AU's team before anything changes. */
  async pageFeedback(interactionId: string, chosenUrl: string | null) {
    return this.post("/v1/feedback/page", { interaction_id: interactionId, chosen_url: chosenUrl });
  }

  async feedback(interactionId: string, rating: 1 | -1, note?: string) {
    await this.post("/v1/feedback", { interaction_id: interactionId, rating, note });
  }

  async event(
    type: "click" | "not_now" | "citation_open" | "highlight" | "journey_start" | "copy" | "share" | "calc_change" | "source_expand",
    interactionId: string,
    sessionId: string,
    actionId?: string,
  ) {
    await this.post("/v1/events", { type, interaction_id: interactionId, action_id: actionId, session_id: sessionId }).catch(() => undefined);
  }

  /** The steps (questions and tap options) of a guided journey. */
  async journeyCard(id: string, lang: Lang): Promise<Card> {
    const r = await this.fetch(this.url(`/v1/journeys/${encodeURIComponent(id)}?lang=${lang}`), { credentials: "omit" });
    if (!r.ok) throw new ApiError("This guided journey isn't available right now.", r.status, "journey");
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
    if (!r.ok) throw new ApiError("Couldn't understand the audio. Please try again or type.", r.status, "voice");
    return r.json();
  }

  private async post(path: string, data: unknown) {
    const r = await this.fetch(this.url(path), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data), credentials: "omit" });
    if (!r.ok) throw new ApiError(`request failed (${r.status})`, r.status, r.status === 429 ? "rate_limit" : "server");
    return r.json();
  }
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public code: ApiErrorCode = "server") {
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

function quietly(show: () => void): void {
  try {
    show();
  } catch (err) {
    console.warn("Saarthi: could not show progress", err);
  }
}

export function newRequestId(): string {
  try {
    return crypto.randomUUID().replace(/-/g, "");
  } catch {
    return Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
}

/** The console's test session this tab belongs to: opened with ?saarthi_test=<code>, kept while the tab is open. */
export function testSession(): string {
  try {
    const asked = new URLSearchParams(location.search).get("saarthi_test");
    if (asked !== null) sessionStorage.setItem("sa-test", /^[a-z0-9]{4,16}$/.test(asked) ? asked : "");
    return sessionStorage.getItem("sa-test") || "";
  } catch {
    return "";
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

/** Continue an earlier chat of this visit: a refresh then stays on it. */
export function useSession(sid: string): void {
  try {
    sessionStorage.setItem("au-saarthi-sid", sid);
  } catch {
    /* storage blocked */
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
