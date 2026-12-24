import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { maskCredentials } from "../src/firewall";

// Shared with backend/tests/test_masking_near.py, so the browser and the server hide the same things.
const cases = JSON.parse(readFileSync(resolve(process.cwd(), "../backend/tests/data/masking_cases.json"), "utf-8")) as {
  hide: [string, string][];
  keep: string[];
  then: [string, string][];
  then_keep: [string, string][];
};

describe("browser credential masking", () => {
  it.each(cases.hide)("hides the secret in: %s", (text, secret) => {
    const r = maskCredentials(text);
    expect(r.text).not.toContain(secret);
    expect(r.text).toContain("hidden]");
    expect(maskCredentials(r.text).text).toBe(r.text);
  });
  it.each(cases.keep)("keeps: %s", (text) => {
    expect(maskCredentials(text)).toEqual({ text, found: [] });
  });
  it.each(cases.then)("after %s, hides the bare number %s", (before, text) => {
    expect(maskCredentials(text, before).text).toBe("[OTP hidden]");
  });
  it.each(cases.then_keep)("after %s, keeps %s", (before, text) => {
    expect(maskCredentials(text, before)).toEqual({ text, found: [] });
  });
  it("hides a PAN", () => {
    expect(maskCredentials("my pan is ABCDE1234F").text).toBe("my pan is [PAN hidden]");
  });
});
