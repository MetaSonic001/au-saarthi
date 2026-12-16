import { describe, expect, it } from "vitest";
import { claims } from "../src/ui/logic";

describe("claims: citation chips sit after the sentence they support", () => {
  it("keeps each sentence with its own sources", () => {
    const c = claims("AU's FD rate is **7.25%** p.a. (**7.75%** for senior citizens). [1][2] A longer tenure earns **7.60%** p.a. [3]");
    expect(c).toEqual([
      { text: "AU's FD rate is **7.25%** p.a. (**7.75%** for senior citizens).", cites: [1, 2] },
      { text: "A longer tenure earns **7.60%** p.a.", cites: [3] },
    ]);
  });
  it("moves a mid-sentence citation to the end of its sentence", () => {
    const c = claims("The rate is 7.25% [1] for 2 years. Next sentence.");
    expect(c[0]).toEqual({ text: "The rate is 7.25% for 2 years.", cites: [1] });
    expect(c[1].text).toBe("Next sentence.");
  });
  it("puts the punctuation before the chip", () => {
    expect(claims("Penalty is 1% [2].")).toEqual([{ text: "Penalty is 1%.", cites: [2] }]);
  });
  it("does not end a sentence at p.a. or Rs.", () => {
    expect(claims("Rs. 500 earns 7% p.a. on deposits [1]. Done.")[0]).toEqual({ text: "Rs. 500 earns 7% p.a. on deposits.", cites: [1] });
  });
  it("text without citations is one claim", () => {
    expect(claims("Plain text. More.")).toEqual([{ text: "Plain text. More.", cites: [] }]);
  });
  it("Hindi danda ends a sentence", () => {
    expect(claims("दर 7.25% है। [1] बाकी।")).toEqual([
      { text: "दर 7.25% है।", cites: [1] },
      { text: "बाकी।", cites: [] },
    ]);
  });
});
