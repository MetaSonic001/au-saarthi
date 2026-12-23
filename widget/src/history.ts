/**
 * Chats of this visit, so a refresh, another tab or "New chat" does not lose them.
 *
 * Kept in sessionStorage only: it belongs to the tab and goes when the tab closes. Open tabs of the same site pass
 * chats to each other over a BroadcastChannel, so a page opened from an answer continues the same chat; when the last
 * tab closes nothing is left. No cookie, no localStorage, no account. Text is what was already masked before sending
 * (firewall.ts), and nothing here is ever sent to the server as history: it keeps its own record of the session.
 */
import type { Turn } from "./types";

export interface Chat {
  sid: string;
  title: string;
  at: number;
  turns: Turn[];
}
interface Stored {
  v: 1;
  chats: Chat[];
}
type Wire = { t: "hello" } | { t: "chats"; chats: Chat[] } | { t: "clear"; at: number };

const KEY = "au-saarthi-chats";
const MAX_CHATS = 10;
const MAX_TURNS = 40;
const MAX_CHARS = 1_500_000;
/** The server forgets a session four hours after its last message (session_ttl_s); so does the list. */
export const KEEP_MS = 4 * 60 * 60 * 1000;

const isTurn = (x: any): x is Turn => !!x && typeof x.id === "string" && (x.role === "user" || x.role === "assistant") && typeof x.text === "string";
const isChat = (x: any): x is Chat =>
  !!x && typeof x.sid === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(x.sid) && typeof x.title === "string" && typeof x.at === "number" && Array.isArray(x.turns) && x.turns.every(isTurn);

/** Finished turns only, without what belongs to the moment they arrived. */
export function settled(turns: Turn[]): Turn[] {
  const out: Turn[] = [];
  for (const { id, role, text, answer, notice, pending, error } of turns) {
    if (pending || error || (role === "assistant" && !answer)) continue;
    out.push({ id, role, text, ...(answer ? { answer } : {}), ...(notice ? { notice } : {}) });
  }
  return out.slice(-MAX_TURNS);
}

export function merge(a: Chat[], b: Chat[], now = Date.now()): Chat[] {
  const by = new Map<string, Chat>();
  for (const c of [...a, ...b]) {
    const old = by.get(c.sid);
    if (now - c.at < KEEP_MS && (!old || c.at > old.at)) by.set(c.sid, c);
  }
  return [...by.values()].sort((x, y) => y.at - x.at).slice(0, MAX_CHATS);
}

export class ChatHistory {
  private chats: Chat[] = [];
  private channel: BroadcastChannel | null = null;
  private clearedAt = 0;

  /** `onChange` runs when another tab sends something new. */
  constructor(private onChange: (chats: Chat[], cleared: boolean) => void = () => undefined) {
    this.chats = this.read();
    try {
      this.channel = new BroadcastChannel(KEY);
      this.channel.onmessage = (e: MessageEvent<Wire>) => this.receive(e.data);
      this.channel.postMessage({ t: "hello" });
    } catch {
      this.channel = null; // no channel: this tab keeps its own chats
    }
  }

  list(): Chat[] {
    return merge(this.chats, []);
  }

  save(sid: string, turns: Turn[], now = Date.now()): void {
    const kept = settled(turns);
    const first = kept.find((x) => x.role === "user")?.text ?? kept[0]?.answer?.cards[0]?.title;
    if (!first) return;
    const old = this.chats.find((c) => c.sid === sid);
    if (old && JSON.stringify(old.turns) === JSON.stringify(kept)) return; // opening a chat does not make it newer
    const chat: Chat = { sid, title: old?.title ?? first.slice(0, 90), at: now, turns: kept };
    this.chats = merge([chat], this.chats, now);
    this.write();
    this.post({ t: "chats", chats: [chat] });
  }

  /** Forget every chat, in this tab and the others. */
  clear(): void {
    this.chats = [];
    this.clearedAt = Date.now();
    this.write();
    this.post({ t: "clear", at: this.clearedAt });
  }

  close(): void {
    this.channel?.close();
  }

  private receive(m: Wire): void {
    if (m?.t === "hello") {
      if (this.chats.length) this.post({ t: "chats", chats: this.list() });
    } else if (m?.t === "clear") {
      this.chats = [];
      this.clearedAt = Date.now();
      this.write();
      this.onChange([], true);
    } else if (m?.t === "chats" && Array.isArray(m.chats)) {
      const before = JSON.stringify(this.chats.map((c) => [c.sid, c.at]));
      this.chats = merge(this.chats, m.chats.filter((c) => isChat(c) && c.at > this.clearedAt));
      if (JSON.stringify(this.chats.map((c) => [c.sid, c.at])) === before) return;
      this.write();
      this.onChange(this.list(), false);
    }
  }

  private post(m: Wire): void {
    try {
      this.channel?.postMessage(m);
    } catch {
      /* channel closed */
    }
  }

  private read(): Chat[] {
    try {
      const d = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as Stored | null;
      return d?.v === 1 && Array.isArray(d.chats) ? merge(d.chats.filter(isChat), []) : [];
    } catch {
      return [];
    }
  }

  private write(): void {
    let keep = this.chats;
    while (true) {
      try {
        if (!keep.length) return sessionStorage.removeItem(KEY);
        const text = JSON.stringify({ v: 1, chats: keep } satisfies Stored);
        if (text.length > MAX_CHARS && keep.length > 1) throw new Error("too large");
        return sessionStorage.setItem(KEY, text);
      } catch {
        if (keep.length <= 1) return; // storage blocked or full: the chat still works, it just won't survive a refresh
        keep = keep.slice(0, -1); // drop the oldest
      }
    }
  }
}
