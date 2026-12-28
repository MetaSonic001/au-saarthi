import { Fragment } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, newRequestId, testSession, newSessionId, SaarthiApi, useSession } from "../api";
import { type Chat, ChatHistory } from "../history";
import { type HiddenKind, hiddenKinds, maskCredentials } from "../firewall";
import { clearPage, highlightQuote, pendingHighlightId } from "../highlight";
import { LANGS, stageText, t } from "../i18n";
import { purgeLegacyHistory } from "../privacy";
import type { Answer, Card, Lang, Turn, WidgetConfig } from "../types";
import { Message, Writing } from "./Message";
import { dedupeSuggestion, scrollToTurn } from "./logic";
import { stripMarkdown } from "./markdown";
import { IChat, IChevDown, IClose, IExpand, IGlobe, IHistory, IMic, IMore, INew, IPeople, IPercent, ISearch, ISend, IShield, ISpeaker, IUser } from "./icons";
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

function localizedError(err: unknown, lang: Lang): string {
  if (err instanceof ApiError) {
    if (err.code === "rate_limit" || err.status === 429) return t("errRateLimit", lang);
    if (err.status === 503) return t("errBusy", lang);
    if (err.code === "timeout" || err.status === 504) return t("errTimeout", lang);
    if (err.code === "network" || err.status === 0) return t("errNetwork", lang);
    if (err.code === "journey") return t("errJourney", lang);
    if (err.code === "voice") return t("errVoice", lang);
  }
  return t("errGeneric", lang);
}

const hiddenNames = (kinds: HiddenKind[], lang: Lang) => kinds.map((k) => t(`hid_${k}` as any, lang)).join(", ");

/** Under the customer's own message: what was hidden in it, and why. */
function HiddenNote({ text, lang }: { text: string; lang: Lang }) {
  const kinds = hiddenKinds(text);
  if (!kinds.length) return null;
  const secret = kinds.some((k) => k !== "contact" && k !== "identity");
  const numeric = kinds.some((k) => k === "otp" || k === "pin" || k === "cvv");
  return (
    <div class="hidden-note" role="note">
      <b>{t("hiddenHead", lang).replace("{what}", hiddenNames(kinds, lang))}</b> {t(secret ? "whySecret" : "whyPersonal", lang)}
      {numeric ? <span class="hidden-tip">{t("wasAmount", lang)}</span> : null}
    </div>
  );
}

