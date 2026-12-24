import { render } from "preact";
import { type FetchLike, SaarthiApi, sessionId } from "./api";
import { CSS } from "./styles";
import type { Lang } from "./types";
import { App } from "./ui/App";

/**
 * <au-saarthi api="https://saarthi.example" mode="panel|inline|search" lang="en|hi|hinglish"
 *             primary-color="#5b2a86" accent-color="#f26f21" open launcher-label="Ask Saarthi">
 * Shadow DOM keeps host-page CSS out and widget CSS in.
 */
export class AUSaarthiElement extends HTMLElement {
  static observedAttributes = ["primary-color", "accent-color"];
  private bus = new EventTarget();
  private root?: ShadowRoot;

  connectedCallback() {
    if (this.root) return;
    this.root = this.attachShadow({ mode: "open" });
    this.applyTheme();
    mount(this.root, {
      api: this.getAttribute("api") || (window as any).AU_SAARTHI_API || location.origin,
      mode: (this.getAttribute("mode") as MountOptions["mode"]) || "panel",
      lang: (this.getAttribute("lang") as Lang) || undefined,
      open: this.hasAttribute("open"),
      launcherLabel: this.getAttribute("launcher-label") || undefined,
      pageUrl: this.getAttribute("page-url") || undefined,
      readerBase: this.getAttribute("reader-base") || undefined,
      bus: this.bus,
    });
  }

  attributeChangedCallback() {
    this.applyTheme();
  }

  private applyTheme() {
    const p = this.getAttribute("primary-color");
    const a = this.getAttribute("accent-color");
    if (p) this.style.setProperty("--sa-primary", p);
    if (a) this.style.setProperty("--sa-accent", a);
  }

  /** Open the assistant, optionally asking a question (used by page prompts and the host site's search box). */
  open(question?: string) {
    this.bus.dispatchEvent(new CustomEvent("open", { detail: { question } }));
  }
}

export interface MountOptions {
  api: string;
  mode?: "panel" | "inline" | "search";
  lang?: Lang;
  open?: boolean;
  launcherLabel?: string;
  pageUrl?: string;
  readerBase?: string;
  bus?: EventTarget;
  fetch?: FetchLike;
  notice?: string;
  surface?: "cream" | "white";
  greet?: "visit" | "page";
}

/** Render the assistant into a shadow root. Used by <au-saarthi> and by hosts without custom elements (extensions). */
export function mount(root: ShadowRoot, o: MountOptions): EventTarget {
  // Typing inside the widget is ours: host pages bind global shortcuts (AU's site cancels "?" on keydown), so
  // keyboard and input events stop at the widget's edge. In mount() so every host (element, extension) gets it.
  for (const type of ["keydown", "keypress", "keyup", "beforeinput", "input"]) {
    root.addEventListener(type, (e) => e.stopPropagation());
  }
  const style = document.createElement("style");
  style.textContent = CSS;
  root.appendChild(style);
  const el = document.createElement("div");
  root.appendChild(el);
  const bus = o.bus ?? new EventTarget();
  const lang = o.lang || (document.documentElement.lang?.startsWith("hi") ? "hi" : "en");
  render(
    <App api={new SaarthiApi(o.api, o.fetch)} sessionId={sessionId()} mode={o.mode || "panel"} initialLang={lang} startOpen={!!o.open} launcherLabel={o.launcherLabel} bus={bus} pageUrl={o.pageUrl || location.href} readerBase={o.readerBase} notice={o.notice} surface={o.surface} greet={o.greet} />,
    el,
  );
  return bus;
}

if (typeof customElements !== "undefined" && customElements && !customElements.get("au-saarthi")) customElements.define("au-saarthi", AUSaarthiElement);

export function ask(question?: string) {
  let el = document.querySelector("au-saarthi") as AUSaarthiElement | null;
  if (!el) {
    el = document.createElement("au-saarthi") as AUSaarthiElement;
    document.body.appendChild(el);
  }
  el.open(question);
}
