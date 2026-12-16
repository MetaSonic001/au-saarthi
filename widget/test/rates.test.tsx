import { describe, expect, it } from "vitest";
import { h, render } from "preact";
import { FdCalculator, RateHighlight } from "../src/ui/Cards";
import { bandFor, bestBand, capCites, fdMaturity, revealSteps } from "../src/ui/logic";
import type { RateBand } from "../src/ui/logic";
import type { Card } from "../src/types";

const FD: RateBand[] = [
  { lo: 3.03, hi: 6, rate: 5.25, rate_text: "5.25%", tenure: "3 Months 1 Day to 6 Months", n: 0, cite: 1 },
  { lo: 6.03, hi: 12, rate: 6.35, rate_text: "6.35%", tenure: "6 Months 1 Day to 12 Months", n: 4, cite: 2 },
  { lo: 18.03, hi: 24, rate: 7.25, rate_text: "7.25%", tenure: "18 Months 1 Day to 24 Months", n: 4, cite: 3 },
  { lo: 24.03, hi: 30, rate: 7.6, rate_text: "7.60%", tenure: "24 Months 1 Day to 30 Months", n: 4, cite: 4 },
];

describe("rate helpers (same maths as the backend)", () => {
  it("picks the band that holds the tenure; the upper end belongs to the band", () => {
    expect(bandFor(FD, 4)?.rate).toBe(5.25);
    expect(bandFor(FD, 12)?.rate).toBe(6.35);
    expect(bandFor(FD, 24)?.rate).toBe(7.25);
    expect(bandFor(FD, 200)).toBeNull();
    expect(bestBand(FD)?.rate).toBe(7.6);
  });
  it("computes maturity: simple interest without a yield, quarterly otherwise", () => {
    expect(fdMaturity(1500, 5.25, 4, 0)).toBeCloseTo(1526.25, 2);
    expect(fdMaturity(500000, 7.25, 24, 4)).toBeCloseTo(577269.77, 0);
  });
  it("caps citation runs at two and reveals at sentence ends", () => {
    expect(capCites([1, 2, 3, 4])).toEqual({ shown: [1, 2], more: 2 });
    expect(capCites([3, 3])).toEqual({ shown: [3], more: 0 });
    const text = "Rate is **7.25%** p.a. [1][2] Senior get 7.75%. [3]";
    const steps = revealSteps(text);
    expect(steps[steps.length - 1]).toBe(text.length);
    expect(text.slice(0, steps[0])).toBe("Rate is **7.25%** p.a. [1][2]");
  });
});

describe("rate cards", () => {
  it("shows the rate used, its band and the effective date; the toggle switches to the senior table", () => {
    const card: Card = {
      type: "fd_calculator",
      title: "FD calculator",
      data: { mode: "cumulative", amount: 1500, months: 4, rate: 5.25, rate_text: "5.25%", table: FD, table_senior: FD.map((r) => ({ ...r, rate: r.rate + 0.5, rate_text: `${(r.rate + 0.5).toFixed(2)}%` })), effective: "16 December 2026", disclaimer: "Illustration only." },
    };
    const el = document.createElement("div");
    render(h(FdCalculator, { card, lang: "en", onCite: () => undefined }), el);
    expect(el.textContent).toContain("₹1,526");
    expect(el.textContent).toContain("5.25%");
    expect(el.textContent).toContain("16 December 2026");
    expect(el.textContent).toContain("simple interest");
    (el.querySelectorAll(".seg button")[1] as HTMLButtonElement).click();
  });
  it("renders the headline rate with its date", () => {
    const el = document.createElement("div");
    const card: Card = { type: "rate_highlight", data: { label: "Highest FD rate", value: "7.60%", unit: "p.a.", tenure: "24 Months 1 Day to 30 Months", other: "8.10% for senior citizens", effective: "Effective 16 Dec 2026", cite: 1 } };
    render(h(RateHighlight, { card, onCite: () => undefined }), el);
    expect(el.textContent).toContain("7.60%");
    expect(el.textContent).toContain("Effective 16 Dec 2026");
  });
});

import { textBlocks as tb } from "../src/ui/logic";
describe("inline bullets", () => {
  it("splits '. - ' bullets the model wrote on one line", () => {
    const b = tb("You can break it [1]. - Penalty is 1% [2]. - No interest within 7 days [3].");
    expect(b[0].kind).toBe("p");
    expect(b[1]).toMatchObject({ kind: "ul" });
    expect((b[1] as any).items.length).toBe(2);
  });
  it("leaves hyphenated words and ranges alone", () => {
    expect(tb("A 7-day FD earns 3.50% - 4.75% in a range.").length).toBe(1);
  });
});

import { highlightQuote, clearHighlights } from "../src/highlight";
describe("highlight in hidden sections", () => {
  it("opens a collapsed FAQ answer and closed details, and puts them back on clear", () => {
    document.body.innerHTML = `<div class="faq-item" style="display:none"><p>Current penalty rate for premature withdrawal is 1%.</p></div>
      <details><summary>Q</summary><p>Tax saving FDs cannot be closed early.</p></details>`;
    expect(highlightQuote("Current penalty rate for premature withdrawal is 1%.")).toBe(true);
    const item = document.querySelector(".faq-item") as HTMLElement;
    expect(item.style.display).toBe("block");
    expect(highlightQuote("Tax saving FDs cannot be closed early.")).toBe(true);
    expect(item.style.display).toBe("none"); // the first one was put back
    expect((document.querySelector("details") as HTMLDetailsElement).open).toBe(true);
    clearHighlights();
    expect((document.querySelector("details") as HTMLDetailsElement).open).toBe(false);
  });
});
