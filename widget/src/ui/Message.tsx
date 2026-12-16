import { useEffect, useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { highlightQuote, isSamePage } from "../highlight";
import { t } from "../i18n";
import type { ActionButton, Answer, Citation, Lang } from "../types";
import { Channels, Comparison, Eligibility, FdCalculator, Journey, JourneyList, ListCard, Products, RdCalculator } from "./Cards";
import { Pages } from "./Pages";
import { IDown, IExternal, IPin, ISpeaker, IUp } from "./icons";
import { speak, stopSpeaking, ttsSupported } from "../voice";

interface Props {
  answer: Answer;
  lang: Lang;
  api: SaarthiApi;
  sessionId: string;
  onAsk: (q: string, opts?: { simple?: boolean }) => void;
  onPreview: (c: Citation) => void;
  humanUrl: string;
  pageUrl: string;
  readerBase?: string;
  voiceOut?: boolean;
  autoSpeak?: boolean;
  /** Start a guided journey ("goals" = show the list of journeys). */
  onJourney?: (id: string) => void;
  /** A finished journey's result, shown as a new reply. */
  onJourneyResult?: (a: Answer) => void;
}

/** Turn "text [1] more [2]" into text with citation buttons. Plain text only: never HTML from the model. */
function renderText(text: string, onCite: (n: number) => void, active: number | null) {
  const paras = text.split(/\n{2,}/);
  return paras.map((p) => {
    const parts = p.split(/(\[\d+\])/g);
    return (
      <p>
        {parts.map((part) => {
          const m = /^\[(\d+)\]$/.exec(part);
          if (m) {
            const n = Number(m[1]);
            return (
              <button class="cite" aria-expanded={active === n} aria-label={`Source ${n}`} onClick={() => onCite(n)}>
                {n}
              </button>
            );
          }
          return renderInline(part);
        })}
      </p>
    );
  });
}

function renderInline(s: string) {
  // Minimal **bold** support; everything else stays literal text.
  return s.split(/(\*\*[^*]+\*\*)/g).map((x) => (x.startsWith("**") && x.endsWith("**") ? <b>{x.slice(2, -2)}</b> : x));
}

/** What "Read aloud" says: the answer, plus the official channels on a secure-channel reply. */
export function spokenAnswer(a: Answer): string {
  const channels = a.cards.find((c) => c.type === "channels")?.data?.items as { label: string; hint?: string }[] | undefined;
  const extra = channels?.length ? " " + channels.map((c) => (c.hint ? `${c.label}: ${c.hint}.` : `${c.label}.`)).join(" ") : "";
  return (a.simple || a.text) + extra;
}

export function Message({
  answer: a,
  lang,
  api,
  sessionId,
  onAsk,
  onPreview,
  humanUrl,
  pageUrl,
  readerBase,
  voiceOut = true,
  autoSpeak = false,
  onJourney = () => undefined,
  onJourneyResult = () => undefined,
}: Props) {
  const [active, setActive] = useState<number | null>(null);
  const [rated, setRated] = useState<1 | -1 | 0>(0);
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [speaking, setSpeaking] = useState(false);
  useEffect(() => {
    if (!autoSpeak || !voiceOut || !ttsSupported()) return;
    if (a.status !== "answered" && a.status !== "redirected" && a.status !== "refused" && a.status !== "not_found") return;
    setSpeaking(true);
    speak(spokenAnswer(a), lang, () => setSpeaking(false));
  }, []);

  const cite = (n: number) => {
    setActive(n);
    const c = a.citations.find((x) => x.n === n);
    if (!c) return;
    api.event("citation_open", a.interaction_id, sessionId);
    if (isSamePage(c.url, pageUrl) && highlightQuote(c.quote)) return; // highlight in place on AU's own page
    onPreview(c);
  };

  const showOnPage = (c: Citation) => {
    api.event("highlight", a.interaction_id, sessionId);
    if (isSamePage(c.url, pageUrl) && highlightQuote(c.quote)) return;
    const target = readerBase && c.kind !== "pdf" ? `${readerBase}?page=${encodeURIComponent(c.url)}#saarthi=${encodeURIComponent(c.sentence_id)}` : c.highlight_url;
    window.open(target, "_blank", "noopener,noreferrer");
  };

  const clickAction = (b: ActionButton) => api.event("click", a.interaction_id, sessionId, b.id);
  const notNow = (b: ActionButton) => {
    setDismissed(new Set([...dismissed, b.id]));
    api.event("not_now", a.interaction_id, sessionId, b.id);
  };

  const conversion = a.actions.filter((b) => b.kind !== "channel" && !dismissed.has(b.id));
  const offers = (a.journeys ?? []).filter((o) => !dismissed.has(`journey:${o.id}`));
  const answered = a.status === "answered";
  const L = lang;

  return (
    <div class="msg bot">
      <span class="au-mark sm" aria-hidden="true">AU</span>
      <div class="bot-body">
        {answered && a.verified ? (
          <div class="ai-label">
            <span class="dot" aria-hidden="true"></span>
            {t("aiLabel", L)}
          </div>
        ) : null}
      {a.notices.map((n) => (
        <div class="notice" role="note">
          {n}
        </div>
      ))}
      {a.status === "search_only" ? <div class="notice">{t("searchOnly", L)}</div> : null}
      <div class="answer">{renderText(a.text, cite, active)}</div>
      {a.simple ? <div class="simple">{a.simple}</div> : null}

      {a.conflicts.length ? (
        <div class="card">
          <h4>{t("conflict", L)}</h4>
          <ul class="check">
            {a.conflicts.flatMap((c) =>
              c.values.map((v) => (
                <li>
                  <b>{v.value}</b> —{" "}
                  <a href={v.url} target="_blank" rel="noopener noreferrer">
                    {new URL(v.url).pathname}
                  </a>
                </li>
              )),
            )}
          </ul>
        </div>
      ) : null}

      {a.cards.map((c) => {
        if (c.type === "fd_calculator") return <FdCalculator card={c} lang={L} onCite={cite} />;
        if (c.type === "comparison") return <Comparison card={c} onCite={cite} />;
        if (c.type === "checklist" || c.type === "steps") return <ListCard card={c} onCite={cite} />;
        if (c.type === "channels") return <Channels card={c} onAction={clickAction} />;
        if (c.type === "eligibility") return <Eligibility card={c} lang={L} api={api} sessionId={sessionId} />;
        if (c.type === "rd_calculator") return <RdCalculator card={c} lang={L} onCite={cite} />;
        if (c.type === "products") return <Products card={c} lang={L} onCite={cite} onAction={clickAction} />;
        if (c.type === "journey") return <Journey card={c} lang={L} api={api} sessionId={sessionId} onResult={onJourneyResult} />;
        if (c.type === "journeys") return <JourneyList card={c} onStart={onJourney} />;
        return null;
      })}

      {a.citations.length ? (
        <section class="sources" aria-label={t("sources", L)}>
          <h3>{t("sources", L)}</h3>
          <div class="source-track">
            {a.citations.map((c) => (
              <div class={`source ${active === c.n ? "active" : ""}`} id={`src-${a.interaction_id}-${c.n}`}>
                <div class="head">
                  <span class="n">[{c.n}]</span>
                  <span class="ttl">{c.title}</span>
                  {c.kind === "pdf" ? (
                    <span class="badge">
                      {t("pdfDoc", L)}
                      {c.pdf_page ? ` · ${t("pdfPage", L)} ${c.pdf_page}` : ""}
                    </span>
                  ) : c.kind === "blog" ? (
                    <span class="badge">
                      {t("blogPost", L)}
                      {c.published ? ` · ${new Date(c.published).toLocaleDateString("en-IN", { month: "short", year: "numeric" })}` : ""}
                    </span>
                  ) : null}
                </div>
                {c.section ? <div class="sec">{c.section}</div> : null}
                <q>{c.quote}</q>
                <div class="row">
                  <button class="link-btn" onClick={() => showOnPage(c)}>
                    <IPin /> {c.kind === "pdf" ? t("showInPdf", L) : t("showOnPage", L)}
                  </button>
                  <button class="link-btn" onClick={() => onPreview(c)}>
                    {t("preview", L)}
                  </button>
                  {c.last_crawled ? (
                    <span class="meta">
                      {t("updated", L)} {new Date(c.last_crawled).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
                    </span>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {a.pages && a.pages.length > (answered ? 1 : 0) ? (
        <Pages
          pages={a.pages}
          interactionId={a.interaction_id}
          lang={L}
          api={api}
          pageUrl={pageUrl}
          readerBase={readerBase}
          expanded={!answered || !a.citations.length}
          canCorrect={answered || a.status === "not_found"}
        />
      ) : a.search_results.length ? (
        <section class="results" aria-label={t("closest", L)}>
          <h3 class="section-h">{t("closest", L)}</h3>
          {a.search_results.map((r) => (
            <a class="result" href={r.highlight_url || r.url} target="_blank" rel="noopener noreferrer">
              <b>{r.title}</b>
              <p>{r.snippet}</p>
            </a>
          ))}
        </section>
      ) : null}

      {conversion.length ? (
        <div class="actions">
          {conversion.map((b, i) => (
            <div>
              <a class={`btn ${i === 0 && b.kind === "primary" ? "primary" : ""}`} href={b.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(b)}>
                {b.label} <IExternal />
              </a>
            </div>
          ))}
          {conversion.some((b) => b.role === "start") ? <p class="fine">{t("opensAu", L)}</p> : null}
          <div class="btn-row">
            {offers.length ? null : (
              <button class="btn" onClick={() => onAsk(t("explore", L))}>
                {t("explore", L)}
              </button>
            )}
            <button class="btn" onClick={() => (conversion.forEach(notNow), offers.forEach((o) => notNow({ id: `journey:${o.id}`, label: o.title, url: "", kind: "secondary" })))}>
              {t("notNow", L)}
            </button>
          </div>
        </div>
      ) : null}

      {offers.length ? (
        <div class="followups journey-offers">
          {offers.map((o) => (
            <button class="chip journey" onClick={() => onJourney(o.id)}>
              <span class="tag">{t("guided", L)}</span> {o.title}
            </button>
          ))}
        </div>
      ) : null}

      {a.actions
        .filter((b) => b.kind === "channel" && !a.cards.some((c) => c.type === "channels"))
        .map((b) => (
          <div class="actions">
            <a class="btn channel" href={b.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(b)}>
              {b.label}
            </a>
          </div>
        ))}

      {a.suggestion && !(a.suggestion.action && dismissed.has(a.suggestion.action.id)) ? (
        <aside class="suggest" aria-label={t("suggestion", L)}>
          <span class="tag">{t("suggestion", L)}</span>
          <div>{a.suggestion.text}</div>
          {a.suggestion.action ? (
            <div class="btn-row" style={{ marginTop: "8px" }}>
              <a class="btn" href={a.suggestion.action.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(a.suggestion!.action!)}>
                {a.suggestion.action.label}
              </a>
              <button class="btn" onClick={() => notNow(a.suggestion!.action!)}>
                {t("notNow", L)}
              </button>
            </div>
          ) : null}
        </aside>
      ) : null}

      {a.followups.length ? (
        <div>
          <h3 class="section-h">{t("related", L)}</h3>
          <div class="followups">
            {a.followups.map((f) => (
              <button class="chip" onClick={() => onAsk(f)}>
                {f}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {voiceOut && ttsSupported() && !answered && a.status === "redirected" ? (
        <div class="feedback">
          <SpeakButton a={a} L={L} speaking={speaking} setSpeaking={setSpeaking} />
        </div>
      ) : null}

      {answered && (a.intent === "information" || a.intent === "journey") ? (
        <div class="feedback">
          {!a.simple && a.intent === "information" ? (
            <button class="chip" onClick={() => onAsk("", { simple: true })}>
              {t("simpler", L)}
            </button>
          ) : null}
          {voiceOut && ttsSupported() ? <SpeakButton a={a} L={L} speaking={speaking} setSpeaking={setSpeaking} /> : null}
          <button class="icon-btn" aria-pressed={rated === 1} aria-label={t("helpful", L)} onClick={() => (setRated(1), api.feedback(a.interaction_id, 1))}>
            <IUp />
          </button>
          <button class="icon-btn" aria-pressed={rated === -1} aria-label={t("notHelpful", L)} onClick={() => (setRated(-1), api.feedback(a.interaction_id, -1))}>
            <IDown />
          </button>
          {rated ? <small role="status">{t("thanks", L)}</small> : null}
          <a class="link-btn" style={{ marginLeft: "auto" }} href={humanUrl} target="_blank" rel="noopener noreferrer">
            {t("human", L)}
          </a>
        </div>
      ) : null}
      </div>
    </div>
  );
}

function SpeakButton({ a, L, speaking, setSpeaking }: { a: Answer; L: Lang; speaking: boolean; setSpeaking: (v: boolean) => void }) {
  return (
    <button
      class="icon-btn"
      aria-pressed={speaking}
      aria-label={speaking ? t("stop", L) : t("listen", L)}
      title={speaking ? t("stop", L) : t("listen", L)}
      onClick={() => {
        if (speaking) {
          stopSpeaking();
          setSpeaking(false);
        } else {
          setSpeaking(true);
          speak(spokenAnswer(a), L, () => setSpeaking(false));
        }
      }}
    >
      <ISpeaker />
    </button>
  );
}
