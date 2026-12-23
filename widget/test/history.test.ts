import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatHistory, KEEP_MS, merge, settled } from "../src/history";

class Channel {
  static all: Channel[] = [];
  onmessage: ((e: any) => void) | null = null;
  constructor(public name: string) {
    Channel.all.push(this);
  }
  postMessage(data: any) {
    for (const c of [...Channel.all]) if (c !== this && c.name === this.name) c.onmessage?.({ data: structuredClone(data) });
  }
  close() {
    Channel.all = Channel.all.filter((c) => c !== this);
  }
}
const answer = (text: string) => ({ status: "answered", text, cards: [], actions: [], citations: [] }) as any;
const talk = (q: string) => [
  { id: q + "u", role: "user" as const, text: q },
  { id: q, role: "assistant" as const, text: "ok", answer: answer("ok"), fresh: true, speak: true },
];

describe("chats of this visit", () => {
  beforeEach(() => {
    Channel.all = [];
    vi.stubGlobal("BroadcastChannel", Channel);
    sessionStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("survives a refresh, newest first", () => {
    const h = new ChatHistory();
    h.save("a", talk("first"), Date.now() - 1000);
    h.save("b", talk("second"));
    const again = new ChatHistory();
    expect(again.list().map((c) => c.title)).toEqual(["second", "first"]);
    expect(again.list()[0].turns).toHaveLength(2);
  });

  it("keeps finished turns only and drops read-aloud and reveal flags", () => {
    const s = settled([...talk("q"), { id: "p", role: "assistant", text: "", pending: "searching" }, { id: "e", role: "assistant", text: "", error: "x" }]);
    expect(s).toHaveLength(2);
    expect(s[1]).not.toHaveProperty("speak");
    expect(s[1]).not.toHaveProperty("fresh");
  });

  it("a new tab receives the chats of the open one, and later updates", () => {
    const one = new ChatHistory();
    one.save("a", talk("hello"));
    sessionStorage.clear(); // the second tab starts with its own empty storage
    const seen: number[] = [];
    const two = new ChatHistory((c) => seen.push(c.length));
    expect(two.list().map((c) => c.sid)).toEqual(["a"]);
    one.save("a", [...talk("hello"), ...talk("more")], Date.now() + 5);
    expect(two.list()[0].turns).toHaveLength(4);
    expect(seen).toHaveLength(2);
  });

  it("clearing empties every tab and the storage", () => {
    const one = new ChatHistory();
    let cleared = false;
    const two = new ChatHistory((_c, gone) => (cleared = gone));
    one.save("a", talk("hello"));
    one.clear();
    expect(two.list()).toEqual([]);
    expect(cleared).toBe(true);
    expect(sessionStorage.getItem("au-saarthi-chats")).toBeNull();
  });

  it("forgets chats older than the server's own memory, and ignores malformed data", () => {
    const old = { sid: "a", title: "t", at: Date.now() - KEEP_MS - 1, turns: [] };
    expect(merge([old], [])).toEqual([]);
    sessionStorage.setItem("au-saarthi-chats", '{"v":1,"chats":[{"sid":"<x>","turns":"no"}]}');
    expect(new ChatHistory().list()).toEqual([]);
  });

  it("never uses storage that outlives the tab", () => {
    const files = import.meta.glob("../src/**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
    expect(Object.entries(files).filter(([, s]) => /localStorage\.setItem|document\.cookie\s*=/.test(s))).toEqual([]);
  });
});
