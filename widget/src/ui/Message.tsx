import { useEffect, useId, useRef, useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { maskCredentials } from "../firewall";
import { highlightQuote, isSamePage } from "../highlight";
import { t } from "../i18n";
import type { ActionButton, Answer, CalcResult, Citation, Lang } from "../types";
import { CalcResultCard, Channels, Comparison, Conditions, Eligibility, FdCalculator, Journey, JourneyList, ListCard, Products, RateHighlight, RdCalculator, TableCard } from "./Cards";
import { Pages } from "./Pages";
import { capCites, citationsByPage, claims, cleanSectionLabel, cleanTitle, formatDate, formatEffective, offerPlan, readableQuote, revealSteps, sourcePages, stripSourceIds, textBlocks } from "./logic";
import { renderInline, stripMarkdown } from "./markdown";
import { ICalc, ICheck, ICopy, IDoc, IDown, IExternal, IPin, IShare, ISpeaker, IUp } from "./icons";
import { speak, stopSpeaking, ttsSupported } from "../voice";

/** An answer that is still being written: its text without source numbers, which come with the finished answer. */
export function Writing({ text, label }: { text: string; label: string }) {
  return (
    <div class="msg bot">
      <span class="au-mark sm" aria-hidden="true">AU</span>
      <div class="bot-body" aria-busy="true">
        <div class="answer">{renderText(text.replace(/ ?\[\d+\]/g, "").trim(), null)}</div>
        <div class="status-line">
          <span class="spinner" aria-hidden="true"></span>
          {label}
        </div>
      </div>
    </div>
  );
}

interface Props {
  answer: Answer;
  lang: Lang;
  api: SaarthiApi;
  sessionId: string;
  onAsk: (q: string, opts?: { simple?: boolean }) => void;
  onPreview?: (c: Citation) => void;
  humanUrl?: string;
  pageUrl: string;
  readerBase?: string;
  voiceOut?: boolean;
  autoSpeak?: boolean;
  /** Start a guided journey ("goals" = show the list of journeys). */
  onJourney?: (id: string, known?: Record<string, string>) => void;
  /** A finished journey's result, shown as a new reply. */
  onJourneyResult?: (a: Answer) => void;
  /** "Opens on AU's official site" is said once per chat, under the first start button. */
  opensNote?: boolean;
  /** Subtle reveal for the (already verified) prose; structured cards/CTAs/sources stay visible immediately. */
  reveal?: boolean;
}

/** Answer text as paragraphs, bullet lists, ordered lists, and inline tables. Never HTML from the model. */
function renderText(
  text: string,
  active: number | null,
  tip: (n: number) => string = (n) => `Source ${n}`,
  onMore: (ns: number[], n?: number, el?: HTMLButtonElement) => void = () => undefined,
  moreOpen: number[] | null = null,
  moreLabel: (n: number) => string = (n) => `${n} more sources`,
  claimPanelId?: string,
) {
  const block = (s: string) =>
    claims(s).map(({ text: body, cites: ns }, ci, arr) => {
      const { shown, more } = capCites(ns, 3);
      const open = !!moreOpen && moreOpen.join() === ns.join();
      return (
        <span key={ci}>
          {renderInline(body.replace(/\s+([.,;:!?।])/g, "$1"))}
          {shown.length ? (
            <span class="cites">
              {shown.map((n) => (
                <button
                  key={n}
                  type="button"
                  class="cite"
                  aria-pressed={active === n}
                  aria-expanded={open}
                  aria-controls={open ? claimPanelId : undefined}
                  aria-label={tip(n)}
                  title={tip(n)}
                  onClick={(e) => onMore(ns, n, e.currentTarget)}
                >
                  {n}
                </button>
              ))}
              {more ? (
                <button
                  type="button"
                  class="cite more"
                  aria-expanded={open}
                  aria-controls={open ? claimPanelId : undefined}
                  aria-label={moreLabel(more)}
                  title={moreLabel(more)}
                  onClick={(e) => onMore(ns, undefined, e.currentTarget)}
                >
                  +{more}
                </button>
              ) : null}
            </span>
          ) : null}
          {ci < arr.length - 1 ? " " : null}
        </span>
      );
    });
  return textBlocks(text).map((b, i) => {
    if (b.kind === "p") return <p key={i}>{block(b.text)}</p>;
    if (b.kind === "h") return <h5 key={i} class="ans-h">{block(b.text)}</h5>;
    if (b.kind === "quote") return <blockquote key={i} class="ans-quote">{block(b.text)}</blockquote>;
    if (b.kind === "code") {
      return (
        <pre key={i} class="ans-pre">
          <code>{b.text}</code>
        </pre>
      );
    }
    if (b.kind === "hr") return <hr key={i} class="ans-hr" />;
    if (b.kind === "ol") {
      return (
        <ol key={i} class="ans-list ans-ol">
          {b.items.map((item, j) => (
            <li key={j}>{block(item)}</li>
          ))}
        </ol>
      );
    }
    if (b.kind === "table") {
      return (
        <div key={i} class="tbl-scroll ans-tbl">
          <table class="cmp">
            <thead>
              <tr>
                {b.headers.map((h, j) => (
                  <th key={j} scope="col">{block(h)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {b.rows.map((r, ri) => (
                <tr key={ri}>
                  {r.map((cell, ci) =>
                    ci === 0 ? (
                      <th key={ci} scope="row">{block(cell)}</th>
                    ) : (
                      <td key={ci}>{block(cell)}</td>
                    ),
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    return (
      <ul key={i} class="ans-list">
        {b.items.map((item, j) => (
          <li key={j}>{block(item)}</li>
        ))}
      </ul>
    );
  });
}

/** What "Read aloud" says: full answer text (never truncated to `simple`), plus official channels on redirects. */
export function spokenAnswer(a: Answer): string {
  const channels = a.cards.find((c) => c.type === "channels")?.data?.items as { label: string; hint?: string }[] | undefined;
  const extra = channels?.length ? " " + channels.map((c) => (c.hint ? `${c.label}: ${c.hint}.` : `${c.label}.`)).join(" ") : "";
  return stripMarkdown(a.text) + extra;
}

/** Plain-text version of an answer for Copy / Share (no internal [S#] IDs; includes source + calculator disclaimer). */
export function formatCopyText(a: Answer, lang: Lang): string {
  const parts: string[] = [stripMarkdown(a.text).replace(/\s*\[\d+\]/g, "").trim()];
  for (const c of a.cards) {
    if (c.type === "calc_result") {
      const r = c.data as CalcResult;
      if (r.disclaimer) parts.push(stripMarkdown(r.disclaimer));
    }
  }
  const src = citationsByPage(a.citations)[0];
  if (src) {
    const eff = src.effective ? ` (${formatEffective(src.effective, lang)})` : "";
    parts.push(`${t("sourceLbl", lang)}: ${cleanTitle(src.title)}${eff} — ${src.url}`);
  }
  return parts.filter(Boolean).join("\n\n");
}

function prefersReducedMotion(): boolean {
  try {
    return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  } catch {
    return false;
  }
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
  opensNote = true,
  reveal = false,
}: Props) {
  const shouldReveal = reveal && !prefersReducedMotion();
  const steps = revealSteps(a.text);
  const [shownUpTo, setShownUpTo] = useState(shouldReveal ? 0 : steps.length - 1);
  useEffect(() => {
    if (shownUpTo >= steps.length - 1) return;
    const id = setTimeout(() => setShownUpTo((i) => Math.min(i + 1, steps.length - 1)), 90);
    return () => clearTimeout(id);
  }, [shownUpTo, steps.length]);
  const revealing = shownUpTo < steps.length - 1;

  const [active, setActive] = useState<number | null>(null);
  const [claimSrc, setClaimSrc] = useState<number[] | null>(null);
  const claimId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const [rated, setRated] = useState<1 | -1 | 0>(0);
  const [fbOpen, setFbOpen] = useState(false);
  const [fbReason, setFbReason] = useState<string>("");
  const [fbNote, setFbNote] = useState<string>("");
  const [fbErr, setFbErr] = useState<string>("");
  const [fbSent, setFbSent] = useState(false);
  const [copied, setCopied] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [calcOpen, setCalcOpen] = useState(false);

  useEffect(() => {
    if (!autoSpeak || !voiceOut || !ttsSupported()) return;
    if (a.status !== "answered" && a.status !== "redirected" && a.status !== "refused" && a.status !== "not_found") return;
    setSpeaking(true);
    speak(spokenAnswer(a), lang, () => setSpeaking(false));
  }, []);

  useEffect(() => {
    if (claimSrc) closeBtnRef.current?.focus();
  }, [claimSrc]);

  const cite = (n: number) => {
    setActive(n);
    const c = a.citations.find((x) => x.n === n);
    if (!c) return;
    api.event("citation_open", a.interaction_id, sessionId);
    showOnPage(c);
  };
  const tip = (n: number) => {
    const c = a.citations.find((x) => x.n === n);
    return c ? t("citeTip", L).replace("{n}", String(n)).replace("{title}", cleanTitle(c.title)) : `Source ${n}`;
  };

  function closeEvidence() {
    const panel = panelRef.current;
    const log = panel?.closest(".log") as HTMLElement | null;
    const next = panel?.nextElementSibling as HTMLElement | null;
    if (panel && log && next && panel.getBoundingClientRect().top < log.getBoundingClientRect().top) {
      const before = next.getBoundingClientRect().top;
      requestAnimationFrame(() => {
        log.scrollTo({ top: log.scrollTop + next.getBoundingClientRect().top - before, behavior: "instant" });
      });
    }
    setClaimSrc(null);
    triggerRef.current?.focus();
  }

  function openEvidence(ns: number[], n?: number, triggerEl?: HTMLButtonElement) {
    const same = !!claimSrc && claimSrc.join() === ns.join();
    if (same && (n === undefined || n === active)) {
      closeEvidence();
      return;
    }
    if (triggerEl) triggerRef.current = triggerEl;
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

  function sendFeedback(rating: 1 | -1, noteText?: string) {
    setFbErr("");
    if (rating === rated && !noteText) {
      // Toggle off locally.
      setRated(0);
      setFbOpen(false);
      setFbSent(false);
      return;
    }
    setRated(rating);
    const masked = noteText ? maskCredentials(noteText).text : undefined;
    api.feedback(a.interaction_id, rating, masked).then(
      () => {
        if (noteText) setFbSent(true);
      },
      () => setFbErr(t("fbErr", L)),
    );
  }

  async function doCopy() {
    const text = formatCopyText(a, L);
    try {
      await navigator.clipboard?.writeText(text);
      setCopied(true);
      api.event("copy", a.interaction_id, sessionId);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard denied */
    }
  }

  async function doShare() {
    const text = formatCopyText(a, L);
    try {
      await navigator.share?.({ title: t("title", L), text });
      api.event("share", a.interaction_id, sessionId);
    } catch {
      /* cancelled */
    }
  }

  const clickAction = (b: ActionButton) => api.event("click", a.interaction_id, sessionId, b.id);
  const plan = offerPlan(a);
  const answered = a.status === "answered";
  const L = lang;
  const src = sourcePages(a.citations, a.pages ?? []);
  const sourcesBox = answered && (a.citations.length > 0 || src.extra.length > 0);
  // In an answer, legacy fd/rd calculators open from their button; calc_result renders inline in place.
  const calc = a.intent === "journey" ? undefined : a.cards.find((c) => c.type === "fd_calculator" || c.type === "rd_calculator");
  const groups = citationsByPage(a.citations);
  const renderCalc = (c: NonNullable<typeof calc>) =>
    c.type === "fd_calculator" ? <FdCalculator card={c} lang={L} onCite={cite} /> : <RdCalculator card={c} lang={L} onCite={cite} />;
  const canShare = typeof navigator !== "undefined" && typeof navigator.share === "function";
  const showFeedbackBar =
    Boolean(a.interaction_id) &&
    (answered || a.status === "not_found" || a.status === "refused" || a.status === "search_only" || a.status === "redirected");

  const fbReasons = [
    { id: "wrong_rate", label: t("fbWrongRate", L) },
    { id: "outdated", label: t("fbOutdated", L) },
    { id: "incomplete", label: t("fbIncomplete", L) },
    { id: "language", label: t("fbLanguage", L) },
  ];

  return (
    <div class="msg bot">
      <span class="au-mark sm" aria-hidden="true">AU</span>
      <div class="bot-body">
      {a.notices.map((n, i) => (
        <div key={i} class="notice" role="note">
          {renderInline(stripSourceIds(n))}
        </div>
      ))}
      {a.status === "search_only" ? <div class="notice">{t("searchOnly", L)}</div> : null}
      <div class="answer" aria-busy={revealing}>
        {renderText(
          a.text.slice(0, steps[shownUpTo]),
          active,
          tip,
          (ns, n, el) => openEvidence(ns, n, el),
          claimSrc,
          (n) => t("moreSources", L).replace("{n}", String(n)),
          claimId,
        )}
      </div>
      {claimSrc ? (
        <div id={claimId} class="claim-src" role="region" aria-label={t("claimSources", L)} ref={panelRef}>
          <div class="claim-head">
            <span>{t("claimSources", L)}</span>
            <button ref={closeBtnRef} type="button" class="nudge-x" aria-label={t("close", L)} onClick={closeEvidence}>
              ×
            </button>
          </div>
          {claimSrc
            .map((n) => a.citations.find((c) => c.n === n))
            .filter((c): c is Citation => !!c)
            .map((c) => (
              <button key={c.n} type="button" class={`src-q ${active === c.n ? "active" : ""}`} onClick={() => (setActive(c.n), showOnPage(c))}>
                <span class="n">{c.n}</span>
                <span class="q">
                  <span class="qt">{stripMarkdown(readableQuote(c.quote))}</span>
                  <span class="claim-ttl">
                    {cleanTitle(c.title)}
                    {c.effective ? ` · ${formatEffective(c.effective, L)}` : ""}
                  </span>
                  <span class="claim-go">
                    {c.kind === "pdf" ? t("showInPdf", L) : t("openOnAu", L)} <IExternal />
                  </span>
                </span>
                <IPin />
              </button>
            ))}
        </div>
      ) : null}

      {/* Structured content renders immediately (never hidden behind fake reveal). */}
      {a.simple ? <div class="simple">{renderInline(stripSourceIds(a.simple))}</div> : null}

      {a.conflicts.length ? (
        <div class="card">
          <h4>{t("conflict", L)}</h4>
          <ul class="check">
            {a.conflicts.flatMap((c) =>
              c.values.map((v, vi) => (
                <li key={`${c.id}-${vi}`}>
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

      {a.cards.map((c, idx) => {
        if (c === calc || c.data?.collapsed) return null;
        const key = `${c.type}-${idx}`;
        if (c.type === "calc_result") return <CalcResultCard key={key} card={c} lang={L} onCite={cite} />;
        if (c.type === "table") return <TableCard key={key} card={c} lang={L} onCite={cite} />;
        if (c.type === "fd_calculator") return <FdCalculator key={key} card={c} lang={L} onCite={cite} />;
        if (c.type === "rd_calculator") return <RdCalculator key={key} card={c} lang={L} onCite={cite} />;
        if (c.type === "comparison") return <Comparison key={key} card={c} onCite={cite} lang={L} />;
        if (c.type === "conditions") return <Conditions key={key} card={c} onCite={cite} lang={L} />;
        if (c.type === "rate_highlight") return <RateHighlight key={key} card={c} onCite={cite} lang={L} />;
        if (c.type === "checklist" || c.type === "steps") return <ListCard key={key} card={c} onCite={cite} />;
        if (c.type === "channels") return <Channels key={key} card={c} onAction={clickAction} />;
        if (c.type === "eligibility") return <Eligibility key={key} card={c} lang={L} api={api} sessionId={sessionId} />;
        if (c.type === "products") return <Products key={key} card={c} lang={L} onCite={cite} onAction={clickAction} />;
        if (c.type === "journey") return <Journey key={key} card={c} lang={L} api={api} sessionId={sessionId} onResult={onJourneyResult} />;
        if (c.type === "journeys") return <JourneyList key={key} card={c} onStart={onJourney} />;
        if (c.type === "chooser")
          return (
            <div key={key} class="chooser" role="group" aria-label={a.text}>
              {(c.data?.options ?? []).map((o: { label: string; ask: string }) => (
                <button key={o.ask} type="button" class="chip prompt" onClick={() => onAsk(o.ask)}>
                  {o.label}
                </button>
              ))}
            </div>
          );
        // Unknown card types safely render nothing.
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
            <a key={r.url} class="result" href={r.highlight_url || r.url} target="_blank" rel="noopener noreferrer">
              <b>{cleanTitle(r.title)}</b>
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
              <button type="button" class="btn calc-btn" aria-expanded={calcOpen} onClick={() => (setCalcOpen(!calcOpen), !calcOpen && api.event("click", a.interaction_id, sessionId, calc.type))}>
                <ICalc /> {t(calc.type === "fd_calculator" ? "fdCalc" : "rdCalc", L)}
              </button>
            ) : null}
          </div>
          {plan.primary?.role === "start" && opensNote ? <p class="fine">{t("opensAu", L)}</p> : null}
          {calc && calcOpen ? renderCalc(calc) : null}
        </div>
      ) : null}

      {a.cards
        .filter((c) => c.data?.collapsed && (c.type === "checklist" || c.type === "steps"))
        .map((c, idx) => (
          <ListCard key={`fold-${idx}`} card={c} onCite={cite} />
        ))}

      {plan.journey ? (
        <div class="followups journey-offers">
          <button type="button" class="chip journey" onClick={() => onJourney(plan.journey!.id, plan.journey!.known)}>
            <span class="tag">{t("guided", L)}</span> {plan.journey.title}
          </button>
        </div>
      ) : null}

      {a.actions
        .filter((b) => b.kind === "channel" && !a.cards.some((c) => c.type === "channels"))
        .map((b) => (
          <div key={b.id} class="actions">
            <a class="btn channel" href={b.url} target="_blank" rel="noopener noreferrer" onClick={() => clickAction(b)}>
              {b.label}
            </a>
          </div>
        ))}

      {plan.suggestion ? (
        <aside class="suggest" aria-label={t("suggestion", L)}>
          <span class="tag">{t("suggestion", L)}</span>
          <div>{renderInline(stripSourceIds(plan.suggestion.text))}</div>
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
            {a.followups.slice(0, 2).map((f) => {
              const label = stripMarkdown(f);
              return (
                <button key={f} type="button" class="chip" onClick={() => onAsk(label)}>
                  {label}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      {sourcesBox ? (
        <details
          class="sources"
          aria-label={t("sources", L)}
          onToggle={(e) => {
            if ((e.target as HTMLDetailsElement).open) api.event("source_expand", a.interaction_id, sessionId);
          }}
        >
          <summary>
            <span class="src-label">{t("allSources", L)}</span>
            {groups.slice(0, 2).map((g) => (
              <span key={g.url} class="src-pill">{cleanTitle(g.title)}</span>
            ))}
            {src.count > Math.min(2, groups.length) ? <span class="src-more">+{src.count - Math.min(2, groups.length)}</span> : null}
          </summary>
          {groups.map((g) => (
            <div key={g.url} class="src-page">
              <div class="src-head">
                <span class="ttl">{cleanTitle(g.title)}</span>
                {g.kind === "pdf" ? <span class="badge">{t("pdfDoc", L)}</span> : g.kind === "blog" ? <span class="badge">{t("blogPost", L)}</span> : null}
                {g.effective ? (
                  <span class="meta">{formatEffective(g.effective, L)}</span>
                ) : g.updated ? (
                  <span class="meta">
                    {t("updated", L)} {formatDate(g.updated, L)}
                  </span>
                ) : null}
              </div>
              {g.items.map((c) => (
                <button key={c.n} type="button" class={`src-q has-ico ${active === c.n ? "active" : ""}`} id={`src-${a.interaction_id}-${c.n}`} onClick={() => showOnPage(c)} title={c.kind === "pdf" ? t("showInPdf", L) : t("showOnPage", L)}>
                  <span class="n">{c.n}</span>
                  <span class="q">{stripMarkdown(readableQuote(c.quote))}</span>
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

      {showFeedbackBar ? (
        <div class="feedback">
          {answered && !a.simple && a.intent === "information" && !a.cards.some((c) => c.type === "rate_highlight" || c.type === "comparison" || c.type === "chooser" || c.type === "table" || c.type === "calc_result") ? (
            <button type="button" class="chip" onClick={() => onAsk("", { simple: true })}>
              {t("simpler", L)}
            </button>
          ) : null}
          {voiceOut && ttsSupported() ? <SpeakButton a={a} L={L} speaking={speaking} setSpeaking={setSpeaking} /> : null}
          <button type="button" class="icon-btn" aria-label={copied ? t("copied", L) : t("copyAnswer", L)} title={copied ? t("copied", L) : t("copyAnswer", L)} onClick={doCopy}>
            {copied ? <ICheck /> : <ICopy />}
          </button>
          {canShare ? (
            <button type="button" class="icon-btn" aria-label={t("shareAnswer", L)} title={t("shareAnswer", L)} onClick={doShare}>
              <IShare />
            </button>
          ) : null}
          <button type="button" class="icon-btn" aria-pressed={rated === 1} aria-label={t("helpful", L)} title={t("helpful", L)} onClick={() => (setFbOpen(false), sendFeedback(1))}>
            <IUp />
          </button>
          <button
            type="button"
            class="icon-btn"
            aria-pressed={rated === -1}
            aria-label={t("notHelpful", L)}
            title={t("notHelpful", L)}
            onClick={() => {
              if (rated === -1) {
                sendFeedback(-1);
              } else {
                setFbOpen(true);
                setFbSent(false);
                sendFeedback(-1);
              }
            }}
          >
            <IDown />
          </button>
          {copied ? <small role="status">{t("copied", L)}</small> : rated && !fbOpen ? <small role="status">{t("thanks", L)}</small> : null}
          {fbErr ? <small class="fb-err" role="alert">{fbErr}</small> : null}
        </div>
      ) : null}

      {fbOpen && rated === -1 ? (
        <form
          class="fb-box"
          onSubmit={(e) => {
            e.preventDefault();
            const combined = [fbReason, fbNote.trim()].filter(Boolean).join(": ");
            if (combined) sendFeedback(-1, combined);
            setFbOpen(false);
          }}
        >
          <span class="fine">{t("fbReason", L)}</span>
          <div class="followups">
            {fbReasons.map((r) => (
              <button
                key={r.id}
                type="button"
                class="chip"
                aria-pressed={fbReason === r.label}
                onClick={() => setFbReason(fbReason === r.label ? "" : r.label)}
              >
                {r.label}
              </button>
            ))}
          </div>
          <div class="fb-row">
            <input
              type="text"
              maxLength={200}
              placeholder={t("fbNotePh", L)}
              value={fbNote}
              onInput={(e) => setFbNote((e.target as HTMLInputElement).value)}
              aria-label={t("fbNotePh", L)}
            />
            <button type="submit" class="btn">{t("fbSend", L)}</button>
          </div>
          {fbSent ? <small role="status">{t("thanks", L)}</small> : null}
        </form>
      ) : null}
      </div>
    </div>
  );
}

function SpeakButton({ a, L, speaking, setSpeaking }: { a: Answer; L: Lang; speaking: boolean; setSpeaking: (v: boolean) => void }) {
  return (
    <button
      type="button"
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

/** Backwards-compatible export for section cleaning. */
export function cleanSection(section: string | undefined): string {
  return cleanSectionLabel(section);
}

/** The main source, visible under the answer: what page, which section, how current, and one tap to see the line. */
export function SourceCard({ group, lang, onShow }: { group: ReturnType<typeof citationsByPage>[number]; lang: Lang; onShow: (c: Citation) => void }) {
  const first = group.items[0];
  const section = cleanSectionLabel(first.section);
  const eff = formatEffective(group.effective, lang);
  const badge = group.kind === "pdf" ? t("pdfDoc", lang) : group.kind === "blog" ? t("blogPost", lang) : t("official", lang);
  return (
    <div class="src-card">
      <span class="doc-ico" aria-hidden="true">
        <IDoc />
      </span>
      <div class="sc-body">
        <div class="sc-top">
          <b class="sc-title" title={group.title}>{cleanTitle(group.title)}</b>
          <span class={`badge ${group.kind === "page" || !group.kind ? "ok" : ""}`}>{badge}</span>
        </div>
        {section || eff ? (
          <div class="meta">
            {section ? `${t("sectionLbl", lang)}: ${section}` : null}
            {section && eff ? " · " : null}
            {eff || null}
          </div>
        ) : null}
        <button type="button" class="link-btn sc-show" onClick={() => onShow(first)}>
          {group.kind === "pdf" ? t("showInPdf", lang) : t("viewRef", lang)} <IExternal />
        </button>
      </div>
    </div>
  );
}
