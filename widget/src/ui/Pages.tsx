import { useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { highlightQuote, isSamePage } from "../highlight";
import { t } from "../i18n";
import type { Lang, PageHit } from "../types";
import { IPin } from "./icons";

interface Props {
  pages: PageHit[];
  interactionId: string;
  lang: Lang;
  api: SaarthiApi;
  pageUrl: string;
  readerBase?: string;
  /** Expanded by default when there's no answer: the list *is* the result then. */
  expanded?: boolean;
  /** Offer "Not the right page?" (only when an answer picked a page). */
  canCorrect?: boolean;
}

const COLLAPSED = 3;

/**
 * Every page on AU's site that is about the question, best first. The user can open any of them with the
 * matching sentence highlighted, and tell us when our first choice was the wrong page.
 */
export function Pages({ pages, interactionId, lang: L, api, pageUrl, readerBase, expanded = false, canCorrect = true }: Props) {
  const [all, setAll] = useState(expanded);
  const [picking, setPicking] = useState(false);
  const [sent, setSent] = useState(false);
  if (!pages.length) return null;
  const shown = all || picking ? pages : pages.slice(0, COLLAPSED);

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
      <div class="hdr">
        <h3 class="section-h">
          {t("pagesAbout", L)} ({pages.length})
        </h3>
        {pages.length > COLLAPSED && !picking ? (
          <button class="link-btn" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? t("showFewer", L) : t("showAll", L)}
          </button>
        ) : null}
      </div>
      {picking ? <div class="pick" role="note">{t("pickPage", L)}</div> : null}
      {shown.map((p) => (
        <div class={`page-hit ${p.rank === 1 ? "top" : ""}`}>
          <span class="rk" aria-hidden="true">
            {p.rank}
          </span>
          <span class="ttl">{p.title}</span>
          {p.kind === "pdf" ? <span class="badge">PDF{p.pdf_page ? ` · p.${p.pdf_page}` : ""}</span> : p.kind === "blog" ? <span class="badge">Blog</span> : null}
          {p.section ? <span class="sec">{p.section}</span> : null}
          {p.snippet ? <p>{p.snippet}</p> : null}
          <div class="row">
            {p.cited ? <span class="badge">{t("cited", L)}</span> : null}
            {picking ? (
              <button class="btn" onClick={() => choose(p)} disabled={p.rank === 1 && p.cited}>
                {t("thisOne", L)}
              </button>
            ) : (
              <button class="link-btn" onClick={() => open(p)}>
                <IPin /> {t("showOnPage", L)}
              </button>
            )}
          </div>
        </div>
      ))}
      {sent ? (
        <small role="status">{t("pickThanks", L)}</small>
      ) : canCorrect ? (
        picking ? (
          <div class="btn-row">
            <button class="btn" onClick={() => choose(null)}>
              {t("noneFit", L)}
            </button>
            <button class="btn" onClick={() => setPicking(false)}>
              {t("cancel", L)}
            </button>
          </div>
        ) : (
          <button class="link-btn" onClick={() => setPicking(true)}>
            {t("wrongPage", L)}
          </button>
        )
      ) : null}
    </section>
  );
}
