import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { SaarthiApi } from "../src/api";
import { stageText } from "../src/i18n";

const ANSWER = `data: {"type":"answer","answer":{"text":"ok"}}\n\n`;
const stream = (...parts: string[]) => new Response(parts.join(""), { headers: { "content-type": "text/event-stream" } });

function pythonFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? pythonFiles(p) : p.endsWith(".py") ? [p] : [];
  });
}

describe("progress steps", () => {
  it("has wording for every step the server sends", () => {
    const src = pythonFiles(resolve(process.cwd(), "../backend/src/saarthi")).map((p) => readFileSync(p, "utf-8")).join("\n");
    const stages = [...src.matchAll(/"type": "status", "stage": "(\w+)"/g)].map((m) => m[1]);
    expect(stages).toContain("calculating");
    for (const s of new Set(stages)) expect(stageText(s, "hi"), s).not.toBe(stageText("a-step-from-a-newer-server", "hi"));
  });

  it("asks once, even when showing a step fails", async () => {
    const body = `data: {"type":"status","stage":"calculating"}\n\ndata: {"type":"answer","answer":{"text":"ok"}}\n\n`;
    const fetch = vi.fn(async () => new Response(body, { headers: { "content-type": "text/event-stream" } }));
    vi.stubGlobal("fetch", fetch);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const api = new SaarthiApi("http://localhost");
    const a = await api.ask({ question: "q", sessionId: "s", lang: "en", onStatus: () => { throw new TypeError("no wording"); } } as any);
    expect(a.text).toBe("ok");
    expect(fetch).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });

  it("ignores events and steps it does not know", async () => {
    const seen: string[] = [];
    const fetch = vi.fn(async () => stream(`data: {"type":"new-kind"}\n\n`, `data: {"type":"status","stage":"new-step"}\n\n`, `not an event\n\n`, ANSWER));
    const a = await new SaarthiApi("", fetch).ask({ question: "q", sessionId: "s", lang: "en", onStatus: (x) => seen.push(x) });
    expect([a.text, seen, fetch.mock.calls.length]).toEqual(["ok", ["new-step"], 1]);
  });

  it("passes on the checked parts of an answer, and the full answer replaces them", async () => {
    const parts: string[] = [];
    const fetch = vi.fn(async () => stream(`data: {"type":"text","text":"The fee is ₹499. [1] "}\n\n`, `data: {"type":"text","text":"It can be waived."}\n\n`, ANSWER));
    const a = await new SaarthiApi("", fetch).ask({ question: "q", sessionId: "s", lang: "en", onText: (x) => parts.push(x) });
    expect([a.text, parts]).toEqual(["ok", ["The fee is ₹499. [1] ", "It can be waived."]]);
  });

  it("asks again only when the connection is lost, with the same id", async () => {
    const lost = new ReadableStream({ start: (c) => c.error(new TypeError("network")) });
    for (const first of [() => new Response(lost), () => stream(`data: {"type":"status","stage":"searching"}\n\n`), () => Promise.reject(new TypeError("network"))]) {
      const ids: string[] = [];
      const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
        ids.push(JSON.parse(String(init?.body)).request_id);
        return ids.length === 1 ? await first() : Response.json({ text: "ok" });
      });
      expect((await new SaarthiApi("", fetch).ask({ question: "q", sessionId: "s", lang: "en" })).text).toBe("ok");
      expect(ids.length).toBe(2);
      expect(ids[0]).toBeTruthy();
      expect(ids[1]).toBe(ids[0]);
    }
  });

  it("does not ask again after an error from the server", async () => {
    for (const r of [() => stream(`data: {"type":"error","message":"no"}\n\n`), () => new Response("", { status: 422 })]) {
      const fetch = vi.fn(async () => r());
      await expect(new SaarthiApi("", fetch).ask({ question: "q", sessionId: "s", lang: "en" })).rejects.toThrow();
      expect(fetch).toHaveBeenCalledTimes(1);
    }
  });
});
