import { describe, expect, it, vi } from "vitest";
import { h, render } from "preact";
import { CalcResultCard, Comparison, Conditions, ListCard, TableCard } from "../src/ui/Cards";
import { formatCopyText, Message, spokenAnswer } from "../src/ui/Message";
import { claims, textBlocks } from "../src/ui/logic";
import { renderInline, stripMarkdown } from "../src/ui/markdown";
import type { Answer, CalcResult, Card, Citation, TableCardData } from "../src/types";

const NAKED_MD = /\*\*|__|~~|`|^#{1,6}\s|\]\((?:https?|javascript|data):/m;

const cit = (n: number, url: string, quote = "Quote with **bold** and `code`"): Citation => ({
  n,
  sentence_id: `s${n}`,
  url,
  title: `Title ${n}`,
  section: "",
  quote,
  last_crawled: null,
  highlight_url: url,
});

function makeAnswer(over: Partial<Answer> = {}): Answer {
  return {
    status: "answered",
    intent: "information",
    lang: "en",
    text: "Rates are **7.25%** p.a. [1].",
    simple: null,
    citations: [cit(1, "https://www.au.bank.in/fd")],
    cards: [],
    actions: [],
    suggestion: null,
    followups: [],
    notices: [],
    search_results: [],
    conflicts: [],
    interaction_id: "md1",
    verified: true,
    timings_ms: {},
    ...over,
  };
}

const api = { event: vi.fn(), feedback: vi.fn(), pageFeedback: vi.fn().mockResolvedValue(undefined) } as any;

function mount(vnode: any) {
  const root = document.createElement("div");
  render(vnode, root);
  return root;
}

describe("markdown inline rendering & stripping", () => {
  it("renders bold, italic, bold-italic, code, strike, and safe links without raw tokens", () => {
    const el = mount(
      h(
        "p",
        null,
        renderInline(
          "**bold** __strong__ *em* _ital_ ***both*** `194A` ~~old~~ [AU FD](https://www.au.bank.in/fd) [bad](javascript:alert(1)) snake_case 7.00%*",
        ),
      ),
    );
    expect(el.querySelectorAll("b").length).toBe(3); // bold, strong, both
    expect(el.querySelectorAll("em").length).toBe(3); // em, ital, both
    expect(el.querySelector("code.md-code")?.textContent).toBe("194A");
    expect(el.querySelector("s")?.textContent).toBe("old");
    const links = el.querySelectorAll("a.md-link");
    expect(links.length).toBe(1);
    expect(links[0].getAttribute("href")).toBe("https://www.au.bank.in/fd");
    expect(el.textContent).toContain("bad");
    expect(el.textContent).toContain("snake_case");
    expect(el.textContent).toContain("7.00%*");
    expect(el.textContent).not.toMatch(NAKED_MD);
  });

  it("strips unbalanced tokens cleanly while preserving footnote markers and snake_case", () => {
    const el = mount(h("p", null, renderInline("Broken **bold and __under and `tick and ~~tilde and * ₹100 Cr rate_id")));
    expect(el.textContent).not.toMatch(NAKED_MD);
    expect(el.textContent).toContain("* ₹100 Cr");
    expect(el.textContent).toContain("rate_id");

    const plain = stripMarkdown("### Title\n> Quote with **bold** and `194A` [AU](https://www.au.bank.in/) **orphan\n7.00%* foo_bar");
    expect(plain).not.toMatch(NAKED_MD);
    expect(plain).toContain("Title");
    expect(plain).toContain("Quote with bold and 194A AU");
    expect(plain).toContain("7.00%*");
    expect(plain).toContain("foo_bar");
  });

  it("parses headings mid-block, blockquotes, horizontal rules, fenced code, and pipe tables", () => {
    const md = [
      "Intro line",
      "### Details",
      "> Important **note**",
      "---",
      "```",
      "const x = 1;",
      "```",
      "| Plan | Rate |",
      "| --- | --- |",
      "| **1 yr** | **6.35%** [1] |",
    ].join("\n");
    expect(textBlocks(md)).toEqual([
      { kind: "p", text: "Intro line" },
      { kind: "h", text: "Details" },
      { kind: "quote", text: "Important **note**" },
      { kind: "hr" },
      { kind: "code", text: "const x = 1;" },
      { kind: "table", headers: ["Plan", "Rate"], rows: [["**1 yr**", "**6.35%** [1]"]] },
    ]);
  });

  it("balances ** across citations so bold spanning [1] never leaks naked asterisks", () => {
    const split = claims("**Earn ₹10,000 [1]. Next sentence** here.");
    expect(split.length).toBe(2);
    expect(split[0].text).toBe("**Earn ₹10,000.**");
    expect(split[1].text).toBe("**Next sentence** here.");
    for (const c of split) {
      const el = mount(h("span", null, renderInline(c.text)));
      expect(el.textContent).not.toMatch(NAKED_MD);
    }
  });
});

