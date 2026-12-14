/**
 * Browser-side credential firewall. Mirrors the server's masking so an OTP, PIN, CVV, card or Aadhaar
 * number is caught *before* it leaves the device. The server masks again (defence in depth).
 */

export interface FirewallResult {
  text: string;
  found: string[];
}

const SECRET_KW = String.raw`(?:otp|o\.t\.p|one[\s-]?time[\s-]?(?:password|code)|verification\s+code|ओटीपी)`;
const PIN_KW = String.raw`(?:m-?pin|upi\s*pin|atm\s*pin|pin(?!\s*-?code)|पिन)`;
const JOIN = String.raw`[\s:=\-–—,]*(?:is|was|hai|h|है)?[\s:=\-–—,]*`;

const RULES: [string, RegExp, string][] = [
  ["otp", new RegExp(String.raw`${SECRET_KW}(?![A-Za-z0-9])${JOIN}(?:number\s*)?(\d[\d\s]{2,8}\d)`, "giu"), "[OTP hidden]"],
  ["otp", new RegExp(String.raw`\b(\d{4,8})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*${SECRET_KW}`, "giu"), "[OTP hidden]"],
  ["cvv", new RegExp(String.raw`\b(?:cvv|cvc|cvv2)\b${JOIN}(\d{3,4})\b`, "giu"), "[CVV hidden]"],
  ["pin", new RegExp(String.raw`${PIN_KW}(?![A-Za-z0-9])${JOIN}(\d{4,6})\b`, "giu"), "[PIN hidden]"],
  ["password", new RegExp(String.raw`\b(?:password|passcode|pwd|पासवर्ड)\b${JOIN}(\S{4,})`, "giu"), "[password hidden]"],
  ["card_number", /\b(?:\d[ -]?){12,18}\d\b/g, "[number hidden]"],
  ["aadhaar", /\b\d{4}[ -]?\d{4}[ -]?\d{4}\b/g, "[number hidden]"],
];

export function maskCredentials(input: string): FirewallResult {
  let text = input;
  const found: string[] = [];
  for (const [kind, re, repl] of RULES) {
    re.lastIndex = 0;
    if (re.test(text)) {
      re.lastIndex = 0;
      // Rules without a capture group get the match offset (a number) as the 2nd argument, not a group.
      text = text.replace(re, (m: string, g1: unknown) => (typeof g1 === "string" && g1 ? m.replace(g1, repl) : repl));
      if (!found.includes(kind)) found.push(kind);
    }
  }
  return { text, found };
}
