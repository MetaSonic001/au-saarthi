import { describe, expect, it } from "vitest";
import { calcText } from "../src/calcText";
import LINES from "./data/calc_lines.json";

// data/calc_lines.json lists what the calculators say (backend/tests/test_calc_lines.py keeps it current).
describe("calculator text in Hindi", () => {
  it.each(LINES)("translates and keeps every figure: %s", (line) => {
    const hi = calcText(line, "hi");
    expect(hi).toMatch(/[\u0900-\u097F]/);
    const figures = (s: string) => (s.match(/\d[\d,.]*\d|\d/g) ?? []).sort();
    expect(figures(hi)).toEqual(figures(line));
    expect(calcText(line, "en")).toBe(line);
  });
  it("shows unknown text as sent", () => expect(calcText("Something new 5%", "hi")).toBe("Something new 5%"));
});
