import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, newSessionId, SaarthiApi } from "../api";
import { maskCredentials } from "../firewall";
import { highlightQuote, pendingHighlightId } from "../highlight";
import { LANGS, t } from "../i18n";
import { archiveChat, clearChats, deleteChat, loadChats, type StoredChat } from "../storage";
import type { Answer, Card, Citation, Lang, Turn, WidgetConfig } from "../types";
import { Message } from "./Message";
import { IChat, IChevDown, IClose, IExpand, IGlobe, IHistory, IMic, INew, IPeople, ISearch, ISend, IShield, ISpeaker, ITrash, IUser } from "./icons";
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
  const [cfg, setCfg] = useState<WidgetConfig | null>(null);
  const [sid, setSid] = useState(sessionId);
  const [chatId, setChatId] = useState(sessionId);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [history, setHistory] = useState<StoredChat[]>([]);
  const [showHistory, setShowHistory] = useState(false);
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
  const wasOpen = useRef(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    loadChats().then(setHistory).catch(() => undefined);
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
          const tryMark = () => cited && !highlightQuote(cited.text) && ++tries < 15 && setTimeout(tryMark, 300);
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
    return () => bus.removeEventListener("open", onOpen);
  });

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
    if (turns.some((tr) => !tr.pending)) {
      archiveChat({ id: chatId, lang, turns }).then(setHistory).catch(() => undefined);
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

  // Escape closes; focus stays inside the dialog while it is open (mobile sheet / side panel).
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && mode === "panel") {
      if (langMenu) setLangMenu(false);
      else if (showHistory) setShowHistory(false);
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

  async function ask(raw: string, opts: { simple?: boolean; voice?: boolean } = {}) {
    stopSpeaking();
    let q = raw.trim();
    if (!q && opts.simple) q = [...turns].reverse().find((x) => x.role === "user")?.text || "";
    if (!q || busy) return;
    const fw = maskCredentials(q);
    setCredWarn(fw.found.length > 0);
    q = fw.text;
    const id = Math.random().toString(36).slice(2);
    setTurns((ts) => [...ts, { id: id + "u", role: "user", text: opts.simple ? `${q} · ${t("simpler", lang)}` : q }, { id, role: "assistant", text: "", pending: "understanding" }]);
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
      });
      if (!langPinned && a.lang !== lang) setLang(a.lang);
      const speakIt = voiceOut && (readAloud || !!opts.voice);
      setTurns((ts) => ts.map((x) => (x.id === id ? { ...x, pending: undefined, answer: a, text: a.text, speak: speakIt } : x)));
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
  const prompts = cfg?.prompts?.length && lang === "en" ? cfg.prompts : DEFAULT_PROMPTS[lang];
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
      <button
        class={`launcher ${launcherLabel ? "labeled" : ""}`}
        ref={launcherRef}
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
        aria-label={launcherLabel || t("open", lang)}
        title={launcherLabel || t("open", lang)}
      >
        <IChat />
        {launcherLabel ? <span>{launcherLabel}</span> : <span class="sr">{t("open", lang)}</span>}
      </button>
    );
  }

  async function startNewChat() {
    abortRef.current?.abort();
    stopSpeaking();
    setBusy(false);
    if (turns.length > 0) {
      await archiveChat({ id: chatId, lang, turns }).then(setHistory).catch(() => undefined);
    }
    const nextId = newSessionId();
    setTurns([]);
    setCredWarn(false);
    setPreview(null);
    setShowHistory(false);
    setChatId(nextId);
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
      <header class="top">
        <span class="au-mark" aria-hidden="true">AU</span>
        <div class="brand">
          <b>{t("title", lang)}</b>
          <span>{t("subtitle", lang)}</span>
        </div>
        <span class="head-sep" aria-hidden="true" />
        <div class="lang-dd">
          <button
            type="button"
            class="lang-btn"
            aria-label="Language"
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
          {voiceOut ? (
            <button
              class="icon-btn"
              title={readAloud ? t("readAloudOn", lang) : t("readAloudOff", lang)}
              aria-label={t("readAloudOff", lang)}
              aria-pressed={readAloud}
              onClick={() => (readAloud && stopSpeaking(), setReadAloud(!readAloud))}
            >
              <ISpeaker />
            </button>
          ) : null}
          <button class="icon-btn" title={t("history", lang)} aria-label={t("history", lang)} aria-pressed={showHistory} onClick={() => setShowHistory((v) => !v)}>
            <IHistory />
          </button>
          <button class="icon-btn" title={t("newChat", lang)} aria-label={t("newChat", lang)} onClick={startNewChat}>
            <INew />
          </button>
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
            <h2>Namaste 🙏</h2>
            <p>{t("subtitle", lang)}</p>
            <div class="prompts">
              {prompts.map((p) => (
                <button class="chip prompt" onClick={() => ask(p)}>
                  {p}
                </button>
              ))}
            </div>
            {journeyItems.length ? (
              <>
                <h3 class="section-h">{t("journeysTitle", lang)}</h3>
                <div class="prompts">
                  {journeyItems.slice(0, 4).map((j) => (
                    <button class="chip prompt journey" onClick={() => startJourney(j.id)}>
                      <span class="tag">{t("guided", lang)}</span> {j.title}
                    </button>
                  ))}
                  {journeyItems.length > 4 ? (
                    <button class="chip prompt journey" onClick={() => startJourney("goals")}>
                      {t("showAll", lang)} ({journeyItems.length})
                    </button>
                  ) : null}
                </div>
              </>
            ) : null}
          </div>
        ) : null}
        {turns.map((tr) =>
          tr.role === "user" ? (
            <div class="msg-row user-row">
              <div class="msg user">{tr.text}</div>
              <span class="avatar user-av" aria-hidden="true">
                <IUser />
              </span>
            </div>
          ) : tr.pending ? (
            <div class="msg bot status" role="status">
              <span class="spinner" aria-hidden="true"></span>
              {t(`stage_${tr.pending}` as any, lang) || "…"}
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
              humanUrl={human.url}
              pageUrl={pageUrl}
              readerBase={readerBase}
              voiceOut={voiceOut}
              autoSpeak={tr.speak}
              onJourney={startJourney}
              onJourneyResult={journeyResult}
            />
          ) : null,
        )}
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
          <button class="send" disabled={busy || !input.trim()} aria-label={t("send", lang)}>
            <ISend />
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

      {showHistory ? (
        <div class="drawer" onClick={(e) => e.target === e.currentTarget && setShowHistory(false)}>
          <div class="sheet" role="dialog" aria-label={t("history", lang)}>
            <div class="head" style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <b style={{ flex: 1 }}>{t("history", lang)}</b>
              {history.length ? (
                <button
                  type="button"
                  class="link-btn"
                  onClick={() => clearChats().then(() => setHistory([]))}
                >
                  {t("clearAll", lang)}
                </button>
              ) : null}
              <button class="icon-btn" style={{ color: "var(--sa-primary)", minHeight: "36px" }} aria-label={t("close", lang)} onClick={() => setShowHistory(false)}>
                <IClose />
              </button>
            </div>
            <div class="hist-note">
              <IShield />
              <span>{t("encryptedNote", lang)}</span>
            </div>
            {history.length === 0 ? (
              <p style={{ color: "var(--sa-muted)", fontSize: "13px" }}>{t("noSaved", lang)}</p>
            ) : (
              <div class="hist-list">
                {history.map((item) => (
                  <div class={`hist-item${item.id === chatId ? " active" : ""}`}>
                    <button
                      type="button"
                      class="hist-open"
                      onClick={() => {
                        setChatId(item.id);
                        setLang(item.lang);
                        setTurns(item.turns);
                        setShowHistory(false);
                      }}
                    >
                      <b>{item.title}</b>
                      <small>
                        {new Date(item.updatedAt).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} · {item.turns.length} {t("msgsCount", lang)}
                      </small>
                    </button>
                    <button
                      type="button"
                      class="hist-del"
                      title={t("deleteChat", lang)}
                      aria-label={t("deleteChat", lang)}
                      onClick={() => deleteChat(item.id).then(setHistory)}
                    >
                      <ITrash />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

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
