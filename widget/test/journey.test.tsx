import { describe, expect, it, vi } from "vitest";
import { h, render } from "preact";
import { Journey, Products, rdFactor } from "../src/ui/Cards";
import type { Answer, Card } from "../src/types";

describe("RD illustration", () => {
  it("is the plain sum of instalments at 0%", () => {
    expect(rdFactor(0, 12)).toBeCloseTo(12, 6);
  });
  it("compounds each instalment quarterly for the months it stays invested", () => {
    // 12 instalments at 7%: Σ (1.0175)^(k/3), k = 1..12
    let want = 0;
    for (let k = 1; k <= 12; k++) want += Math.pow(1.0175, k / 3);
    expect(rdFactor(7, 12)).toBeCloseTo(want, 9);
    expect(5000 * rdFactor(7, 12)).toBeGreaterThan(60000);
  });
});

const tick = () => new Promise((r) => setTimeout(r, 0));

describe("guided journey card", () => {
  const card: Card = {
    type: "journey",
    title: "Grow my savings",
    data: {
      id: "grow_money",
      steps: [
        { id: "mode", label: "How?", options: [{ id: "lump_sum", label: "Lump sum" }] },
        { id: "age", label: "60+?", options: [{ id: "below_60", label: "Below 60" }] },
      ],
    },
  };

  it("asks one question at a time and sends only the tapped options", async () => {
    const result = { status: "answered", text: "ok" } as unknown as Answer;
    const api = { journey: vi.fn().mockResolvedValue(result) } as any;
    const onResult = vi.fn();
    const root = document.createElement("div");
    render(h(Journey, { card, lang: "en", api, sessionId: "s", onResult }), root);
    expect(root.textContent).toContain("How?");
    (root.querySelector("button.chip") as HTMLButtonElement).click();
    await tick();
    expect(root.textContent).toContain("60+?");
    (root.querySelector("button.chip") as HTMLButtonElement).click();
    await tick();
    await tick();
    expect(api.journey).toHaveBeenCalledWith("grow_money", { mode: "lump_sum", age: "below_60" }, "en", "s");
    expect(onResult).toHaveBeenCalledWith(result);
  });
});

describe("product tiles", () => {
  it("show AU's start button with the 'opens on AU's site' note and cite their facts", () => {
    const card: Card = {
      type: "products",
      title: "Options",
      data: {
        items: [
          {
            name: "Fixed Deposit",
            facts: [{ label: "", text: "Earn high interest", cite: 1 }],
            start: { id: "open_fd", label: "Open an FD online", url: "https://fixed-deposit.au.bank.in/x", kind: "primary", role: "start" },
            learn: { id: "page:fd", label: "FD", url: "https://www.au.bank.in/fd", kind: "secondary", role: "learn" },
          },
        ],
        note: "General information, not personalised advice.",
      },
    };
    const onAction = vi.fn();
    const root = document.createElement("div");
    render(h(Products, { card, lang: "en", onCite: () => undefined, onAction }), root);
    const start = root.querySelector("a.btn.primary") as HTMLAnchorElement;
    expect(start.href).toContain("fixed-deposit.au.bank.in");
    expect(start.rel).toContain("noopener");
    expect(root.textContent).toContain("Opens on AU's official site");
    expect(root.querySelector("button.cite")?.textContent).toBe("1");
    start.click();
    expect(onAction).toHaveBeenCalled();
  });
});
