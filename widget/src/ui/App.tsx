import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, newSessionId, SaarthiApi } from "../api";
import { maskCredentials } from "../firewall";
import { clearPage, highlightQuote, pendingHighlightId } from "../highlight";
import { LANGS, t } from "../i18n";
import { purgeLegacyHistory } from "../privacy";
import type { Answer, Card, Citation, Lang, Turn, WidgetConfig } from "../types";
import { Message } from "./Message";
import { dedupeSuggestion, scrollToTurn } from "./logic";
import { IChat, IChevDown, IClose, IExpand, IGlobe, IMic, IMore, INew, IPeople, IPercent, ISearch, ISend, IShield, ISpeaker, IUser } from "./icons";
import { stopSpeaking, ttsSupported } from "../voice";

export interface AppProps {
  api: SaarthiApi;
  sessionId: string;
  mode: "panel" | "inline" | "search";
  initialLang: Lang;
  startOpen: boolean;
  launcherLabel?: string;
  bus: EventTarget;
  pageUrl: string;
  readerBase?: string;
  /** Shown under the header, e.g. "Local demo overlay, not part of AU's website". */
  notice?: string;
  surface?: "cream" | "white";
}

const DEFAULT_PROMPTS: Record<Lang, string[]> = {
  en: ["What are the FD interest rates for senior citizens?", "Which documents do I need to open a savings account?", "How do I block my debit card?", "What are the charges for cheque book?"],
  hi: ["वरिष्ठ नागरिकों के लिए FD ब्याज दर क्या है?", "बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?", "डेबिट कार्ड कैसे ब्लॉक करें?"],
  hinglish: ["Senior citizen FD rate kitna hai?", "Savings account kholne ke liye kaunse documents chahiye?", "Debit card block kaise karein?"],
};

