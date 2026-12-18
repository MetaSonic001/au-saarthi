// Relays the widget's API calls to the Saarthi server. AU's page CSP (connect-src) does not allow the page to
// reach other hosts; an extension worker with host permission may. Only the public /v1 API is reachable, never
// /v1/admin, and nothing else (no cookies, no other sites).
const DEFAULT_API = "https://d2qj2mhcqwtupj.cloudfront.net";

async function apiBase() {
  const { apiBase } = await chrome.storage.local.get({ apiBase: DEFAULT_API });
  return String(apiBase || DEFAULT_API).replace(/\/$/, "");
}

function allowed(url, base) {
  if (!url.startsWith(base + "/v1/")) return false;
  const path = url.slice(base.length);
  return !path.startsWith("/v1/admin");
}

function fromB64(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "saarthi-fetch") return;
  const ac = new AbortController();
  port.onDisconnect.addListener(() => ac.abort());
  port.onMessage.addListener(async (req) => {
    const send = (m) => {
      try {
        port.postMessage(m);
      } catch {
        /* the tab went away */
      }
    };
    try {
      const base = await apiBase();
      if (typeof req.url !== "string" || !allowed(req.url, base)) {
        send({ type: "error", message: "blocked: not a public Saarthi API path" });
        return;
      }
      let body = req.body ?? undefined;
      if (req.form) {
        body = new FormData();
        for (const [name, v] of req.form) {
          if (typeof v === "string") body.append(name, v);
          else body.append(name, new Blob([fromB64(v.b64)], { type: v.type }), v.filename);
        }
      }
      const headers = { ...(req.headers || {}) };
      if (req.form) delete headers["content-type"];
      const r = await fetch(req.url, { method: req.method || "GET", headers, body, credentials: "omit", signal: ac.signal });
      send({ type: "head", status: r.status, headers: { "content-type": r.headers.get("content-type") || "" } });
      if (r.body) {
        const reader = r.body.getReader();
        const dec = new TextDecoder();
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          send({ type: "chunk", data: dec.decode(value, { stream: true }) });
        }
      }
      send({ type: "end" });
    } catch (e) {
      send({ type: "error", message: String((e && e.message) || e) });
    }
  });
});

// "Learn as I browse" (off by default): the content script sends the HTML of the AU page the user has open.
// Only https://www.au.bank.in pages, only to the configured Saarthi API's capture endpoint, with the user's
// capture token. Nothing is fetched from AU by the extension: it only forwards what the browser already shows.
const LEARN_TTL_MS = 12 * 3600 * 1000;

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg?.type !== "saarthi-capture") return;
  (async () => {
    const tabUrl = sender.tab?.url || "";
    const { learn, captureToken } = await chrome.storage.local.get({ learn: false, captureToken: "" });
    if (!learn || !captureToken) return reply({ ok: false, reason: "learning is off" });
    if (!tabUrl.startsWith("https://www.au.bank.in/") || !String(msg.url).startsWith("https://www.au.bank.in/")) return reply({ ok: false, reason: "not an AU page" });
    if (typeof msg.html !== "string" || msg.html.length > 3_000_000) return reply({ ok: false, reason: "too large" });
    const { learned = {} } = await chrome.storage.local.get("learned");
    const now = Date.now();
    if (learned[msg.url] && now - learned[msg.url] < LEARN_TTL_MS) return reply({ ok: true, skipped: true });
    const base = await apiBase();
    const r = await fetch(`${base}/v1/admin/capture?index=true`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-capture-token": captureToken },
      body: JSON.stringify([{ url: msg.url, html: msg.html }]),
      credentials: "omit",
    });
    const j = await r.json().catch(() => ({}));
    if (r.ok && j.saved) {
      learned[msg.url] = now;
      await chrome.storage.local.set({ learned });
    }
    reply({ ok: r.ok, ...j });
  })().catch((e) => reply({ ok: false, reason: String(e) }));
  return true; // async reply
});
