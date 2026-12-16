// @vitest-environment happy-dom
import { beforeAll, beforeEach, describe, expect, it } from "vitest";
import { archiveChat, clearChats, deleteChat, loadChats, sanitizeTurns } from "../src/storage";

const map = new Map<string, string>();
beforeAll(() => {
  if (typeof globalThis.localStorage?.clear !== "function") {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: {
        getItem: (k: string) => map.get(k) ?? null,
        setItem: (k: string, v: string) => void map.set(k, String(v)),
        removeItem: (k: string) => void map.delete(k),
        clear: () => map.clear(),
      },
    });
  }
});

describe("secure local chat storage", () => {
  beforeEach(async () => {
    localStorage.clear();
    await clearChats();
  });

  it("masks credentials and strips pending flags before storing", () => {
    const clean = sanitizeTurns([
      { id: "1", role: "user", text: "My OTP is 482913 and card 4111 2222 3333 4444" },
      { id: "2", role: "assistant", text: "", pending: "searching" },
      { id: "3", role: "assistant", text: "Check FD rates safely." },
    ]);
    expect(clean).toHaveLength(2);
    expect(clean[0].text).not.toContain("482913");
    expect(clean[0].text).toContain("[OTP hidden]");
    expect(clean[0].text).toContain("[number hidden]");
    expect(clean[1].text).toBe("Check FD rates safely.");
  });

  it("encrypts stored chats in localStorage (no plaintext persisted) and round-trips", async () => {
    await archiveChat({
      id: "chat_1",
      lang: "en",
      turns: [
        { id: "u1", role: "user", text: "Senior citizen FD rate for 2 years" },
        { id: "a1", role: "assistant", text: "Senior citizens earn 7.50% p.a." },
      ],
    });
    const raw = localStorage.getItem("au_saarthi_chats_v1");
    expect(raw).toBeTruthy();
    expect(raw).not.toContain("Senior citizen");
    expect(raw).not.toContain("7.50%");
    const parsed = JSON.parse(raw!);
    expect(parsed.v).toBe(1);
    expect(typeof parsed.iv).toBe("string");
    expect(typeof parsed.ct).toBe("string");

    const list = await loadChats();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe("chat_1");
    expect(list[0].turns[1].text).toBe("Senior citizens earn 7.50% p.a.");
  });

  it("supports deleting individual chats and clearing all saved chats", async () => {
    await archiveChat({ id: "c1", lang: "en", turns: [{ id: "1", role: "user", text: "Chat one" }] });
    await archiveChat({ id: "c2", lang: "hi", turns: [{ id: "2", role: "user", text: "Chat two" }] });
    let list = await deleteChat("c1");
    expect(list.map((x) => x.id)).toEqual(["c2"]);
    await clearChats();
    list = await loadChats();
    expect(list).toHaveLength(0);
  });
});
