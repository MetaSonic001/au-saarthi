import { describe, expect, it, vi } from "vitest";
import { h, render } from "preact";
import { ApiError, SaarthiApi } from "../src/api";
import { CalcResultCard, TableCard } from "../src/ui/Cards";
import { App } from "../src/ui/App";
import { emiCalc, fdMaturity, fdPayout, isNumericCell, rdGoalMonthly, rdMaturity, savingsInterestCalc } from "../src/ui/logic";
import type { Answer, CalcResult, Card, TableCardData } from "../src/types";

const tick = () => new Promise((r) => setTimeout(r, 20));

describe("JS calculator math mirrors verified backend vectors (audit 02 §7)", () => {
  it("FD cumulative quarterly compounding & broken period", () => {
    expect(fdMaturity(200000, 7.75, 18, 4)).toBeCloseTo(224405.69, 2);
    expect(fdMaturity(200000, 7.25, 18, 4)).toBeCloseTo(222759.69, 2);
    expect(fdMaturity(200000, 8.1, 30, 4)).toBeCloseTo(244397.09, 2);
    expect(fdMaturity(100000, 6.35, 12, 4)).toBeCloseTo(106502.82, 2);
    expect(fdMaturity(100000, 7.25, 20, 4)).toBeCloseTo(112725.68, 2);
    expect(fdMaturity(150000, 6.75, 60, 4)).toBeCloseTo(209624.8, 2);
    expect(fdMaturity(1500, 5.25, 4, 0)).toBeCloseTo(1526.25, 2);
  });

  it("FD monthly & quarterly payouts", () => {
    expect(fdPayout(500000, 7.55, "monthly", { isPublishedMonthlyRate: true })).toBeCloseTo(3145.83, 2);
    expect(fdPayout(500000, 7.6, "quarterly")).toBeCloseTo(9500.0, 2);
    expect(fdPayout(500000, 7.6, "monthly")).toBeCloseTo(3146.82, 2);
  });

  it("RD IBA quarterly compounding (save & goal)", () => {
    expect(rdMaturity(5000, 6.35, 12).maturity).toBeCloseTo(62093.07, 2);
    expect(rdMaturity(5000, 7.25, 24).maturity).toBeCloseTo(129437.11, 2);
    expect(rdMaturity(5000, 7.75, 24).maturity).toBeCloseTo(130116.33, 2);
    expect(rdMaturity(10000, 7.25, 36).maturity).toBeCloseTo(402948.08, 2);
    expect(rdGoalMonthly(300000, 7.0, 24).monthly).toBeCloseTo(11619.0, 1);
  });

  it("EMI reducing balance & amortisation schedule", () => {
    const pl18 = emiCalc(1000000, 18.0, 36);
    expect(pl18.emi).toBeCloseTo(36152.4, 2);
    expect(pl18.totalInterest).toBeCloseTo(301486.24, 2);
    expect(pl18.schedule.length).toBe(3); // rolled up yearly for 36 months
    expect(pl18.schedule[2].closing).toBeCloseTo(0, 2);

    expect(emiCalc(1000000, 11.0, 36).emi).toBeCloseTo(32738.72, 2);
    expect(emiCalc(1000000, 26.0, 36).emi).toBeCloseTo(40290.62, 2);
    expect(emiCalc(5000000, 9.0, 240).emi).toBeCloseTo(44986.3, 2);
    expect(emiCalc(120000, 0, 12).emi).toBeCloseTo(10000.0, 2);
  });

  it("Savings account incremental slab interest", () => {
    const s1 = savingsInterestCalc(100000);
    expect(s1.annualInterest).toBeCloseTo(2500.0, 2);
    expect(s1.monthlyInterest).toBeCloseTo(205.48, 2);
    expect(s1.effectiveRate).toBeCloseTo(2.5, 2);

    const s12 = savingsInterestCalc(1200000);
    expect(s12.annualInterest).toBeCloseTo(43500.0, 2);
    expect(s12.monthlyInterest).toBeCloseTo(3575.34, 2);
    expect(s12.effectiveRate).toBeCloseTo(3.625, 3);

    expect(savingsInterestCalc(2500000).annualInterest).toBeCloseTo(128000.0, 2);
  });

  it("isNumericCell recognizes footnote markers on rate cells", () => {
    expect(isNumericCell("7.00%*")).toBe(true);
    expect(isNumericCell("4.00%^")).toBe(true);
    expect(isNumericCell("6.50%†")).toBe(true);
    expect(isNumericCell("Below ₹1 lakh")).toBe(false);
  });
});

