import { afterEach, describe, expect, it } from "vitest";
import { hiddenKinds, maskCredentials } from "../src/firewall";
import { mount } from "../src/main";

const answer = (extra = {}) => ({
  status: "answered", intent: "information", lang: "en", text: "Here you go.", simple: null, citations: [], cards: [], actions: [],
  suggestion: null, followups: [], journeys: [], notices: [], search_results: [], pages: [], conflicts: [], interaction_id: "i1", ...extra,
});
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));

async function send(text: string, extra = {}) {
  const sent: string[] = [];
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = host.attachShadow({ mode: "open" });
  mount(root, {
    api: "http://x",
    open: true,
    fetch: (async (_url: string, init?: RequestInit) => {
      if (init?.body) sent.push(String(init.body));
      return new Response(JSON.stringify(answer(extra)), { headers: { "content-type": "application/json" } });
    }) as any,
  } as any);
  await tick();
  const box = root.querySelector("#sa-q") as HTMLTextAreaElement;
  box.value = text;
  box.dispatchEvent(new Event("input", { bubbles: true }));
  await tick();
  const typing = root.querySelector(".warn-inline")?.textContent ?? "";
  box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await tick(150);
  const row = [...root.querySelectorAll(".user-row")].pop(); // open tabs share their chats, so earlier ones may be above
  const under = row?.nextElementSibling;
  return { typing, sent: sent.join("\n"), bubble: row?.querySelector(".msg.user")?.textContent ?? "", note: under?.classList.contains("hidden-note") ? under.textContent ?? "" : "", all: root.textContent ?? "" };
}

describe("a secret typed in the chat", () => {
  afterEach(() => (sessionStorage.clear(), void (document.body.innerHTML = "")));

  it("never shows or leaves the browser, and the chat says why", async () => {
    const r = await send("my otp is here: 023442");
    expect(r.typing).toContain("OTP");
    expect(r.bubble).toBe("my otp is here: [OTP hidden]");
    expect(r.note).toContain("Hidden for your safety: OTP");
    expect(r.note).toContain("Was it an amount?");
    expect(r.all).not.toContain("023442");
    expect(r.sent).not.toContain("023442");
    expect(JSON.stringify({ ...sessionStorage })).not.toContain("023442");
  });

  it("explains a hidden phone number without calling it a secret", async () => {
    const r = await send("call me on 9876543210");
    expect(r.bubble).toBe("call me on [PHONE hidden]");
    expect(r.note).toContain("contact details");
    expect(r.note).not.toContain("Anyone who has it");
  });

  it("leaves an amount alone, with no warning", async () => {
    const r = await send("I want to invest 250500 for 24 months");
    expect([r.typing, r.bubble, r.note]).toEqual(["", "I want to invest 250500 for 24 months", ""]);
  });

  it("also hides what only the server caught", async () => {
    const r = await send("some odd wording 5521", { question_masked: "some odd wording [OTP hidden]" });
    expect(r.bubble).toBe("some odd wording [OTP hidden]");
    expect(r.note).toContain("OTP");
  });

  it("names each thing hidden", () => {
    const text = "otp 023442 cvv 321 card 4111 1111 1111 1111 aadhaar 2345 6789 0124 mail a@b.com password: Blue#Sky9";
    expect(hiddenKinds(maskCredentials(text).text).sort()).toEqual(["card", "contact", "cvv", "identity", "otp", "password"]);
  });
});
