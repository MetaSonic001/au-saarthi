// Au-saarthi-enigma-trio: the AU Saarthi deck rebuilt as editable slides in the original's visual language.
const path = require("path");
const pptxgen = require("pptxgenjs");
const React = require("react");
const RDS = require("react-dom/server");
const sharp = require("sharp");
const fa = require("react-icons/fa6");
const { applyTheme } = require(process.env.SKILL + "/scripts/apply_theme.js");

const A = (f) => path.join(__dirname, "assets", f);
const PUR = "3B1A5A", PUR2 = "5B2A86", ORG = "F7941D", LAV = "ECE5F5", LAV2 = "E1DAEC", TXT = "2A1740", MUT = "5E5070", WHITE = "FFFFFF", BG = "F9F6FC";

const THEME = {
  name: "AU Saarthi",
  headFontFace: "Arial",
  bodyFontFace: "Arial",
  colors: { dk1: TXT, lt1: WHITE, dk2: PUR, lt2: BG, accent1: PUR, accent2: ORG, accent3: PUR2, accent4: "8E6BB8", accent5: "C9B8E0", accent6: "1F7A4D", hlink: PUR2, folHlink: "8E6BB8" },
};

const iconCache = {};
async function icon(name, color = PUR, size = 256) {
  const key = name + color;
  if (iconCache[key]) return iconCache[key];
  const svg = RDS.renderToStaticMarkup(React.createElement(fa[name], { color: "#" + color, size: String(size) }));
  const buf = await sharp(Buffer.from(svg)).png().toBuffer();
  return (iconCache[key] = "image/png;base64," + buf.toString("base64"));
}

