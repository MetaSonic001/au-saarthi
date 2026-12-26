import { useEffect, useId, useMemo, useState } from "preact/hooks";
import {
  bandFor,
  bestBand,
  compactInrHint,
  DEFAULT_SAVINGS_SLABS,
  emiCalc,
  fdMaturity,
  fdPayout,
  formatEffective,
  formatInr,
  isNumericCell,
  localizeTenure,
  rdFactor,
  rdGoalMonthly,
  rdMaturity,
  RETAIL_FD_MAX,
  savingsInterestCalc,
  stripSourceIds,
  nextStep,
} from "./logic";
import type { RateBand } from "./logic";
import { renderInline, stripMarkdown } from "./markdown";
import type { SaarthiApi } from "../api";
import { calcText } from "../calcText";
import { t } from "../i18n";
import type { ActionButton, Answer, CalcResult, Card, Lang, ScheduleRow, TableCardData, TableCell } from "../types";
import { IChevron, IExternal, IHeadset, IPhone, IShield } from "./icons";

export { rdFactor };

const inr = (n: number) => formatInr(n, 0);

/** Split-label typed amount + slider with live onInput recompute (WCAG: one label per input). */
function NumberSlider({
  label,
  value,
  min,
  max,
  step,
  onChange,
  prefix,
  unit,
  showHint,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (v: number) => void;
  prefix?: string;
  unit?: string;
  showHint?: boolean;
}) {
  const numId = useId();
  const [draft, setDraft] = useState<string>(String(value));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) setDraft(String(value));
  }, [value, focused]);

  const clamp = (v: number) => Math.min(max, Math.max(min, Number.isFinite(v) ? v : min));
  const valueText = prefix === "₹" ? compactInrHint(value) : unit ? `${value} ${unit}` : String(value);

  return (
    <div class="calc-field">
      <label for={numId}>{label}</label>
      <span class="calc-num">
        {prefix ? <span class="calc-pre" aria-hidden="true">{prefix}</span> : null}
        <input
          id={numId}
          type="number"
          inputMode="decimal"
          min={min}
          max={max}
          step={step}
          value={focused ? draft : String(value)}
          onFocus={() => {
            setFocused(true);
            setDraft(String(value));
          }}
          onBlur={() => {
            setFocused(false);
            const n = Number(draft);
            const next = draft.trim() === "" || !Number.isFinite(n) ? value : clamp(n);
            onChange(next);
            setDraft(String(next));
          }}
          onInput={(e) => {
            const raw = (e.target as HTMLInputElement).value;
            setDraft(raw);
            const n = Number(raw);
            if (raw.trim() !== "" && Number.isFinite(n) && n >= min && n <= max) {
              onChange(n);
            }
          }}
        />
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={clamp(value)}
        aria-label={`${label} slider`}
        aria-valuetext={valueText}
        onInput={(e) => {
          const v = clamp(Number((e.target as HTMLInputElement).value));
          onChange(v);
          setDraft(String(v));
        }}
      />
      {showHint && prefix === "₹" ? <span class="calc-hint" aria-hidden="true">{compactInrHint(value)}</span> : null}
    </div>
  );
}

/** Regular / senior toggle, shown only when the page has both tables. */
function CategoryToggle({ value, onChange, lang }: { value: string; onChange: (v: string) => void; lang: Lang }) {
  return (
    <div class="seg" role="radiogroup" aria-label={t("customerType", lang)}>
      {(["regular", "senior"] as const).map((k) => (
        <button key={k} type="button" role="radio" aria-checked={value === k} class={value === k ? "on" : ""} onClick={() => onChange(k)}>
          {t(k, lang)}
        </button>
      ))}
    </div>
  );
}

/** Compact inline SVG donut chart for Principal vs Interest (zero library dependency). */
function SplitDonut({ principal, interest, lang, pLabel, iLabel }: { principal: number; interest: number; lang: Lang; pLabel?: string; iLabel?: string }) {
  const total = Math.max(0, principal) + Math.max(0, interest);
  if (total <= 0) return null;
  const r = 18;
  const circ = 2 * Math.PI * r;
  const pFrac = Math.max(0, Math.min(1, principal / total));
  const pLen = pFrac * circ;
  return (
    <div class="calc-donut-wrap">
      <svg class="calc-donut" viewBox="0 0 48 48" width="52" height="52" aria-hidden="true">
        <circle cx="24" cy="24" r={r} fill="none" stroke="#e8a23a" stroke-width="8" />
        <circle
          cx="24"
          cy="24"
          r={r}
          fill="none"
          stroke="var(--sa-primary)"
          stroke-width="8"
          stroke-dasharray={`${pLen} ${circ}`}
          transform="rotate(-90 24 24)"
        />
      </svg>
      <div class="legend">
        <span>
          <i class="dep" /> {pLabel ?? t("principalLbl", lang)} <b>{inr(principal)}</b> ({Math.round(pFrac * 100)}%)
        </span>
        <span>
          <i class="int" /> {iLabel ?? t("interestLbl", lang)} <b>{inr(interest)}</b> ({Math.round((1 - pFrac) * 100)}%)
        </span>
      </div>
    </div>
  );
}

/** The rate actually used, where it comes from and its date: every calculator shows this. */
function RateUsed({ band, card, lang, onCite, simple, effective, disclaimer }: { band: RateBand | null; card?: Card; lang: Lang; onCite: (n: number) => void; simple?: boolean; effective?: string | null; disclaimer?: string }) {
  if (!band) return <p class="fine">{t("noBand", lang)}</p>;
  const eff = effective ?? card?.data?.effective;
  const disc = disclaimer ?? card?.data?.disclaimer ?? "";
  return (
    <p class="fine">
      {t("rateUsed", lang)}: <b>{band.rate_text}</b> p.a. ({localizeTenure(band.tenure, lang).toLowerCase()}
      {simple ? `, ${t("simpleInt", lang)}` : ""}) <CiteBtn n={band.cite ?? card?.data?.citation_n} onCite={onCite} />
      {eff ? ` · ${formatEffective(eff, lang)}` : ""}
      <br />
      {band.n === 4 ? t("compQ", lang) + " " : band.n === 12 ? t("compM", lang) + " " : ""}
      {t("taxNote", lang)} {disc}
    </p>
  );
}

/**
 * FD illustration computed in the browser from AU's own table (sent with the answer): amount and tenure in months
 * pick the row, and the compounding AU's annualized yield implies is used (none published → simple interest).
 */
/** TDS rate as the server sends it: a percentage (10) from the calculators, or a fraction (0.1) from older payloads. */
const tdsPct = (r: number) => Math.round(r > 1 ? r : r * 100);

