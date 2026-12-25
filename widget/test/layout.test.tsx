import { describe, expect, it, vi } from "vitest";
import { h, render } from "preact";
import { Comparison, Conditions, TableCard } from "../src/ui/Cards";
import { Message, SourceCard } from "../src/ui/Message";
import {
  citationsByPage,
  cleanSectionLabel,
  cleanTitle,
  dedupeSuggestion,
  formatEffective,
  localizeTenure,
  offerPlan,
  readableQuote,
  scrollToTurn,
  sourcePages,
  stripSourceIds,
  textBlocks,
} from "../src/ui/logic";
import type { ActionButton, Answer, Card, Citation, PageHit } from "../src/types";

const btn = (id: string, kind: ActionButton["kind"] = "primary"): ActionButton => ({ id, label: id, url: `https://www.au.bank.in/${id}`, kind });
const cit = (n: number, url: string): Citation => ({ n, sentence_id: `s${n}`, url, title: `T${n}`, section: "", quote: "q", last_crawled: null, highlight_url: url });
const page = (rank: number, url: string): PageHit => ({ rank, url, title: url, section: "", snippet: "", sentence_id: "", highlight_url: url, score: 1, cited: false, pinned: false });

function answer(over: Partial<Answer> = {}): Answer {
  return {
    status: "answered",
    intent: "information",
    lang: "en",
    text: "Senior citizens get 7.75% [1].",
    simple: null,
    citations: [cit(1, "https://www.au.bank.in/fd")],
    cards: [],
    actions: [],
    suggestion: null,
    followups: [],
    notices: [],
    search_results: [],
    conflicts: [],
    interaction_id: "i1",
    verified: true,
    timings_ms: {},
    ...over,
  };
}

const api = { event: vi.fn(), feedback: vi.fn(), pageFeedback: vi.fn().mockResolvedValue(undefined) } as any;
function show(a: Answer) {
  const root = document.createElement("div");
  render(h(Message, { answer: a, lang: "en", api, sessionId: "s", onAsk: () => undefined, onPreview: () => undefined, pageUrl: "https://example.test/", voiceOut: false }), root);
  return root;
}

