/**
 * Browser-side credential firewall. Mirrors the server's masking so an OTP, PIN, CVV, card or Aadhaar
 * number is caught *before* it leaves the device. The server masks again (defence in depth).
 */

export interface FirewallResult {
  text: string;
  found: string[];
}

const SECRET_KW = String.raw`(?:[o0][\s.]{0,2}t[\s.]{0,2}p(?:s|p)?|one[\s\-]?time[\s\-]?(?:password|code|pin)|verification\s+code|ओ[\s.]{0,2}टी[\s.]{0,2}पी)`;
const PIN_KW = String.raw`(?:[mt]-?pin|m\s+pin|upi\s*pin|atm\s*pin|pin(?!\s*-?code)|पिन)`;
const CVV_KW = String.raw`(?:cvv2?|cvc|card\s+verification|सी\s?वी\s?वी)`;
const PWD_KW = String.raw`(?:password|passcode|passwd|pwd|पासवर्ड)`;
// Words saying what happened to the password ("was stolen", "reset kaise kare"): not the password itself.
const PWD_EVENT = String.raw`(?:stolen|hacked|leaked|compromised|changed|reset|expired|forgotten|forgot|lost|blocked|locked|wrong|incorrect|not|kya|kaise|chori|bhool|galat|reset|change|kab|for|and|nahi|nahin|help|issue|problem|error|link|policy|rule|rules|limit|please|batao|bata|here|yahan|yaha|yeh|ye|this|as|the|below|following|यह|यहाँ|यहां)`;
const JOIN = String.raw`[\s:=\-–—,]*(?:is|was|hai|h|है)?[\s:=\-–—,]*`;

const RULES: [string, RegExp, string][] = [
  ["otp", new RegExp(String.raw`${SECRET_KW}(?![A-Za-z0-9])${JOIN}(?:number\s*)?(\d[\d\s]{2,13}\d)`, "giu"), "[OTP hidden]"],
  ["otp", new RegExp(String.raw`\b(\d{4,8})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*${SECRET_KW}`, "giu"), "[OTP hidden]"],
  ["pin", new RegExp(String.raw`\b(\d{4,6})\b\s*(?:is|hai|h|है)?\s*(?:my|mera|meri)?\s*${PIN_KW}(?![A-Za-z0-9])`, "giu"), "[PIN hidden]"],
  ["cvv", new RegExp(String.raw`\b(?:cvv|cvc|cvv2)\b${JOIN}(\d{3,4})\b`, "giu"), "[CVV hidden]"],
  ["pin", new RegExp(String.raw`${PIN_KW}(?![A-Za-z0-9])${JOIN}(\d{4,6})\b`, "giu"), "[PIN hidden]"],
  ["password", new RegExp(String.raw`${PWD_KW}(?:\s*[:=\-–—]+\s*|\s+(?:is|was|hai|h|है)[\s:=\-–—,]+|[\s,]+(?=\S*\d))(?!${PWD_EVENT}\b|(?:\[\w+ )?hidden\])(\S{4,64})`, "giu"), "[password hidden]"],
  ["pan", /\b[A-Z]{5}\d{4}[A-Z]\b/gi, "[PAN hidden]"],
  ["card_number", /\b(?:\d[ -]?){12,18}\d\b/g, "[CARD NUMBER hidden]"],
  ["aadhaar", /\b(?!91[6-9])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b/g, "[AADHAAR hidden]"],
];

