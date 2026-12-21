import { useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { highlightQuote, isSamePage } from "../highlight";
import { t } from "../i18n";
import type { Lang, PageHit } from "../types";
import { IPin } from "./icons";
import { cleanSectionLabel, cleanTitle } from "./logic";

interface Props {
  pages: PageHit[];
  interactionId: string;
  lang: Lang;
  api: SaarthiApi;
  pageUrl: string;
  readerBase?: string;
  /** The list is the result (no answer): 4 rows show before "Show all" instead of 3. */
  expanded?: boolean;
  /** Offer "Not the right page?" (only when an answer picked a page). */
  canCorrect?: boolean;
  /** Pages already shown as sources: listed only while picking the right page. */
  exclude?: string[];
  /** Heading override (inside the Sources panel: "More pages about this"). */
  title?: string;
}

const COLLAPSED = 3;
const COLLAPSED_RESULT = 4;

/**
 * Every page on AU's site that is about the question, best first. The user can open any of them with the
 * matching sentence highlighted, and tell us when our first choice was the wrong page.
 */
export function Pages({ pages, interactionId, lang: L, api, pageUrl, readerBase, expanded = false, canCorrect = true, exclude = [], title }: Props) {
  const [all, setAll] = useState(false);
  const first = expanded ? COLLAPSED_RESULT : COLLAPSED;
  const [picking, setPicking] = useState(false);
  const [sent, setSent] = useState(false);
  if (!pages.length) return null;
  const listed = picking ? pages : pages.filter((p) => !exclude.includes(p.url));
  const shown = all || picking ? listed : listed.slice(0, first);

  const open = (p: PageHit) => {
    if (isSamePage(p.url, pageUrl) && p.snippet && highlightQuote(p.snippet)) return;
    const target = readerBase && p.sentence_id ? `${readerBase}?page=${encodeURIComponent(p.url)}#saarthi=${encodeURIComponent(p.sentence_id)}` : p.highlight_url || p.url;
    window.open(target, "_blank", "noopener,noreferrer");
  };

  const choose = (p: PageHit | null) => {
    setPicking(false);
    setSent(true);
    api.pageFeedback(interactionId, p ? p.url : null).catch(() => {});
    if (p) open(p);
  };

  return (
    <section class="pages" aria-label={t("pagesAbout", L)}>
      {listed.length ? (
        <div class="hdr">
          <h3 class="section-h">
            {title ?? t("pagesAbout", L)} ({listed.length})
          </h3>
          {listed.length > first && !picking ? (
            <button type="button" class="link-btn" aria-expanded={all} onClick={() => setAll(!all)}>
              {all ? t("showFewer", L) : t("showAll", L)}
            </button>
          ) : null}
        </div>
      ) : null}
      {picking ? <div class="pick" role="note">{t("pickPage", L)}</div> : null}
      {shown.map((p) => {
        const sec = cleanSectionLabel(p.section);
        return (
          <button key={p.url} type="button" class={`page-hit ${p.rank === 1 ? "top" : ""}`} onClick={() => (picking ? choose(p) : open(p))} disabled={picking && p.rank === 1 && p.cited} title={picking ? t("thisOne", L) : t("showOnPage", L)}>
            <span class="rk" aria-hidden="true">
              {p.rank}
            </span>
            <span class="txt">
              <span class="ttl">
                {cleanTitle(p.title)}
                {p.kind === "pdf" ? <span class="badge">PDF{p.pdf_page ? ` · p.${p.pdf_page}` : ""}</span> : p.kind === "blog" ? <span class="badge">{t("blogPost", L)}</span> : null}
                {p.cited ? <span class="badge">{t("cited", L)}</span> : null}
              </span>
              {sec ? <span class="sec">{sec}</span> : null}
            </span>
            <span class="go" aria-hidden="true">
              {picking ? "✓" : <IPin />}
            </span>
          </button>
        );
      })}
      {sent ? (
        <small role="status">{t("pickThanks", L)}</small>
      ) : canCorrect ? (
        picking ? (
          <div class="btn-row">
            <button type="button" class="btn" onClick={() => choose(null)}>
              {t("noneFit", L)}
            </button>
            <button type="button" class="btn" onClick={() => setPicking(false)}>
              {t("cancel", L)}
            </button>
          </div>
        ) : (
          <button type="button" class="link-btn" onClick={() => setPicking(true)}>
            {t("wrongPage", L)}
          </button>
        )
      ) : null}
    </section>
  );
}