export function App({ api, sessionId, mode, initialLang, startOpen, launcherLabel, bus, pageUrl, readerBase, notice, surface = "cream" }: AppProps) {
  const [open, setOpen] = useState(startOpen || mode === "inline");
  const [wide, setWide] = useState(false);
  const [lang, setLang] = useState<Lang>(initialLang);
  const [langPinned, setLangPinned] = useState(false);
  const [langMenu, setLangMenu] = useState(false);
  const [moreMenu, setMoreMenu] = useState(false);
  const moreRef = useRef<HTMLButtonElement>(null);
  // The question just sent: scrolled to the top of the log; the answer then grows below it, no jump to the end.
  const anchorRef = useRef<string | null>(null);
  const scrollPending = useRef(false);
  const [spacer, setSpacer] = useState(0);
  const seenSuggestions = useRef<Set<string>>(new Set());
  const [cfg, setCfg] = useState<WidgetConfig | null>(null);
  const [sid, setSid] = useState(sessionId);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [credWarn, setCredWarn] = useState(false);
  const [recording, setRecording] = useState(false);
  // Voice replies: always after a spoken question; after every reply when the header toggle is on.
  const [readAloud, setReadAloud] = useState(false);
  const [preview, setPreview] = useState<{ c: Citation; data: any | null } | null>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);
  // One hint beside the launcher, once per visit (sessionStorage), gone after a few seconds or on close.
  const [nudge, setNudge] = useState(false);
  useEffect(() => {
    if (open || mode === "inline") return;
    let seen = false;
    try {
      seen = sessionStorage.getItem("sa-nudge") === "1";
      sessionStorage.setItem("sa-nudge", "1");
    } catch {
      seen = true;
    }
    if (seen) return;
    const show = setTimeout(() => setNudge(true), 1500);
    const hide = setTimeout(() => setNudge(false), 9500);
    return () => (clearTimeout(show), clearTimeout(hide));
  }, []);
  // Phones: keep the composer above the on-screen keyboard (the visual viewport shrinks when it opens).
  useEffect(() => {
    const vv = (window as any).visualViewport as VisualViewport | undefined;
    if (!open || !vv || mode === "inline") return;
    const fit = () => panelRef.current?.style.setProperty("--sa-vh", `${Math.round(Math.min(vv.height, window.innerHeight * 0.88))}px`);
    fit();
    vv.addEventListener("resize", fit);
    return () => vv.removeEventListener("resize", fit);
  }, [open]);
  // Phones: drag the sheet's handle down to close it.
  const dragY = useRef<number | null>(null);
  // Highlight-to-ask: select text on AU's page → a small "Ask Saarthi about this" button next to it.
  // Arrived from a citation on another page: say what is highlighted, without covering the page with the panel.
  const [arrived, setArrived] = useState<string | null>(null);
  const [selAsk, setSelAsk] = useState<{ x: number; y: number; text: string } | null>(null);
  useEffect(() => {
    if (mode !== "panel") return;
    const onUp = () =>
      setTimeout(() => {
        const sel = document.getSelection();
        const text = sel?.toString().replace(/\s+/g, " ").trim() ?? "";
        if (!sel || sel.rangeCount === 0 || text.length < 8 || text.length > 400) return setSelAsk(null);
        const r = sel.getRangeAt(0).getBoundingClientRect();
        if (!r.width && !r.height) return setSelAsk(null);
        setSelAsk({ x: Math.min(window.innerWidth - 190, Math.max(8, r.left + r.width / 2 - 80)), y: Math.min(window.innerHeight - 48, r.bottom + 8), text });
      }, 0);
    const onScroll = () => setSelAsk(null);
    document.addEventListener("mouseup", onUp);
    document.addEventListener("keyup", onUp);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => (document.removeEventListener("mouseup", onUp), document.removeEventListener("keyup", onUp), window.removeEventListener("scroll", onScroll));
  }, []);
  const wasOpen = useRef(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    purgeLegacyHistory(); // nothing about the chat is kept in the browser; remove what an earlier build saved
    api.config(pageUrl).then(setCfg).catch(() => setCfg(null));
    // Arrived from a Saarthi citation link: highlight the cited sentence on this page.
    const sid = pendingHighlightId();
    if (sid) {
      api
        .source(sid)
        .then((s) => {
          const cited = s.sentences.find((x) => x.cited);
          // The host page may still be rendering: retry for a few seconds.
          let tries = 0;
          const tryMark = () => {
            if (!cited) return;
            if (highlightQuote(cited.text)) setArrived(cited.text);
            else if (++tries < 15) setTimeout(tryMark, 300);
          };
          if (cited) setTimeout(tryMark, 200);
        })
        .catch(() => undefined);
    }
  }, []);

  useEffect(() => {
    const onOpen = (e: Event) => {
      setOpen(true);
      const q = (e as CustomEvent).detail?.question;
      if (q) ask(q);
    };
    bus.addEventListener("open", onOpen);
    // A search bar elsewhere on the page (mode="search") hands its question to this chat panel.
    const onPageAsk = (e: Event) => {
      const q = (e as CustomEvent).detail?.question;
      if (mode === "search" || !q) return;
      e.preventDefault();
      setOpen(true);
      ask(q);
    };
    window.addEventListener("au-saarthi:ask", onPageAsk);
    return () => (bus.removeEventListener("open", onOpen), window.removeEventListener("au-saarthi:ask", onPageAsk));
  });

  useEffect(() => {
    const log = logRef.current;
    const el = anchorRef.current && log ? log.querySelector<HTMLElement>(`[data-turn="${anchorRef.current}"]`) : null;
    if (log && el) {
      const turnTop = el.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop;
      const pos = scrollToTurn(log, turnTop, spacer);
      if (pos.spacer !== spacer) setSpacer(pos.spacer);
      if (scrollPending.current) {
        scrollPending.current = false;
        // after the spacer renders, so the position is reachable
        setTimeout(() => log.scrollTo({ top: pos.top }), 0);
      }
    } else if (log && !anchorRef.current) {
      log.scrollTo({ top: log.scrollHeight });
    }
  }, [turns]);

  useEffect(() => {
    if (open && mode === "panel") setTimeout(() => inputRef.current?.focus(), 50);
    if (!open) stopSpeaking();
    // Closing returns focus to the launcher, so keyboard and screen-reader users keep their place (WCAG 2.4.3).
    if (!open && wasOpen.current) setTimeout(() => launcherRef.current?.focus(), 0);
    wasOpen.current = open;
  }, [open]);
  useEffect(() => () => stopSpeaking(), []);
  // Opening the "more" menu moves focus to its first item (keyboard users land inside it).
  useEffect(() => {
    if (moreMenu) setTimeout(() => panelRef.current?.querySelector<HTMLElement>(".more-opt")?.focus(), 0);
  }, [moreMenu]);

  // Escape closes; focus stays inside the dialog while it is open (mobile sheet / side panel).
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && moreMenu) {
      setMoreMenu(false);
      moreRef.current?.focus();
      e.stopPropagation();
      return;
    }
    if (e.key === "Escape" && mode === "panel") {
      if (langMenu) setLangMenu(false);
      else if (preview) setPreview(null);
      else setOpen(false);
    }
    if (e.key === "Tab" && mode === "panel" && panelRef.current) {
      const f = Array.from(panelRef.current.querySelectorAll<HTMLElement>("button,a[href],textarea,input")).filter((x) => !x.hasAttribute("disabled"));
      if (!f.length) return;
      const root = panelRef.current.getRootNode() as ShadowRoot;
      const activeEl = root.activeElement;
      if (e.shiftKey && activeEl === f[0]) (f[f.length - 1].focus(), e.preventDefault());
      else if (!e.shiftKey && activeEl === f[f.length - 1]) (f[0].focus(), e.preventDefault());
    }
  };

  function askAboutSelection() {
    const text = selAsk?.text;
    setSelAsk(null);
    document.getSelection()?.removeAllRanges();
    if (!text) return;
    setOpen(true);
    ask(`${t("explainThis", lang)}: "${text.slice(0, 300)}"`);
  }

  async function ask(raw: string, opts: { simple?: boolean; voice?: boolean } = {}) {
    stopSpeaking();
    let q = raw.trim();
    if (!q && opts.simple) q = [...turns].reverse().find((x) => x.role === "user")?.text || "";
    if (!q || busy) return;
    const fw = maskCredentials(q);
    // The warning belongs to this message only: shown on its reply, not pinned above the composer.
    setCredWarn(false);
    // A new question starts clean: the previous answer's highlight on AU's page is removed.
    clearPage();
    // Worded in the reply's language when it is shown (the question may switch the language).
    const note = fw.found.length ? "credNotice" : undefined;
    q = fw.text;
    const id = Math.random().toString(36).slice(2);
    anchorRef.current = id + "u";
    scrollPending.current = true;
    setTurns((ts) => [...ts, { id: id + "u", role: "user", text: opts.simple ? `${q} · ${t("simpler", lang)}` : q }, { id, role: "assistant", text: "", pending: "understanding", notice: note }]);
    setInput("");
    setBusy(true);
    abortRef.current = new AbortController();
    try {
      const a = await api.ask({
        question: q,
        sessionId: sid,
        lang: langPinned ? lang : "auto",
        pageUrl,
        simple: opts.simple,
        signal: abortRef.current.signal,
        onStatus: (stage) => setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: stage } : x))),
        onSources: (pages) => setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, reading: pages } : x))),
      });
      if (!langPinned && a.lang !== lang) setLang(a.lang);
      const speakIt = voiceOut && (readAloud || !!opts.voice);
      const shown = dedupeSuggestion(a, seenSuggestions.current);
      setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: undefined, answer: shown, text: a.text, speak: speakIt, fresh: true } : x)));
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Saarthi couldn't answer right now. Please try again.";
      setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: undefined, error: message } : x)));
    } finally {
      setBusy(false);
    }
  }

  /** A reply built in the browser (journey steps, journey list): no model call, nothing to verify. */
  function localAnswer(card: Card, text: string): Answer {
    return {
      status: "answered",
      intent: "journey_steps",
      lang,
      text,
      simple: null,
      citations: [],
      cards: [card],
      actions: [],
      suggestion: null,
      followups: [],
      notices: [],
      search_results: [],
      conflicts: [],
      interaction_id: "",
      verified: false,
      timings_ms: {},
    };
  }

  // "Opens on AU's official site" is said once per chat: under the first reply that has AU's start button.
  const firstStartTurn = turns.find((x) => x.answer?.actions.some((b) => b.kind !== "channel" && b.role === "start"))?.id;
  const journeyItems = (cfg?.journeys ?? []).map((j) => ({ id: j.id, title: typeof j.title === "string" ? j.title : j.title[lang] ?? j.title.en }));

  async function startJourney(id: string) {
    if (busy) return;
    stopSpeaking();
    const rid = Math.random().toString(36).slice(2);
    if (id === "goals") {
      const card: Card = { type: "journeys", title: t("journeysTitle", lang), data: { items: journeyItems } };
      setTurns((ts) => [...ts, { id: rid, role: "assistant", text: "", answer: localAnswer(card, "") }]);
      return;
    }
    api.event("journey_start", "", sid, id);
    try {
      const card = await api.journeyCard(id, lang);
      setTurns((ts) => [...ts, { id: rid + "u", role: "user", text: card.title }, { id: rid, role: "assistant", text: "", answer: localAnswer(card, card.data.intro || "") }]);
    } catch (e) {
      setTurns((ts) => [...ts, { id: rid, role: "assistant", text: "", error: (e as Error).message }]);
    }
  }

  function journeyResult(a: Answer) {
    setTurns((ts) => [...ts, { id: Math.random().toString(36).slice(2), role: "assistant", text: a.text, answer: a }]);
  }

  async function openPreview(c: Citation) {
    setPreview({ c, data: null });
    try {
      setPreview({ c, data: await api.source(c.sentence_id) });
    } catch {
      setPreview({ c, data: { sentences: [{ id: c.sentence_id, text: c.quote, cited: true }] } });
    }
  }

  async function toggleMic() {
    if (recording) {
      recRef.current?.stop();
      return;
    }
    stopSpeaking(); // never record our own voice reply
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (cfg?.server_stt && navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined") {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const rec = new MediaRecorder(stream);
        const chunks: Blob[] = [];
        rec.ondataavailable = (e) => chunks.push(e.data);
        rec.onstop = async () => {
          stream.getTracks().forEach((tr) => tr.stop());
          setRecording(false);
          try {
            const r = await api.transcribe(new Blob(chunks, { type: rec.mimeType || "audio/webm" }), langPinned ? lang : "auto", sessionId);
            if (r.text) ask(r.text, { voice: true });
          } catch (e) {
            setInput("");
            setTurns((ts) => [...ts, { id: "e" + Date.now(), role: "assistant", text: "", error: (e as Error).message }]);
          }
        };
        recRef.current = rec;
        rec.start();
        setRecording(true);
        setTimeout(() => rec.state === "recording" && rec.stop(), 30000);
        return;
      } catch {
        /* fall through to the browser recogniser */
      }
    }
    if (SR) {
      const r = new SR();
      r.lang = lang === "hi" ? "hi-IN" : "en-IN";
      r.onresult = (e: any) => ask(e.results[0][0].transcript, { voice: true });
      r.onend = () => setRecording(false);
      setRecording(true);
      r.start();
    }
  }

  const disclosure = cfg?.disclosure?.[lang === "hi" ? "hi" : "en"] ?? "AU Saarthi is an AI assistant. It answers only from AU's public website and shows the source for every answer.";
  const prompts = cfg?.prompts_by_lang?.[lang]?.length ? cfg.prompts_by_lang[lang]! : cfg?.prompts?.length && lang === "en" ? cfg.prompts : DEFAULT_PROMPTS[lang];
  const human = cfg?.human ?? { label: t("human", lang), url: "https://www.au.bank.in/support/contact-us" };
  const voiceOut = (cfg?.voice_output ?? true) && ttsSupported();
  const voiceOk = (cfg?.voice_input ?? true) && (cfg?.server_stt || !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition));

  if (mode === "search" && !open) {
    return (
      <form
        class="searchbar"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          if (!input.trim()) return;
          // Prefer the page's chat panel (one conversation, one place); open here only when there is none.
          const handled = !window.dispatchEvent(new CustomEvent("au-saarthi:ask", { detail: { question: input }, cancelable: true }));
          if (handled) return setInput("");
          setOpen(true);
          ask(input);
        }}
      >
        <span class="search-ico" aria-hidden="true">
          <ISearch />
        </span>
        <input aria-label={t("placeholder", lang)} placeholder={t("placeholder", lang)} value={input} onInput={(e) => setInput((e.target as HTMLInputElement).value)} />
        <button class="send" aria-label={t("send", lang)}>
          <ISend />
        </button>
      </form>
    );
  }

  if (!open) {
    return (
      <>
      {nudge ? (
        <div class="nudge" role="status">
          {/* The page's own first question (rates page → a rates question), so the hint fits where the customer is. */}
          {prompts[0] ? (
            <button type="button" class="nudge-q" onClick={() => (setNudge(false), setOpen(true), ask(prompts[0]))}>
              <span>{t("nudgeLead", lang)}</span>
              <b>{prompts[0]}</b>
            </button>
          ) : (
            t("nudge", lang)
          )}
          <button type="button" class="nudge-x" aria-label={t("close", lang)} onClick={() => setNudge(false)}>
            ×
          </button>
        </div>
      ) : null}
      {arrived && !open ? (
        <div class="nudge arrive" role="status">
          <span class="arrive-h">{t("arrivedLead", lang)}</span>
          <q>{arrived.length > 140 ? arrived.slice(0, 137) + "…" : arrived}</q>
          <span class="arrive-acts">
            <button type="button" class="link-btn" onClick={() => (setArrived(null), setOpen(true), ask(`${t("explainThis", lang)}: "${arrived.slice(0, 300)}"`))}>
              {t("askSelection", lang)}
            </button>
            <button type="button" class="link-btn ghost" onClick={() => (setArrived(null), setOpen(true))}>
              {t("backToChat", lang)}
            </button>
          </span>
          <button type="button" class="nudge-x" aria-label={t("close", lang)} onClick={() => setArrived(null)}>
            ×
          </button>
        </div>
      ) : null}
      {selAsk ? (
        <button type="button" class="sel-ask" style={{ left: `${selAsk.x}px`, top: `${selAsk.y}px` }} onMouseDown={(e) => e.preventDefault()} onClick={() => askAboutSelection()}>
          <IChat /> {t("askSelection", lang)}
        </button>
      ) : null}
      <button
        class={`launcher ${launcherLabel ? "labeled" : ""}`}
        ref={launcherRef}
        onClick={() => (setNudge(false), setOpen(true))}
        aria-haspopup="dialog"
        aria-label={launcherLabel || t("open", lang)}
        title={launcherLabel || t("open", lang)}
      >
        <IChat />
        {launcherLabel ? <span>{launcherLabel}</span> : <span class="sr">{t("open", lang)}</span>}
      </button>
      </>
    );
  }

  async function startNewChat() {
    abortRef.current?.abort();
    stopSpeaking();
    setBusy(false);
    const nextId = newSessionId();
    anchorRef.current = null;
    seenSuggestions.current = new Set();
    setSpacer(0);
    setTurns([]);
    setCredWarn(false);
    setPreview(null);
    setSid(nextId);
    setTimeout(() => inputRef.current?.focus(), 0);
  }

  return (
    <div
      ref={panelRef}
      class={`panel ${surface === "white" ? "white" : ""} ${wide ? "wide" : ""} ${mode === "inline" ? "inline" : ""}`}
      role={mode === "inline" ? "region" : "dialog"}
      aria-modal={mode === "inline" ? undefined : "false"}
      aria-label={t("title", lang)}
      onKeyDown={onKeyDown as any}
    >
      {selAsk ? (
        <button type="button" class="sel-ask" style={{ left: `${selAsk.x}px`, top: `${selAsk.y}px` }} onMouseDown={(e) => e.preventDefault()} onClick={() => askAboutSelection()}>
          <IChat /> {t("askSelection", lang)}
        </button>
      ) : null}
      {mode !== "inline" ? (
        <button
          type="button"
          class="grab"
          aria-label={t("close", lang)}
          onClick={() => setOpen(false)}
          onTouchStart={(e) => (dragY.current = e.touches[0].clientY)}
          onTouchMove={(e) => {
            const start = dragY.current;
            if (start === null || !panelRef.current) return;
            const dy = Math.max(0, e.touches[0].clientY - start);
            panelRef.current.style.transform = `translateY(${dy}px)`;
          }}
          onTouchEnd={(e) => {
            const start = dragY.current;
            dragY.current = null;
            if (!panelRef.current) return;
            panelRef.current.style.transform = "";
            if (start !== null && e.changedTouches[0].clientY - start > 90) setOpen(false);
          }}
        />
      ) : null}
      <header class="top">
        <span class="au-mark" aria-hidden="true">AU</span>
        <div class="brand">
          <b>{t("title", lang)}</b>
          <span title={t("subtitle", lang)}>{t("subtitle", lang)}</span>
        </div>
        <span class="head-sep" aria-hidden="true" />
        <div class="lang-dd">
          <button
            type="button"
            class="lang-btn"
            aria-label={`${LANGS.find((l) => l.id === lang)?.label ?? lang}: Language`}
            aria-haspopup="listbox"
            aria-expanded={langMenu}
            onClick={() => setLangMenu((v) => !v)}
          >
            <IGlobe />
            <span>{LANGS.find((l) => l.id === lang)?.label ?? lang}</span>
            <IChevDown />
          </button>
          {langMenu ? (
            <div class="lang-menu" role="listbox" aria-label="Language">
              {LANGS.map((l) => (
                <button
                  type="button"
                  role="option"
                  aria-selected={lang === l.id}
                  class={`lang-opt${lang === l.id ? " active" : ""}`}
                  onClick={() => {
                    setLang(l.id);
                    setLangPinned(true);
                    setLangMenu(false);
                  }}
                >
                  {l.label}
                </button>
              ))}
            </div>
          ) : null}
        </div>
        <div class="head-actions">
          <div
            class="more-dd"
            onFocusOut={(e) => {
              const next = (e as FocusEvent).relatedTarget as Node | null;
              if (moreMenu && next && !(e.currentTarget as HTMLElement).contains(next)) setMoreMenu(false);
            }}
          >
            <button
              ref={moreRef}
              type="button"
              class="icon-btn"
              title={t("moreMenu", lang)}
              aria-label={t("moreMenu", lang)}
              aria-haspopup="menu"
              aria-expanded={moreMenu}
              onClick={() => (setLangMenu(false), setMoreMenu((v) => !v))}
            >
              <IMore />
            </button>
            {moreMenu ? (
              <div class="more-menu" role="menu" aria-label={t("moreMenu", lang)}>
                <button
                  type="button"
                  role="menuitem"
                  class="more-opt"
                  onClick={() => (setMoreMenu(false), startNewChat())}
                >
                  <INew /> {t("newChat", lang)}
                </button>
                {voiceOut ? (
                  <button
                    type="button"
                    role="menuitemcheckbox"
                    aria-checked={readAloud}
                    class="more-opt"
                    onClick={() => (readAloud && stopSpeaking(), setReadAloud(!readAloud), setMoreMenu(false), moreRef.current?.focus())}
                  >
                    <ISpeaker /> {t("readAloudMenu", lang)}
                    {readAloud ? " ✓" : ""}
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
          {mode !== "inline" ? (
            <>
              <button class="icon-btn hide-mobile" title={t("expand", lang)} aria-label={t("expand", lang)} aria-pressed={wide} onClick={() => setWide(!wide)}>
                <IExpand />
              </button>
              <button class="icon-btn" title={t("close", lang)} aria-label={t("close", lang)} onClick={() => setOpen(false)}>
                <IClose />
              </button>
            </>
          ) : null}
        </div>
      </header>

      {cfg && !cfg.generation ? <div class="paused" role="status">{t("searchOnly", lang)}</div> : null}

      {notice && <div class="top-notice" role="note">{notice}</div>}
      <div class="log" ref={logRef} aria-live="polite" aria-relevant="additions">
        {turns.length === 0 ? (
          <div class="welcome">
            <div class="disclosure">{disclosure}</div>
            <h2>{t("welcomeTitle", lang)}</h2>
            <p>{t("welcomeSub", lang)}</p>
            {/* Three ways in (mockup): find a product, check rates, get help. The composer stays the main way in. */}
            <div class="intents">
              {journeyItems.length ? (
                <button class="intent" onClick={() => startJourney("goals")}>
                  <span class="intent-ic" aria-hidden="true">
                    <ISearch />
                  </span>
                  <span>{t("intentFind", lang)}</span>
                </button>
              ) : null}
              <button class="intent" onClick={() => ask(t("intentRatesAsk", lang))}>
                <span class="intent-ic" aria-hidden="true">
                  <IPercent />
                </span>
                <span>{t("intentRates", lang)}</span>
              </button>
              <button class="intent" onClick={() => ask(t("intentHelpAsk", lang))}>
                <span class="intent-ic" aria-hidden="true">
                  <IShield />
                </span>
                <span>{t("intentHelp", lang)}</span>
              </button>
            </div>
            <h3 class="section-h">{t("tryAsking", lang)}</h3>
            <div class="prompts">
              {prompts.slice(0, 3).map((p) => (
                <button class="chip prompt" onClick={() => ask(p)}>
                  {p}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {turns.map((tr) =>
          tr.role === "user" ? (
            <div class="msg-row user-row" data-turn={tr.id}>
              <div class="msg user">{tr.text}</div>
              <span class="avatar user-av" aria-hidden="true">
                <IUser />
              </span>
            </div>
          ) : tr.pending ? (
            <div class="msg bot status" role="status">
              <div class="status-line">
                <span class="spinner" aria-hidden="true"></span>
                {t(`stage_${tr.pending}` as any, lang) || "…"}
              </div>
              {tr.reading?.length ? (
                <div class="reading">
                  <small>{t("readingPages", lang)}</small>
                  <ul>
                    {tr.reading.map((p) => (
                      <li>
                        <a href={p.url} target="_blank" rel="noopener noreferrer">
                          {p.title}
                        </a>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          ) : tr.error ? (
            <div class="msg bot">
              <div class="notice">{tr.error}</div>
            </div>
          ) : tr.answer ? (
            <Message
              answer={tr.answer}
              lang={lang}
              api={api}
              sessionId={sid}
              onAsk={ask}
              onPreview={openPreview}
              pageUrl={pageUrl}
              note={tr.notice ? t("credNotice", tr.answer.lang ?? lang) : undefined}
              readerBase={readerBase}
              voiceOut={voiceOut}
              autoSpeak={tr.speak}
              onJourney={startJourney}
              onJourneyResult={journeyResult}
              opensNote={firstStartTurn === tr.id}
              reveal={!!tr.fresh && !tr.speak}
            />
          ) : null,
        )}
        {spacer ? <div class="log-spacer" aria-hidden="true" style={{ height: `${spacer}px`, flexShrink: 0 }} /> : null}
      </div>

      <footer class="composer">
        {credWarn ? (
          <div class="warn-inline" role="alert">
            {t("credWarn", lang)}
          </div>
        ) : null}
        <form
          class="input-row"
          onSubmit={(e) => {
            e.preventDefault();
            ask(input);
          }}
        >
          <label class="sr" for="sa-q">
            {t("placeholder", lang)}
          </label>
          <textarea
            id="sa-q"
            ref={inputRef}
            rows={1}
            maxLength={1000}
            placeholder={t("placeholder", lang)}
            value={input}
            onInput={(e) => {
              const v = (e.target as HTMLTextAreaElement).value;
              setInput(v);
              setCredWarn(maskCredentials(v).found.length > 0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                ask(input);
              }
            }}
          />
          {voiceOk ? (
            <button type="button" class="send mic" aria-pressed={recording} aria-label={recording ? t("listening", lang) : t("mic", lang)} title={recording ? t("listening", lang) : t("mic", lang)} onClick={toggleMic}>
              <IMic />
            </button>
          ) : null}
          <button class="send" disabled={busy || !input.trim()} aria-label={busy ? t("thinking", lang) : t("send", lang)} aria-busy={busy}>
            {busy ? <span class="spinner light" aria-hidden="true"></span> : <ISend />}
          </button>
        </form>
        <div class="human-bar">
          <span class="meta-ico">
            <IShield />
            <span>{t("aiLabel", lang)}</span>
          </span>
          <a class="meta-ico" href={human.url} target="_blank" rel="noopener noreferrer">
            <IPeople />
            <span>{t("human", lang)}</span>
          </a>
        </div>
      </footer>

      {preview ? (
        <div class="drawer" onClick={(e) => e.target === e.currentTarget && setPreview(null)}>
          <div class="sheet" role="dialog" aria-label={t("preview", lang)}>
            <div class="head" style={{ display: "flex", alignItems: "center" }}>
              <b style={{ flex: 1 }}>{preview.c.title}</b>
              <button class="icon-btn" aria-label={t("close", lang)} onClick={() => setPreview(null)}>
                <IClose />
              </button>
            </div>
            {preview.c.section ? <div class="sec" style={{ fontSize: "12px", color: "var(--sa-muted)" }}>{preview.c.section}</div> : null}
            {preview.data ? (
              preview.data.sentences.map((s: any) => <p class={s.cited ? "cited" : ""}>{s.text}</p>)
            ) : (
              <div class="status">
                <span class="spinner"></span>
              </div>
            )}
            <a class="btn primary" style={{ width: "100%", marginTop: "10px" }} href={readerBase ? `${readerBase}?page=${encodeURIComponent(preview.c.url)}#saarthi=${encodeURIComponent(preview.c.sentence_id)}` : preview.c.highlight_url} target="_blank" rel="noopener noreferrer">
              {t("openPage", lang)} ↗
            </a>
          </div>
        </div>
      ) : null}
    </div>
  );
}