// People put any words between the keyword and the code ("OTP is as the following 123466"), so after the exact rules
// every number close behind a keyword is treated as that secret, unless the words around it say it is something else
// (an amount, a year, a helpline, "10 minutes"). Mirrors _mask_near in privacy/rules.py. No regex lookbehind: older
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
// A code read out in words, and "the code is 123466" (mirrors _SPOKEN and _BARE_CODE in privacy/rules.py).
const DIGIT_WORD = "(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple|shunya|ek|do|teen|tin|char|chaar|paanch|panch|chhe|chhah|che|saat|aath|nau|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पांच|पाँच|छह|छः|छे|सात|आठ|नौ)";
const SPOKEN = new RegExp(String.raw`(^|[^A-Za-z\u0900-\u0963\u0966-\u097F])${DIGIT_WORD}(?:[\s,.\-]+${DIGIT_WORD}){3,}(?![A-Za-z\u0900-\u0963\u0966-\u097F])`, "giu");
const ANY_KW = new RegExp(`${SECRET_KW}|${CVV_KW}|${PIN_KW}|${PWD_KW}`, "iu");
const BARE_CODE = new RegExp(String.raw`(?:([A-Za-z]+)[\s\-]+|^|[^A-Za-z])(?:code|कोड)${JOIN}(\d{6})(?![\d%]|[,.]\d)`, "giu");
// "I told him 556129 which was the otp": a bare six-digit number earlier in the same sentence as the keyword.
const BEFORE_OTP = new RegExp(String.raw`(^|[^\d,.₹\-])(\d{6})(?![\d%]|[,.]\d)(?=([^\d\[]{1,60}?)${SECRET_KW}(?![A-Za-z0-9]))`, "giu");
const NOT_SECRET_CODE = /^(?:pin|area|post|postal|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr|hsn|sac|mcc|bsr|purpose|state|gst|category)$/i;
const isYear = (d: string) => d.length === 4 && /^(?:19|20)/.test(d); // also the 1930 helpline

