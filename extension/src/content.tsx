/**
 * Content script for www.au.bank.in: mounts the real Saarthi widget into the live page (in this browser only).
 * Network calls go through the extension's background worker, because AU's CSP connect-src only allows AU hosts.
 * Highlights work in place on AU's real DOM; citation links to other AU pages carry #saarthi=<sentence> so the
 * widget on that page highlights the cited sentence or table row after navigation.
 */
import { pendingHighlightId } from "../../widget/src/highlight";
import { mount } from "../../widget/src/main";

declare const chrome: any;

const DEFAULT_API = "http://127.0.0.1:8000";
const NOTICE = "Local demo overlay: this assistant runs on your computer and is not part of AU's website.";

function toB64(buf: ArrayBuffer): string {
  let s = "";
  const b = new Uint8Array(buf);
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
  return btoa(s);
}

async function serialiseBody(body: BodyInit | null | undefined): Promise<{ body?: string; form?: [string, unknown][] }> {
  if (body == null) return {};
  if (typeof body === "string") return { body };
  if (body instanceof FormData) {
    const form: [string, unknown][] = [];
    for (const [name, v] of body.entries()) {
      if (typeof v === "string") form.push([name, v]);
      else form.push([name, { b64: toB64(await v.arrayBuffer()), type: v.type, filename: (v as File).name || "blob" }]);
    }
    return { form };
  }
  throw new TypeError("unsupported request body");
}

/** fetch() over a runtime Port: the worker streams the response back in text chunks (keeps SSE status events live). */
export async function extensionFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const payload = await serialiseBody(init.body);
  const headers: Record<string, string> = {};
  new Headers(init.headers).forEach((v, k) => (headers[k] = v));
  return new Promise<Response>((resolve, reject) => {
    const port = chrome.runtime.connect({ name: "saarthi-fetch" });
    const enc = new TextEncoder();
    let ctrl!: ReadableStreamDefaultController<Uint8Array>;
    const stream = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
    let started = false;
    let finished = false;
    const fail = (msg: string) => {
      if (finished) return;
      finished = true;
      if (!started) reject(new TypeError(msg));
      else ctrl.error(new Error(msg));
    };
    port.onMessage.addListener((m: any) => {
      if (m.type === "head") {
        started = true;
        resolve(new Response(stream, { status: m.status, headers: m.headers }));
      } else if (m.type === "chunk") ctrl.enqueue(enc.encode(m.data));
      else if (m.type === "end") {
        finished = true;
        ctrl.close();
        port.disconnect();
      } else if (m.type === "error") {
        fail(m.message);
        port.disconnect();
      }
    });
    port.onDisconnect.addListener(() => fail("Saarthi API connection closed"));
    init.signal?.addEventListener("abort", () => {
      fail("aborted");
      port.disconnect();
    });
    port.postMessage({ url, method: init.method || "GET", headers, ...payload });
  });
}

async function main() {
  if (window.top !== window || document.querySelector("[data-saarthi-host]")) return;
  const { enabled, apiBase } = await chrome.storage.local.get({ enabled: true, apiBase: DEFAULT_API });
  if (!enabled) return;
  const host = document.createElement("div");
  host.setAttribute("data-saarthi-host", "");
  host.style.cssText = "all:initial;position:fixed;z-index:2147483646;inset:auto 0 0 auto;";
  document.documentElement.appendChild(host);
  const root = host.attachShadow({ mode: "open" });
  mount(root, {
    api: String(apiBase || DEFAULT_API),
    mode: "panel",
    fetch: extensionFetch,
    notice: NOTICE,
    pageUrl: location.href.split("#")[0],
    open: !!pendingHighlightId(),
    launcherLabel: "Ask AU Saarthi (demo)",
  });
}

/** Snapshot of the rendered AU page without our overlay, for "Learn as I browse". */
function pageHtml(): string {
  const clone = document.documentElement.cloneNode(true) as HTMLElement;
  clone.querySelectorAll("[data-saarthi-host], script, noscript, iframe").forEach((n) => n.remove());
  return "<!doctype html>" + clone.outerHTML;
}

async function learn() {
  const { learn } = await chrome.storage.local.get({ learn: false });
  if (!learn || window.top !== window) return;
  // Let client-side rendering finish (tabs, accordions, rate tables) before taking the copy.
  await new Promise((r) => setTimeout(r, 2500));
  const res = await chrome.runtime.sendMessage({ type: "saarthi-capture", url: location.href.split("#")[0], html: pageHtml() });
  if (res && !res.skipped) console.info("[saarthi-demo] learn:", res);
}

main().catch((e) => console.warn("[saarthi-demo]", e));
learn().catch((e) => console.warn("[saarthi-demo] learn", e));
