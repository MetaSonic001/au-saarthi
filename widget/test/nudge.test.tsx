import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "../src/main";

/** The hint above the launcher: once per visit on a website, on every page load in the browser extension. */
const load = (greet?: "visit" | "page") => {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = host.attachShadow({ mode: "open" });
  mount(root, { api: "http://x", greet, fetch: (async () => new Response("{}", { headers: { "content-type": "application/json" } })) as any });
  return root;
};
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

describe("welcome pop-up", () => {
  beforeEach(() => (vi.useFakeTimers(), sessionStorage.clear()));
  afterEach(() => (vi.useRealTimers(), (document.body.innerHTML = "")));

  it("shows on every page load in the extension, then hides itself", async () => {
    for (let page = 0; page < 3; page++) {
      const root = load("page");
      await wait(1000);
      expect(root.querySelector(".nudge")).toBeTruthy();
      await wait(13000);
      expect(root.querySelector(".nudge")).toBeNull();
    }
  });

  it("shows once per visit elsewhere", async () => {
    const first = load();
    await wait(2000);
    expect(first.querySelector(".nudge")).toBeTruthy();
    const second = load();
    await wait(2000);
    expect(second.querySelector(".nudge")).toBeNull();
  });

  it("can be closed", async () => {
    const root = load("page");
    await wait(1000);
    (root.querySelector(".nudge-x") as HTMLButtonElement).click();
    await wait(50);
    expect(root.querySelector(".nudge")).toBeNull();
  });
});