describe("CalcResultCard", () => {
  it("prioritizes 4 clean numeric KPIs and hides mode metadata for loan_prepayment", () => {
    const data: CalcResult = {
      calculator: "loan_prepayment",
      title: "Loan Prepayment Analysis",
      inputs: { principal: 5000000, annual_rate_pct: 9, tenure_months: 240, prepay_amount: 500000 },
      rate_used: { value: 9, text: "9.00% p.a.", compounding: 12 },
      summary: {
        mode: "both",
        original_emi: 44986.3,
        new_emi: 44986.3,
        new_months: 193,
        months_saved: 23,
        interest_saved: 2318684.59,
        net_saving: 2318684.59,
        charge_amount: 0,
      },
      disclaimer: "Illustration only.",
    };
    const el = document.createElement("div");
    render(h(CalcResultCard, { card: { type: "calc_result", title: data.title, data }, lang: "en", onCite: () => undefined }), el);
    const kpiLabels = [...el.querySelectorAll(".calc-kpis .kpi span")].map((n) => n.textContent);
    expect(kpiLabels).toEqual(["Interest Saved", "Months Saved", "Net Saving", "New Emi"]);
    expect(el.textContent).not.toContain("Mode");
    expect(el.textContent).toContain("₹23,18,685");
  });
  it("renders KPIs, SVG donut, TDS & DICGC badges, Earn more callout, collapsible schedule, and RateUsed citation", () => {
    const data: CalcResult = {
      calculator: "fd_cumulative",
      title: "FD Maturity Estimate",
      inputs: { amount: 1000000, months: 12, category: "regular" },
      rate_used: {
        value: 6.35,
        text: "6.35% p.a.",
        tenure_band: "6 Months 1 Day to 12 Months",
        compounding: 4,
        effective: "16 Dec 2026",
        source: { n: 1, url: "https://www.au.bank.in/fd", title: "AU FD Rates", quote: "6.35%" },
      },
      summary: { maturity: 1065028.16, total_principal: 1000000, total_interest: 65028.16 },
      schedule: [
        { period: "Q1", label: "Quarter 1", opening: 1000000, interest: 15875, closing: 1015875 },
        { period: "Q2", label: "Quarter 2", opening: 1015875, interest: 16127.02, closing: 1032002.02 },
      ],
      tax_and_safety: { estimated_tds: 6502.82, tds_threshold: 50000, tds_rate: 0.1, dicgc_covered: false, dicgc_excess: 565028.16 },
      alternatives: [{ label: "12 Months 1 Day to 15 Months", detail: "1 extra day pays 7.25% p.a.", gain: 10400 }],
      assumptions: ["Quarterly compounding", "Pre-tax illustration"],
      disclaimer: "Illustration only.",
      interactive: { kind: "fd", amount: 1000000, months: 12, rate: 6.35, category: "regular" },
    };
    const card: Card = { type: "calc_result", title: data.title, data };
    const onCite = vi.fn();
    const el = document.createElement("div");
    render(h(CalcResultCard, { card, lang: "en", onCite }), el);

    expect(el.textContent).toContain("₹10,65,028");
    expect(el.textContent).toContain("₹65,028");
    expect(el.querySelector("svg.calc-donut")).not.toBeNull();
    expect(el.textContent).toContain("above ₹5L DICGC cover");
    expect(el.textContent).toContain("Est. TDS: ₹6,503");
    expect(el.textContent).toContain("Earn more");
    expect(el.textContent).toContain("+₹10,400");
    expect(el.querySelector("details.calc-sched summary")?.textContent).toContain("Show schedule (2)");
    expect(el.textContent).toContain("6.35% p.a.");
    (el.querySelector("button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(1);
  });

  it("recomputes live when toggling FD payout mode", async () => {
    const data: CalcResult = {
      calculator: "fd_cumulative",
      title: "FD Calculator",
      inputs: { amount: 500000, months: 30 },
      rate_used: { value: 7.6, text: "7.60% p.a.", compounding: 4 },
      summary: { maturity: 603500, total_principal: 500000, total_interest: 103500 },
      disclaimer: "Illustration only.",
      interactive: { kind: "fd", amount: 500000, months: 30, rate: 7.6, compounding: 4 },
    };
    const el = document.createElement("div");
    render(h(CalcResultCard, { card: { type: "calc_result", title: data.title, data }, lang: "en", onCite: () => undefined }), el);
    const radios = el.querySelectorAll('[role="radio"]');
    (radios[1] as HTMLButtonElement).click(); // Quarterly
    await tick();
    expect(el.textContent).toContain("₹9,500");
  });
});

describe("Loan card", () => {
  const data: any = {
    calculator: "loan_options",
    title: "Personal loan: EMI for ₹15,00,000",
    inputs: { amount: 1500000, months: 36 },
    rate_used: { value: 20.01, text: "20.01% p.a." },
    summary: { emi: 55433, total_interest: 496000, total_payable: 1996000 },
    alternatives: [
      { label: "2 years", detail: "EMI ₹76,044/month", years: 2 },
      { label: "4 years", detail: "EMI ₹45,319/month", years: 4 },
      { label: "At 26.00% p.a.", detail: "EMI ₹60,436/month" },
    ],
    assumptions: ["Processing fee, GST and insurance are not included."],
    interactive: { kind: "emi", amount: 1500000, months: 36, rate: 20.01 },
  };
  const draw = () => {
    const el = document.createElement("div");
    render(h(CalcResultCard, { card: { type: "calc_result", title: data.title, data }, lang: "en", onCite: () => undefined }), el);
    return el;
  };
  it("shows one main figure and one row per tenure, with the customer's own marked", () => {
    const el = draw();
    expect(el.querySelector(".calc-main")?.textContent).toBe("Monthly EMI₹55,433");
    expect(el.querySelectorAll(".kpi, svg.calc-donut, .calc-alt")).toHaveLength(0);
    expect([...el.querySelectorAll(".calc-cmp tbody tr")].map((r) => r.querySelector("td")?.textContent)).toEqual(["2 years", "3 years", "4 years"]);
    expect(el.querySelector(".calc-cmp tr.on")?.textContent).toContain("3 years");
    expect(el.querySelector(".calc-assump")?.textContent).toContain("At 26.00% p.a.: EMI ₹60,436/month");
  });
  it("reworks the main figure and every row when the amount changes", async () => {
    const el = draw();
    const before = el.querySelector(".calc-cmp tr.on")?.textContent;
    const slider = el.querySelector('input[type="range"]') as HTMLInputElement;
    slider.value = "1000000";
    slider.dispatchEvent(new Event("input", { bubbles: true }));
    await tick();
    expect(el.querySelector(".calc-main b")?.textContent).not.toBe("₹55,433");
    expect(el.querySelector(".calc-cmp tr.on")?.textContent).not.toBe(before);
  });
});

describe("TableCard", () => {
  it("renders caption, highlight row, notes, and source footer with citation & effective date", () => {
    const data: TableCardData = {
      columns: ["Balance slab", "Interest p.a."],
      rows: [
        ["Below ₹1 lakh", "2.50%"],
        ["₹10L – ₹25Cr", "6.50%"],
      ],
      caption: "Incremental savings slabs",
      highlight_row: 1,
      notes: ["Calculated daily, credited monthly."],
      source: { n: 2, title: "Savings Account Rates", url: "https://www.au.bank.in/sa", effective: "10 Jun 2026" },
    };
    const onCite = vi.fn();
    const el = document.createElement("div");
    render(h(TableCard, { card: { type: "table", title: "Savings Slabs", data }, lang: "en", onCite }), el);
    expect(el.querySelector(".tbl-cap")?.textContent).toBe("Incremental savings slabs");
    expect(el.querySelector("tr.hl")?.textContent).toContain("6.50%");
    expect(el.querySelector(".tbl-notes")?.textContent).toContain("Calculated daily");
    expect(el.querySelector(".cmp-src")?.textContent).toContain("w.e.f. 10 Jun 2026");
    (el.querySelector("button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(2);
  });
});

describe("SSE fallback to POST /v1/chat and error retry", () => {
  it("falls back to POST /v1/chat when /v1/chat/stream fails with 502", async () => {
    const sampleAnswer: Answer = {
      status: "answered",
      intent: "information",
      lang: "en",
      text: "Fallback answer.",
      simple: null,
      citations: [],
      cards: [],
      actions: [],
      suggestion: null,
      followups: [],
      notices: [],
      search_results: [],
      conflicts: [],
      interaction_id: "fb1",
      verified: true,
      timings_ms: {},
    };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith("/v1/chat/stream")) return new Response("bad gateway", { status: 502 });
      if (url.endsWith("/v1/chat")) return new Response(JSON.stringify(sampleAnswer), { status: 200, headers: { "content-type": "application/json" } });
      throw new Error(`unexpected ${url}`);
    });
    const api = new SaarthiApi("https://example.test", fetchMock);
    const got = await api.ask({ question: "FD rate?", sessionId: "s1", lang: "en" });
    expect(got.text).toBe("Fallback answer.");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not fall back on 429 rate limit", async () => {
    const fetchMock = vi.fn(async () => new Response("rate limited", { status: 429 }));
    const api = new SaarthiApi("https://example.test", fetchMock);
    await expect(api.ask({ question: "FD rate?", sessionId: "s1", lang: "en" })).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("renders role=alert with Retry button on error and retries the question", async () => {
    let calls = 0;
    const okAnswer: Answer = {
      status: "answered",
      intent: "information",
      lang: "en",
      text: "Recovered after retry.",
      simple: null,
      citations: [],
      cards: [],
      actions: [],
      suggestion: null,
      followups: [],
      notices: [],
      search_results: [],
      conflicts: [],
      interaction_id: "r1",
      verified: true,
      timings_ms: {},
    };
    const api = {
      config: vi.fn().mockResolvedValue({ config_version: 1, generation: true, voice_input: false, server_stt: false, disclosure: {}, prompts: [], human: { label: "Talk", url: "https://www.au.bank.in/support" } }),
      ask: vi.fn(async () => {
        calls += 1;
        if (calls === 1) throw new ApiError("fail", 500, "server");
        return okAnswer;
      }),
      event: vi.fn(),
      feedback: vi.fn().mockResolvedValue(undefined),
    } as any;
    const bus = new EventTarget();
    const el = document.createElement("div");
    render(h(App, { api, sessionId: "s", mode: "inline", initialLang: "en", startOpen: true, bus, pageUrl: "https://www.au.bank.in/" }), el);
    const ta = el.querySelector("textarea") as HTMLTextAreaElement;
    ta.value = "FD rate?";
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    await tick();
    (el.querySelector("form.input-row") as HTMLFormElement).dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await tick();
    const alert = el.querySelector('.err-turn[role="alert"]');
    expect(alert).not.toBeNull();
    const retryBtn = [...alert!.querySelectorAll("button")].find((b) => b.textContent === "Try again") as HTMLButtonElement;
    expect(retryBtn).not.toBeNull();
    retryBtn.click();
    await tick();
    expect(el.textContent).toContain("Recovered after retry.");
    expect(calls).toBe(2);
  });
});
