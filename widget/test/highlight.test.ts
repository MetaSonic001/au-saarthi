import { beforeEach, describe, expect, it } from "vitest";
import { clearPage, findRow, highlightQuote, isSamePage, pendingHighlightId, rowValues } from "../src/highlight";
import { parseSse } from "../src/api";
import { maskCredentials } from "../src/firewall";

const TABLES = `
<h2>1.a) Domestic Retail Fixed Deposit Interest Rates</h2>
<table><tr><td>Tenures</td><td>Interest Rates (per annum)</td><td>Annualized Yield</td></tr>
<tr><td>18 months 1 days to 24 months</td><td>7.00%</td><td>7.19%</td></tr></table>
<h2>2. Senior Citizen Fixed Deposit Interest Rates</h2>
<table><tr><td>Tenures</td><td>Interest Rates (Per annum)</td><td>Annualized Yield</td></tr>
<tr id="sr"><td>18 months 1 days to 24 months</td><td>7.50%</td><td>7.71%</td></tr></table>
<p id="p">Video KYC enables you to open an AU Savings Account instantly.</p>`;

describe("highlight on AU's real page", () => {
  beforeEach(() => {
    document.body.innerHTML = TABLES;
  });

  it("reads cell values from an indexed table row", () => {
    expect(rowValues("Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50%")).toEqual(["18 months 1 days to 24 months", "7.50%"]);
    expect(rowValues("Senior citizens get 0.50% extra.")).toBeNull();
  });

  it("picks the senior-citizen row, not the regular row with the same tenure", () => {
    const row = findRow("Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50% | Annualized Yield: 7.71%");
    expect(row?.id).toBe("sr");
  });

  it("highlights a table row and a prose sentence", () => {
    expect(highlightQuote("Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50%")).toBe(true);
    expect(document.getElementById("sr")?.hasAttribute("data-saarthi-row")).toBe(true);
    expect(highlightQuote("Video KYC enables you to open an AU Savings Account instantly.")).toBe(true);
    expect(document.getElementById("sr")?.hasAttribute("data-saarthi-row")).toBe(false);
    expect(document.querySelector("mark[data-saarthi-mark]")?.textContent).toContain("Video KYC");
  });

  it("clears an old row and sentence highlight before a new question", () => {
    expect(highlightQuote("Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 7.50%")).toBe(true);
    clearPage();
    expect(document.querySelector("[data-saarthi-row]")).toBeNull();
    expect(document.querySelector("mark[data-saarthi-mark]")).toBeNull();
  });

  it("does not highlight a row when a value differs", () => {
    expect(highlightQuote("Tenures: 18 months 1 days to 24 months | Interest Rates (Per annum): 9.99%")).toBe(false);
  });
});

describe("helpers", () => {
  it("parses SSE events", () => {
    expect(parseSse('event: x\ndata: {"type":"status","stage":"searching"}')).toEqual({ type: "status", stage: "searching" });
    expect(parseSse("data: not json")).toBeNull();
  });

  it("recognises same-page links and pending highlights", () => {
    expect(isSamePage("https://www.au.bank.in/a/b/", "https://www.au.bank.in/a/b#x")).toBe(true);
    expect(isSamePage("https://www.au.bank.in/a/c", "https://www.au.bank.in/a/b")).toBe(false);
    expect(pendingHighlightId("#saarthi=abc%3A7:~:text=x")).toBe("abc:7");
  });

  it("masks credentials before they leave the browser", () => {
    const r = maskCredentials("my OTP is 482913 and card 4111 1111 1111 1111");
    expect(JSON.stringify(r)).not.toContain("482913");
    expect(JSON.stringify(r)).not.toContain("4111 1111 1111 1111");
  });
});