export function FdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const monthly = card.data.mode === "monthly";
  const startMonths = Math.round(Number(card.data.months ?? (card.data.years ?? 1) * 12));
  const minMonths = monthly ? 4 : 1;
  const [amount, setAmount] = useState<number>(Math.min(RETAIL_FD_MAX, Number(card.data.amount ?? 100000)));
  const [months, setMonths] = useState<number>(Math.max(minMonths, Math.min(120, startMonths)));
  const [cat, setCat] = useState<string>(card.data.category ?? "regular");
  const table: RateBand[] | undefined = cat === "senior" && card.data.table_senior?.length ? card.data.table_senior : card.data.table;
  const fallback: RateBand = { lo: 0, hi: 1e9, rate: Number(card.data.rate), rate_text: card.data.rate_text, tenure: card.data.tenure ?? "", n: Number(card.data.compounding ?? 4), cite: card.data.citation_n };
  const band = table?.length ? bandFor(table, months) : fallback;
  const best = bestBand(table);
  const higher = best && band && best.rate > band.rate ? best : null;
  const [compare, setCompare] = useState(false);
  const rows = table?.length
    ? [...new Set([12, 24, 36, 60, months])]
        .sort((x, y) => x - y)
        .map((m) => ({ m, b: bandFor(table, m) }))
        .filter((r): r is { m: number; b: RateBand } => !!r.b)
    : [];
  const maturity = useMemo(() => (band ? fdMaturity(amount, band.rate, months, band.n) : 0), [amount, months, band]);
  const payout = band ? fdPayout(amount, band.rate, "monthly", { isPublishedMonthlyRate: true }) : 0;
  return (
    <div class="card calc" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      {card.data.table_senior?.length ? <CategoryToggle value={cat} onChange={setCat} lang={lang} /> : null}
      <NumberSlider label={t("calcAmount", lang)} value={amount} min={1000} max={RETAIL_FD_MAX} step={1000} prefix="₹" showHint onChange={setAmount} />
      {amount >= RETAIL_FD_MAX ? <p class="calc-note">{t("bulkCapNote", lang)}</p> : null}
      <NumberSlider label={t("calcMonths", lang)} value={months} min={minMonths} max={120} step={1} unit={t("monthsShort", lang)} onChange={setMonths} />
      {band ? (
        <div class="calc-rate">
          <span>{t("rateFor", lang).replace("{m}", String(months))}</span>
          <b>{band.rate_text} p.a.</b>
          <CiteBtn n={band.cite ?? card.data.citation_n} onCite={onCite} />
          <span>{localizeTenure(band.tenure, lang).toLowerCase()}</span>
          {cat === "senior" ? <span class="calc-note">{t("seniorNote", lang)}</span> : null}
        </div>
      ) : null}
      {band ? (
        <div class="calc-out" aria-live="polite">
          {monthly ? (
            <>
              <div>
                <b>{inr(payout)}</b>
                <span>{t("monthlyPayout", lang)}</span>
              </div>
              <div>
                <b>{inr(payout * 12)}</b>
                <span>{t("yearlyPayout", lang)}</span>
              </div>
            </>
          ) : (
            <div class="calc-total">
              <b>{inr(maturity)}</b>
              <span>{t("calcMaturity", lang)}</span>
              <span class="split" aria-hidden="true">
                <i style={{ width: `${maturity > 0 ? Math.round((amount / maturity) * 100) : 0}%` }} />
              </span>
              <span class="legend">
                <span>
                  <i class="dep" /> {t("deposit", lang)} {inr(amount)}
                </span>
                <span>
                  <i class="int" /> {t("calcInterest", lang)} {inr(maturity - amount)}
                </span>
              </span>
            </div>
          )}
        </div>
      ) : null}
      {higher && !monthly ? (
        <button type="button" class="chip best" onClick={() => setMonths(Math.min(120, Math.round(higher.hi)))}>
          {t("tryTenure", lang).replace("{t}", localizeTenure(higher.tenure, lang).toLowerCase()).replace("{r}", higher.rate_text)} →
        </button>
      ) : null}
      {rows.length > 1 && !monthly ? (
        <>
          <button type="button" class="chip best" aria-expanded={compare} onClick={() => setCompare(!compare)}>
            {t("compareTenures", lang)}
          </button>
          {compare ? (
            <div class="tbl-scroll">
              <table class="cmp calc-cmp">
                <thead>
                  <tr>
                    <th scope="col">{t("calcMonths", lang)}</th>
                    <th scope="col" class="num">{t("colRate", lang)}</th>
                    <th scope="col" class="num">{t("calcMaturity", lang)}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ m, b }) => (
                    <tr key={m} class={m === months ? "on" : ""} onClick={() => setMonths(m)}>
                      <td>
                        <button type="button" class="row-pick" aria-pressed={m === months}>
                          {m} {t("monthsShort", lang)}
                        </button>
                      </td>
                      <td class="num">
                        {b.rate_text} <CiteBtn n={b.cite ?? card.data.citation_n} onCite={onCite} />
                      </td>
                      <td class="num">{inr(fdMaturity(amount, b.rate, m, b.n))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      ) : null}
      <RateUsed band={band} card={card} lang={lang} onCite={onCite} simple={!monthly && band?.n === 0} />
    </div>
  );
}

/** The headline figure of a rate answer: big rate (or amount), its tenure band, the effective date and its source. */
export function RateHighlight({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  const d = card.data;
  const eff = d.effective ? (d.effective.startsWith("Effective") || d.effective.includes("से लागू") ? d.effective : formatEffective(d.effective, lang)) : "";
  return (
    <div class="card rate-hl" role="group" aria-label={d.label}>
      <span class="rl">{d.label}</span>
      <div class="rv">
        <b>{d.value}</b>
        {d.unit ? <span>{d.unit}</span> : null}
      </div>
      <span class="rt">
        {stripMarkdown(localizeTenure(d.tenure, lang))}
        {d.other ? ` · ${stripMarkdown(d.other)}` : ""}
      </span>
      <span class="hl-foot">
        {d.yield ? <span class="badge">{d.yield}</span> : null}
        {eff ? <span class="badge eff">{eff}</span> : null}
      </span>
      {d.cite ? (
        <button type="button" class="hl-src" onClick={() => onCite(d.cite)}>
          {t("viewTable", lang)} <IExternal />
        </button>
      ) : null}
    </div>
  );
}

function CiteBtn({ n, onCite }: { n: number | null | undefined; onCite: (n: number) => void }) {
  if (!n) return null;
  return (
    <button type="button" class="cite" onClick={() => onCite(n)} aria-label={`Source ${n}`}>
      {n}
    </button>
  );
}

function CiteList({ cites, cite, onCite }: { cites?: number[] | null; cite?: number | null; onCite: (n: number) => void }) {
  const list = cites?.length ? cites : cite ? [cite] : [];
  if (!list.length) return null;
  return (
    <>
      {list.map((n) => (
        <CiteBtn key={n} n={n} onCite={onCite} />
      ))}
    </>
  );
}

export function Comparison({ card, onCite, lang = "en" }: { card: Card; onCite: (n: number) => void; lang?: Lang }) {
  const cols: string[] = card.data.columns ?? [];
  const src = card.data.source as { title?: string; url?: string; effective?: string; n?: number | null; cite?: number | null } | undefined;
  const srcCite = src?.n ?? src?.cite;
  const srcId = useId();
  return (
    <div class="card tbl-card">
      <h4>{card.title}</h4>
      <div class="tbl-scroll">
        <table class="cmp" aria-describedby={src ? srcId : undefined}>
          <thead>
            <tr>
              <th scope="col">{card.data.first_column ? renderInline(stripSourceIds(card.data.first_column)) : ""}</th>
              {cols.map((c, idx) => (
                <th key={idx} scope="col">{renderInline(stripSourceIds(c))}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(card.data.rows ?? []).map((r: any, rIdx: number) => (
              <tr key={rIdx} class={r.highlight ? "hl" : undefined}>
                <th scope="row">{renderInline(localizeTenure(stripSourceIds(r.label), lang))}</th>
                {(r.cells ?? []).map((c: any, cIdx: number) => {
                  const txt = stripSourceIds(c.text);
                  return (
                    <td key={cIdx} class={isNumericCell(txt) ? "num" : "wrap"}>
                      {renderInline(txt)} {!src ? <CiteList cites={c.cites} cite={c.cite} onCite={onCite} /> : null}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {src ? (
        <div class="cmp-src fine" id={srcId}>
          {t("sourceLbl", lang)}:{" "}
          {src.url ? (
            <a href={src.url} target="_blank" rel="noopener noreferrer">{src.title || src.url}</a>
          ) : (
            <span>{src.title}</span>
          )}
          {srcCite ? <> <CiteBtn n={srcCite} onCite={onCite} /></> : null}
          {src.effective ? ` · ${formatEffective(src.effective, lang)}` : ""}
        </div>
      ) : null}
    </div>
  );
}

/** Shared table card renderer (`card.type === "table"`). Supports both string[][] rows and structured { cells, cite, highlight } rows. */
export function TableCard({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  const d = (card.data ?? {}) as TableCardData;
  const cols = d.columns ?? [];
  const rows = d.rows ?? [];
  const srcId = useId();
  if (!cols.length && !rows.length) return null;
  const hl = typeof d.highlight_row === "number" ? d.highlight_row : -1;
  const getCellText = (cell: TableCell | undefined): string =>
    cell == null ? "" : typeof cell === "string" ? cell : cell.text ?? "";
  const isSrcTable = rows.some((r) => !Array.isArray(r));
  const firstRowCells = rows.length ? (Array.isArray(rows[0]) ? rows[0] : rows[0].cells ?? []) : [];
  const srcCite = d.source?.n ?? d.source?.cite;
  return (
    <div class="card tbl-card" role="group" aria-label={card.title || d.caption || "Table"}>
      {card.title ? <h4>{card.title}</h4> : null}
      <div class="tbl-scroll">
        <table class={isSrcTable ? "cmp tbl-std src" : "cmp tbl-std"} aria-describedby={d.source ? srcId : undefined}>
          {d.caption ? <caption class="tbl-cap">{renderInline(stripSourceIds(d.caption))}</caption> : null}
          {cols.length ? (
            <thead>
              <tr>
                {cols.map((c, i) => (
                  <th key={i} scope="col" class={firstRowCells.length && isNumericCell(getCellText(firstRowCells[i])) ? "num" : ""}>
                    {renderInline(stripSourceIds(c))}
                  </th>
                ))}
              </tr>
            </thead>
          ) : null}
          <tbody>
            {rows.map((r, rIdx) => {
              const isObj = !Array.isArray(r);
              const cells = isObj ? r.cells ?? [] : r;
              const isHl = (isObj && !!r.highlight) || rIdx === hl;
              const rowCite = isObj ? r.cite : null;
              return (
                <tr key={rIdx} class={isHl ? "hl" : undefined}>
                  {cells.map((cell, cIdx) => {
                    const txt = stripSourceIds(getCellText(cell));
                    const num = cIdx > 0 && isNumericCell(txt);
                    const isLast = cIdx === cells.length - 1;
                    return cIdx === 0 ? (
                      <th key={cIdx} scope="row">{renderInline(localizeTenure(txt, lang))}</th>
                    ) : (
                      <td key={cIdx} class={num ? "num" : "wrap"}>
                        {renderInline(txt)}
                        {isLast && rowCite ? <> <CiteBtn n={rowCite} onCite={onCite} /></> : null}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {d.notes?.length ? (
        <ul class="tbl-notes fine">
          {d.notes.map((n, i) => {
            const text = typeof n === "string" ? n : n.text;
            const noteCite = typeof n === "string" ? null : n.cite;
            return (
              <li key={i}>
                {renderInline(stripSourceIds(text))}
                {noteCite ? <> <CiteBtn n={noteCite} onCite={onCite} /></> : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {d.source ? (
        <div class="cmp-src fine" id={srcId}>
          {t("sourceLbl", lang)}:{" "}
          {d.source.url ? (
            <a href={d.source.url} target="_blank" rel="noopener noreferrer">{d.source.title || d.source.url}</a>
          ) : d.source.title ? (
            <span>{d.source.title}</span>
          ) : null}
          {srcCite ? <> <CiteBtn n={srcCite} onCite={onCite} /></> : null}
          {d.source.effective ? ` · ${formatEffective(d.source.effective, lang)}` : ""}
        </div>
      ) : null}
    </div>
  );
}

/** Conditions that change the answer for some customers, each with its source. */
export function Conditions({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  return (
    <div class="card cond" role="note" aria-label={t("conditions", lang)}>
      <h4>{card.title || t("conditions", lang)}</h4>
      <ul>
        {(card.data?.items ?? []).map((item: any, idx: number) => (
          <li key={idx}>
            {renderInline(stripSourceIds(item.text))} <CiteBtn n={item.cite} onCite={onCite} />
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Shared schedule / amortisation table for CalcResultCard. */
function ScheduleTable({ rows, lang }: { rows: ScheduleRow[]; lang: Lang }) {
  const [open, setOpen] = useState(false);
  if (!rows.length) return null;
  const hasClosing = rows.some((r) => r.closing != null);
  const hasRate = rows.some((r) => r.rate_pct != null);
  const hasPrincipal = rows.some((r) => r.principal != null);
  return (
    <details class="calc-sched" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>{open ? t("scheduleHide", lang) : t("scheduleShow", lang)} ({rows.length})</summary>
      <div class="tbl-scroll">
        <table class="cmp sched-tbl">
          <thead>
            <tr>
              <th scope="col">{t("colPeriod", lang)}</th>
              {hasPrincipal ? <th scope="col" class="num">{t("colPrincipal", lang)}</th> : null}
              {hasRate ? <th scope="col" class="num">{t("colRate", lang)}</th> : null}
              <th scope="col" class="num">{t("colInterest", lang)}</th>
              {hasClosing ? <th scope="col" class="num">{t("colClosing", lang)}</th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <th scope="row">{r.label || String(r.period)}</th>
                {hasPrincipal ? <td class="num">{r.principal != null ? inr(r.principal) : "—"}</td> : null}
                {hasRate ? <td class="num">{r.rate_pct != null ? `${r.rate_pct.toFixed(2)}%` : "—"}</td> : null}
                <td class="num">{inr(r.interest)}</td>
                {hasClosing ? <td class="num">{r.closing != null ? inr(r.closing) : "—"}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** Map backend calculator kinds onto the four interactive slider families ("" = static card). */
export function normaliseCalcKind(kind: string): "fd" | "rd" | "emi" | "savings" | "" {
  if (kind === "fd" || kind === "fd_cumulative" || kind === "fd_payout") return "fd";
  if (kind === "rd" || kind === "rd_goal") return "rd";
  if (kind === "emi") return "emi";
  if (kind === "savings" || kind === "savings_interest") return "savings";
  return "";
}

/** The same loan over a few tenures, at the amount and rate now on the sliders: what the answer's text does not list. */
function LoanTenures({ amount, rate, months, years, lang }: { amount: number; rate: number; months: number; years: number[]; lang: Lang }) {
  const rows = [...new Set([...years.map((y) => Math.round(y * 12)), months])].sort((a, b) => a - b);
  return (
    <div class="tbl-scroll">
      <table class="cmp calc-cmp">
        <thead>
          <tr>
            <th scope="col">{t("colPeriod", lang)}</th>
            <th scope="col" class="num">{t("emiLbl", lang)}</th>
            <th scope="col" class="num">{t("totalInterest", lang)}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((m) => {
            const e = emiCalc(amount, rate, m);
            return (
              <tr key={m} class={m === months ? "on" : undefined}>
                <td>{localizeTenure(m % 12 ? `${m} months` : `${m / 12} years`, lang)}</td>
                <td class="num">{inr(e.emi)}</td>
                <td class="num">{inr(e.totalInterest)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Generic structured calculator result card (`card.type === "calc_result"`). */
export function CalcResultCard({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const res = (card.data ?? {}) as CalcResult;
  const inter = res.interactive;
  // Backend calculators name kinds by calculator (fd_cumulative, rd_goal, savings_interest…); map them to slider families.
  const kind = normaliseCalcKind(inter?.kind ?? res.calculator ?? "");
  const isFd = kind === "fd";
  const isRd = kind === "rd";
  const isEmi = kind === "emi";
  const isSav = kind === "savings";

  const [cat, setCat] = useState<string>(inter?.category ?? res.inputs?.category ?? "regular");
  const [payoutMode, setPayoutMode] = useState<"cumulative" | "quarterly" | "monthly">(
    (inter?.mode as any) || (res.calculator === "fd_payout" ? "monthly" : "cumulative"),
  );
  const [rdMode, setRdMode] = useState<"save" | "goal">(inter?.mode === "goal" || res.calculator === "rd_goal" ? "goal" : "save");
  const [amount, setAmount] = useState<number>(Number(inter?.amount ?? res.inputs?.amount ?? res.inputs?.principal ?? res.inputs?.balance ?? 100000));
  const [monthly, setMonthly] = useState<number>(Number(inter?.monthly ?? res.inputs?.monthly ?? 5000));
  const [target, setTarget] = useState<number>(Number(inter?.target ?? res.inputs?.target ?? 100000));
  const [months, setMonths] = useState<number>(Math.max(1, Math.round(Number(inter?.months ?? res.inputs?.months ?? 12))));
  const [rate, setRate] = useState<number>(Number(inter?.rate ?? res.rate_used?.value ?? res.inputs?.rate ?? 7.25));

  // Track whether user touched interactive controls; if not, display exact backend summary/schedule verbatim.
  const [dirty, setDirty] = useState(false);

  const fdTable: RateBand[] | undefined =
    isFd && cat === "senior" && inter?.table_senior?.length
      ? inter.table_senior
      : isFd && payoutMode === "monthly" && inter?.table_monthly?.length
        ? inter.table_monthly
        : inter?.table;
  const rdTable: RateBand[] | undefined = isRd && cat === "senior" && inter?.table_senior?.length ? inter.table_senior : inter?.table;
  const activeBand = isFd ? bandFor(fdTable, months) : isRd ? bandFor(rdTable, months) : null;

  const live = useMemo(() => {
    if (!dirty || !inter) return null;
    if (isFd) {
      const r = activeBand?.rate ?? rate;
      const comp = activeBand?.n ?? inter.compounding ?? res.rate_used?.compounding ?? 4;
      if (payoutMode === "cumulative") {
        const mat = fdMaturity(amount, r, months, comp);
        return {
          kpis: [
            { label: t("calcMaturity", lang), value: inr(mat) },
            { label: t("calcInterest", lang), value: inr(mat - amount) },
            { label: t("colRate", lang), value: `${r.toFixed(2)}% p.a.` },
          ],
          principal: amount,
          interest: mat - amount,
          ratePct: r,
          schedule: res.schedule ?? [],
        };
      }
      const isPublishedMonthly = payoutMode === "monthly" && !!inter.table_monthly?.length;
      const pay = fdPayout(amount, r, payoutMode, { isPublishedMonthlyRate: isPublishedMonthly });
      const perYear = payoutMode === "monthly" ? pay * 12 : pay * 4;
      return {
        kpis: [
          { label: payoutMode === "monthly" ? t("monthlyPayout", lang) : t("quarterlyPayout", lang), value: inr(pay) },
          { label: t("yearlyPayout", lang), value: inr(perYear) },
          { label: t("colRate", lang), value: `${r.toFixed(2)}% p.a.` },
        ],
        principal: amount,
        interest: (perYear * months) / 12,
        ratePct: r,
        schedule: res.schedule ?? [],
      };
    }
    if (isRd) {
      const r = activeBand?.rate ?? rate;
      if (rdMode === "goal") {
        const g = rdGoalMonthly(target, r, months);
        return {
          kpis: [
            { label: t("rdNeed", lang), value: inr(g.monthly) },
            { label: t("rdPaidIn", lang), value: inr(g.paidIn) },
            { label: t("calcInterest", lang), value: inr(g.interest) },
          ],
          principal: g.paidIn,
          interest: g.interest,
          ratePct: r,
          schedule: res.schedule ?? [],
        };
      }
      const m = rdMaturity(monthly, r, months);
      return {
        kpis: [
          { label: t("calcMaturity", lang), value: inr(m.maturity) },
          { label: t("rdPaidIn", lang), value: inr(m.principal) },
          { label: t("calcInterest", lang), value: inr(m.interest) },
        ],
        principal: m.principal,
        interest: m.interest,
        ratePct: r,
        schedule: res.schedule ?? [],
      };
    }
    if (isEmi) {
      const e = emiCalc(amount, rate, months);
      return {
        kpis: [
          { label: t("emiLbl", lang), value: inr(e.emi) },
          { label: t("totalInterest", lang), value: inr(e.totalInterest) },
          { label: t("totalPayable", lang), value: inr(e.totalPayable) },
        ],
        principal: amount,
        interest: e.totalInterest,
        ratePct: rate,
        schedule: e.schedule,
      };
    }
    if (isSav) {
      const s = savingsInterestCalc(amount, inter.slabs?.length ? inter.slabs : DEFAULT_SAVINGS_SLABS);
      return {
        kpis: [
          { label: t("annualInt", lang), value: inr(s.annualInterest) },
          { label: t("monthlyInt", lang), value: inr(s.monthlyInterest) },
          { label: t("effRate", lang), value: `${s.effectiveRate.toFixed(2)}%` },
        ],
        principal: amount,
        interest: s.annualInterest,
        ratePct: s.effectiveRate,
        schedule: s.schedule,
      };
    }
    return null;
  }, [dirty, inter, isFd, isRd, isEmi, isSav, activeBand, amount, monthly, target, months, rate, payoutMode, rdMode, lang, res.rate_used?.compounding, res.schedule]);

  // Build initial KPIs from backend `summary`.
  const s = res.summary ?? {};
  const initKpis: { label: string; value: string }[] = [];
  if (s.emi != null) initKpis.push({ label: t("emiLbl", lang), value: inr(Number(s.emi)) });
  if (s.monthly_payout != null) initKpis.push({ label: t("monthlyPayout", lang), value: inr(Number(s.monthly_payout)) });
  if (s.quarterly_payout != null) initKpis.push({ label: t("quarterlyPayout", lang), value: inr(Number(s.quarterly_payout)) });
  if (s.monthly_payout == null && s.quarterly_payout == null && s.periodic_payout != null) {
    const label =
      s.payout_frequency === "quarterly"
        ? t("quarterlyPayout", lang)
        : s.payout_frequency === "monthly"
          ? t("monthlyPayout", lang)
          : "Periodic payout";
    initKpis.push({ label, value: inr(Number(s.periodic_payout)) });
  }
  if (s.monthly_needed != null) initKpis.push({ label: t("rdNeed", lang), value: inr(Number(s.monthly_needed)) });
  if (s.maturity != null) initKpis.push({ label: t("calcMaturity", lang), value: inr(Number(s.maturity)) });
  if (s.annual_interest != null) initKpis.push({ label: t("annualInt", lang), value: inr(Number(s.annual_interest)) });
  if (s.monthly_interest != null) initKpis.push({ label: t("monthlyInt", lang), value: inr(Number(s.monthly_interest)) });
  if (s.total_interest != null) initKpis.push({ label: t("totalInterest", lang), value: inr(Number(s.total_interest)) });
  if (s.total_payable != null) initKpis.push({ label: t("totalPayable", lang), value: inr(Number(s.total_payable)) });
  const effRate = s.effective_rate ?? s.effective_rate_pct;
  if (effRate != null) initKpis.push({ label: t("effRate", lang), value: `${Number(effRate).toFixed(2)}%` });
  if (s.max_loan != null) initKpis.push({ label: "Max loan", value: inr(Number(s.max_loan)) });
  if (s.maturity_date) initKpis.push({ label: "Maturity date", value: String(s.maturity_date) });

  if (res.kpis?.length) initKpis.splice(0, initKpis.length, ...res.kpis.map((k) => ({ label: k.label[lang] ?? k.label.en, value: k.value })));

  // Generic fallback for newer calculator kinds (expression, loan_prepayment, post_tax_return, effective_yield, real_return, etc.)
  const genericSummary = initKpis.length === 0;
  if (genericSummary) {
    const humanize = (k: string) =>
      k
        .replace(/_pct$/, "")
        .replace(/_/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase());
    const fmtGeneric = (k: string, v: any): string => {
      if (typeof v === "number") {
        if (k.endsWith("_pct")) return `${v.toFixed(2)}%`;
        if (k.includes("month") || k === "compounding" || k === "count") return String(v);
        if (k === "result" && res.calculator === "expression") return v.toLocaleString("en-IN", { maximumFractionDigits: 6 });
        if (Math.abs(v) >= 1000) return formatInr(v, 0);
        return formatInr(v, Math.abs(v % 1) > 1e-6 ? 2 : 0);
      }
      return String(v);
    };
    const entries = Object.entries(s).filter(
      ([k, v]) =>
        v != null &&
        typeof v !== "object" &&
        k !== "label" &&
        k !== "mode" &&
        k !== "payout_frequency" &&
        !(res.calculator === "expression" && k === "expression"),
    );
    const priority = [
      "result",
      "interest_saved",
      "months_saved",
      "net_saving",
      "new_emi",
      "original_emi",
      "post_tax_yield_pct",
      "net_interest",
      "tax",
      "real_rate_pct",
      "post_tax_real_rate_pct",
      "annualised_effective_yield_pct",
      "new_months",
    ];
    const rank = (k: string) => {
      const i = priority.indexOf(k);
      return i === -1 ? priority.length : i;
    };
    entries.sort(([a], [b]) => rank(a) - rank(b));
    for (const [k, v] of entries) {
      initKpis.push({ label: humanize(k), value: fmtGeneric(k, v) });
    }
  }

  const kpis = live ? live.kpis : initKpis.slice(0, genericSummary ? 4 : 3);
  const exprSteps: string[] = Array.isArray(s.steps) ? s.steps.filter((x: any) => typeof x === "string") : [];
  const splitPrincipal = live ? live.principal : Number(s.total_principal ?? s.principal ?? res.inputs?.amount ?? res.inputs?.principal ?? res.inputs?.balance ?? 0);
  const splitInterest = live ? live.interest : Number(s.total_interest ?? s.annual_interest ?? s.interest ?? 0);
  const showDonut = !genericSummary && splitPrincipal > 0 && splitInterest > 0;
  const schedule = live ? live.schedule : res.schedule ?? [];
  const ts = res.tax_and_safety;
  const ru = res.rate_used;
  // A loan shows one main figure and a table of tenures; the answer already says the rest.
  const given = (res.alternatives ?? []).flatMap((a) => (a.years ? [a.years] : []));
  const startYears = Math.max(1, Math.round(Number(inter?.months ?? 12) / 12));
  const tenures = given.length ? [...given, startYears] : (startYears >= 10 ? [-5, 0, 5] : [-2, -1, 0]).map((d) => startYears + d).filter((y) => y >= 1 && y <= 30);

  return (
    <div class="card calc calc-res" role="group" aria-label={calcText(res.title || card.title, lang)}>
      <h4>{calcText(res.title || card.title, lang)}</h4>

      {/* Interactive toggles */}
      {isFd && inter?.table_senior?.length ? (
        <CategoryToggle value={cat} onChange={(v) => (setCat(v), setDirty(true))} lang={lang} />
      ) : isRd && inter?.table_senior?.length ? (
        <CategoryToggle value={cat} onChange={(v) => (setCat(v), setDirty(true))} lang={lang} />
      ) : null}

      {isFd ? (
        <div class="seg" role="radiogroup" aria-label={t("payoutMode", lang)}>
          {(["cumulative", "quarterly", "monthly"] as const).map((m) => (
            <button key={m} type="button" role="radio" aria-checked={payoutMode === m} class={payoutMode === m ? "on" : ""} onClick={() => (setPayoutMode(m), setDirty(true))}>
              {m === "cumulative" ? t("cumulative", lang) : m === "quarterly" ? t("quarterlyPayout", lang) : t("monthlyShort", lang)}
            </button>
          ))}
        </div>
      ) : null}

      {isRd ? (
        <div class="seg" role="radiogroup" aria-label={t("payoutMode", lang)}>
          {(["save", "goal"] as const).map((m) => (
            <button key={m} type="button" role="radio" aria-checked={rdMode === m} class={rdMode === m ? "on" : ""} onClick={() => (setRdMode(m), setDirty(true))}>
              {m === "save" ? t("saveMonthly", lang) : t("reachGoal", lang)}
            </button>
          ))}
        </div>
      ) : null}

      {/* Headline KPI tiles */}
      {isEmi && kpis.length ? (
        <div class="calc-main" aria-live="polite">
          <span>{kpis[0].label}</span>
          <b>{kpis[0].value}</b>
        </div>
      ) : kpis.length ? (
        <div class="calc-kpis" aria-live="polite">
          {kpis.map((k, i) => (
            <div key={i} class={i === 0 ? "kpi main" : "kpi"}>
              <span>{k.label}</span>
              <b>{k.value}</b>
            </div>
          ))}
        </div>
      ) : null}

      {exprSteps.length ? (
        <details class="calc-assump fine">
          <summary>{s.expression ? `${s.expression} — steps` : "Steps"}</summary>
          <ul>
            {exprSteps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ul>
        </details>
      ) : null}

      {/* Principal vs interest SVG donut */}
      {showDonut && !isEmi ? (
        <SplitDonut
          principal={splitPrincipal}
          interest={splitInterest}
          lang={lang}
          pLabel={isSav ? t("balanceLbl", lang).replace(" (₹)", "") : t("principalLbl", lang)}
        />
      ) : null}

      {/* Tax & DICGC safety badges */}
      {ts && (ts.dicgc_covered != null || ts.estimated_tds != null || ts.tds_threshold != null) ? (
        <div class="calc-badges">
          {ts.dicgc_covered === true ? <span class="badge ok">{t("dicgcOk", lang)}</span> : null}
          {ts.dicgc_covered === false && ts.dicgc_excess ? (
            <span class="badge warn">{t("dicgcExcess", lang).replace("{amt}", inr(ts.dicgc_excess))}</span>
          ) : null}
          {ts.estimated_tds != null ? (
            ts.estimated_tds > 0 ? (
              <span class="badge warn">{t("tdsLabel", lang)}: {inr(ts.estimated_tds)}{ts.tds_rate ? ` (${tdsPct(ts.tds_rate)}%)` : ""}</span>
            ) : (
              <span class="badge ok">{t("tdsNil", lang)}</span>
            )
          ) : null}
        </div>
      ) : null}

      {/* Interactive sliders for supported calculator kinds */}
      {inter && (isFd || isRd || isEmi || isSav) ? (
        <div class="calc-controls">
          {isFd ? (
            <>
              <NumberSlider label={t("calcAmount", lang)} value={amount} min={inter.min_amount ?? 1000} max={inter.max_amount ?? RETAIL_FD_MAX} step={1000} prefix="₹" showHint onChange={(v) => (setAmount(v), setDirty(true))} />
              <NumberSlider label={t("calcMonths", lang)} value={months} min={payoutMode === "monthly" ? 4 : 1} max={120} step={1} unit={t("monthsShort", lang)} onChange={(v) => (setMonths(v), setDirty(true))} />
            </>
          ) : null}
          {isRd ? (
            <>
              {rdMode === "goal" ? (
                <NumberSlider label={t("rdTarget", lang)} value={target} min={1000} max={10000000} step={1000} prefix="₹" showHint onChange={(v) => (setTarget(v), setDirty(true))} />
              ) : (
                <NumberSlider label={t("rdMonthly", lang)} value={monthly} min={100} max={500000} step={100} prefix="₹" showHint onChange={(v) => (setMonthly(v), setDirty(true))} />
              )}
              <NumberSlider label={t("rdMonths", lang)} value={months} min={3} max={120} step={1} unit={t("monthsShort", lang)} onChange={(v) => (setMonths(v), setDirty(true))} />
            </>
          ) : null}
          {isEmi ? (
            <>
              <NumberSlider label={t("loanAmount", lang)} value={amount} min={10000} max={inter.max_amount ?? 100000000} step={10000} prefix="₹" showHint onChange={(v) => (setAmount(v), setDirty(true))} />
              <NumberSlider label={t("annualRate", lang)} value={rate} min={inter.rate_min ?? 0} max={inter.rate_max ?? 40} step={0.25} unit="%" onChange={(v) => (setRate(v), setDirty(true))} />
              <NumberSlider label={t("calcMonths", lang)} value={months} min={1} max={360} step={1} unit={t("monthsShort", lang)} onChange={(v) => (setMonths(v), setDirty(true))} />
              <LoanTenures amount={amount} rate={rate} months={months} years={tenures} lang={lang} />
            </>
          ) : null}
          {isSav ? (
            <NumberSlider label={t("balanceLbl", lang)} value={amount} min={0} max={inter.max_amount ?? 100000000} step={5000} prefix="₹" showHint onChange={(v) => (setAmount(v), setDirty(true))} />
          ) : null}
        </div>
      ) : null}

      {/* Alternatives: more to earn on a deposit, or the same loan at other rates and tenures */}
      {res.alternatives?.length && !isEmi ? (
        <div class="calc-alt" role="note">
          <span class="tag">{t(res.alternatives.some((a) => a.gain != null) ? "earnMore" : "otherOptions", lang)}</span>
          {res.alternatives.map((alt, i) => (
            <div key={i} class="calc-alt-row">
              <div>
                <b>{renderInline(calcText(stripSourceIds(alt.label), lang))}</b>
                {alt.detail ? <div class="fine" style={{ marginTop: "1px" }}>{renderInline(calcText(stripSourceIds(alt.detail), lang))}</div> : null}
              </div>
              {alt.gain != null ? <span class="badge ok">{typeof alt.gain === "number" ? `+${inr(alt.gain)}` : alt.gain}</span> : null}
            </div>
          ))}
        </div>
      ) : null}

      {/* Collapsible schedule / amortisation */}
      {isEmi ? null : <ScheduleTable rows={schedule} lang={lang} />}

      {/* RateUsed footer with citation chip */}
      {ru ? (
        <p class="fine">
          {t("rateUsed", lang)}: <b>{live ? `${live.ratePct.toFixed(2)}%` : ru.text}</b>
          {ru.tenure_band ? ` (${localizeTenure(ru.tenure_band, lang)})` : ""}
          {ru.source?.n ? <> <CiteBtn n={ru.source.n} onCite={onCite} /></> : null}
          {ru.effective || ru.source?.effective ? ` · ${formatEffective(ru.effective || ru.source?.effective, lang)}` : ""}
        </p>
      ) : null}

      {res.assumptions?.length ? (
        <details class="calc-assump fine">
          <summary>{t("assumptions", lang)}</summary>
          <ul>
            {res.assumptions.map((a, i) => (
              <li key={i}>{renderInline(calcText(stripSourceIds(a), lang))}</li>
            ))}
            {(isEmi ? res.alternatives ?? [] : []).filter((a) => !a.years).map((a) => (
              <li key={a.label}>
                {calcText(a.label, lang)}: {calcText(a.detail ?? "", lang)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {res.disclaimer ? <p class="fine calc-disc">{renderInline(calcText(stripSourceIds(res.disclaimer), lang))}</p> : null}
    </div>
  );
}

export function ListCard({ card, onCite }: { card: Card; onCite: (n: number) => void }) {
  const items = card.data.items ?? [];
  const Tag = card.type === "steps" ? "ol" : "ul";
  const list = (
    <Tag class={card.type === "steps" ? "steps" : "check"}>
      {items.map((i: any, idx: number) => (
        <li key={idx}>
          {renderInline(stripSourceIds(i.text))} <CiteList cites={i.cites} cite={i.cite} onCite={onCite} />
        </li>
      ))}
    </Tag>
  );
  if (card.data.collapsed) {
    return (
      <details class="card fold">
        <summary>
          <h4>{card.title}</h4>
        </summary>
        {list}
      </details>
    );
  }
  return (
    <div class="card">
      <h4>{card.title}</h4>
      {list}
    </div>
  );
}

export function Channels({ card, onAction }: { card: Card; onAction: (a: ActionButton) => void }) {
  const iconFor = (id: string, label: string) => {
    const s = `${id} ${label}`.toLowerCase();
    if (s.includes("cyber") || s.includes("1930")) return <IShield />;
    if (s.includes("call") || s.includes("care") || s.includes("phone") || s.includes("helpline")) return <IHeadset />;
    return <IPhone />;
  };
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="actions">
        {(card.data.items ?? []).map((c: any) => (
          <a key={c.id || c.url} class="btn channel" href={c.url} target="_blank" rel="noopener noreferrer" onClick={() => onAction({ id: c.id, label: c.label, url: c.url, kind: "channel" })}>
            <span class="ch-ico" aria-hidden="true">{iconFor(c.id || "", c.label || "")}</span>
            <span class="ch-txt">
              {c.label}
              {c.hint ? <small style={{ display: "block", fontWeight: 400, color: "var(--sa-muted)" }}>{c.hint}</small> : null}
            </span>
            <span class="ch-chev" aria-hidden="true"><IChevron /></span>
          </a>
        ))}
      </div>
    </div>
  );
}

/** "Accounts you may be eligible for" in three taps. Never "best for you". */
export function Eligibility({ card, lang, api, sessionId }: { card: Card; lang: Lang; api: SaarthiApi; sessionId: string }) {
  const qs: any[] = card.data.questions ?? [];
  const [step, setStep] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [result, setResult] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  async function pick(qid: string, opt: string) {
    const next = { ...answers, [qid]: opt };
    setAnswers(next);
    if (step + 1 < qs.length) return setStep(step + 1);
    setBusy(true);
    try {
      setResult(await api.eligibility(next, lang, sessionId));
    } finally {
      setBusy(false);
    }
  }

  if (result) {
    return (
      <div class="card">
        <h4>{t("eligTitle", lang)}</h4>
        {result.products.length === 0 ? <p>—</p> : null}
        <div class="results">
          {result.products.map((p: any) => (
            <a key={p.url || p.name} class="result" href={p.url} target="_blank" rel="noopener noreferrer">
              <b>{p.name}</b>
              {p.facts?.map((f: any, idx: number) => (
                <p key={idx}>
                  {f.label}: {f.value}
                </p>
              ))}
            </a>
          ))}
        </div>
        <p class="fine">{result.note}</p>
        <button type="button" class="chip" onClick={() => (setResult(null), setStep(0), setAnswers({}))}>
          {t("restart", lang)}
        </button>
      </div>
    );
  }
  const q = qs[step];
  if (!q) return null;
  return (
    <div class="card" role="group" aria-label={t("eligTitle", lang)}>
      <h4>
        {q.label} <span class="meta">{step + 1}/{qs.length}</span>
      </h4>
      <div class="followups">
        {q.options.map((o: any) => (
          <button key={o.id} type="button" class="chip" disabled={busy} onClick={() => pick(q.id, o.id)}>
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** RD illustration from the cited rate: monthly amount → maturity, or goal → monthly amount needed. */
export function RdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const [goal, setGoal] = useState(card.data.mode === "goal");
  const [monthly, setMonthly] = useState<number>(Number(card.data.monthly ?? 5000));
  const [target, setTarget] = useState<number>(Number(card.data.target ?? 100000));
  const [months, setMonths] = useState<number>(Math.max(3, Math.min(120, Math.round(Number(card.data.months ?? 12)))));
  const [cat, setCat] = useState<string>(card.data.category ?? "regular");
  const table: RateBand[] | undefined = cat === "senior" && card.data.table_senior?.length ? card.data.table_senior : card.data.table;
  const fallback: RateBand = { lo: 0, hi: 1e9, rate: Number(card.data.rate), rate_text: card.data.rate_text, tenure: card.data.tenure ?? "", n: Number(card.data.compounding || 4), cite: card.data.citation_n };
  const rawBand = table?.length ? bandFor(table, months) : fallback;
  const band = rawBand ? { ...rawBand, n: rawBand.n || 4 } : null;
  const calc = useMemo(() => {
    if (!band) return null;
    if (goal) return rdGoalMonthly(target, band.rate, months);
    return rdMaturity(monthly, band.rate, months);
  }, [band, goal, target, monthly, months]);
  const totalOut = goal ? target : (calc as { maturity: number } | null)?.maturity ?? 0;
  const paidIn = goal ? (calc as { paidIn: number } | null)?.paidIn ?? 0 : (calc as { principal: number } | null)?.principal ?? 0;
  return (
    <div class="card calc" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="seg" role="radiogroup" aria-label={t("payoutMode", lang)}>
        <button type="button" role="radio" aria-checked={!goal} class={!goal ? "on" : ""} onClick={() => setGoal(false)}>
          {t("saveMonthly", lang)}
        </button>
        <button type="button" role="radio" aria-checked={goal} class={goal ? "on" : ""} onClick={() => setGoal(true)}>
          {t("reachGoal", lang)}
        </button>
      </div>
      {card.data.table_senior?.length ? <CategoryToggle value={cat} onChange={setCat} lang={lang} /> : null}
      {goal ? (
        <NumberSlider label={t("rdTarget", lang)} value={target} min={1000} max={10000000} step={1000} prefix="₹" showHint onChange={setTarget} />
      ) : (
        <NumberSlider label={t("rdMonthly", lang)} value={monthly} min={100} max={500000} step={100} prefix="₹" showHint onChange={setMonthly} />
      )}
      <NumberSlider label={t("rdMonths", lang)} value={months} min={3} max={120} step={1} unit={t("monthsShort", lang)} onChange={setMonths} />
      {band && calc ? (
        <div class="calc-out" aria-live="polite">
          <div class="calc-total">
            <b>{inr(goal ? (calc as { monthly: number }).monthly : totalOut)}</b>
            <span>{goal ? t("rdNeed", lang) : t("calcMaturity", lang)}</span>
            <span class="split" aria-hidden="true">
              <i style={{ width: `${totalOut > 0 ? Math.round((paidIn / totalOut) * 100) : 0}%` }} />
            </span>
            <span class="legend">
              <span>
                <i class="dep" /> {t("rdPaidIn", lang)} {inr(paidIn)}
              </span>
              <span>
                <i class="int" /> {t("calcInterest", lang)} {inr(totalOut - paidIn)}
              </span>
            </span>
          </div>
        </div>
      ) : null}
      <RateUsed band={band} card={card} lang={lang} onCite={onCite} />
    </div>
  );
}

/** Product tiles from a guided journey: cited facts, AU's own start button and the product page. */
export function Products({ card, lang, onCite, onAction }: { card: Card; lang: Lang; onCite: (n: number) => void; onAction: (b: ActionButton) => void }) {
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="tiles">
        {(card.data.items ?? []).map((it: any) => (
          <div key={it.name} class="tile">
            <b>{it.name}</b>
            {(it.facts ?? []).map((f: any, idx: number) => (
              <p key={idx}>
                {f.label ? <span class="meta">{f.label}: </span> : null}
                {renderInline(stripSourceIds(f.text))} <CiteBtn n={f.cite} onCite={onCite} />
              </p>
            ))}
            <div class="btn-row">
              {it.start ? (
                <a class="btn primary" href={it.start.url} target="_blank" rel="noopener noreferrer" onClick={() => onAction(it.start)}>
                  {it.start.label} <IExternal />
                </a>
              ) : null}
              {it.learn ? (
                <a class="btn" href={it.learn.url} target="_blank" rel="noopener noreferrer" onClick={() => onAction(it.learn)}>
                  {t("openPage", lang)} <IExternal />
                </a>
              ) : null}
            </div>
          </div>
        ))}
      </div>
      {(card.data.items ?? []).some((it: any) => it.start) ? <p class="fine">{t("opensAu", lang)}</p> : null}
      {card.data.note ? <p class="fine">{renderInline(stripSourceIds(card.data.note))}</p> : null}
    </div>
  );
}

/** The list of guided journeys (goal picker). */
export function JourneyList({ card, onStart }: { card: Card; onStart: (id: string) => void }) {
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="prompts">
        {(card.data.items ?? []).map((j: any) => (
          <button key={j.id} type="button" class="chip prompt journey" onClick={() => onStart(j.id)}>
            {j.title}
          </button>
        ))}
      </div>
    </div>
  );
}

/** A guided journey: one question at a time, tap answers only (no typing, no personal details). */
export function Journey({
  card,
  lang,
  api,
  sessionId,
  onResult,
}: {
  card: Card;
  lang: Lang;
  api: SaarthiApi;
  sessionId: string;
  onResult: (a: Answer) => void;
}) {
  const steps: any[] = card.data.steps ?? [];
  const known: Record<string, string> = card.data.known ?? {};
  const [answers, setAnswers] = useState<Record<string, string>>(known);
  const [step, setStep] = useState(() => nextStep(steps, known));
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (steps.length && step >= steps.length) void finish(answers); // the chat had already answered every step
  }, []);

  function pick(qid: string, opt: string) {
    const next = { ...answers, [qid]: opt };
    setAnswers(next);
    const at = nextStep(steps, next);
    if (at < steps.length) return setStep(at);
    return finish(next);
  }

  async function finish(next: Record<string, string>) {
    setBusy(true);
    setErr("");
    try {
      onResult(await api.journey(card.data.id, next, lang, sessionId));
      setDone(true);
    } catch {
      setErr(t("errGeneric", lang));
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div class="card" role="group" aria-label={card.title}>
        <h4>{card.title}</h4>
        <p class="meta">
          {steps.map((s) => s.options.find((o: any) => o.id === answers[s.id])?.label).filter(Boolean).join(" · ")}
        </p>
        <button type="button" class="chip" onClick={() => (setDone(false), setStep(0), setAnswers({}))}>
          {t("restart", lang)}
        </button>
      </div>
    );
  }
  const q = steps[step];
  if (!q) return null;
  return (
    <div class="card journey-card" role="group" aria-label={card.title}>
      <div class="journey-head">
        <span class="tag">{t("guided", lang)}</span>
        <span class="meta">
          {step + 1}/{steps.length}
        </span>
      </div>
      <h4 id={`jq-${card.data.id}-${step}`}>{q.label}</h4>
      <div class="followups" role="group" aria-labelledby={`jq-${card.data.id}-${step}`}>
        {q.options.map((o: any) => (
          <button key={o.id} type="button" class="chip" disabled={busy} aria-pressed={answers[q.id] === o.id} onClick={() => pick(q.id, o.id)}>
            {o.label}
          </button>
        ))}
      </div>
      {step > 0 ? (
        <button type="button" class="link-btn" disabled={busy} onClick={() => setStep(step - 1)}>
          ← {t("back", lang)}
        </button>
      ) : null}
      {busy ? <p class="meta" role="status">…</p> : null}
      {err ? (
        <p class="notice" role="alert">
          {err}
        </p>
      ) : null}
    </div>
  );
}
