import { describe, expect, it, vi } from "vitest";
import { h, render } from "preact";
import { Comparison } from "../src/ui/Cards";
import { Message } from "../src/ui/Message";
import { citationsByPage, dedupeSuggestion, offerPlan, readableQuote, scrollToTurn, sourcePages, stripSourceIds, textBlocks } from "../src/ui/logic";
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
function show(a: Answer, note?: string) {
  const root = document.createElement("div");
  render(h(Message, { answer: a, lang: "en", api, sessionId: "s", onAsk: () => undefined, onPreview: () => undefined, pageUrl: "https://example.test/", voiceOut: false, note }), root);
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
  it("renders bullets as a list and drops stray markdown", () => {
    expect(textBlocks("Rates:\n- 1 year: **6.35%** [1]\n* 2 years: 7% [2]\n\n### Note\n1) closing early *costs* [3]")).toEqual([
      { kind: "p", text: "Rates:" },
      { kind: "ul", items: ["1 year: **6.35%** [1]", "2 years: 7% [2]"] },
      { kind: "p", text: "Note" },
      { kind: "ul", items: ["closing early costs [3]"] },
    ]);
    const root = show(answer({ text: "Up to **7.40%** p.a. [1]\n\n- Seniors get more [1]\n- Rate on deposit date [1]" }));
    expect(root.querySelectorAll(".answer ul.ans-list li").length).toBe(2);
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
    const first = show(answer(), "We removed a confidential number before sending.");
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
  it("a reference shows the sentence's excerpt in the chat and opens no tab until the customer asks", async () => {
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