describe("zero naked markdown across all Message and Card surfaces", () => {
  it("formats Message prose, headings, quotes, code, hr, table citations, simple, notices, suggestion, and followups", () => {
    const ans = makeAnswer({
      text: "Lead **7.25%** [1].\n### Section\n> Quoted *rule* [1]\n---\n```\nEMI = P\n```\n| Col | Val |\n| --- | --- |\n| **FD** | **7.25%** [1] |",
      simple: "Simple **7.25%** summary [S1]",
      notices: ["Check **PAN** status `194A`"],
      suggestion: { text: "Try **RD** [S2]", citation_n: null, action: null },
      followups: ["Compare **FD** vs `RD`?"],
    });
    const el = mount(
      h(Message, { answer: ans, lang: "en", api, sessionId: "s", onAsk: () => undefined, pageUrl: "https://www.au.bank.in/", voiceOut: false }),
    );
    expect(el.querySelector(".answer h5.ans-h")?.textContent).toBe("Section");
    expect(el.querySelector(".answer blockquote.ans-quote em")?.textContent).toBe("rule");
    expect(el.querySelector(".answer pre.ans-pre code")?.textContent).toBe("EMI = P");
    expect(el.querySelector(".answer hr.ans-hr")).not.toBeNull();
    expect(el.querySelectorAll(".answer table.cmp .cite").length).toBeGreaterThanOrEqual(1);
    expect(el.querySelector(".simple b")?.textContent).toBe("7.25%");
    expect(el.querySelector(".notice b")?.textContent).toBe("PAN");
    expect(el.querySelector(".suggest b")?.textContent).toBe("RD");
    expect(el.textContent).not.toMatch(NAKED_MD);

    const copied = formatCopyText(ans, "en");
    const spoken = spokenAnswer(ans);
    expect(copied).not.toMatch(NAKED_MD);
    expect(spoken).not.toMatch(NAKED_MD);
  });

  it("formats Conditions, ListCard, Comparison, TableCard, and CalcResultCard without naked tokens", () => {
    const cond: Card = { type: "conditions", title: "Rules", data: { items: [{ text: "Penalty is **1%** [S1]", cite: 1 }] } };
    const list: Card = { type: "checklist", title: "Docs", data: { items: [{ text: "Bring **PAN** `KYC`", cite: 1 }] } };
    const cmp: Card = {
      type: "comparison",
      title: "Compare",
      data: { columns: ["**Option**"], rows: [{ label: "**FD**", cells: [{ text: "**7.25%** *p.a.*", cite: 1 }] }] },
    };
    const tblData: TableCardData = {
      columns: ["**Slab**"],
      rows: [["**Below ₹1L**", "**2.50%**"]],
      caption: "*Incremental* slabs",
      notes: ["**Note:** `194A` applies"],
    };
    const tbl: Card = { type: "table", title: "Slabs", data: tblData };
    const calc: CalcResult = {
      calculator: "fd_cumulative",
      title: "FD",
      inputs: { amount: 100000, months: 12 },
      summary: { maturity: 106503, total_interest: 6503 },
      alternatives: [{ label: "**12m + 1 day**", detail: "Earn *7.25%*", gain: 1000 }],
      assumptions: ["Uses **quarterly** compounding"],
      disclaimer: "Illustration *only*.",
    };
    const calcCard: Card = { type: "calc_result", title: "FD", data: calc };

    for (const vnode of [
      h(Conditions, { card: cond, lang: "en", onCite: () => undefined }),
      h(ListCard, { card: list, onCite: () => undefined }),
      h(Comparison, { card: cmp, lang: "en", onCite: () => undefined }),
      h(TableCard, { card: tbl, lang: "en", onCite: () => undefined }),
      h(CalcResultCard, { card: calcCard, lang: "en", onCite: () => undefined }),
    ]) {
      const el = mount(vnode);
      expect(el.textContent).not.toMatch(NAKED_MD);
      expect(el.querySelector("b")).not.toBeNull();
    }
  });
});
