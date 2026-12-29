import { describe, expect, it } from "vitest";
import { changed } from "../admin/coverage";

describe("what changed on AU's site, in plain words", () => {
  it("one figure for another is shown as before and after", () => {
    expect(changed("fd|interest_rate|senior|pct: 0.25% p.a. → 0.50% p.a.")).toEqual({ what: "fd, interest rate, senior", said: "0.25% p.a. → 0.50% p.a." });
  });
  it("a long list says only what came and what went", () => {
    expect(changed("credit_card|charge||pct: 1% / 2.99% / 3.49% → 1% / 4%").said).toBe("now also 4%; no longer 2.99%, 3.49%");
  });
  it("the same figures in another order are not called a change of figures", () => {
    expect(changed("service-fee|charge|inr: INR 10 / INR 20 → INR 20 / INR 10").said).toBe("same figures, listed differently");
  });
  it("a new page's figures are cut short", () => {
    expect(changed("au-eternity|limit|inr: 1 / 2 / 3 / 4 / 5 / 6 / 7 / 8").said).toBe("1, 2, 3, 4, 5, 6 and 2 more");
  });
});