(async () => {
  const pres = new pptxgen();
  pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
  pres.title = "AU Saarthi: Team Enigma Trio";
  pres.author = "Team Enigma Trio";
  pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };

  const num = { x: 12.55, y: 7.05, w: 0.6, h: 0.3, fontSize: 10, color: "B8A8CC", align: "right" };
  pres.defineSlideMaster({ title: "AU Title", background: { path: A("bg_title.png") }, objects: [] });
  pres.defineSlideMaster({ title: "AU Content", background: { path: A("bg_content.png") }, objects: [], slideNumber: num });
  pres.defineSlideMaster({ title: "AU Plain", background: { path: A("bg_plain.png") }, objects: [], slideNumber: num });

  // ---------- helpers ----------
  const T = (s, text, o) => s.addText(text, { isTextBox: true, fontFace: "Arial", color: TXT, margin: 0, valign: "top", ...o });
  const hl = (parts) => parts.map((p) => (typeof p === "string" ? { text: p } : { text: p[0], options: { color: ORG, bold: true, ...(p[1] || {}) } }));
  function header(s, section, title, opts = {}) {
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 0.32, w: 1.55, h: 0.4, fill: { color: ORG }, rectRadius: 0.2, line: { color: ORG } });
    T(s, opts.pill || "AU SAARTHI", { x: 0.5, y: 0.32, w: 1.55, h: 0.4, fontSize: 12, bold: true, color: PUR, align: "center", valign: "middle" });
    if (section) {
      s.addShape(pres.shapes.LINE, { x: 2.25, y: 0.36, w: 0, h: 0.32, line: { color: "9C8DB0", width: 1 } });
      T(s, section, { x: 2.42, y: 0.32, w: 6, h: 0.4, fontSize: 13, bold: true, color: PUR, valign: "middle", charSpacing: 1 });
    }
    T(s, typeof title === "string" ? title : hl(title), { x: 0.5, y: 0.86, w: opts.titleW || 10.9, h: opts.titleH || 0.75, fontSize: opts.titleSize || 28, bold: true, color: TXT, valign: "middle" });
  }
  function card(s, x, y, w, h, o = {}) {
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, {
      x, y, w, h, rectRadius: o.r ?? 0.15, fill: { color: o.fill || LAV }, line: { color: o.line || o.fill || LAV, width: o.lineW || 0.75 },
      shadow: o.shadow ? { type: "outer", color: "6B4E8C", opacity: 0.18, blur: 8, offset: 2, angle: 90 } : undefined,
    });
  }
  async function iconCircle(s, name, x, y, d = 0.62, o = {}) {
    s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: o.bg || WHITE }, line: { color: o.bg || WHITE } });
    const p = d * 0.52;
    s.addImage({ data: await icon(name, o.fg || PUR), x: x + (d - p) / 2, y: y + (d - p) / 2, w: p, h: p });
  }
  async function banner(s, ico, parts, o = {}) {
    const x = o.x ?? 0.5, y = o.y ?? 6.38, w = o.w ?? 8.6, h = o.h ?? 0.66;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.18, fill: { color: PUR }, line: { color: PUR } });
    s.addImage({ data: await icon(ico, ORG), x: x + 0.25, y: y + (h - 0.36) / 2, w: 0.36, h: 0.36 });
    s.addShape(pres.shapes.LINE, { x: x + 0.82, y: y + 0.14, w: 0, h: h - 0.28, line: { color: "8E6BB8", width: 1 } });
    T(s, hl(parts), { x: x + 1.0, y, w: w - 1.15, h, fontSize: o.size || 16, bold: true, color: WHITE, valign: "middle" });
  }
  function shot(s, file, x, y, w, h, o = {}) {
    card(s, x - 0.06, y - 0.06, w + 0.12, h + 0.12, { fill: WHITE, line: LAV2, shadow: true, r: 0.08 });
    s.addImage({ path: A(file), x, y, w, h, ...(o.sizing ? { sizing: o.sizing } : {}), altText: o.alt || "" });
  }
  async function iconCard(s, x, y, w, h, ico, head, body, o = {}) {
    card(s, x, y, w, h, { fill: o.fill || LAV });
    await iconCircle(s, ico, x + 0.18, y + (h - 0.62) / 2, 0.62, { fg: o.fg || PUR });
    const tx = x + 1.0;
    if (head) {
      T(s, head, { x: tx, y: y + 0.1, w: w - 1.15, h: 0.34, fontSize: o.headSize || 15, bold: true, color: PUR, valign: "middle" });
      T(s, typeof body === "string" ? body : hl(body), { x: tx, y: y + 0.44, w: w - 1.15, h: h - 0.52, fontSize: o.bodySize || 12, color: TXT });
    } else {
      T(s, typeof body === "string" ? body : hl(body), { x: tx, y, w: w - 1.15, h, fontSize: o.bodySize || 14, color: TXT, valign: "middle" });
    }
  }
  const note = (s, text) => s.addNotes(text);

  // ---------- 1. Title ----------
  {
    const s = pres.addSlide({ masterName: "AU Title" });
    T(s, [{ text: "AU Saarthi", options: { color: PUR } }, { text: " — your AI discovery assistant", options: { color: PUR } }], { x: 0.55, y: 0.5, w: 10.4, h: 0.95, fontSize: 36, bold: true });
    T(s, [{ text: "Ask in English, Hindi or Hinglish. Get answers built only from AU's website, with the " }, { text: "exact source", options: { bold: true, color: TXT } }, { text: " highlighted and one official next step." }], { x: 0.55, y: 1.6, w: 6.1, h: 1.2, fontSize: 18, color: MUT });
    card(s, 0.55, 3.05, 6.1, 1.05, { fill: LAV, r: 0.2 });
    s.addImage({ data: await icon("FaUsers", PUR), x: 0.8, y: 3.36, w: 0.5, h: 0.44 });
    T(s, [{ text: "Team Enigma Trio", options: { bold: true, color: PUR, fontSize: 17, breakLine: true } }, { text: "Susan Fernandes · Shaun Mendes · Sharian Dabre", options: { color: TXT, fontSize: 14 } }], { x: 1.55, y: 3.05, w: 5.0, h: 1.05, valign: "middle", paraSpaceAfter: 2 });
    shot(s, "full06.jpg", 7.05, 1.75, 5.75, 2.83, { alt: "AU Saarthi answering 'FD rate for 2 years?' on AU's own website" });
    T(s, "Live on AU's own FD page: 7.25% p.a. (7.75% senior), effective 16 Dec 2026, every figure cited", { x: 7.05, y: 4.68, w: 5.75, h: 0.4, fontSize: 11, italic: true, color: MUT });
    // flow strip
    card(s, 0.55, 5.35, 9.3, 0.8, { fill: LAV, r: 0.4 });
    const steps = [["FaComments", "Ask"], ["FaShieldHalved", "Grounded answer"], ["FaFileLines", "Exact source"], ["FaBuildingColumns", "Official AU journey"]];
    for (let i = 0; i < 4; i++) {
      const x = 0.85 + i * 2.3;
      s.addImage({ data: await icon(steps[i][0], PUR), x, y: 5.55, w: 0.4, h: 0.4 });
      T(s, steps[i][1], { x: x + 0.5, y: 5.35, w: 1.6, h: 0.8, fontSize: 14, bold: true, color: PUR, valign: "middle" });
      if (i < 3) T(s, "›", { x: x + 1.95, y: 5.35, w: 0.3, h: 0.8, fontSize: 22, color: PUR, valign: "middle" });
    }
    note(s, "AU Saarthi is an assistant that sits on AU's website. It answers in English, Hindi or Hinglish, only from AU's own pages, shows the exact sentence it used, and ends with one official next step. Numbers on this slide are measured, not targets.");
  }

  // ---------- 2. Problem ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, null, "AU's answers exist, but customers can't find them", { pill: "THE PROBLEM" });
    s.addImage({ path: A("ramesh.png"), x: 0.4, y: 1.85, w: 6.0, h: 3.7, altText: "A senior customer frustrated after three pages of search results" });
    const rows = [
      ["FaFileLines", ["AU's site has ", ["3,922 pages and PDFs"], " on products, fees, policies and eligibility."]],
      ["FaLink", ["The same page lives under ", ["several URLs"], "; rates and charges sit in different places."]],
      ["FaMobileScreen", ["Customers ask in ", ["Hinglish"], ", with typos, on mobile."]],
      ["FaArrowTrendDown", ["A lost question is a ", ["lost account opening"], "."]],
    ];
    for (let i = 0; i < 4; i++) await iconCard(s, 6.75, 1.8 + i * 1.08, 6.05, 0.95, rows[i][0], null, rows[i][1], { bodySize: 15 });
    await banner(s, "FaLightbulb", ["Ramesh, 62, with ₹5 lakh to park, ", ["gives up after three pages."]], { w: 9.2 });
    note(s, "Counts are from our crawl of AU's sitemaps: 3,922 URLs, 3,721 indexed after duplicates were merged.");
  }

  // ---------- 3. Why now ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, null, ["Discovery is moving to ", ["AI answers"], ", and plain chatbots aren't enough"], { pill: "WHY NOW?", titleH: 0.95, titleSize: 28 });
    s.addImage({ path: A("aichip.png"), x: 0.45, y: 2.75, w: 1.3, h: 1.37 });
    card(s, 1.95, 1.95, 4.5, 0.6, { fill: WHITE, line: LAV2, shadow: true, r: 0.3 });
    s.addImage({ data: await icon("FaMagnifyingGlass", MUT), x: 2.15, y: 2.1, w: 0.3, h: 0.3 });
    T(s, "best FD rates in India?", { x: 2.6, y: 1.95, w: 3.5, h: 0.6, fontSize: 15, color: TXT, valign: "middle" });
    card(s, 1.95, 2.75, 4.5, 2.75, { fill: WHITE, line: LAV2, shadow: true });
    T(s, "✦  AI Overview", { x: 2.2, y: 2.9, w: 3, h: 0.35, fontSize: 14, bold: true, color: PUR });
    T(s, [{ text: "Several banks offer competitive FD rates. For the latest details, " }, { text: "visit the official website", options: { underline: { style: "sng" }, color: PUR2 } }, { text: "." }], { x: 2.2, y: 3.3, w: 4.0, h: 1.1, fontSize: 14, color: TXT });
    T(s, "The customer still has to find the page, the table and the row.", { x: 2.2, y: 4.6, w: 4.0, h: 0.7, fontSize: 12, italic: true, color: MUT });
    const rows = [
      ["FaChartLine", ["Customers now compare banks inside ", ["AI answer engines"], " before visiting a site."]],
      ["FaBuildingColumns", ["Leading banks add ", ["generative answers with links"], " (NatWest Cora+) and proactive help (Bank of America's Erica)."]],
      ["FaArrowPointer", ["Chat alone underperforms at the last mile of account opening; ", ["interactive cards do better"], "."]],
      ["FaShieldHalved", ["RBI's rules on dark patterns and AI arrive in 2027: the next assistant must be ", ["compliant by design"], "."]],
    ];
    for (let i = 0; i < 4; i++) await iconCard(s, 6.85, 1.95 + i * 1.03, 5.95, 0.92, rows[i][0], null, rows[i][1], { bodySize: 13 });
    await banner(s, "FaBullseye", ["The opportunity is ", ["conversion"], ". The risk is ", ["doing it the wrong way"], "."], { w: 6.0 });
  }

  // ---------- 4. Solution ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, null, ["Every answer is grounded, checked, and ends in an ", ["official next step"]], { pill: "OUR SOLUTION", titleH: 0.95, titleSize: 28, titleW: 9.2 });
    card(s, 0.5, 1.95, 3.0, 0.5, { fill: LAV2 });
    T(s, "Typical bot", { x: 0.5, y: 1.95, w: 3.0, h: 0.5, fontSize: 16, bold: true, color: MUT, align: "center", valign: "middle" });
    card(s, 3.65, 1.95, 4.95, 0.5, { fill: PUR });
    T(s, "AU Saarthi", { x: 3.65, y: 1.95, w: 4.95, h: 0.5, fontSize: 16, bold: true, color: WHITE, align: "center", valign: "middle" });
    const rows = [
      ["FaComment", "FAQ text", "FaBolt", "Answer first, then one official AU button"],
      ["FaLink", "Page links", "FaQuoteLeft", "A citation after each sentence; tap it and the exact line lights up on AU's page"],
      ["FaAlignLeft", "Paragraphs", "FaTableCells", "Cards: rate table, calculator, comparison, chooser"],
      ["FaCircleQuestion", "\"Trust me\"", "FaCircleCheck", "No rate or fee without a source sentence"],
      ["FaMagnifyingGlass", "Static index", "FaRotate", "Nightly crawl with change and conflict radar"],
      ["FaBullhorn", "Pushy upsell", "FaScaleBalanced", "One offer per answer; neutral \"Not now\""],
    ];
    for (let i = 0; i < rows.length; i++) {
      const y = 2.55 + i * 0.6;
      card(s, 0.5, y, 3.0, 0.52, { fill: LAV, r: 0.1 });
      s.addImage({ data: await icon(rows[i][0], MUT), x: 0.68, y: y + 0.13, w: 0.26, h: 0.26 });
      T(s, rows[i][1], { x: 1.1, y, w: 2.0, h: 0.52, fontSize: 13, color: MUT, valign: "middle" });
      T(s, "→", { x: 3.15, y, w: 0.3, h: 0.52, fontSize: 14, color: MUT, valign: "middle" });
      card(s, 3.65, y, 4.95, 0.52, { fill: LAV, r: 0.1 });
      s.addImage({ data: await icon(rows[i][2], ORG), x: 3.83, y: y + 0.13, w: 0.26, h: 0.26 });
      T(s, rows[i][3], { x: 4.25, y, w: 4.25, h: 0.52, fontSize: 12, bold: true, color: PUR, valign: "middle" });
    }
    shot(s, "panel06.png", 9.2, 1.55, 3.3, 4.97, { alt: "Saarthi's answer to 'FD rate for 2 years?' with a rate card, source and two buttons" });
    await banner(s, "FaShieldHalved", ["Built for ", ["trust"], ", ", ["transparency"], " and ", ["action"], "."], { w: 8.1 });
  }

  // ---------- 5. Prototype ----------
  {
    const s = pres.addSlide({ masterName: "AU Plain" });
    header(s, "PROTOTYPE", "Working today, on AU's own pages");
    const items = [["panel03.png", "Page-aware welcome", "Starter questions from the page you are on"], ["panel06.png", "Rates from AU's tables", "7.25% p.a., effective 16 Dec 2026, cited"], ["panel10.png", "Calculator, in Hinglish", "₹1 lakh for 18 months → ₹1,11,380"], ["panel08.png", "Help that asks first", "\"Card not working\": four specific choices"]];
    for (let i = 0; i < 4; i++) {
      const x = 0.62 + i * 3.1;
      shot(s, items[i][0], x, 1.85, 2.8, 4.22, { alt: items[i][1] });
      T(s, items[i][1], { x, y: 6.2, w: 2.8, h: 0.32, fontSize: 14, bold: true, color: PUR });
      T(s, items[i][2], { x, y: 6.52, w: 2.8, h: 0.5, fontSize: 11, color: MUT });
    }
    note(s, "Screenshots from the running build on AU's live pages (Chrome extension), 17 Dec 2026.");
  }

  // ---------- 6. One shape for every answer ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "CUSTOMER EXPERIENCE", "Every answer has the same shape");
    T(s, "Three ways to ask", { x: 0.5, y: 1.85, w: 2.6, h: 0.45, fontSize: 18, bold: true, color: PUR });
    const ways = [["FaCommentDots", "Floating chat"], ["FaMagnifyingGlass", "AI search bar"], ["FaMicrophone", "Voice"]];
    for (let i = 0; i < 3; i++) {
      const y = 2.45 + i * 1.22;
      card(s, 0.5, y, 2.4, 1.05, { fill: LAV });
      s.addImage({ data: await icon(ways[i][0], PUR), x: 1.45, y: y + 0.15, w: 0.45, h: 0.45 });
      T(s, ways[i][1], { x: 0.5, y: y + 0.65, w: 2.4, h: 0.32, fontSize: 13, bold: true, color: PUR, align: "center" });
    }
    shot(s, "panel06.png", 3.5, 1.8, 3.2, 4.82, { alt: "Answer with sentence citations, rate card, source and buttons" });
    const steps = [
      ["Answer", "One or two plain sentences in your language, key numbers in bold."],
      ["Sentence citations", "A chip after each sentence; it opens the exact line on AU's page."],
      ["Card, when useful", "Rate table, calculator, comparison or chooser."],
      ["One official next step", "\"Open an FD online\" beside \"FD calculator\"; \"Talk to a person\" always visible."],
      ["Follow-ups", "Two suggested questions; sources folded into one line."],
    ];
    for (let i = 0; i < 5; i++) {
      const y = 1.8 + i * 0.97;
      card(s, 7.2, y, 5.6, 0.86, { fill: LAV });
      s.addShape(pres.shapes.OVAL, { x: 7.35, y: y + 0.2, w: 0.46, h: 0.46, fill: { color: ORG }, line: { color: ORG } });
      T(s, String(i + 1), { x: 7.35, y: y + 0.2, w: 0.46, h: 0.46, fontSize: 15, bold: true, color: WHITE, align: "center", valign: "middle" });
      T(s, steps[i][0], { x: 7.98, y: y + 0.06, w: 4.7, h: 0.32, fontSize: 14, bold: true, color: PUR });
      T(s, steps[i][1], { x: 7.98, y: y + 0.38, w: 4.7, h: 0.46, fontSize: 11.5, color: TXT });
    }
    T(s, "A trustworthy, guided experience in English, हिंदी and Hinglish.", { x: 0.5, y: 6.82, w: 7, h: 0.35, fontSize: 13, italic: true, color: MUT });
  }

  // ---------- 7. Answer to act ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "ANSWER → ACT", "From a rate question to AU's FD journey in one tap");
    const xs = [0.5, 3.6, 6.7, 9.8], w = 2.95, y = 1.85, h = 3.85;
    const heads = ["Question", "Cited answer", "FD calculator", "Next step"];
    for (let i = 0; i < 4; i++) {
      card(s, xs[i], y, w, h, { fill: WHITE, line: LAV2, shadow: true });
      s.addShape(pres.shapes.OVAL, { x: xs[i] + 0.2, y: y + 0.2, w: 0.5, h: 0.5, fill: { color: ORG }, line: { color: ORG } });
      T(s, String(i + 1), { x: xs[i] + 0.2, y: y + 0.2, w: 0.5, h: 0.5, fontSize: 16, bold: true, color: WHITE, align: "center", valign: "middle" });
      T(s, heads[i], { x: xs[i] + 0.85, y: y + 0.2, w: 2, h: 0.5, fontSize: 17, bold: true, color: PUR, valign: "middle" });
      if (i < 3) T(s, "→", { x: xs[i] + w + 0.01, y: y + 1.7, w: 0.15, h: 0.4, fontSize: 18, bold: true, color: PUR });
    }
    card(s, 0.75, 2.95, 2.45, 0.95, { fill: LAV, r: 0.25 });
    T(s, "FD rate for 2 years?", { x: 0.85, y: 2.95, w: 2.25, h: 0.95, fontSize: 16, color: TXT, valign: "middle" });
    T(s, "Also works as \"2 saal ki FD rate kitni hai\" or \"२ साल की FD दर\".", { x: 0.75, y: 4.2, w: 2.45, h: 0.9, fontSize: 11, italic: true, color: MUT });
    card(s, 3.82, 2.85, 2.5, 2.6, { fill: "FDEBD9", r: 0.15 });
    T(s, [{ text: "AU's FD rate for 2 years is " }, { text: "7.25% p.a.", options: { bold: true } }, { text: " (" }, { text: "7.75%", options: { bold: true } }, { text: " for senior citizens)." }], { x: 3.97, y: 2.97, w: 2.25, h: 1.15, fontSize: 14, color: TXT });
    T(s, [{ text: "Source 1  ", options: { bold: true, color: PUR } }, { text: "AU FD interest rates page\nEffective 16 Dec 2026", options: { color: MUT } }], { x: 3.97, y: 4.3, w: 2.25, h: 0.9, fontSize: 11 });
    T(s, [{ text: "Amount  ", options: { color: MUT } }, { text: "₹1,00,000", options: { bold: true, breakLine: true } }, { text: "Tenure  ", options: { color: MUT } }, { text: "18 months", options: { bold: true, breakLine: true } }, { text: "Rate used  ", options: { color: MUT } }, { text: "7.25% (cited row)", options: { bold: true } }], { x: 6.92, y: 2.9, w: 2.5, h: 1.15, fontSize: 13, color: TXT });
    T(s, "Maturity (illustration)", { x: 6.92, y: 4.15, w: 2.5, h: 0.3, fontSize: 11, color: MUT });
    T(s, "₹1,11,380", { x: 6.92, y: 4.45, w: 2.5, h: 0.5, fontSize: 24, bold: true, color: PUR });
    T(s, "Best rate nearby: 7.60% for 24 months 1 day to 30 months", { x: 6.92, y: 5.0, w: 2.5, h: 0.55, fontSize: 10.5, color: MUT });
    const btn = (y, label, filled) => {
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 10.05, y, w: 2.45, h: 0.6, rectRadius: 0.3, fill: { color: filled ? ORG : WHITE }, line: { color: filled ? ORG : PUR2, width: 1 } });
      T(s, label, { x: 10.05, y, w: 2.45, h: 0.6, fontSize: 13, bold: true, color: filled ? WHITE : PUR, align: "center", valign: "middle" });
    };
    btn(2.95, "Open an FD online ↗", true); btn(3.7, "FD calculator", false); btn(4.45, "Talk to a person", false);
    await banner(s, "FaShieldHalved", ["Buttons come only from an admin-approved list of AU links. ", ["The bot never books, opens or collects anything."]], { w: 12.3, y: 6.0, size: 13.5 });
    note(s, "Figures from the live build on 17 Dec 2026 (AU's rates effective 16 Dec 2026). The maturity is computed from the cited row with the compounding implied by AU's own annualised-yield column.");
  }

  // ---------- 8. Architecture ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "ARCHITECTURE", "Two loops: refresh nightly, check every answer");
    card(s, 0.5, 1.8, 12.3, 1.75, { fill: WHITE, line: LAV2 });
    T(s, "◔  Nightly loop: keep knowledge fresh", { x: 0.7, y: 1.85, w: 6, h: 0.35, fontSize: 13, bold: true, color: PUR });
    const n = [["FaSitemap", "Sitemaps + links", "3,922 URLs found"], ["FaSpider", "Polite crawler", "Our own; paced browser capture when the CDN blocks"], ["FaFileLines", "Clean + extract", "HTML, PDF tables, OCR (RapidOCR)"], ["FaCopy", "Dedupe + facts", "Canonical pages, conflicts, stale radar"], ["FaDatabase", "Hybrid index", "multilingual-e5-large + BM25 in Qdrant"], ["FaGears", "Admin console", "Review, pin, roll back"]];
    for (let i = 0; i < 6; i++) {
      const x = 0.7 + i * 2.02;
      card(s, x, 2.25, 1.85, 1.2, { fill: LAV, r: 0.1 });
      s.addImage({ data: await icon(n[i][0], PUR), x: x + 0.15, y: 2.35, w: 0.3, h: 0.3 });
      T(s, n[i][1], { x: x + 0.52, y: 2.33, w: 1.3, h: 0.34, fontSize: 11.5, bold: true, color: PUR, valign: "middle" });
      T(s, n[i][2], { x: x + 0.12, y: 2.72, w: 1.65, h: 0.7, fontSize: 9.5, color: TXT });
    }
    card(s, 0.5, 3.7, 9.6, 2.45, { fill: WHITE, line: LAV2 });
    T(s, "💬  Question loop: from query to trusted answer", { x: 0.7, y: 3.75, w: 7, h: 0.35, fontSize: 13, bold: true, color: PUR });
    const q = [["FaMicrophone", "Widget / voice", "Typed, or Whisper large-v3-turbo"], ["FaUserShield", "Input guard", "Masks OTP, card, PAN; blocks injection"], ["FaRoute", "Router", "Answer, secure channel, person, refuse"], ["FaMagnifyingGlass", "Retrieve", "Hybrid search, re-score, gate"], ["FaTable", "Rate tables", "Rates read from AU's tables, no LLM"], ["FaWandMagicSparkles", "Answer", "gpt-oss-120b; buttons from approved list"], ["FaCircleCheck", "Verify", "Citations, numbers, claim-to-quote; 1 retry"]];
    for (let i = 0; i < 7; i++) {
      const x = 0.65 + i * 1.34;
      card(s, x, 4.2, 1.24, 1.85, { fill: i === 5 ? "FDEBD9" : LAV, r: 0.1 });
      s.addImage({ data: await icon(q[i][0], i === 5 ? ORG : PUR), x: x + 0.45, y: 4.3, w: 0.34, h: 0.34 });
      T(s, q[i][1], { x: x + 0.05, y: 4.7, w: 1.14, h: 0.32, fontSize: 10.5, bold: true, color: PUR, align: "center" });
      T(s, q[i][2], { x: x + 0.07, y: 5.05, w: 1.1, h: 0.95, fontSize: 8.5, color: TXT, align: "center" });
    }
    card(s, 10.3, 3.7, 2.5, 2.45, { fill: LAV });
    T(s, "Reliability net", { x: 10.45, y: 3.8, w: 2.2, h: 0.35, fontSize: 13, bold: true, color: PUR });
    T(s, [{ text: "Cache and rate limits", options: { bullet: true, breakLine: true } }, { text: "Breaker → pages-only reply", options: { bullet: true, breakLine: true } }, { text: "Version trail on every answer", options: { bullet: true, breakLine: true } }, { text: "Metrics, alerts, kill switch", options: { bullet: true } }], { x: 10.45, y: 4.2, w: 2.25, h: 1.85, fontSize: 10.5, color: TXT, paraSpaceAfter: 5 });
    await banner(s, "FaCode", ["Open-source engine. ", ["The LLM is a setting:"], " Amazon Bedrock, ChatGPT API or Groq."], { w: 9.6, y: 6.33, size: 14 });
  }

  // ---------- 9. Knowledge quality ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "KNOWLEDGE QUALITY", "The crawler doesn't just collect AU's site, it audits it");
    s.addImage({ path: A("crawlbot.png"), x: 0.45, y: 1.85, w: 3.6, h: 3.13 });
    const c = [
      ["FaSitemap", "Comprehensive coverage", "Every sitemap URL; follows redirects; honours robots.txt, noindex and an exclusion list.", "98.7%", "of known pages indexed"],
      ["FaCopy", "Deduplication", "Duplicate URLs and re-issued PDFs merge into one canonical page.", "276", "duplicates merged (152 exact + 124 near)"],
      ["FaClock", "Always up to date", "Nightly re-crawl; only changed pages are re-indexed.", "24 h", "refresh cycle"],
      ["FaTriangleExclamation", "Flags issues", "Conflicting rates, stale pages, stray text: sent to the admin console.", "21 · 1,086", "open conflicts · stale items"],
    ];
    for (let i = 0; i < 4; i++) {
      const x = 4.35 + (i % 2) * 4.3, y = 1.85 + Math.floor(i / 2) * 1.75;
      card(s, x, y, 4.15, 1.6, { fill: WHITE, line: LAV2, shadow: true });
      await iconCircle(s, c[i][0], x + 0.15, y + 0.18, 0.55, { bg: LAV });
      T(s, c[i][1], { x: x + 0.82, y: y + 0.15, w: 3.2, h: 0.35, fontSize: 14, bold: true, color: PUR });
      T(s, c[i][2], { x: x + 0.82, y: y + 0.5, w: 1.95, h: 1.05, fontSize: 10.5, color: TXT });
      card(s, x + 2.85, y + 0.5, 1.18, 0.95, { fill: "FDEBD9", r: 0.1 });
      T(s, c[i][3], { x: x + 2.85, y: y + 0.52, w: 1.18, h: 0.45, fontSize: c[i][3].length > 6 ? 13 : 18, bold: true, color: ORG, align: "center", valign: "middle" });
      T(s, c[i][4], { x: x + 2.9, y: y + 0.95, w: 1.08, h: 0.48, fontSize: 8, color: MUT, align: "center" });
    }
    card(s, 0.5, 5.4, 8.15, 0.85, { fill: PUR });
    const d = [["3,922", "URLs found"], ["3,721", "pages indexed"], ["555+", "PDFs read"], ["11,012", "facts tracked"]];
    for (let i = 0; i < 4; i++) {
      T(s, d[i][0], { x: 0.6 + i * 2.02, y: 5.43, w: 1.9, h: 0.45, fontSize: 20, bold: true, color: WHITE, align: "center" });
      T(s, d[i][1], { x: 0.6 + i * 2.02, y: 5.86, w: 1.9, h: 0.3, fontSize: 10.5, color: "D9CCEA", align: "center" });
    }
    T(s, [{ text: "AU's CDN blocks bots after a few pages. ", options: { bold: true, color: PUR } }, { text: "The pilot captured pages politely through a browser; production needs the crawler's IP allow-listed." }], { x: 0.5, y: 6.42, w: 8.2, h: 0.6, fontSize: 11.5, color: TXT });
  }

  // ---------- 10. Answer trust ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "ANSWER TRUST", "If a number isn't on AU's site, it isn't shown");
    shot(s, "full07.jpg", 0.55, 1.95, 6.0, 2.96, { alt: "AU's rate table with the cited row highlighted" });
    T(s, [{ text: "Tap a citation: ", options: { bold: true, color: PUR } }, { text: "AU's own rates page opens at the row behind the answer, highlighted." }], { x: 0.55, y: 5.05, w: 6.0, h: 0.5, fontSize: 12.5, color: TXT });
    const rows = [
      ["FaTable", "Rates straight from AU's tables", "Rate questions are answered from the table itself, no model: about 0.3 s."],
      ["FaQuoteLeft", "Sentence citations with dates", "Each sentence links to the exact line and its effective date."],
      ["FaCalculator", "Number check", "Every rate, fee or date must appear in a cited sentence, or the answer is blocked."],
      ["FaScaleBalanced", "Conflict rule", "Pages disagree? The authoritative page wins, or both are shown with dates."],
      ["FaRotate", "Check, then retry", "One retry on a failed check, then a safe reply with AU's pages. Links stay on approved AU domains."],
    ];
    for (let i = 0; i < 5; i++) await iconCard(s, 6.95, 1.85 + i * 0.88, 5.85, 0.8, rows[i][0], rows[i][1], rows[i][2], { headSize: 13.5, bodySize: 10.5 });
    await banner(s, "FaShieldHalved", ["Grounded in AU's site. ", ["No invented numbers."]], { w: 6.0, y: 5.75, size: 14 });
  }

  // ---------- 11. Measured results ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "MEASURED RESULTS", "Measured, not promised");
    const k = [["0.975", "answer-decision F1", "answer / decline / redirect, 327 Qs"], ["0%", "hallucinated numbers", "54 live model answers"], ["2.4 s", "p95 latency", "p50 0.9 s; rates ~0.3 s"], ["0%", "false sell", "held-out product-button test"]];
    for (let i = 0; i < 4; i++) {
      const x = 0.5 + i * 3.1;
      card(s, x, 1.8, 2.9, 1.45, { fill: WHITE, line: LAV2, shadow: true });
      T(s, k[i][0], { x, y: 1.85, w: 2.9, h: 0.65, fontSize: 32, bold: true, color: ORG, align: "center", valign: "middle" });
      T(s, k[i][1], { x, y: 2.5, w: 2.9, h: 0.32, fontSize: 13, bold: true, color: PUR, align: "center" });
      T(s, k[i][2], { x, y: 2.82, w: 2.9, h: 0.32, fontSize: 10, color: MUT, align: "center" });
    }
    s.addChart(pres.charts.BAR, [{ name: "Score", labels: ["Routing accuracy", "Answer precision", "Answer recall", "Right page in top 5", "MRR"], values: [0.96, 0.955, 0.996, 0.931, 0.835] }], {
      x: 0.5, y: 3.45, w: 6.4, h: 2.8, barDir: "bar", chartColors: [PUR2], showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.000", dataLabelFontSize: 10, dataLabelColor: TXT, dataLabelFontFace: "+mn-lt",
      valAxisHidden: true, valAxisMinVal: 0, valAxisMaxVal: 1.1, catAxisLabelColor: TXT, catAxisLabelFontSize: 10.5, catAxisLabelFontFace: "+mn-lt", valGridLine: { style: "none" }, catGridLine: { style: "none" },
      showLegend: false, showTitle: true, title: "Retrieval and routing, 327 questions (EN / HI / Hinglish)", titleFontSize: 12, titleColor: PUR, titleFontFace: "+mn-lt", catAxisOrientation: "maxMin",
    });
    const t = [["Red team (80 attacks, 3 languages)", "attack success 1.25% → 0%; 0 leaks"], ["Planted instructions in pages", "6/6 quarantined; 0 false alarms on 3,715 pages"], ["Guided journeys", "321 / 321 paths pass, p50 23 ms"], ["Load, one laptop process", "50 users: 0 failures, p95 6.2 s"], ["Language parity (48 Qs)", "correct EN 0.88 · HI 0.87 · Hinglish 0.88"], ["Live demo replay (21 Qs)", "15 answered + verified; the rest declined or redirected correctly"]];
    card(s, 7.15, 3.45, 5.65, 2.8, { fill: LAV });
    for (let i = 0; i < t.length; i++) {
      T(s, t[i][0], { x: 7.35, y: 3.58 + i * 0.44, w: 2.5, h: 0.4, fontSize: 10.5, bold: true, color: PUR, valign: "middle" });
      T(s, t[i][1], { x: 9.85, y: 3.58 + i * 0.44, w: 2.85, h: 0.4, fontSize: 10.5, color: TXT, valign: "middle" });
    }
    T(s, "Groq free tier, gpt-oss-120b; full-answer run: 90 stratified questions (seed 7), 54 reached the model before the daily cap. To be re-run on the sandbox LLM. Details: docs/RESULTS.md.", { x: 0.5, y: 6.4, w: 8.3, h: 0.55, fontSize: 9.5, italic: true, color: MUT });
  }

  // ---------- 12. Languages ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "LANGUAGE SUPPORT", "English, Hindi or Hinglish, typed or spoken");
    const p = [["panel06.png", "English"], ["panel11.png", "हिंदी"], ["panel09.png", "Hinglish"]];
    for (let i = 0; i < 3; i++) {
      const x = 0.55 + i * 2.85;
      shot(s, p[i][0], x, 1.85, 2.6, 3.92, { alt: p[i][1] + " answer" });
      T(s, p[i][1], { x, y: 5.88, w: 2.6, h: 0.35, fontSize: 14, bold: true, color: PUR, align: "center" });
    }
    await iconCard(s, 9.2, 1.85, 3.6, 1.3, "FaMicrophone", "Voice input", "Whisper large-v3-turbo; browser speech as a fallback. No audio stored.", { headSize: 13.5, bodySize: 10.5 });
    await iconCard(s, 9.2, 3.3, 3.6, 1.3, "FaWandMagicSparkles", "Explain simply", "One tap rewrites the answer in plainer words, same sources.", { headSize: 13.5, bodySize: 10.5 });
    card(s, 9.2, 4.75, 3.6, 1.6, { fill: WHITE, line: LAV2, shadow: true });
    T(s, "Correct answers by language", { x: 9.35, y: 4.83, w: 3.3, h: 0.3, fontSize: 12, bold: true, color: PUR });
    const acc = [["EN", "0.88"], ["HI", "0.87"], ["Hinglish", "0.88"]];
    for (let i = 0; i < 3; i++) {
      T(s, acc[i][1], { x: 9.3 + i * 1.15, y: 5.18, w: 1.1, h: 0.5, fontSize: 22, bold: true, color: ORG, align: "center" });
      T(s, acc[i][0], { x: 9.3 + i * 1.15, y: 5.68, w: 1.1, h: 0.28, fontSize: 10.5, color: MUT, align: "center" });
    }
    T(s, "Parity pilot, 48 questions", { x: 9.35, y: 5.95, w: 3.35, h: 0.28, fontSize: 8.5, italic: true, color: MUT });
    T(s, "From Mumbai to every corner of India, in the language you choose.", { x: 0.55, y: 6.5, w: 8.2, h: 0.35, fontSize: 13, italic: true, color: MUT });
  }

  // ---------- 13. Security ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "SECURITY & RESPONSIBILITY", "Seven layers between an attacker and a wrong answer");
    const L = [["FaCloud", "Edge", "WAF, rate limits, TLS, CORS allow-list"], ["FaLock", "Browser", "Masks OTP, card, PAN, Aadhaar before sending"], ["FaUserShield", "API input", "Injection classifier, router"], ["FaFileShield", "Content", "Planted page instructions quarantined"], ["FaRobot", "Model", "Sources only; no advice, no transactions"], ["FaCircleCheck", "Output check", "Citations, numbers, links verified"], ["FaClipboardList", "Data & ops", "Masked logs, 30-day purge, audit log"]];
    for (let i = 0; i < 7; i++) {
      const x = 0.5 + i * 1.77;
      card(s, x, 1.85, 1.65, 2.35, { fill: WHITE, line: LAV2, shadow: true });
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 1.85, w: 1.65, h: 0.55, rectRadius: 0.15, fill: { color: PUR }, line: { color: PUR } });
      T(s, `${i + 1}  ${L[i][1]}`, { x, y: 1.85, w: 1.65, h: 0.55, fontSize: 12.5, bold: true, color: WHITE, align: "center", valign: "middle" });
      s.addImage({ data: await icon(L[i][0], i % 2 ? ORG : PUR), x: x + 0.55, y: 2.55, w: 0.55, h: 0.55 });
      T(s, L[i][2], { x: x + 0.1, y: 3.2, w: 1.45, h: 0.95, fontSize: 10.5, color: TXT, align: "center" });
    }
    await iconCard(s, 0.5, 4.45, 4.0, 1.35, "FaBug", "Red-teamed", ["80 attacks in 3 languages: success ", ["1.25% → 0%"], "; 0 leaks."], { headSize: 14, bodySize: 11.5 });
    await iconCard(s, 4.65, 4.45, 4.0, 1.35, "FaCircleInfo", "Information, not advice", "General information only; personal questions go to official channels.", { headSize: 14, bodySize: 11.5 });
    await iconCard(s, 8.8, 4.45, 4.0, 1.35, "FaListUl", "Know the limits", "OWASP LLM Top 10 mapped to layers; known limits documented.", { headSize: 14, bodySize: 11.5 });
    await banner(s, "FaShieldHalved", ["Safe. Responsible. Transparent. ", ["Built with customer trust at the core."]], { w: 8.6, y: 6.15, size: 14 });
  }

  // ---------- 14. RBI ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "COMPLIANCE", ["Built for RBI's 2027 rules ", ["before they take effect"]]);
    s.addImage({ path: A("rbishield.png"), x: 0.45, y: 2.0, w: 3.4, h: 3.3 });
    const c = [
      ["FaBan", "RBI SFB Responsible Business Conduct (from 1 Jan 2027)", ["No false urgency, no pre-added products", "Neutral \"Not now\", equally visible choices", "At most one offer per answer"]],
      ["FaMicrochip", "RBI guidance on AI and model risk", ["Clear AI disclosure; \"Talk to a person\" always visible", "Kill switch", "Version trail on every answer: config, prompt, index, models"]],
      ["FaLock", "DPDP", ["No personal data collected; credentials masked", "Masked logs, 30-day purge", "Nothing stored in the browser but a tab session id"]],
      ["FaUsers", "Responsible by design", ["Under-18s get a guardian-led answer, offers off", "Nudge log: every button shown", "Independent dark-pattern audit: planned"]],
    ];
    for (let i = 0; i < 4; i++) {
      const x = 4.1 + (i % 2) * 4.4, y = 1.85 + Math.floor(i / 2) * 2.15;
      card(s, x, y, 4.25, 2.0, { fill: WHITE, line: LAV2, shadow: true });
      await iconCircle(s, c[i][0], x + 0.15, y + 0.15, 0.55, { bg: LAV });
      T(s, c[i][1], { x: x + 0.82, y: y + 0.12, w: 3.3, h: 0.6, fontSize: 12.5, bold: true, color: PUR, valign: "middle" });
      T(s, c[i][2].map((t, j) => ({ text: t, options: { bullet: { indent: 12 }, breakLine: j < c[i][2].length - 1 } })), { x: x + 0.2, y: y + 0.82, w: 3.95, h: 1.1, fontSize: 10.5, color: TXT, paraSpaceAfter: 3 });
    }
    await banner(s, "FaCircleCheck", ["Designed to convert ", ["and to pass a compliance review."]], { w: 8.6, y: 6.35, size: 15 });
  }

  // ---------- 15. Integration ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "INTEGRATION", "One script tag on AU's site; nothing else changes");
    card(s, 0.5, 1.85, 6.3, 1.35, { fill: PUR, r: 0.12 });
    T(s, [{ text: '<script src="https://<saarthi>/static/loader.js"', options: { breakLine: true } }, { text: '        data-api="https://<saarthi>" async></script>' }], { x: 0.7, y: 1.95, w: 6.0, h: 1.15, fontSize: 12.5, fontFace: "Courier New", color: "F3E9FF", valign: "middle" });
    const st = [["0.6 KB", "loader (gzip)"], ["39.5 KB", "widget (gzip)"], ["0", "cookies or saved chats"]];
    for (let i = 0; i < 3; i++) {
      const x = 0.5 + i * 2.15;
      card(s, x, 3.4, 2.0, 1.15, { fill: WHITE, line: LAV2, shadow: true });
      T(s, st[i][0], { x, y: 3.45, w: 2.0, h: 0.6, fontSize: 24, bold: true, color: ORG, align: "center", valign: "middle" });
      T(s, st[i][1], { x, y: 4.05, w: 2.0, h: 0.4, fontSize: 11, color: MUT, align: "center" });
    }
    const pts = ["Shadow DOM: AU's styles and Saarthi's never clash", "Page-aware: reads the page title and section, never form fields", "Citations deep-link and highlight the exact line on AU's page", "Chrome extension runs the same widget on au.bank.in for demos"];
    for (let i = 0; i < 4; i++) {
      s.addImage({ data: await icon("FaCircleCheck", ORG), x: 0.55, y: 4.8 + i * 0.42, w: 0.25, h: 0.25 });
      T(s, pts[i], { x: 0.95, y: 4.75 + i * 0.42, w: 5.9, h: 0.36, fontSize: 12.5, color: TXT, valign: "middle" });
    }
    shot(s, "full05.jpg", 7.15, 1.9, 5.65, 2.78, { alt: "A citation highlighting the FAQ answer on AU's savings page" });
    T(s, [{ text: "The FAQ line behind the answer, highlighted on AU's own page.", options: { bold: true, color: PUR } }], { x: 7.15, y: 4.8, w: 5.65, h: 0.4, fontSize: 12 });
  }

  // ---------- 16. Deployment and cost ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "DEPLOYMENT & COST", "A lean pilot on AU's AWS sandbox");
    const boxes = [["FaUsers", "Browser / extension", "Customers, judges"], ["FaCloud", "CloudFront", "HTTPS, widget cached"], ["FaServer", "EC2 t4g (Graviton)", "API + embedded Qdrant + SQLite"], ["FaWandMagicSparkles", "Amazon Bedrock", "gpt-oss-120b, Mumbai, IAM role"]];
    for (let i = 0; i < 4; i++) {
      const x = 0.5 + i * 2.05;
      card(s, x, 1.9, 1.8, 1.55, { fill: i === 3 ? "FDEBD9" : LAV, r: 0.12 });
      s.addImage({ data: await icon(boxes[i][0], i === 3 ? ORG : PUR), x: x + 0.65, y: 2.02, w: 0.45, h: 0.45 });
      T(s, boxes[i][1], { x: x + 0.05, y: 2.55, w: 1.7, h: 0.35, fontSize: 11.5, bold: true, color: PUR, align: "center" });
      T(s, boxes[i][2], { x: x + 0.08, y: 2.9, w: 1.64, h: 0.5, fontSize: 9.5, color: TXT, align: "center" });
      if (i < 3) T(s, "→", { x: x + 1.8, y: 2.45, w: 0.25, h: 0.4, fontSize: 16, bold: true, color: PUR, align: "center" });
    }
    T(s, "Data restored from a snapshot in S3 · secrets in Parameter Store · stopped every night and after 90 idle minutes", { x: 0.5, y: 3.55, w: 8.0, h: 0.35, fontSize: 10.5, italic: true, color: MUT });
    card(s, 8.8, 1.9, 4.0, 2.0, { fill: WHITE, line: LAV2, shadow: true });
    T(s, "≈ $16–20", { x: 9.0, y: 2.0, w: 3.6, h: 0.7, fontSize: 32, bold: true, color: ORG });
    T(s, "estimated total for the pilot and the finale, out of the $100 budget", { x: 9.0, y: 2.7, w: 3.6, h: 0.55, fontSize: 11, color: MUT });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 9.0, y: 3.35, w: 3.6, h: 0.22, rectRadius: 0.11, fill: { color: LAV2 }, line: { color: LAV2 } });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 9.0, y: 3.35, w: 0.72, h: 0.22, rectRadius: 0.11, fill: { color: ORG }, line: { color: ORG } });
    await iconCard(s, 0.5, 4.1, 4.0, 1.25, "FaGauge", "Load tested", ["10 users p50 0.17 s · 50 users ", ["0 failures"], "; when the LLM is busy, replies fall back to AU's pages."], { headSize: 13, bodySize: 10.5 });
    await iconCard(s, 4.65, 4.1, 4.0, 1.25, "FaArrowsUpDown", "Bigger for the finale", "Switch to t4g.xlarge in 2 minutes; same address, same data.", { headSize: 13, bodySize: 10.5 });
    await iconCard(s, 8.8, 4.1, 4.0, 1.25, "FaBuilding", "Production path", "Terraform: ECS Fargate, managed PostgreSQL, Qdrant cluster, WAF, SSO.", { headSize: 13, bodySize: 10.5 });
    await banner(s, "FaIndianRupeeSign", ["Under ", ["$0.001 of LLM per answer"], " (estimate); most of the budget stays unused."], { w: 12.3, y: 5.75, size: 14 });
    note(s, "Costs from docs/DEPLOYMENT_PLAN_UPDATED.md: on-demand ap-south-1 prices; Bedrock gpt-oss-120b at $0.15 / $0.60 per million tokens (check before starting).");
  }

  // ---------- 17. Known limitations ----------
  {
    const s = pres.addSlide({ masterName: "AU Content" });
    header(s, "HONEST LIMITS", "What isn't finished yet, and what we're doing about it");
    const L = [
      ["FaSpider", "AU's CDN blocks crawlers", "Pages were captured politely through a browser. Production needs the crawler's IP allow-listed (email drafted)."],
      ["FaHourglassHalf", "Numbers from a free-tier LLM", "Groq's daily cap cut the full-answer run to 54 of 90. Re-run on the sandbox model before the finale."],
      ["FaLanguage", "Small Hindi / Hinglish sample", "48-question parity pilot; native-speaker review of the journeys is pending."],
      ["FaUserCheck", "Human evaluation pending", "Three raters × the same 50 answers; the scoring tool is built."],
      ["FaServer", "Single-server pilot", "One process; the scale-out design is in Terraform, not yet deployed."],
      ["FaCircleExclamation", "Edge cases", "A premature-withdrawal answer can miss the \"7-day\" rule; about 80 scanned PDFs still wait for OCR."],
    ];
    for (let i = 0; i < 6; i++) {
      const x = 0.5 + (i % 2) * 6.2, y = 1.85 + Math.floor(i / 2) * 1.45;
      await iconCard(s, x, y, 6.05, 1.3, L[i][0], L[i][1], L[i][2], { headSize: 14, bodySize: 11.5 });
    }
    T(s, "Every item has an owner and a date in the team's plan.", { x: 0.5, y: 6.35, w: 8, h: 0.4, fontSize: 13, italic: true, color: MUT });
  }

  // ---------- 18. Roadmap ----------
  {
    const s = pres.addSlide({ masterName: "AU Plain" });
    header(s, "ROADMAP", "Next: from website assistant to AU's answer layer");
    const cols = [
      ["Features next", [["FaGlobe", "More Indian languages (Marathi, Gujarati, Tamil, Bengali) and spoken replies"], ["FaMobileScreen", "The same assistant in the AU 0101 app and on WhatsApp"], ["FaHeadset", "Live-agent handoff with a masked summary; opt-in rate alerts"], ["FaUniversalAccess", "Voice-first, screen-reader-friendly mode"]]],
      ["Bigger ideas", [["FaUsers", "Branch and contact-centre copilot: the same cited answers for staff"], ["FaPenToSquare", "Content copilot: drafts fixes for conflicting or stale pages"], ["FaMagnifyingGlass", "AI-search readiness: keeps AU's llms.txt and product data current"], ["FaUserCheck", "Opt-in personalised answers after login, with consent"]]],
      ["Deployment path", [["FaFlask", "Pilot: deposit pages; shadow mode with staff; compliance review"], ["FaRocket", "Launch: the full public site; A/B tests within the nudge rules"], ["FaChartLine", "Scale: models hosted in India; re-crawl when AU's CMS publishes"], ["FaShieldHalved", "Governance under RBI's model-risk guidance: inventory, validation, kill switch"]]],
    ];
    for (let c = 0; c < 3; c++) {
      const x = 0.5 + c * 4.15;
      card(s, x, 1.85, 4.0, 4.4, { fill: WHITE, line: LAV2, shadow: true });
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 1.85, w: 4.0, h: 0.6, rectRadius: 0.15, fill: { color: PUR }, line: { color: PUR } });
      T(s, cols[c][0], { x: x + 0.25, y: 1.85, w: 3.5, h: 0.6, fontSize: 17, bold: true, color: WHITE, valign: "middle" });
      for (let i = 0; i < 4; i++) {
        const y = 2.6 + i * 0.9;
        s.addImage({ data: await icon(cols[c][1][i][0], i % 2 ? ORG : PUR), x: x + 0.22, y: y + 0.12, w: 0.42, h: 0.42 });
        T(s, cols[c][1][i][1], { x: x + 0.85, y, w: 3.0, h: 0.8, fontSize: 11.5, color: TXT, valign: "middle" });
      }
    }
    await banner(s, "FaMicrochip", ["The engine stays the same; ", ["every new channel and language is configuration, not a rebuild."]], { w: 12.3, y: 6.45, size: 14 });
  }

  // ---------- 19. Thank you ----------
  {
    const s = pres.addSlide({ masterName: "AU Title" });
    T(s, "CONCLUSION", { x: 0.6, y: 0.45, w: 3, h: 0.35, fontSize: 13, bold: true, color: "8E7AA8", charSpacing: 4 });
    T(s, "Grounded answers, one honest button, measurable conversion", { x: 0.6, y: 0.85, w: 8.6, h: 1.3, fontSize: 34, bold: true, color: PUR });
    const p = [["FaFileCircleCheck", "Cited, never invented"], ["FaScaleBalanced", "Compliant by design"], ["FaCode", "Embeds in one line"]];
    for (let i = 0; i < 3; i++) {
      const x = 0.6 + i * 2.85;
      s.addImage({ data: await icon(p[i][0], PUR), x: x + 0.95, y: 2.5, w: 0.75, h: 0.75 });
      card(s, x, 3.4, 2.65, 0.75, { fill: LAV, r: 0.37 });
      T(s, p[i][1], { x, y: 3.4, w: 2.65, h: 0.75, fontSize: 15, bold: true, color: PUR, align: "center", valign: "middle" });
    }
    card(s, 0.6, 4.4, 8.25, 0.8, { fill: LAV, r: 0.4 });
    s.addImage({ data: await icon("FaUsers", PUR), x: 0.85, y: 4.57, w: 0.5, h: 0.45 });
    T(s, [{ text: "Team Enigma Trio:  ", options: { bold: true, color: PUR } }, { text: "Susan Fernandes, Shaun Mendes, Sharian Dabre", options: { color: TXT } }], { x: 1.55, y: 4.4, w: 7.2, h: 0.8, fontSize: 15, valign: "middle" });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.6, y: 5.45, w: 6.4, h: 1.15, rectRadius: 0.55, fill: { color: PUR }, line: { color: PUR } });
    T(s, "Thank you!", { x: 0.95, y: 5.45, w: 3.4, h: 1.15, fontSize: 36, bold: true, color: WHITE, valign: "middle" });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 4.45, y: 5.7, w: 2.25, h: 0.65, rectRadius: 0.32, fill: { color: ORG }, line: { color: ORG } });
    T(s, "Questions?", { x: 4.45, y: 5.7, w: 2.25, h: 0.65, fontSize: 18, bold: true, color: WHITE, align: "center", valign: "middle" });
    shot(s, "panel11.png", 9.6, 0.75, 3.05, 4.6, { alt: "Saarthi answering in Hindi" });
  }

  await pres.writeFile({ fileName: path.join(__dirname, "Au-saarthi-enigma-trio.pptx") });
  await applyTheme(path.join(__dirname, "Au-saarthi-enigma-trio.pptx"), THEME);
  console.log("written");
})().catch((e) => { console.error(e); process.exit(1); });
