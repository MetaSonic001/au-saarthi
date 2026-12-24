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
const CVV_KW = String.raw`(?:cvv2?|cvc|card\s+verification)`;
const PWD_KW = String.raw`(?:password|passcode|passwd|pwd|पासवर्ड)`;
// Words saying what happened to the password ("was stolen", "reset kaise kare"): not the password itself.
const PWD_EVENT = String.raw`(?:stolen|hacked|leaked|compromised|changed|reset|expired|forgotten|forgot|lost|blocked|locked|wrong|incorrect|not|kya|kaise|chori|bhool|galat|reset|change|kab|for|and|nahi|nahin|help|issue|problem|error|link|policy|rule|rules|limit|please|batao|bata)`;
const JOIN = String.raw`[\s:=\-–—,]*(?:is|was|hai|h|है)?[\s:=\-–—,]*`;

const RULES: [string, RegExp, string][] = [
  ["otp", new RegExp(String.raw`${SECRET_KW}(?![A-Za-z0-9])${JOIN}(?:number\s*)?(\d[\d\s]{2,13}\d)`, "giu"), "[OTP hidden]"],
  ["otp", new RegExp(String.raw`\b(\d{4,8})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*${SECRET_KW}`, "giu"), "[OTP hidden]"],
  ["pin", new RegExp(String.raw`\b(\d{4,6})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*${PIN_KW}(?![A-Za-z0-9])`, "giu"), "[PIN hidden]"],
  ["cvv", new RegExp(String.raw`\b(?:cvv|cvc|cvv2)\b${JOIN}(\d{3,4})\b`, "giu"), "[CVV hidden]"],
  ["pin", new RegExp(String.raw`${PIN_KW}(?![A-Za-z0-9])${JOIN}(\d{4,6})\b`, "giu"), "[PIN hidden]"],
  ["password", new RegExp(String.raw`${PWD_KW}(?:\s*[:=\-–—]+\s*|\s+(?:is|was|hai|h|है)[\s:=\-–—,]+|[\s,]+(?=\S*\d))(?!${PWD_EVENT}\b|(?:\[\w+ )?hidden\])(\S{4,64})`, "giu"), "[password hidden]"],
  ["pan", /\b[A-Z]{5}\d{4}[A-Z]\b/gi, "[PAN hidden]"],
  ["card_number", /\b(?:\d[ -]?){12,18}\d\b/g, "[number hidden]"],
  ["aadhaar", /\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b/g, "[number hidden]"],
];

// People put any words between the keyword and the code ("OTP is as the following 123466"), so after the exact rules
// every number close behind a keyword is treated as that secret, unless the words around it say it is something else
// (an amount, a year, a helpline, "10 minutes"). Mirrors _mask_near in security/pii.py. No regex lookbehind: older
// Safari can't parse it.
const NEAR_CHARS = 80;
const NEAR_KW: [string, RegExp, number, number][] = [
  ["otp", new RegExp(`${SECRET_KW}(?![A-Za-z0-9])`, "giu"), 4, 8],
  ["cvv", new RegExp(`${CVV_KW}(?![A-Za-z0-9])`, "giu"), 3, 4],
  ["pin", new RegExp(`${PIN_KW}(?![A-Za-z0-9])`, "giu"), 4, 6],
  ["password", new RegExp(`${PWD_KW}(?![A-Za-z0-9])`, "giu"), 4, 12],
];
const NEAR_OTHER =
  /₹|\b(?:rs|inr|rupees?|amount|balance|limit|loan|fd|rd|deposit|salary|emi|invest\w*|sav(?:e|ings?)|debited|deducted|withdrawn|withdrew|transferred|paid|pay|lost|gone|stolen|spent|charged|fees?|kat|kate|paise|paisa|helpline|call|dial|pin\s*-?code|area|city|branch|ifsc)\b|रुपये|रुपए|रुपया|लोन|जमा|कॉल|हेल्पलाइन/i;
const NEAR_PREV = /\b(?:ending|ending\s+(?:in|with)|last|above|below|over|than|upto|up\s+to|since|year)\s*$/i;
const NEAR_UNIT =
  /^\s*(?:%|\/-|rs\b|rupees?|rupaye|lakhs?|lacs?|crores?|k\b|thousand|hazaa?r|digits?|min(?:ute)?s?\b|sec(?:ond)?s?\b|hours?|days?|months?|years?|times?|attempts?|रुपये|रुपए|लाख|हज़ार|हजार|अंक|मिनट)/i;