describe("[S#] source ids", () => {
  it("are stripped from text", () => {
    expect(stripSourceIds("7.25% p.a. [S12]")).toBe("7.25% p.a.");
    expect(stripSourceIds("Rs 500 [S3, S7] per year")).toBe("Rs 500 per year");
    expect(stripSourceIds("No ids [1] here")).toBe("No ids [1] here");
  });
  it("never show in comparison cells", () => {
    const card: Card = { type: "comparison", title: "Compare", data: { columns: ["A [S1]", "B"], rows: [{ label: "Rate", cells: [{ text: "7% [S12]", cite: 1 }, { text: "8% [S4]" }] }] } };
    const root = document.createElement("div");
    render(h(Comparison, { card, onCite: () => undefined }), root);
    expect(root.textContent).not.toMatch(/\[S\d+/);
    expect(root.textContent).toContain("7%");
  });
});

describe("one offer per answer", () => {
  const sug = { text: "Try an RD", citation_n: null, action: btn("rd", "secondary") };
  const journeys = [{ id: "grow", title: "Grow my savings" }];
  it("a main button hides the suggestion and the journey chip", () => {
    const p = offerPlan({ actions: [btn("open"), btn("more", "secondary")], suggestion: sug, journeys });
    expect(p.primary?.id).toBe("open");
    expect(p.suggestion).toBeNull();
    expect(p.journey).toBeNull();
  });
  it("without a button, a suggestion beats a journey; channels are not offers", () => {
    expect(offerPlan({ actions: [btn("call", "channel")], suggestion: sug, journeys }).suggestion).toBe(sug);
    const j = offerPlan({ actions: [], suggestion: null, journeys });
    expect(j.journey?.id).toBe("grow");
  });
  it("renders one button, no 'Not now', no per-message 'Talk to a person', at most two follow-ups", () => {
    const root = show(answer({ actions: [btn("open"), btn("other", "secondary")], suggestion: sug, journeys, followups: ["a", "b", "c"] }));
    expect(root.querySelectorAll(".actions .btn").length).toBe(1);
    expect(root.textContent).not.toContain("Not now");
    expect(root.textContent).not.toContain("Talk to a person");
    expect(root.querySelector(".suggest")).toBeNull();
    expect(root.querySelector(".journey-offers")).toBeNull();
    expect(root.querySelectorAll(".followups .chip").length).toBe(2);
  });
  it("a suggestion shows once per chat", () => {
    const seen = new Set<string>();
    expect(dedupeSuggestion(answer({ suggestion: sug }), seen).suggestion).toBe(sug);
    expect(dedupeSuggestion(answer({ suggestion: sug }), seen).suggestion).toBeNull();
  });
});

describe("sources", () => {
  it("count distinct pages: cited first, other pages deduped by URL", () => {
    const c = [cit(1, "https://a"), cit(2, "https://a"), cit(3, "https://b")];
    const s = sourcePages(c, [page(1, "https://a"), page(2, "https://c"), page(3, "https://c")]);
    expect(s.count).toBe(3);
    expect(s.extra.map((p) => p.url)).toEqual(["https://c"]);
  });
  it("sit in one collapsed strip: label, page pills, then each quoted line opens on the page", () => {
    const root = show(answer({ pages: [page(1, "https://www.au.bank.in/fd"), page(2, "https://www.au.bank.in/rd")] }));
    const d = root.querySelector("details.sources") as HTMLDetailsElement;
    expect(d).not.toBeNull();
    expect(d.open).toBe(false);
    const sum = d.querySelector("summary")!;
    expect(sum.textContent).toContain("All sources");
    expect(sum.querySelectorAll(".src-pill").length).toBe(1);
    expect(sum.textContent).toContain("+1");
    expect(d.querySelectorAll("button.src-q").length).toBe(1);
    expect(d.textContent).toContain("Not the right page?");
    expect(root.querySelectorAll("section.pages").length).toBe(1); // only inside the box
    expect(d.querySelector(".page-hit p")).toBeNull(); // page rows are one line, no snippet
  });
  it("show table rows as readable lines", () => {
    expect(readableQuote("Tenures: 7 Days to 1 Month | Interest Rates (per annum): 3.50%")).toBe("7 Days to 1 Month · Interest Rates (per annum) 3.50%");
    expect(readableQuote("Plain sentence: unchanged.")).toBe("Plain sentence: unchanged.");
  });
  it("group quoted lines by page", () => {
    const g = citationsByPage([cit(1, "https://a"), cit(2, "https://b"), cit(3, "https://a")]);
    expect(g.map((x) => [x.url, x.items.map((c) => c.n)])).toEqual([["https://a", [1, 3]], ["https://b", [2]]]);
  });
});

describe("answer text", () => {
  it("renders headings, bullets, numbered steps, inline markdown tables, italics, and drops stray markdown", () => {
    expect(textBlocks("Rates:\n- 1 year: **6.35%** [1]\n* 2 years: 7% [2]\n\n### Note\n1) closing early *costs* [3]")).toEqual([
      { kind: "p", text: "Rates:" },
      { kind: "ul", items: ["1 year: **6.35%** [1]", "2 years: 7% [2]"] },
      { kind: "h", text: "Note" },
      { kind: "ol", items: ["closing early *costs* [3]"] },
    ]);
    const tbl = textBlocks("| Slab | Rate |\n| --- | --- |\n| <1L | 2.50% |\n| 1-3L | 2.50% |");
    expect(tbl).toEqual([
      { kind: "table", headers: ["Slab", "Rate"], rows: [["<1L", "2.50%"], ["1-3L", "2.50%"]] },
    ]);
    const root = show(answer({ text: "Up to **7.40%** p.a. [1]\n\n### Note\n- Seniors get *more* [1]\n- Rate on deposit date [1]\n\n1. Step one\n2. Step two" }));
    expect(root.querySelector(".answer h5.ans-h")?.textContent).toBe("Note");
    expect(root.querySelector(".answer em")?.textContent).toBe("more");
    expect(root.querySelectorAll(".answer ul.ans-list li").length).toBe(2);
    expect(root.querySelectorAll(".answer ol.ans-ol li").length).toBe(2);
    expect(root.querySelector(".answer")!.textContent).not.toMatch(/[*#]/);
  });
});

describe("calculator", () => {
  it("opens from its own button next to the main one, not inline", () => {
    const calc: Card = { type: "fd_calculator", title: "FD", data: { rate: 7.4, rate_text: "7.40%", citation_n: 1, amount: 100000, years: 3, compounding: 4, disclaimer: "x" } };
    const root = show(answer({ actions: [btn("open_fd")], cards: [calc] }));
    const b = root.querySelector(".cta-row .calc-btn") as HTMLButtonElement;
    expect(root.querySelectorAll(".cta-row .btn").length).toBe(2);
    expect(b.textContent).toContain("FD calculator");
    expect(root.querySelector("input")).toBeNull();
  });
});

describe("notices", () => {
  it("show on the reply they belong to and not on later replies", () => {
    const first = show(answer({ notices: ["We hid your confidential details before they were processed."] }));
    expect(first.querySelector(".notice")?.textContent).toContain("confidential");
    const later = show(answer());
    expect(later.querySelector(".notice")).toBeNull();
  });
});

describe("scroll to the question", () => {
  it("puts the sent question at the top and pads short answers so that is reachable", () => {
    // log 500px tall, content 900px (incl. no spacer), question at 800px: only 100px below it
    expect(scrollToTurn({ clientHeight: 500, scrollHeight: 900 }, 800, 0)).toEqual({ top: 792, spacer: 392 });
    // long answer below the question: no spacer needed
    expect(scrollToTurn({ clientHeight: 500, scrollHeight: 2000 }, 800, 0).spacer).toBe(0);
    // existing spacer is not counted as content
    expect(scrollToTurn({ clientHeight: 500, scrollHeight: 1292 }, 800, 392).spacer).toBe(392);
  });
});

describe("references open their evidence first", () => {
  it("references open their evidence first", async () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const root = show(answer({ text: "Senior citizens get 7.75% p.a. [1][2]", citations: [cit(1, "https://www.au.bank.in/fd"), cit(2, "https://www.au.bank.in/rates")] }));
    const ref = root.querySelector(".answer .cite") as HTMLButtonElement;
    expect(ref.querySelector("svg")).toBeNull(); // a plain raised number, not a boxed chip
    ref.click();
    await new Promise((r) => setTimeout(r, 0));
    const panel = root.querySelector(".claim-src");
    expect(panel?.querySelectorAll(".src-q").length).toBe(2);
    expect(panel?.textContent).toContain("Open on AU's page");
    expect(open).not.toHaveBeenCalled();
    expect([...root.querySelectorAll(".answer .cite")].map((b) => b.textContent)).toEqual(["1", "2"]); // no "+1"
    (panel?.querySelector(".src-q") as HTMLButtonElement).click();
    expect(open).toHaveBeenCalledTimes(1);
    open.mockRestore();
  });
});

describe("SourceCard overflow, Comparison source, and i18n polish", () => {
  it("cleans SEO titles and uses overflow-safe wrapping classes on SourceCard", () => {
    expect(cleanTitle("Get High Savings Account Interest Rates In 2026")).toBe("Savings Account Interest Rates");
    expect(cleanSectionLabel("the")).toBe("");
    const g = citationsByPage([{ ...cit(1, "https://www.au.bank.in/sa"), title: "Get High Savings Account Interest Rates In 2026", section: "Savings", effective: "10 June 2026" }])[0];
    const el = document.createElement("div");
    render(h(SourceCard, { group: g, lang: "hi", onShow: () => undefined }), el);
    expect(el.querySelector(".src-card .sc-title")?.textContent).toBe("Savings Account Interest Rates");
    expect(el.querySelector(".sc-body")?.textContent).toContain("10 June 2026 से लागू");
  });

  it("renders Comparison source footer and multi-citation cells", () => {
    const withSrc: Card = {
      type: "comparison",
      title: "FD Rates",
      data: {
        columns: ["Regular", "Senior"],
        rows: [{ label: "18 months 1 days to 24 months", cells: [{ text: "7.25%", cite: 1 }, { text: "7.75%", cites: [1, 2] }] }],
        source: { title: "AU FD Rates", url: "https://www.au.bank.in/fd", effective: "16 December 2026" },
      },
    };
    const el = document.createElement("div");
    render(h(Comparison, { card: withSrc, lang: "en", onCite: () => undefined }), el);
    expect(el.querySelector(".cmp-src")?.textContent).toContain("AU FD Rates");
    expect(el.querySelector(".cmp-src")?.textContent).toContain("w.e.f. 16 December 2026");
    expect(el.textContent).toContain("18 months 1 day to 24 months");
    // Without source footer, multi-cite cells render all citation buttons.
    const noSrc: Card = {
      type: "comparison",
      title: "Compare",
      data: {
        columns: ["A"],
        rows: [{ label: "Rate", cells: [{ text: "7.75%", cites: [1, 2] }] }],
      },
    };
    const el2 = document.createElement("div");
    render(h(Comparison, { card: noSrc, lang: "en", onCite: () => undefined }), el2);
    expect(el2.querySelectorAll("button.cite").length).toBe(2);
  });

  it("localizes tenure grammar and Hindi effective date order", () => {
    expect(localizeTenure("18 months 1 days to 24 months", "en")).toBe("18 months 1 day to 24 months");
    expect(localizeTenure("18 months 1 days to 24 months", "hi")).toBe("18 महीने 1 दिन से 24 महीने");
    expect(formatEffective("10 Jun 2026", "hi")).toBe("10 Jun 2026 से लागू");
    expect(formatEffective("10 Jun 2026", "en")).toBe("w.e.f. 10 Jun 2026");
  });

  it("renders Copy button and handles feedback rejection without throwing", async () => {
    const failingApi = {
      event: vi.fn(),
      feedback: vi.fn().mockRejectedValue(new Error("offline")),
      pageFeedback: vi.fn().mockResolvedValue(undefined),
    } as any;
    const el = document.createElement("div");
    render(h(Message, { answer: answer(), lang: "en", api: failingApi, sessionId: "s", onAsk: () => undefined, pageUrl: "https://example.test/", voiceOut: false }), el);
    expect(el.querySelector('button[aria-label="Copy"]')).not.toBeNull();
    (el.querySelector('button[aria-label="Not helpful"]') as HTMLButtonElement).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(el.querySelector(".fb-err")?.textContent).toContain("Couldn't send feedback");
    expect(el.querySelector(".fb-box")).not.toBeNull();
  });

  it("safely renders nothing for unknown card types", () => {
    const el = show(answer({ cards: [{ type: "future_unknown_card", title: "X", data: { foo: 1 } }] }));
    expect(el.querySelector(".answer")?.textContent).toContain("Senior citizens get 7.75%");
    expect(el.querySelectorAll(".card").length).toBe(0);
  });

  it("renders Conditions card with default/custom heading, stripped text, and citation callback", () => {
    const onCite = vi.fn();
    const card: Card = {
      type: "conditions",
      title: "",
      data: { items: [{ text: "Premature closure attracts 1% penalty [S4]", cite: 3 }] },
    };
    const el = document.createElement("div");
    render(h(Conditions, { card, lang: "en", onCite }), el);
    const box = el.querySelector('.card.cond[role="note"]');
    expect(box?.getAttribute("aria-label")).toBe("Conditions that apply");
    expect(box?.querySelector("h4")?.textContent).toBe("Conditions that apply");
    expect(box?.textContent).toContain("Premature closure attracts 1% penalty");
    expect(box?.textContent).not.toMatch(/\[S\d+/);
    (box?.querySelector("button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(3);

    // Renders via Message when card.type === "conditions".
    const msgEl = show(answer({ cards: [{ type: "conditions", title: "Key rules", data: card.data }] }));
    expect(msgEl.querySelector(".card.cond h4")?.textContent).toBe("Key rules");
  });

  it("renders Comparison first_column header, row highlight, and source.cite", () => {
    const onCite = vi.fn();
    const card: Card = {
      type: "comparison",
      title: "FD Comparison",
      data: {
        first_column: "Tenure",
        columns: ["Regular", "Senior"],
        rows: [
          { label: "12 months", cells: [{ text: "6.35%" }, { text: "6.85%" }] },
          { label: "18 months", highlight: true, cells: [{ text: "7.25%" }, { text: "7.75%" }] },
        ],
        source: { title: "AU FD Rates", url: "https://www.au.bank.in/fd", cite: 4 },
      },
    };
    const el = document.createElement("div");
    render(h(Comparison, { card, lang: "en", onCite }), el);
    expect(el.querySelector("thead th")?.textContent).toBe("Tenure");
    expect(el.querySelectorAll("tbody tr.hl").length).toBe(1);
    expect(el.querySelector("tbody tr.hl")?.textContent).toContain("7.75%");
    (el.querySelector(".cmp-src button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(4);
  });

  it("renders TableCard with structured object rows, notes with citations, and source.cite", () => {
    const onCite = vi.fn();
    const card: Card = {
      type: "table",
      title: "Savings Charges",
      data: {
        columns: ["Fee", "Amount"],
        rows: [
          { cells: [{ text: "NEFT online" }, { text: "Free [S2]" }], cite: 2 },
          { cells: [{ text: "SMS alerts" }, { text: "₹15/quarter" }], cite: 3, highlight: true },
        ],
        notes: [{ text: "Plus applicable GST [S5]", cite: 5 }, "Subject to change."],
        source: { title: "Schedule of Charges", cite: 6, effective: "1 Oct 2026" },
      },
    };
    const el = document.createElement("div");
    render(h(TableCard, { card, lang: "en", onCite }), el);
    expect(el.querySelector("table.cmp.tbl-std.src")).not.toBeNull();
    expect(el.querySelectorAll("tbody tr.hl").length).toBe(1);
    expect(el.querySelector("tbody tr.hl")?.textContent).toContain("SMS alerts");
    expect(el.textContent).not.toMatch(/\[S\d+/);
    const rowCites = el.querySelectorAll("tbody td button.cite");
    expect(rowCites.length).toBe(2);
    (rowCites[1] as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(3);
    (el.querySelector(".tbl-notes button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(5);
    (el.querySelector(".cmp-src button.cite") as HTMLButtonElement).click();
    expect(onCite).toHaveBeenCalledWith(6);
  });

  it("hides 'Explain simply' chip for table and calc_result cards", () => {
    const tableMsg = show(answer({ cards: [{ type: "table", title: "T", data: { columns: ["A"], rows: [["1"]] } }] }));
    expect(tableMsg.textContent).not.toContain("Explain simply");
    const calcMsg = show(answer({ cards: [{ type: "calc_result", title: "C", data: { calculator: "expression", title: "C", inputs: {}, summary: { result: 42 }, disclaimer: "d" } }] }));
    expect(calcMsg.textContent).not.toContain("Explain simply");
    const plainMsg = show(answer());
    expect(plainMsg.textContent).toContain("Explain simply");
  });
});
