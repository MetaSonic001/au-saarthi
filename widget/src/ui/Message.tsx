import { useEffect, useRef, useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { highlightQuote, isSamePage } from "../highlight";
import { t } from "../i18n";
import type { ActionButton, Answer, Citation, Lang } from "../types";
import { Calculation, Channels, Comparison, Conditions, Eligibility, FdCalculator, Journey, JourneyList, ListCard, Products, RateHighlight, RdCalculator, SourceTable } from "./Cards";
import { Pages } from "./Pages";
import { capCites, citationsByPage, claims, offerPlan, readableQuote, revealSteps, sourcePages, textBlocks } from "./logic";
import { ICalc, IDoc, IDown, IExternal, IPin, ISpeaker, IUp } from "./icons";
import { speak, stopSpeaking, ttsSupported } from "../voice";

interface Props {
  answer: Answer;
  lang: Lang;
  api: SaarthiApi;
  sessionId: string;
  onAsk: (q: string, opts?: { simple?: boolean }) => void;
  onPreview: (c: Citation) => void;
  humanUrl?: string;
  pageUrl: string;
  readerBase?: string;
  voiceOut?: boolean;
  autoSpeak?: boolean;
  /** Start a guided journey ("goals" = show the list of journeys). */
  onJourney?: (id: string) => void;
  /** A finished journey's result, shown as a new reply. */
  onJourneyResult?: (a: Answer) => void;
  /** A one-off note for this reply only (e.g. a masked OTP). */
  note?: string;
  /** "Opens on AU's official site" is said once per chat, under the first start button. */
  opensNote?: boolean;
  /** Reveal the (already verified) text sentence by sentence; cards and buttons follow once it is all shown. */
  reveal?: boolean;
}

/** Answer text as paragraphs and bullet lists, with "[1]" turned into citation buttons. Never HTML from the model. */
function renderText(
  text: string,
  _onCite: (n: number) => void,
  active: number | null,
  tip: (n: number) => string = (n) => `Source ${n}`,
  onMore: (ns: number[], n?: number) => void = () => undefined,
  moreOpen: number[] | null = null,
  moreLabel: (n: number) => string = (n) => `${n} more sources`,
) {
  // Sources never interrupt a sentence: each sentence reads as plain text and its references sit after its closing
  // punctuation, one raised number per source ("+N" only past three, which is rare).
  const block = (s: string) =>
    claims(s).map(({ text: body, cites: ns }) => {
      const { shown, more } = capCites(ns, 3);
      const open = !!moreOpen && moreOpen.join() === ns.join();
      return (
        <>
          {renderInline(body.replace(/\s+([.,;:!?।])/g, "$1"))}
          {shown.length ? (
            <span class="cites">
              {shown.map((n) => (
                <button class="cite" aria-pressed={active === n} aria-expanded={open} aria-label={tip(n)} title={tip(n)} onClick={() => onMore(ns, n)}>
                  {n}
                </button>
              ))}
              {more ? (
                <button class="cite more" aria-expanded={open} aria-label={moreLabel(more)} title={moreLabel(more)} onClick={() => onMore(ns)}>
                  +{more}
                </button>
              ) : null}
            </span>
          ) : null}{" "}
        </>
      );
    });
  return textBlocks(text).map((b) =>
    b.kind === "p" ? (
      <p>{block(b.text)}</p>
    ) : (
      <ul class="ans-list">
        {b.items.map((i) => (
          <li>{block(i)}</li>
        ))}
      </ul>
    ),
  );
}

function renderInline(s: string) {
  // **bold** for key figures; everything else stays literal text.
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
  pageUrl,
  readerBase,
  voiceOut = true,
  autoSpeak = false,
  onJourney = () => undefined,
  onJourneyResult = () => undefined,
  note,
  opensNote = true,
  reveal = false,
}: Props) {
  const steps = revealSteps(a.text);
  const [shownUpTo, setShownUpTo] = useState(reveal ? 0 : steps.length - 1);
  useEffect(() => {
    if (shownUpTo >= steps.length - 1) return;
    const id = setTimeout(() => setShownUpTo((i) => i + 1), 140);
    return () => clearTimeout(id);
  }, [shownUpTo]);
  const revealing = shownUpTo < steps.length - 1;
  const [active, setActive] = useState<number | null>(null);
  // "+N" on a sentence: the sources behind that sentence only.
  const [claimSrc, setClaimSrc] = useState<number[] | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [rated, setRated] = useState<1 | -1 | 0>(0);
  const [speaking, setSpeaking] = useState(false);
  const [calcOpen, setCalcOpen] = useState(false);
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
    // The point of a citation: see the line on AU's page. Same page → highlight it here; another page → open that
    // page (new tab, so this chat stays) with the line highlighted. PDFs open at the cited page.
    showOnPage(c);
  };
  const tip = (n: number) => {
    const c = a.citations.find((x) => x.n === n);
    return c ? t("citeTip", L).replace("{n}", String(n)).replace("{title}", c.title) : `Source ${n}`;
  };

  // A reference opens the evidence for its sentence (excerpt, page, date) inside the chat; a source on this very page
  // is also highlighted at once. Leaving for another page is always the customer's explicit choice.
  // Closing the evidence must not move what the customer is reading. The element after the panel is the anchor:
  // if the view is below the panel, the chat scrolls back by however far that element moved (the browser's own
  // scroll anchoring may already have done it, then the correction is zero).
  function closeEvidence() {
    const panel = panelRef.current;
    const log = panel?.closest(".log") as HTMLElement | null;
    const next = panel?.nextElementSibling as HTMLElement | null;
    if (panel && log && next && panel.getBoundingClientRect().top < log.getBoundingClientRect().top) {
      const before = next.getBoundingClientRect().top;
      requestAnimationFrame(() => {
        // Instant, not the log's smooth scrolling: the content must not visibly slide.
        log.scrollTo({ top: log.scrollTop + next.getBoundingClientRect().top - before, behavior: "instant" });
      });
    }
    setClaimSrc(null);
  }

  function openEvidence(ns: number[], n?: number) {
    const same = !!claimSrc && claimSrc.join() === ns.join();
    if (same && (n === undefined || n === active)) {
      closeEvidence();
      return;
    }
    setClaimSrc(ns);
    const c = a.citations.find((x) => x.n === (n ?? ns[0]));
    if (!c) return;
    setActive(c.n);
    api.event("citation_open", a.interaction_id, sessionId);
    if (isSamePage(c.url, pageUrl)) highlightQuote(c.quote);
  }

  function showOnPage(c: Citation) {
    api.event("highlight", a.interaction_id, sessionId);
    if (isSamePage(c.url, pageUrl) && highlightQuote(c.quote)) return;
    const target = readerBase && c.kind !== "pdf" ? `${readerBase}?page=${encodeURIComponent(c.url)}#saarthi=${encodeURIComponent(c.sentence_id)}` : c.highlight_url;
    window.open(target, "_blank", "noopener,noreferrer");
  }

  const clickAction = (b: ActionButton) => api.event("click", a.interaction_id, sessionId, b.id);
  const plan = offerPlan(a);
  const answered = a.status === "answered";
  const L = lang;
  const src = sourcePages(a.citations, a.pages ?? []);
  // Answered with sources: one collapsed "Sources (N)" row. No answer: the page list is the result, shown open.
  const sourcesBox = answered && (a.citations.length > 0 || src.extra.length > 0);
  // In an answer the calculator opens from its own button next to the main one; a guided journey shows it as its result.
  const calc = a.intent === "journey" ? undefined : a.cards.find((c) => c.type === "fd_calculator" || c.type === "rd_calculator");
  const groups = citationsByPage(a.citations);
  const renderCalc = (c: NonNullable<typeof calc>) =>
    c.type === "fd_calculator" ? <FdCalculator card={c} lang={L} onCite={cite} /> : <RdCalculator card={c} lang={L} onCite={cite} />;

  return (
    <div class="msg bot">
      <span class="au-mark sm" aria-hidden="true">AU</span>
      <div class="bot-body">
      {note ? (
        <div class="notice" role="note">
          {note}
        </div>
      ) : null}
      {a.notices.map((n) => (
        <div class="notice" role="note">
          {n}
        </div>
      ))}
      {a.status === "search_only" ? <div class="notice">{t("searchOnly", L)}</div> : null}
      <div class="answer" aria-busy={revealing}>
        {renderText(
          a.text.slice(0, steps[shownUpTo]),
          cite,
          active,
          tip,
          (ns, n) => openEvidence(ns, n),
          claimSrc,
          (n) => t("moreSources", L).replace("{n}", String(n)),
        )}
      </div>
      {claimSrc ? (
        <div class="claim-src" role="region" aria-label={t("claimSources", L)} ref={panelRef}>
          <div class="claim-head">
            <span>{t("claimSources", L)}</span>
            <button class="nudge-x" aria-label={t("close", L)} onClick={closeEvidence}>
              ×
            </button>
          </div>
          {claimSrc
            .map((n) => a.citations.find((c) => c.n === n))
            .filter((c): c is Citation => !!c)
            .map((c) => (
              <button class={`src-q ${active === c.n ? "active" : ""}`} onClick={() => (setActive(c.n), showOnPage(c))}>
                <span class="n">{c.n}</span>
                <span class="q">
                  <span class="qt">{readableQuote(c.quote)}</span>
                  <span class="claim-ttl">
                    {c.title}
                    {c.effective ? ` · ${t("wefShort", L)} ${c.effective}` : ""}
                  </span>
                  <span class="claim-go">
                    {c.kind === "pdf" ? t("showInPdf", L) : t("openOnAu", L)} <IExternal />
                  </span>
                </span>
              </button>
            ))}
        </div>
      ) : null}
      {revealing ? null : (
      <>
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
        if (c === calc || c.data?.collapsed) return null;
        if (c.type === "fd_calculator") return <FdCalculator card={c} lang={L} onCite={cite} />;
        if (c.type === "comparison") return <Comparison card={c} onCite={cite} lang={L} />;
        if (c.type === "table") return <SourceTable card={c} onCite={cite} lang={L} />;
        if (c.type === "calculation") return <Calculation card={c} onCite={cite} lang={L} />;
        if (c.type === "conditions") return <Conditions card={c} onCite={cite} lang={L} />;
        if (c.type === "rate_highlight") return <RateHighlight card={c} onCite={cite} lang={L} />;
        if (c.type === "checklist" || c.type === "steps") return <ListCard card={c} onCite={cite} />;
        if (c.type === "channels") return <Channels card={c} onAction={clickAction} />;
        if (c.type === "eligibility") return <Eligibility card={c} lang={L} api={api} sessionId={sessionId} />;
        if (c.type === "rd_calculator") return <RdCalculator card={c} lang={L} onCite={cite} />;
        if (c.type === "products") return <Products card={c} lang={L} onCite={cite} onAction={clickAction} />;
        if (c.type === "journey") return <Journey card={c} lang={L} api={api} sessionId={sessionId} onResult={onJourneyResult} />;
        if (c.type === "journeys") return <JourneyList card={c} onStart={onJourney} />;
        if (c.type === "chooser")
          return (
            <div class="chooser" role="group" aria-label={a.text}>
              {(c.data?.options ?? []).map((o: { label: string; ask: string }) => (
                <button class="chip prompt" onClick={() => onAsk(o.ask)}>
                  {o.label}
                </button>
              ))}
            </div>
          );
        return null;
      })}

      {!sourcesBox && !answered && a.pages?.length ? (
        <Pages
          pages={a.pages}
          interactionId={a.interaction_id}
          lang={L}
          api={api}
          pageUrl={pageUrl}
          readerBase={readerBase}
          expanded
          canCorrect={a.status === "not_found"}
        />
      ) : !sourcesBox && a.search_results.length ? (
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

      {answered && groups.length ? (
        <SourceCard group={groups[0]} lang={L} onShow={(c) => (setActive(c.n), showOnPage(c))} />
      ) : null}

      {plan.primary || calc ? (
        <div class="actions">
          <div class="cta-row">
            {plan.primary ? (
              <a class={`btn ${plan.primary.kind === "primary" ? "primary" : ""}`} href={plan.primary.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(plan.primary!)}>
                {plan.primary.label} <IExternal />
              </a>
            ) : null}
            {calc ? (
              <button class="btn calc-btn" aria-expanded={calcOpen} onClick={() => (setCalcOpen(!calcOpen), !calcOpen && api.event("click", a.interaction_id, sessionId, calc.type))}>
                <ICalc /> {t(calc.type === "fd_calculator" ? "fdCalc" : "rdCalc", L)}
              </button>
            ) : null}
          </div>
          {plan.primary?.role === "start" && opensNote ? <p class="fine">{t("opensAu", L)}</p> : null}
          {calc && calcOpen ? renderCalc(calc) : null}
        </div>
      ) : null}

      {/* Folded detail ("Good to know") comes after the one next step, so the answer and its button fit in view. */}
      {a.cards.filter((c) => c.data?.collapsed && (c.type === "checklist" || c.type === "steps")).map((c) => <ListCard card={c} onCite={cite} />)}

      {plan.journey ? (
        <div class="followups journey-offers">
          <button class="chip journey" onClick={() => onJourney(plan.journey!.id)}>
            <span class="tag">{t("guided", L)}</span> {plan.journey.title}
          </button>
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

      {plan.suggestion ? (
        <aside class="suggest" aria-label={t("suggestion", L)}>
          <span class="tag">{t("suggestion", L)}</span>
          <div>{plan.suggestion.text}</div>
          {plan.suggestion.action ? (
            <div class="btn-row" style={{ marginTop: "8px" }}>
              <a class="btn" href={plan.suggestion.action.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(plan.suggestion!.action!)}>
                {plan.suggestion.action.label}
              </a>
            </div>
          ) : null}
        </aside>
      ) : null}

      {a.followups.length ? (
        <div>
          <h3 class="section-h">{t("related", L)}</h3>
          <div class="followups">
            {a.followups.slice(0, 2).map((f) => (
              <button class="chip" onClick={() => onAsk(f)}>
                {f}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {/* Sources last: the answer, one button and two chips come first; the evidence is one tap away. */}
      {sourcesBox ? (
        <details class="sources" aria-label={t("sources", L)}>
          <summary>
            <span class="src-label">{t("allSources", L)}</span>
            {groups.slice(0, 2).map((g) => (
              <span class="src-pill">{g.title}</span>
            ))}
            {src.count > Math.min(2, groups.length) ? <span class="src-more">+{src.count - Math.min(2, groups.length)}</span> : null}
          </summary>
          {groups.map((g) => (
            <div class="src-page">
              <div class="src-head">
                <span class="ttl">{g.title}</span>
                {g.kind === "pdf" ? <span class="badge">{t("pdfDoc", L)}</span> : g.kind === "blog" ? <span class="badge">{t("blogPost", L)}</span> : null}
                {g.effective ? <span class="meta">{t("wefShort", L)} {g.effective}</span> : g.updated ? (
                  <span class="meta">
                    {t("updated", L)} {new Date(g.updated).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
                  </span>
                ) : null}
              </div>
              {g.items.map((c) => (
                <button class={`src-q ${active === c.n ? "active" : ""}`} id={`src-${a.interaction_id}-${c.n}`} onClick={() => showOnPage(c)} title={c.kind === "pdf" ? t("showInPdf", L) : t("showOnPage", L)}>
                  <span class="n">{c.n}</span>
                  <span class="q">{readableQuote(c.quote)}</span>
                  <IPin />
                </button>
              ))}
            </div>
          ))}
          {a.pages?.length ? (
            <Pages
              pages={a.pages}
              interactionId={a.interaction_id}
              lang={L}
              api={api}
              pageUrl={pageUrl}
              readerBase={readerBase}
              exclude={a.citations.map((c) => c.url)}
              title={t("morePages", L)}
              canCorrect
            />
          ) : null}
        </details>
      ) : null}

      {voiceOut && ttsSupported() && !answered && a.status === "redirected" ? (
        <div class="feedback">
          <SpeakButton a={a} L={L} speaking={speaking} setSpeaking={setSpeaking} />
        </div>
      ) : null}
      </>
      )}

      {!revealing && answered && (a.intent === "information" || a.intent === "journey") ? (
        <div class="feedback">
          {!a.simple && a.intent === "information" && !a.cards.some((c) => c.type === "rate_highlight" || c.type === "comparison" || c.type === "chooser" || c.type === "table" || c.type === "calculation") ? (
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

/** "1.a) Domestic, NRE** & NRO Retail Fixed Deposit Interest Rates (for amounts…)" → "Domestic, NRE & NRO Retail Fixed Deposit Interest Rates". */
export function cleanSection(section: string | undefined): string {
  const last = (section || "").split(" › ").filter(Boolean).slice(-1)[0] || "";
  return last
    .replace(/^\s*[\w.]{1,4}[.)]\s+/, "")
    .replace(/\*+/g, "")
    .replace(/\s*\(.*$/, "")
    .trim();
}

/** The main source, visible under the answer: what page, which section, how current, and one tap to see the line. */
function SourceCard({ group, lang, onShow }: { group: ReturnType<typeof citationsByPage>[number]; lang: Lang; onShow: (c: Citation) => void }) {
  const first = group.items[0];
  const section = cleanSection(first.section);
  const eff = group.effective ? group.effective.replace(/^(\d+ )([A-Za-z]{3})[a-z]*( \d{4})$/, "$1$2$3") : "";
  const badge = group.kind === "pdf" ? t("pdfDoc", lang) : group.kind === "blog" ? t("blogPost", lang) : t("official", lang);
  return (
    <div class="src-card">
      <span class="doc-ico" aria-hidden="true">
        <IDoc />
      </span>
      <div class="sc-body">
        <div class="sc-top">
          <b>{group.title}</b>
          <span class={`badge ${group.kind === "page" || !group.kind ? "ok" : ""}`}>{badge}</span>
        </div>
        <div class="meta">
          {section ? `${t("sectionLbl", lang)}: ${section}` : null}
          {eff ? ` · ${t("wefShort", lang)} ${eff}` : null}
        </div>
        <button type="button" class="link-btn sc-show" onClick={() => onShow(first)}>
          {group.kind === "pdf" ? t("showInPdf", lang) : t("viewRef", lang)} <IExternal />
        </button>
      </div>
    </div>
  );
}