const REVERSED = new RegExp(
  String.raw`(^|[^\d,.₹])(\d{4,8})(\s+(?:(?:is|was|hai|h|the|this|my|mera|meri|a|code|number|as|for|from|credit|debit|card|bank|au|atm|है|मेरा|मेरी)\s+){1,7})(?:(${SECRET_KW})|(${PIN_KW}))(?![A-Za-z0-9])`,
  "giu",
);
const NEAR_PWD = new RegExp(String.raw`(${PWD_KW}(?![A-Za-z0-9])[^\d\[\n]{0,60}?\s)(?=\S*[A-Za-z])(?=\S*\d)[^\s\[\]₹]{6,64}`, "giu");
// A code read out in words, and "the code is 123466" (mirrors _SPOKEN and _BARE_CODE in security/pii.py).
const DIGIT_WORD = "(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple|shunya|ek|do|teen|tin|char|chaar|paanch|panch|chhe|chhah|che|saat|aath|nau|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पांच|पाँच|छह|छः|छे|सात|आठ|नौ)";
const SPOKEN = new RegExp(String.raw`(^|[^A-Za-z\u0900-\u097F])${DIGIT_WORD}(?:[\s,.\-]+${DIGIT_WORD}){3,}(?![A-Za-z\u0900-\u097F])`, "giu");
const ANY_KW = new RegExp(`${SECRET_KW}|${CVV_KW}|${PIN_KW}|${PWD_KW}`, "iu");
const BARE_CODE = new RegExp(String.raw`(?:([A-Za-z]+)[\s\-]+|^|[^A-Za-z])(?:code|कोड)${JOIN}(\d{6})(?![\d%]|[,.]\d)`, "giu");
// "I told him 556129 which was the otp": a bare six-digit number earlier in the same sentence as the keyword.
const BEFORE_OTP = new RegExp(String.raw`(^|[^\d,.₹\-])(\d{6})(?![\d%]|[,.]\d)(?=([^\d\n.!?।\[]{1,60}?)${SECRET_KW}(?![A-Za-z0-9]))`, "giu");
const NOT_SECRET_CODE = /^(?:pin|area|post|postal|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr)$/i;
const isYear = (d: string) => d.length === 4 && /^(?:19|20)/.test(d); // also the 1930 helpline

function maskNear(input: string, found: string[]): string {
  const add = (k: string) => void (found.includes(k) || found.push(k));
  let text = input;
  if (ANY_KW.test(text)) text = text.replace(SPOKEN, (_m: string, pre: string) => (add("otp"), `${pre}[OTP hidden]`));
  text = text.replace(BARE_CODE, (m: string, word: string | undefined, num: string) => {
    if (NOT_SECRET_CODE.test(word ?? "")) return m;
    add("otp");
    return m.slice(0, -num.length) + "[OTP hidden]";
  });
  text = text.replace(BEFORE_OTP, (m: string, pre: string, _num: string, between: string, at: number, all: string) => {
    if (NEAR_OTHER.test(between) || NEAR_UNIT.test(between) || NEAR_OTHER.test(all.slice(Math.max(0, at - 30), at + pre.length))) return m;
    add("otp");
    return `${pre}[OTP hidden]`;
  });
  text = text.replace(REVERSED, (m: string, pre: string, num: string, link: string, otp?: string, pin?: string) => {
    if (isYear(num)) return m;
    add(otp ? "otp" : "pin");
    return `${pre}[${otp ? "OTP" : "PIN"} hidden]${link}${otp ?? pin}`;
  });
  text = text.replace(NEAR_PWD, (_m: string, head: string) => {
    add("password");
    return `${head}[password hidden]`;
  });
  const spans = new Map<number, [number, string]>();
  for (const [kind, kw, lo, hi] of NEAR_KW) {
    for (const m of text.matchAll(kw)) {
      const at = m.index ?? 0;
      if (at > 0 && /[A-Za-z0-9[]/.test(text[at - 1])) continue;
      const from = at + m[0].length;
      const win = text.slice(from, from + NEAR_CHARS);
      let seg = 0;
      for (const n of win.matchAll(/\d(?:[ -]?\d)+/g)) {
        const i = n.index ?? 0;
        const between = win.slice(seg, i);
        seg = i + n[0].length;
        if (between.includes("hidden]")) break; // this keyword's value is already masked
        const start = from + i;
        const end = start + n[0].length;
        const digits = n[0].replace(/\D/g, "");
        const after = text.slice(end, end + 14);
        if (digits.length < lo || digits.length > hi || isYear(digits)) continue;
        if (NEAR_OTHER.test(between) || NEAR_PREV.test(between) || ",.₹".includes(text[start - 1])) continue;
        if (/^(?:[A-Za-z\d]|[,.]\d)/.test(after) || NEAR_UNIT.test(after)) continue;
        if (!spans.has(start)) spans.set(start, [end, kind]);
      }
    }
  }
  for (const [start, [end, kind]] of [...spans].sort((a, b) => b[0] - a[0])) {
    add(kind);
    text = `${text.slice(0, start)}[${kind === "password" ? kind : kind.toUpperCase()} hidden]${text.slice(end)}`;
  }
  return text;
}

export function maskCredentials(input: string): FirewallResult {
  // ०१२३ → 0123 (one character each): the rules below read ASCII digits. Text with nothing to hide is returned as typed.
  let text = input.replace(/[०-९]/g, (d) => String(d.charCodeAt(0) - 0x0966));
  const found: string[] = [];
  for (const [kind, re, repl] of RULES) {
    re.lastIndex = 0;
    if (re.test(text)) {
      re.lastIndex = 0;
      // Rules without a capture group get the match offset (a number) as the 2nd argument, not a group.
      text = text.replace(re, (m: string, g1: unknown) => (typeof g1 === "string" && g1 ? m.slice(0, m.lastIndexOf(g1)) + repl + m.slice(m.lastIndexOf(g1) + g1.length) : repl));
      if (!found.includes(kind)) found.push(kind);
    }
  }
  text = maskNear(text, found);
  return { text: found.length ? text : input, found };
}