export function App({ api, sessionId, mode, initialLang, startOpen, launcherLabel, bus, pageUrl, readerBase, notice, surface = "cream" }: AppProps) {
  const [open, setOpen] = useState(startOpen || mode === "inline");
  const [wide, setWide] = useState(false);
  const [isMobile, setIsMobile] = useState(() =>
    typeof window !== "undefined" && !!window.matchMedia?.("(max-width: 640px)")?.matches,
  );
  const [lang, setLang] = useState<Lang>(initialLang);
  const [langPinned, setLangPinned] = useState(false);
  const [langMenu, setLangMenu] = useState(false);
  const [moreMenu, setMoreMenu] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const moreRef = useRef<HTMLButtonElement>(null);
  const anchorRef = useRef<string | null>(null);
  const scrollPending = useRef(false);
  const [spacer, setSpacer] = useState(0);
  const seenSuggestions = useRef<Set<string>>(new Set());
  const [cfg, setCfg] = useState<WidgetConfig | null>(null);
  const [sid, setSid] = useState(sessionId);
  const historyRef = useRef<ChatHistory | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [chats, setChats] = useState<Chat[]>([]);
  const [showChats, setShowChats] = useState(false);
  const now = useRef({ sid, turns, busy: false });
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  now.current = { sid, turns, busy };
  const [credWarn, setCredWarn] = useState<HiddenKind[]>([]);
  const [recording, setRecording] = useState(false);
  const [readAloud, setReadAloud] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const mq = window.matchMedia?.("(max-width: 640px)");
    if (!mq) return;
    const onChange = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    setIsMobile(mq.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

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

  useEffect(() => {
    const vv = (window as any).visualViewport as VisualViewport | undefined;
    if (!open || !vv || mode === "inline") return;
    const fit = () => panelRef.current?.style.setProperty("--sa-vh", `${Math.round(Math.min(vv.height, window.innerHeight * 0.94))}px`);
    fit();
    vv.addEventListener("resize", fit);
    return () => vv.removeEventListener("resize", fit);
  }, [open]);

  const dragY = useRef<number | null>(null);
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

  // Chats of this visit: restored after a refresh, shared with the other open tabs (history.ts).
  useEffect(() => {
    if (mode === "search") return;
    const take = (list: Chat[], cleared: boolean) => {
      setChats(list);
      const { sid: mine, turns: shown, busy: working } = now.current;
      if (working) return;
      if (cleared) return shown.length ? resetView(newSessionId()) : undefined;
      const same = list.find((c) => c.sid === mine);
      if (same && same.turns.length > shown.filter((x) => !x.error).length) setTurns(same.turns);
      else if (!shown.length && !same && list[0]) openChat(list[0]); // a tab opened from an answer continues that chat
    };
    const h = new ChatHistory(take);
    historyRef.current = h;
    const mine = h.list().find((c) => c.sid === sid);
    setChats(h.list());
    if (mine) setTurns(mine.turns);
    return () => h.close();
  }, []);
  useEffect(() => {
    if (busy || !turns.length || !historyRef.current) return;
    historyRef.current.save(sid, turns);
    setChats(historyRef.current.list());
  }, [turns, busy]);

  const wasOpen = useRef(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    purgeLegacyHistory();
    api.config(pageUrl).then(setCfg).catch(() => setCfg(null));
    const hsId = pendingHighlightId();
    if (hsId) {
      api
        .source(hsId)
        .then((s) => {
          const cited = s.sentences.find((x) => x.cited);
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
        setTimeout(() => log.scrollTo({ top: pos.top }), 0);
      }
    } else if (log && !anchorRef.current) {
      log.scrollTo({ top: log.scrollHeight });
    }
  }, [turns]);

  useEffect(() => {
    if (open && mode === "panel") setTimeout(() => inputRef.current?.focus(), 50);
    if (!open) stopSpeaking();
    if (!open && wasOpen.current) setTimeout(() => launcherRef.current?.focus(), 0);
    wasOpen.current = open;
  }, [open]);
  useEffect(() => () => stopSpeaking(), []);
  useEffect(() => {
    if (moreMenu) setTimeout(() => panelRef.current?.querySelector<HTMLElement>(".more-opt")?.focus(), 0);
  }, [moreMenu]);

  const modalActive = mode === "panel" && isMobile;

  // Escape closes; focus trap engages only when aria-modal="true" (mobile overlay sheet).
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && moreMenu) {
      setMoreMenu(false);
      moreRef.current?.focus();
      e.stopPropagation();
      return;
    }
    if (e.key === "Escape" && showChats) {
      setShowChats(false);
      e.stopPropagation();
      return;
    }
    if (e.key === "Escape" && mode === "panel") {
      if (langMenu) setLangMenu(false);
      else setOpen(false);
    }
    if (e.key === "Tab" && modalActive && panelRef.current) {
      const f = Array.from(panelRef.current.querySelectorAll<HTMLElement>("button,a[href],textarea,input")).filter((x) => !x.hasAttribute("disabled"));
      if (!f.length) return;
      const root = panelRef.current.getRootNode() as ShadowRoot;
      const activeEl = root.activeElement;
      if (e.shiftKey && activeEl === f[0]) (f[f.length - 1].focus(), e.preventDefault());
      else if (!e.shiftKey && activeEl === f[f.length - 1]) (f[0].focus(), e.preventDefault());
    }
  };

  /** Leave the current chat (it stays in the list) and show another one, or an empty one. */
  function resetView(nextSid: string, shown: Turn[] = []) {
    abortRef.current?.abort();
    stopSpeaking();
    setBusy(false);
    anchorRef.current = null;
    seenSuggestions.current = new Set();
    setSpacer(0);
    setTurns(shown);
    setCredWarn([]);
    setAnnouncement("");
    setSid(nextSid);
    setShowChats(false);
  }

  function openChat(c: Chat) {
    if (c.sid === now.current.sid && now.current.turns.length) return setShowChats(false);
    useSession(c.sid);
    resetView(c.sid, c.turns);
  }

  function clearChats() {
    historyRef.current?.clear();
    setChats([]);
    startNewChat();
  }

  function askAboutSelection() {
    const text = selAsk?.text;
    setSelAsk(null);
    document.getSelection()?.removeAllRanges();
    if (!text) return;
    setOpen(true);
    ask(`${t("explainThis", lang)}: "${text.slice(0, 300)}"`);
  }

  function stopRequest() {
    abortRef.current?.abort();
    setBusy(false);
  }

  const lastAsked = () => [...turns].reverse().find((x) => x.role === "user")?.text ?? "";

  async function ask(raw: string, opts: { simple?: boolean; voice?: boolean; requestId?: string } = {}) {
    stopSpeaking();
    let q = raw.trim();
    if (!q && opts.simple) q = [...turns].reverse().find((x) => x.role === "user")?.text || "";
    if (!q || busy) return;
    setShowChats(false);
    q = maskCredentials(q, lastAsked()).text;
    setCredWarn([]);
    clearPage();
    const id = Math.random().toString(36).slice(2);
    // "Try again" keeps the id: if the server did finish, its answer comes back instead of a second run
    const requestId = opts.requestId ?? newRequestId();
    anchorRef.current = id + "u";
    scrollPending.current = true;
    setTurns((ts) => [
      ...ts,
      { id: id + "u", role: "user", text: opts.simple ? `${q} · ${t("simpler", lang)}` : q },
      { id, role: "assistant", text: "", pending: "understanding" },
    ]);
    setInput("");
    setBusy(true);
    setAnnouncement(t("stage_understanding", lang));
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      const a = await api.ask({
        question: q,
        sessionId: sid,
        lang: langPinned ? lang : "auto",
        pageUrl,
        simple: opts.simple,
        requestId,
        signal: ctrl.signal,
        onStatus: (stage) => {
          setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: stage } : x)));
          setAnnouncement(stageText(stage, lang));
        },
        onText: (text) => setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, writing: (x.writing ?? "") + text } : x))),
        onSources: (pages) => setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, reading: pages } : x))),
      });
      if (!langPinned && a.lang !== lang) setLang(a.lang);
      const speakIt = voiceOut && (readAloud || !!opts.voice);
      const shown = dedupeSuggestion(a, seenSuggestions.current);
      // The server masks again: if it hid something this browser missed, the customer's own message shows it hidden too.
      const hid = a.question_masked;
      setTurns((ts) =>
        ts.map((x) =>
          x.id === id ? { ...x, pending: undefined, answer: shown, text: a.text, speak: speakIt, fresh: !x.writing, writing: undefined } : hid && x.id === id + "u" ? { ...x, text: hid } : x,
        ),
      );
      setAnnouncement(stripMarkdown(a.text).slice(0, 180));
    } catch (err) {
      if ((err as Error)?.name === "AbortError" || ctrl.signal.aborted) {
        // Remove the cancelled pending bubble cleanly without showing an error.
        setTurns((ts) => ts.filter((x) => x.id !== id));
        return;
      }
      const message = localizedError(err, lang);
      setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: undefined, writing: undefined, error: message, retryQuestion: q, retryOpts: { ...opts, requestId } } : x)));
      setAnnouncement(message);
    } finally {
      if (abortRef.current === ctrl) setBusy(false);
    }
  }

  /** A reply built in the browser (journey steps, journey list): uses valid backend intent "journey". */
  function localAnswer(card: Card, text: string): Answer {
    return {
      status: "answered",
      intent: "journey",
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

  const firstStartTurn = turns.find((x) => x.answer?.actions.some((b) => b.kind !== "channel" && b.role === "start"))?.id;
  const journeyItems = (cfg?.journeys ?? []).map((j) => ({ id: j.id, title: typeof j.title === "string" ? j.title : j.title[lang] ?? j.title.en }));

  async function startJourney(id: string, known: Record<string, string> = {}) {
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
      card.data.known = known;
      setTurns((ts) => [...ts, { id: rid + "u", role: "user", text: card.title }, { id: rid, role: "assistant", text: "", answer: localAnswer(card, card.data.intro || "") }]);
    } catch (e) {
      setTurns((ts) => [...ts, { id: rid, role: "assistant", text: "", error: localizedError(e, lang) }]);
    }
  }

  function journeyResult(a: Answer) {
    setTurns((ts) => [...ts, { id: Math.random().toString(36).slice(2), role: "assistant", text: a.text, answer: a }]);
  }

  async function toggleMic() {
    if (recording) {
      recRef.current?.stop();
      return;
    }
    stopSpeaking();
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
            setTurns((ts) => [...ts, { id: "e" + Date.now(), role: "assistant", text: "", error: localizedError(e, lang) }]);
          }
        };
        recRef.current = rec;
        rec.start();
        setRecording(true);
        setTimeout(() => rec.state === "recording" && rec.stop(), 30000);
        return;
      } catch {
        /* fall through to browser recogniser */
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
      {nudge && !arrived ? (
        <div class="nudge" role="status">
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
        type="button"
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

  function startNewChat() {
    resetView(newSessionId());
    setTimeout(() => inputRef.current?.focus(), 0);
  }

  return (
    <>
    {modalActive ? <div class="scrim" aria-hidden="true" onClick={() => setOpen(false)} /> : null}
    <div
      ref={panelRef}
      data-lang={lang}
      class={`panel ${surface === "white" ? "white" : ""} ${wide ? "wide" : ""} ${mode === "inline" ? "inline" : ""}`}
      role={mode === "inline" ? "region" : "dialog"}
      aria-modal={mode === "inline" ? undefined : modalActive ? "true" : "false"}
      aria-label={t("title", lang)}
      onKeyDown={onKeyDown as any}
    >
      <div class="sr" role="status" aria-live="polite">{announcement}</div>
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
            aria-label={`${LANGS.find((l) => l.id === lang)?.label ?? lang}: ${t("languageLbl", lang)}`}
            aria-haspopup="listbox"
            aria-expanded={langMenu}
            onClick={() => setLangMenu((v) => !v)}
          >
            <IGlobe />
            <span>{LANGS.find((l) => l.id === lang)?.label ?? lang}</span>
            <IChevDown />
          </button>
          {langMenu ? (
            <div class="lang-menu" role="listbox" aria-label={t("languageLbl", lang)}>
              {LANGS.map((l) => (
                <button
                  key={l.id}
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
          <button type="button" class="icon-btn" title={t("chats", lang)} aria-label={t("chats", lang)} aria-pressed={showChats} onClick={() => (setLangMenu(false), setMoreMenu(false), setShowChats((v) => !v))}>
            <IHistory />
          </button>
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
                <button type="button" role="menuitem" class="more-opt" onClick={() => (setMoreMenu(false), startNewChat())}>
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
              <button type="button" class="icon-btn hide-mobile" title={t("expand", lang)} aria-label={t("expand", lang)} aria-pressed={wide} onClick={() => setWide(!wide)}>
                <IExpand />
              </button>
              <button type="button" class="icon-btn" title={t("close", lang)} aria-label={t("close", lang)} onClick={() => setOpen(false)}>
                <IClose />
              </button>
            </>
          ) : null}
        </div>
      </header>

      {cfg && !cfg.generation ? <div class="paused" role="status">{t("searchOnly", lang)}</div> : null}
      {notice && <div class="top-notice" role="note">{notice}</div>}
      {testSession() ? <div class="top-notice" role="note">Test session: questions here are recorded for AU's team. Use made-up details.</div> : null}

      {showChats ? (
        <section class="chats" aria-label={t("chats", lang)}>
          <div class="chats-top">
            <h2>{t("chats", lang)}</h2>
            <button type="button" class="chip" onClick={startNewChat}>
              + {t("newChat", lang)}
            </button>
          </div>
          <p class="chats-note">{chats.length ? t("chatsNote", lang) : t("chatsEmpty", lang)}</p>
          {chats.length ? (
            <ul>
              {chats.map((x) => ({ ...x, asked: x.turns.filter((u) => u.role === "user").length })).map((c) => (
                <li key={c.sid}>
                  <button type="button" class="chat-row" aria-current={c.sid === sid ? "true" : undefined} onClick={() => openChat(c)}>
                    <b>{c.title}</b>
                    <small>
                      {c.sid === sid ? t("chatNow", lang) : new Date(c.at).toLocaleTimeString(lang === "hi" ? "hi-IN" : "en-IN", { hour: "numeric", minute: "2-digit" })}
                      {" · "}
                      {c.asked} {t(c.asked === 1 ? "questions1" : "questionsN", lang)}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          <div class="err-acts">
            <button type="button" class="link-btn" onClick={() => setShowChats(false)}>
              {t("backLbl", lang)}
            </button>
            {chats.length ? (
              <button type="button" class="link-btn ghost" onClick={clearChats}>
                {t("clearChats", lang)}
              </button>
            ) : null}
          </div>
        </section>
      ) : null}

      <div class="log" ref={logRef} hidden={showChats} style={showChats ? { display: "none" } : undefined}>
        {turns.length === 0 ? (
          <div class="welcome">
            <div class="disclosure">{disclosure}</div>
            <h2>{t("welcomeTitle", lang)}</h2>
            <p>{t("welcomeSub", lang)}</p>
            <div class="intents">
              {journeyItems.length ? (
                <button type="button" class="intent" onClick={() => startJourney("goals")}>
                  <span class="intent-ic" aria-hidden="true">
                    <ISearch />
                  </span>
                  <span>{t("intentFind", lang)}</span>
                </button>
              ) : null}
              <button type="button" class="intent" onClick={() => ask(t("intentRatesAsk", lang))}>
                <span class="intent-ic" aria-hidden="true">
                  <IPercent />
                </span>
                <span>{t("intentRates", lang)}</span>
              </button>
              <button type="button" class="intent" onClick={() => ask(t("intentHelpAsk", lang))}>
                <span class="intent-ic" aria-hidden="true">
                  <IShield />
                </span>
                <span>{t("intentHelp", lang)}</span>
              </button>
            </div>
            <h3 class="section-h">{t("tryAsking", lang)}</h3>
            <div class="prompts">
              {prompts.slice(0, 3).map((p) => (
                <button key={p} type="button" class="chip prompt" onClick={() => ask(p)}>
                  {p}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {turns.map((tr) =>
          tr.role === "user" ? (
            <Fragment key={tr.id}>
              <div class="msg-row user-row" data-turn={tr.id}>
                <div class="msg user">{tr.text}</div>
                <span class="avatar user-av" aria-hidden="true">
                  <IUser />
                </span>
              </div>
              <HiddenNote text={tr.text} lang={lang} />
            </Fragment>
          ) : tr.pending && tr.writing?.trim() ? (
            <Writing key={tr.id} text={tr.writing} label={stageText("checking", lang)} />
          ) : tr.pending ? (
            <div key={tr.id} class="msg bot status" role="status">
              <div class="status-line">
                <span class="spinner" aria-hidden="true"></span>
                {stageText(tr.pending, lang)}
              </div>
              {tr.reading?.length ? (
                <div class="reading">
                  <small>{t("readingPages", lang)}</small>
                  <ul>
                    {tr.reading.map((p) => (
                      <li key={p.url}>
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
            <div key={tr.id} class="msg bot err-turn" role="alert">
              <span class="au-mark sm" aria-hidden="true">AU</span>
              <div class="bot-body">
                <div class="notice">{tr.error}</div>
                <div class="err-acts">
                  {tr.retryQuestion ? (
                    <button
                      type="button"
                      class="chip"
                      onClick={() => {
                        const q = tr.retryQuestion!;
                        const opts = tr.retryOpts;
                        setTurns((ts) => ts.filter((x) => x.id !== tr.id));
                        ask(q, opts);
                      }}
                    >
                      {t("retry", lang)}
                    </button>
                  ) : null}
                  <a class="link-btn" href={human.url} target="_blank" rel="noopener noreferrer">
                    {t("human", lang)}
                  </a>
                </div>
              </div>
            </div>
          ) : tr.answer ? (
            <Message
              key={tr.answer.interaction_id || tr.id}
              answer={tr.answer}
              lang={lang}
              api={api}
              sessionId={sid}
              onAsk={ask}
              pageUrl={pageUrl}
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
        {credWarn.length ? (
          <div class="warn-inline" role="alert">
            {t("credWarn", lang).replace("{what}", hiddenNames(credWarn, lang))}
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
              setCredWarn(hiddenKinds(maskCredentials(v, lastAsked()).text));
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
          {busy ? (
            <button type="button" class="send stop-btn" aria-label={t("stopGen", lang)} title={t("stopGen", lang)} onClick={stopRequest}>
              <IClose />
            </button>
          ) : (
            <button class="send" disabled={!input.trim()} aria-label={t("send", lang)}>
              <ISend />
            </button>
          )}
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
    </div>
    </>
  );
}
