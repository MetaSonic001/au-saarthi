import { describe, expect, it } from "vitest";
import { purgeLegacyHistory } from "../src/privacy";

describe("nothing about the chat is kept in the browser", () => {
  it("removes chats saved by an earlier build", () => {
    localStorage.setItem("au_saarthi_chats_v1", "{\"v\":1,\"iv\":\"x\",\"ct\":\"y\"}");
    localStorage.setItem("host-site-key", "keep");
    purgeLegacyHistory();
    expect(localStorage.getItem("au_saarthi_chats_v1")).toBeNull();
    expect(localStorage.getItem("host-site-key")).toBe("keep"); // never touches the host site's own data
  });

  it("the widget source has no chat-history storage left", async () => {
    const files = import.meta.glob("../src/**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
    const offenders = Object.entries(files)
      .filter(([path]) => !path.endsWith("privacy.ts"))
      .filter(([, src]) => /localStorage\.setItem|indexedDB\.open|chrome\.storage\.local\.set\([^)]*chat/i.test(src))
      .map(([path]) => path);
    expect(offenders).toEqual([]);
  });
});