// Ways people write a secret that the rules above miss. Mirrors _EXTRA in privacy/rules.py line by line: group 1 is kept,
// group 2 hidden, the last item says which words nearby veto it.
const EXTRA: [string, RegExp, string][] = [
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])otps?)(\d{4,8})(?!\d)`, "giu"), ""],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])${SECRET_KW}(?![A-Za-z0-9])[^\d\n\[]{0,40}?)(\d(?:\s?[.,_\/\-]\s?\d|\s\d){3,7})(?!\d)`, "giu"), ""],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])${SECRET_KW}(?![A-Za-z0-9])[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{3}[,.]\d{3})(?!\d)`, "giu"), ""],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my|mera|meri|the|मेरा)\s+opt(?:\s+(?:no|number|code))?[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{4,8})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my|mera|meri|login|security|access|auth|authentication|मेरा|मेरी)\s+(?:code|कोड)[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{4,8})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), "other"],
  ["otp", new RegExp(String.raw`(^|[^\dA-Za-z,.₹\/+\-])(0\d{5})(?![\d%\/]|[,.\-]\d)`, "giu"), "code"],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:codes?|कोड)[^\d\n.!?।\[]{1,45}?)(\d{6})(?![\d%]|[,.]\d)`, "giu"), "all"],
  ["otp", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:sms|texted|a\s+text|text\s+message|msg|messaged?|verify|verification|log\s?in|एसएमएस|मैसेज|लॉगिन)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])[^\d\n\[]{1,45}?)(\d{6})(?![\d%]|[,.]\d)`, "giu"), "all"],
  ["otp", new RegExp(String.raw`(^|[^\d,.₹A-Za-z\-])(\d{6})(?![\d%]|[,.]\d)(?=[^\d\n\[]{1,45}?[^A-Za-z0-9\u0900-\u0963\u0966-\u097F](?:sms|texted|a\s+text|text\s+message|msg|messaged?|verify|log\s?in|एसएमएस|मैसेज|लॉगिन)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))`, "giu"), "all"],
  ["cvv", new RegExp(String.raw`((?:digits?|number|code)[^\d\n]{0,12}(?:on|at|behind)\s+(?:the\s+)?back[^\d\n\[]{0,20}?)(\d{3,4})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["cvv", new RegExp(String.raw`((?:card|कार्ड)\s+(?:ke|के)\s+(?:peeche|piche|पीछे)[^\d\n\[]{0,20}?)(\d{3})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["password", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])${PWD_KW}\s+(?:(?:is|hai|है)\s+)?(?:here|yahan?(?:\s+hai)?|ye?h?\s+(?:raha|rahi|hai)|as\s+follows|below|यहाँ(?:\s+है)?|यह\s+रहा)\s*[:=\-]+\s*)([^\s\[]\S{3,63})`, "giu"), ""],
  ["password", new RegExp(String.raw`(user\s*(?:name|id)\s*(?:is|hai|:)?\s*(?!(?:and|or|aur|ya|password)(?![A-Za-z]))[^\s\[]+\s+(?:and\s+|aur\s+)?${PWD_KW}\s+)(?!${PWD_EVENT}(?![A-Za-z]))([^\s\[]\S{3,63})`, "giu"), ""],
  ["pan", new RegExp(String.raw`(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{5}[ \-]\d{4}[ \-]?[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "gu"), ""],
  ["pan", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F\[])pan(?:\s*(?:card|no|number|is|hai|:))*\s*)([A-Z]{5}[ \-]?\d{4}[ \-]?[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["account_number", new RegExp(String.raw`((?:(?:customer|cust|client|user|login|net\s?banking)\s*id|cif)(?:\s*(?:no|number))?\.?[\s:=\-–—,"'(*#]*(?:(?:is|was|are|hai|h|है)[\s:=\-–—,"'(*#]*)?)(\d{6,12})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["id_number", new RegExp(String.raw`((?:passport|पासपोर्ट)[^\d\n\[]{0,25}?)([A-Z]\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["id_number", new RegExp(String.raw`((?:voter|epic)[^\d\n\[]{0,25}?)([A-Z]{3}\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["id_number", new RegExp(String.raw`(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{2}[ \-]?\d{2}[ \-]?(?:19|20)\d{2}[ \-]?\d{7})(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["cvv", new RegExp(String.raw`(^|[^\d,.₹])(\d{3,4})(?=\s+(?:(?:is|was|hai|h|है)\s+)?(?:(?:my|the|mera|मेरा)\s+)?${CVV_KW}(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))`, "giu"), ""],
  ["id_number", new RegExp(String.raw`(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["id_number", new RegExp(String.raw`(^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])([A-Z]{4}\d{5}[A-Z])(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
  ["date_of_birth", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:dob|d\.o\.b\.?|date\s+of\s+birth|birth\s?date|born\s+on|janm\s?(?:din|tithi|tarikh|tareekh)|जन्म\s?(?:तिथि|तारीख|दिन))[^\d\n\[]{0,15}?)(\d{1,2}[\/.\- ]\d{1,2}[\/.\- ](?:19|20)\d{2})(?!\d)`, "giu"), ""],
  ["name", new RegExp(String.raw`((?:^|[^A-Za-z0-9\u0900-\u0963\u0966-\u097F])(?:my\s+name\s+is|mera\s+na+m|मेरा\s+नाम)\s+)((?!(?:hai|h|है|and|aur|और|i|me|not|on|in|is|the|a|an|wrong|spelt|spelled|misspelled|changed|change|different|missing|printed|incorrect|galat|nahi|kaise|kya|badalna|still|shown|showing|from|main|mujhe|want|need|with|please|which|what|looking|मुझे|मैं)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))[A-Za-z\u0900-\u0963\u0970-\u097F]{2,20}(?:\s+(?!(?:hai|h|है|and|aur|और|i|me|not|on|in|is|the|a|an|wrong|spelt|spelled|misspelled|changed|change|different|missing|printed|incorrect|galat|nahi|kaise|kya|badalna|still|shown|showing|from|main|mujhe|want|need|with|please|which|what|looking|मुझे|मैं)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F]))[A-Za-z\u0900-\u0963\u0970-\u097F]{2,20})?)(?![A-Za-z0-9\u0900-\u0963\u0966-\u097F])`, "giu"), ""],
];
const CODE_OTHER = /\b(?:pin\s?code|pincode|area|post(?:al)?|zip|branch|ifsc|swift|micr|dial|country|std|isd|promo|coupon|offer|referral|error|product|qr|hsn|sac|mcc|bsr|purpose|state|gst|category|merchant|application|reference|ref|complaint|ticket|request|account|a\/c)\b|पिन\s*कोड/iu;
const MONEY_NEAR = /\b(?:debit(?!\s+card)|credited|sent|bheja|bheje|refund|cashback|price|cost|worth)\b/iu;
const LOSS_AFTER = /^\s*(?:(?:is|are|was|were|got|has|have|been|bhi|से|se)\s+){0,3}(?:gone|lost|stolen|debit\w*|deduct\w*|withdraw\w*|taken|kat|kate|kata|nikal\w*|chal[ae]|ud|कट|निकल|गायब|चले)/iu;
const LINKED = /(?:\b(?:is|was|are|hai)|है|[:=])\s*$|^\s*for\s+(?!an?\s)(?:[a-z]+\s+){1,4}$/iu;
const CLAUSE = /\b(?:and|but|aur|lekin|so|then|limit|amount|maximum|minimum|fees?|charges?)\b|[,;.!?।\n]|और|लेकिन/iu;
// Another question after the number says nothing about the number: "log in with 731904 and what is the FD rate?"
const NEXT_ASK = /(?:\b(?:and|aur|but)\b|[,;.!?।\n])\s*(?=(?:what|how|which|show|tell|please|check|is|kya|batao)\b)/iu;
const ONLY_CODE = /^[^A-Za-z0-9\u0900-\u0963\u0966-\u097F]*\d(?:[\s-]?\d){3,7}[^A-Za-z0-9\u0900-\u0963\u0966-\u097F]*$/u;
// Personal details the server would hide too, hidden here so they never leave the device. Not secrets: no warning is shown.
const PERSONAL: [RegExp, string][] = [
  [/[\w.-]{2,64}@(?:ok\w+|ybl|ibl|axl|paytm|upi|apl|aubank|au|sbi|hdfcbank|icici|kotak|yesbank)(?!\w|\.\w)/giu, "[UPI ID hidden]"],
  [/[\w.+-]+@[\w-]+\.[\w.-]+/giu, "[EMAIL hidden]"],
  [/(^|[^\d.,+])((?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5})(?!\d|[,.]\d)/gu, "$1[PHONE hidden]"],
];
const ACCOUNT = /((?:account|a\/c|khata|खाता|खाते)[^\d\n[]{0,30}?)(\d(?:[\s-]?\d){8,17})(?!\d|[,.]\d)/giu;

// The expiry date goes with the card number or CVV it was typed beside. Mirrors _EXPIRY and _EXPIRY_SAID in privacy/rules.py.
const EXPIRY = /(^|[^\d/.\-])((?:0?[1-9]|1[0-2])\s?[/\-]\s?(?:20)?[2-4]\d)(?![\d/%]|[\-.]\d)/gu;
const EXPIRY_SAID =
  /((?:\bexp(?:iry|ires?|iring)?|\bvalid(?:\s+(?:till|thru|through|up\s?to|until))?|एक्सपायरी|वैध)(?![A-Za-z])[^\d\n[]{0,15}?)((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,'’\-]*(?:20)?[2-4]\d|(?:0?[1-9]|1[0-2])[\s.]+(?:20)?[2-4]\d|(?:0[1-9]|1[0-2])[2-4]\d)(?![\d%])/giu;

function maskExpiry(text: string, found: string[]): string {
  if (!found.includes("card_number") && !found.includes("cvv") && !/\[(?:CARD NUMBER|CVV) hidden\]/.test(text)) return text;
  const out = text.replace(EXPIRY, "$1[EXPIRY hidden]").replace(EXPIRY_SAID, "$1[EXPIRY hidden]");
  if (out !== text && !found.includes("expiry")) found.push("expiry");
  return out;
}

// "my OTPs are 023442 and 556677": the second code, once the first is hidden.
const SECOND = /(\[OTP hidden\]\s*(?:and|or|aur|ya|&|\/|,|और|या)\s*)(\d{4,8})(?![A-Za-z0-9%\u0900-\u0963\u0966-\u097F]|[,.]\d)/giu;

function maskSecond(text: string): string {
  return text.replace(SECOND, (m: string, pre: string, num: string, at: number, all: string) => {
    const after = all.slice(at + m.length, at + m.length + 40).split(NEXT_ASK)[0];
    if (num.endsWith("000") || NEAR_UNIT.test(after) || LOSS_AFTER.test(after) || NEAR_OTHER.test(after) || MONEY_NEAR.test(after)) return m;
    return `${pre}[OTP hidden]`;
  });
}

function maskExtra(input: string, add: (k: string) => void): string {
  let text = input;
  for (const [kind, re, guard] of EXTRA) {
    text = text.replace(re, (m: string, pre: string, num: string, at: number, all: string) => {
      const start = at + pre.length;
      const around = all.slice(Math.max(0, at - 25), start);
      const after = all.slice(start + num.length, start + num.length + 25).split(NEXT_ASK)[0];
      if (guard && CODE_OTHER.test(around)) return m;
      if ((guard === "all" || guard === "other") && (NEAR_OTHER.test(around) || MONEY_NEAR.test(around) || NEAR_UNIT.test(after))) return m;
      if (guard === "all" && (num.endsWith("000") || NEAR_OTHER.test(after) || MONEY_NEAR.test(after) || LOSS_AFTER.test(after))) return m;
      const personal = kind === "name" || kind === "date_of_birth"; // hidden, but no secret: no warning
      if (!personal) add(kind);
      return `${pre}[${kind.replace(/_/g, " ").toUpperCase()} hidden]${kind === "date_of_birth" ? ` (born ${num.slice(-4)})` : ""}`;
    });
  }
  return text;
}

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
        if (LOSS_AFTER.test(text.slice(end, end + 40))) continue;
        if ((NEAR_OTHER.test(between) && !(LINKED.test(between) && !CLAUSE.test(between))) || NEAR_PREV.test(between) || ",.₹".includes(text[start - 1])) continue;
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

/** `before` is the customer's previous message: after "my OTP is", a message that is only a number is that OTP. */
export function maskCredentials(input: string, before = ""): FirewallResult {
  // ०१२३ → 0123 (one character each): the rules below read ASCII digits. Text with nothing to hide is returned as typed.
  const typed = input.replace(/[\u200b-\u200f\u2060-\u2064\ufeff]/g, "").replace(/[०-९০-৯੦-੯૦-૯୦-୯௦-௯౦-౯೦-೯൦-൯]/g, (d) => String((d.charCodeAt(0) & 0x7f) - 0x66)).normalize("NFKC");
  if (before && ONLY_CODE.test(typed) && !/000\D*$/.test(typed) && (ANY_KW.test(before) || /\[(?:OTP|PIN|CVV|password) hidden\]/i.test(before)))
    return { text: "[OTP hidden]", found: ["otp"] };
  const found: string[] = [];
  let text = maskExtra(typed, (k) => void (found.includes(k) || found.push(k)));
  for (const [kind, re, repl] of RULES) {
    re.lastIndex = 0;
    if (re.test(text)) {
      re.lastIndex = 0;
      // Rules without a capture group get the match offset (a number) as the 2nd argument, not a group.
      text = text.replace(re, (m: string, g1: unknown) => (typeof g1 === "string" && g1 ? m.slice(0, m.lastIndexOf(g1)) + repl + m.slice(m.lastIndexOf(g1) + g1.length) : repl));
      if (!found.includes(kind)) found.push(kind);
    }
  }
  text = maskSecond(maskNear(text, found));
  text = text.replace(ACCOUNT, (_m: string, head: string) => {
    if (!found.includes("account_number")) found.push("account_number");
    return `${head}[ACCOUNT NUMBER hidden]`;
  });
  text = maskExpiry(text, found);
  for (const [re, repl] of PERSONAL) text = text.replace(re, repl);
  return { text: text === typed ? input : text, found };
}

export type HiddenKind = "otp" | "pin" | "cvv" | "password" | "card" | "account" | "identity" | "contact";
const LABELS: [RegExp, HiddenKind][] = [
  [/^OTP$/i, "otp"],
  [/^(?:UPI )?PIN$/i, "pin"],
  [/^CVV$/i, "cvv"],
  [/^PASSWORD$/i, "password"],
  [/^(?:CARD NUMBER|EXPIRY)$/i, "card"],
  [/^ACCOUNT NUMBER$/i, "account"],
  [/^(?:AADHAAR|PAN|ID NUMBER)$/i, "identity"],
  [/^(?:PHONE|EMAIL|UPI ID|NAME|ADDRESS|DATE OF BIRTH)$/i, "contact"],
];

/** What was hidden in an already masked message, read from its "[OTP hidden]" marks, so the chat can say why. */
export function hiddenKinds(masked: string): HiddenKind[] {
  const kinds = new Set<HiddenKind>();
  for (const m of masked.matchAll(/\[([A-Za-z ]{3,16}) hidden\]/g)) {
    const hit = LABELS.find(([re]) => re.test(m[1]));
    if (hit) kinds.add(hit[1]);
  }
  return [...kinds];
}
