import { useMemo, useState } from "preact/hooks";
import { bandFor, bestBand, fdMaturity, stripSourceIds } from "./logic";
import type { RateBand } from "./logic";
import type { SaarthiApi } from "../api";
import { t } from "../i18n";
import type { ActionButton, Answer, Card, Lang } from "../types";
import { IChevron, IExternal, IHeadset, IPhone, IShield } from "./icons";

const inr = (n: number) => "₹" + Math.round(n).toLocaleString("en-IN");

/** Typed amount + slider, used by both calculators (large tap target, keyboard and screen-reader friendly). */
function NumberSlider({ label, value, min, max, step, onChange, prefix }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; prefix?: string }) {
  const clamp = (v: number) => Math.min(max, Math.max(min, Number.isFinite(v) ? v : min));
  return (
    <label class="calc-field">
      <span>{label}</span>
      <span class="calc-num">
        {prefix ? <span aria-hidden="true">{prefix}</span> : null}
        <input type="number" inputMode="numeric" min={min} max={max} step={step} value={value} onChange={(e) => onChange(clamp(Number((e.target as HTMLInputElement).value)))} />
      </span>
      <input type="range" min={min} max={max} step={step} value={value} aria-label={label} onInput={(e) => onChange(clamp(Number((e.target as HTMLInputElement).value)))} />
    </label>
  );
}

/** Regular / senior toggle, shown only when the page has both tables. */
function CategoryToggle({ value, onChange, lang }: { value: string; onChange: (v: string) => void; lang: Lang }) {
  return (
    <div class="seg" role="radiogroup" aria-label={t("customerType", lang)}>
      {(["regular", "senior"] as const).map((k) => (
        <button type="button" role="radio" aria-checked={value === k} class={value === k ? "on" : ""} onClick={() => onChange(k)}>
          {t(k, lang)}
        </button>
      ))}
    </div>
  );
}

/** The rate actually used, where it comes from and its date: every calculator shows this. */
function RateUsed({ band, card, lang, onCite, simple }: { band: RateBand | null; card: Card; lang: Lang; onCite: (n: number) => void; simple?: boolean }) {
  if (!band) return <p class="fine">{t("noBand", lang)}</p>;
  return (
    <p class="fine">
      {t("rateUsed", lang)}: <b>{band.rate_text}</b> p.a. ({band.tenure.toLowerCase()}
      {simple ? `, ${t("simpleInt", lang)}` : ""}) <CiteBtn n={band.cite ?? card.data.citation_n} onCite={onCite} />
      {card.data.effective ? ` · ${t("wefShort", lang)} ${card.data.effective}` : ""}
      <br />
      {band.n === 4 ? t("compQ", lang) + " " : band.n === 12 ? t("compM", lang) + " " : ""}
      {t("taxNote", lang)} {card.data.disclaimer}
    </p>
  );
}

/**
 * FD illustration computed in the browser from AU's own table (sent with the answer): amount and tenure in months
 * pick the row, and the compounding AU's annualized yield implies is used (none published → simple interest).
 * Older answers without a table fall back to the single cited rate.
 */
export function FdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const monthly = card.data.mode === "monthly";
  const startMonths = Math.round(Number(card.data.months ?? (card.data.years ?? 1) * 12));
  const [amount, setAmount] = useState<number>(Number(card.data.amount ?? 100000));
  const [months, setMonths] = useState<number>(Math.max(1, Math.min(120, startMonths)));
  const [cat, setCat] = useState<string>(card.data.category ?? "regular");
  const table: RateBand[] | undefined = cat === "senior" && card.data.table_senior?.length ? card.data.table_senior : card.data.table;
  const fallback: RateBand = { lo: 0, hi: 1e9, rate: Number(card.data.rate), rate_text: card.data.rate_text, tenure: card.data.tenure ?? "", n: Number(card.data.compounding ?? 4), cite: card.data.citation_n };
  const band = table?.length ? bandFor(table, months) : fallback;
  const best = bestBand(table);
  // Shown only when another band pays more than the one in use, so 7.60% is never read as the rate for 18 months.
  const higher = best && band && best.rate > band.rate ? best : null;
  const [compare, setCompare] = useState(false);
  // Common tenures plus the one chosen, each priced from its own row of AU's table.
  const rows = table?.length
    ? [...new Set([12, 24, 36, 60, months])]
        .sort((x, y) => x - y)
        .map((m) => ({ m, b: bandFor(table, m) }))
        .filter((r): r is { m: number; b: RateBand } => !!r.b)
    : [];
  const maturity = useMemo(() => (band ? fdMaturity(amount, band.rate, months, band.n) : 0), [amount, months, band]);
  const payout = band ? (amount * band.rate) / 100 / 12 : 0;
  return (
    <div class="card calc" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      {card.data.table_senior?.length ? <CategoryToggle value={cat} onChange={setCat} lang={lang} /> : null}
      <NumberSlider label={t("calcAmount", lang)} value={amount} min={1000} max={5000000} step={1000} onChange={setAmount} />
      {monthly ? null : <NumberSlider label={t("calcMonths", lang)} value={months} min={1} max={120} step={1} onChange={setMonths} />}
      {band && !monthly ? (
        <div class="calc-rate">
          <span>{t("rateFor", lang).replace("{m}", String(months))}</span>
          <b>{band.rate_text} p.a.</b>
          <CiteBtn n={band.cite ?? card.data.citation_n} onCite={onCite} />
          <span>{band.tenure.toLowerCase()}</span>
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
                <i style={{ width: `${Math.round((amount / maturity) * 100)}%` }} />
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
          {t("tryTenure", lang).replace("{t}", higher.tenure.toLowerCase()).replace("{r}", higher.rate_text)} →
        </button>
      ) : null}
      {rows.length > 1 && !monthly ? (
        <>
          <button type="button" class="chip best" aria-expanded={compare} onClick={() => setCompare(!compare)}>
            {t("compareTenures", lang)}
          </button>
          {compare ? (
            <table class="cmp calc-cmp">
              <thead>
                <tr>
                  <th scope="col">{t("calcMonths", lang)}</th>
                  <th scope="col">{t("colRate", lang)}</th>
                  <th scope="col">{t("calcMaturity", lang)}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ m, b }) => (
                  <tr class={m === months ? "on" : ""} onClick={() => setMonths(m)}>
                    <td>
                      <button type="button" class="row-pick" aria-pressed={m === months}>
                        {m} {t("monthsShort", lang)}
                      </button>
                    </td>
                    <td>
                      {b.rate_text} <CiteBtn n={b.cite ?? card.data.citation_n} onCite={onCite} />
                    </td>
                    <td>{inr(fdMaturity(amount, b.rate, m, b.n))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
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
  return (
    <div class="card rate-hl" role="group" aria-label={d.label}>
      <span class="rl">{d.label}</span>
      <div class="rv">
        <b>{d.value}</b>
        {d.unit ? <span>{d.unit}</span> : null}
      </div>
      <span class="rt">
        {d.tenure}
        {d.other ? ` · ${d.other}` : ""}
      </span>
      <span class="hl-foot">
        {d.yield ? <span class="badge">{d.yield}</span> : null}
        {d.effective ? <span class="badge eff">{d.effective}</span> : null}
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
    <button class="cite" onClick={() => onCite(n)} aria-label={`Source ${n}`}>
      {n}
    </button>
  );
}

/** "Source: page · w.e.f. date [n]" under a table that cites its rows once, through its source. */
function SourceLine({ src, lang, onCite }: { src: any; lang: Lang; onCite: (n: number) => void }) {
  if (!src?.title) return null;
  return (
    <p class="fine src-line">
      {t("source", lang)}: {src.title}
      {src.effective ? ` · ${t("wefShort", lang)} ${src.effective}` : ""} <CiteBtn n={src.cite} onCite={onCite} />
    </p>
  );
}

export function Comparison({ card, onCite, lang = "en" }: { card: Card; onCite: (n: number) => void; lang?: Lang }) {
  const cols: string[] = card.data.columns ?? [];
  return (
    <div class="card">
      <h4>{card.title}</h4>
      <div class="tbl-scroll">
        <table class="cmp">
          <thead>
            <tr>
              <th scope="col">{card.data.first_column ?? ""}</th>
              {cols.map((c) => (
                <th scope="col">{stripSourceIds(c)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(card.data.rows ?? []).map((r: any) => (
              <tr class={r.highlight ? "hl" : undefined}>
                <th scope="row">{stripSourceIds(r.label)}</th>
                {r.cells.map((c: any) => (
                  <td>
                    {stripSourceIds(c.text)} {card.data.source ? null : <CiteBtn n={c.cite} onCite={onCite} />}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <SourceLine src={card.data.source} lang={lang} onCite={onCite} />
    </div>
  );
}

/** A complete table from an AU page, exactly as published (rows cited one by one); rows that apply to the customer
 * are highlighted. Long text cells wrap; the table scrolls sideways on narrow screens. */
export function SourceTable({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  const cols: string[] = card.data.columns ?? [];
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="tbl-scroll">
        <table class="cmp src">
          <thead>
            <tr>
              {cols.map((c) => (
                <th scope="col">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(card.data.rows ?? []).map((r: any) => (
              <tr class={r.highlight ? "hl" : undefined}>
                {r.cells.map((c: any, i: number) =>
                  i === 0 ? (
                    <th scope="row">{c.text}</th>
                  ) : (
                    <td>
                      {c.text}
                      {i === r.cells.length - 1 ? <CiteBtn n={r.cite} onCite={onCite} /> : null}
                    </td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <SourceLine src={card.data.source} lang={lang} onCite={onCite} />
    </div>
  );
}

/** A worked calculation: the result first, then the inputs, the rows used (cited), every step, and the assumptions. */
export function Calculation({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  const d = card.data;
  const [open, setOpen] = useState(false);
  return (
    <div class="card calc-res" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      {d.result?.value ? (
        <div class="res-hero" aria-live="polite">
          <span>{d.result.label}</span>
          <b>{d.result.value}</b>
          {d.result.detail ? <small>{d.result.detail}</small> : null}
        </div>
      ) : null}
      {d.inputs?.length ? (
        <dl class="kv">
          {d.inputs.map((i: any) => (
            <>
              <dt>{i.label}</dt>
              <dd>{i.value}</dd>
            </>
          ))}
        </dl>
      ) : null}
      {d.columns?.length && d.rows?.length ? (
        <div class="tbl-scroll">
          <table class="cmp">
            <thead>
              <tr>
                {d.columns.map((c: string) => (
                  <th scope="col">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {d.rows.map((r: any) => (
                <tr>
                  {r.cells.map((c: any, i: number) =>
                    i === 0 ? (
                      <th scope="row">{c.text}</th>
                    ) : (
                      <td>
                        {c.text}
                        {i === r.cells.length - 1 ? <CiteBtn n={r.cite} onCite={onCite} /> : null}
                      </td>
                    ),
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <button class="link-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? t("hideWorking", lang) : t("showWorking", lang)}
      </button>
      {open ? (
        <div class="working">
          <ol class="steps">
            {(d.steps ?? []).map((st: any) => (
              <li>
                {st.text} <CiteBtn n={st.cite} onCite={onCite} />
              </li>
            ))}
          </ol>
          {d.method ? <p class="fine">{d.method}</p> : null}
        </div>
      ) : null}
      {(d.assumptions ?? []).length ? (
        <ul class="fine assume">
          {d.assumptions.map((a: string) => (
            <li>{a}</li>
          ))}
        </ul>
      ) : null}
      <SourceLine src={d.source} lang={lang} onCite={onCite} />
    </div>
  );
}

/** Conditions that change the answer for some customers, each with its source. */
export function Conditions({ card, onCite, lang }: { card: Card; onCite: (n: number) => void; lang: Lang }) {
  return (
    <div class="card cond" role="note" aria-label={t("conditions", lang)}>
      <h4>{card.title || t("conditions", lang)}</h4>
      <ul>
        {(card.data.items ?? []).map((i: any) => (
          <li>
            {stripSourceIds(i.text)} <CiteBtn n={i.cite} onCite={onCite} />
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ListCard({ card, onCite }: { card: Card; onCite: (n: number) => void }) {
  const items = card.data.items ?? [];
  const Tag = card.type === "steps" ? "ol" : "ul";
  const list = (
    <Tag class={card.type === "steps" ? "steps" : "check"}>
      {items.map((i: any) => (
        <li>
          {stripSourceIds(i.text)} <CiteBtn n={i.cite} onCite={onCite} />
        </li>
      ))}
    </Tag>
  );
  if (card.data.collapsed) {
    // Secondary detail ("Good to know"): one line until the customer opens it.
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
          <a class="btn channel" href={c.url} target="_blank" rel="noopener noreferrer" onClick={() => onAction({ id: c.id, label: c.label, url: c.url, kind: "channel" })}>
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
            <a class="result" href={p.url} target="_blank" rel="noopener noreferrer">
              <b>{p.name}</b>
              {p.facts?.map((f: any) => (
                <p>
                  {f.label}: {f.value}
                </p>
              ))}
            </a>
          ))}
        </div>
        <p class="fine">{result.note}</p>
        <button class="chip" onClick={() => (setResult(null), setStep(0), setAnswers({}))}>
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
          <button class="chip" disabled={busy} onClick={() => pick(q.id, o.id)}>
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Sum over instalments of (1 + r/400)^(months invested / 3): quarterly compounding, as AU's RD terms state. */
export function rdFactor(rate: number, months: number) {
  let f = 0;
  for (let k = 1; k <= months; k++) f += Math.pow(1 + rate / 400, k / 3);
  return f;
}

/** RD illustration from the cited rate: monthly amount → maturity, or goal → monthly amount needed. */
export function RdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const goal = card.data.mode === "goal";
  const [monthly, setMonthly] = useState<number>(Number(card.data.monthly ?? 5000));
  const [target, setTarget] = useState<number>(Number(card.data.target ?? 100000));
  const [months, setMonths] = useState<number>(Math.max(3, Math.min(120, Math.round(Number(card.data.months ?? 12)))));
  const [cat, setCat] = useState<string>(card.data.category ?? "regular");
  const table: RateBand[] | undefined = cat === "senior" && card.data.table_senior?.length ? card.data.table_senior : card.data.table;
  const fallback: RateBand = { lo: 0, hi: 1e9, rate: Number(card.data.rate), rate_text: card.data.rate_text, tenure: card.data.tenure ?? "", n: 4, cite: card.data.citation_n };
  const band = table?.length ? bandFor(table, months) : fallback;
  const f = useMemo(() => (band ? rdFactor(band.rate, Math.max(1, Math.round(months))) : 1), [band, months]);
  return (
    <div class="card calc" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      {card.data.table_senior?.length ? <CategoryToggle value={cat} onChange={setCat} lang={lang} /> : null}
      {goal ? (
        <NumberSlider label={t("rdTarget", lang)} value={target} min={1000} max={10000000} step={1000} onChange={setTarget} />
      ) : (
        <NumberSlider label={t("rdMonthly", lang)} value={monthly} min={100} max={500000} step={100} onChange={setMonthly} />
      )}
      <NumberSlider label={t("rdMonths", lang)} value={months} min={3} max={120} step={1} onChange={setMonths} />
      {band ? (
        <div class="calc-out" aria-live="polite">
          {goal ? (
            <>
              <div>
                <b>{inr(target / f)}</b>
                <span>{t("rdNeed", lang)}</span>
              </div>
              <div>
                <b>{inr((target / f) * months)}</b>
                <span>{t("rdPaidIn", lang)}</span>
              </div>
            </>
          ) : (
            <>
              <div>
                <b>{inr(monthly * f)}</b>
                <span>{t("calcMaturity", lang)}</span>
              </div>
              <div>
                <b>{inr(monthly * f - monthly * months)}</b>
                <span>{t("calcInterest", lang)}</span>
              </div>
            </>
          )}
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
          <div class="tile">
            <b>{it.name}</b>
            {(it.facts ?? []).map((f: any) => (
              <p>
                {f.label ? <span class="meta">{f.label}: </span> : null}
                {f.text} <CiteBtn n={f.cite} onCite={onCite} />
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
      {card.data.note ? <p class="fine">{card.data.note}</p> : null}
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
          <button class="chip prompt journey" onClick={() => onStart(j.id)}>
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
  const [step, setStep] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");

  async function pick(qid: string, opt: string) {
    const next = { ...answers, [qid]: opt };
    setAnswers(next);
    if (step + 1 < steps.length) return setStep(step + 1);
    setBusy(true);
    setErr("");
    try {
      onResult(await api.journey(card.data.id, next, lang, sessionId));
      setDone(true);
    } catch (e) {
      setErr((e as Error).message || "Something went wrong.");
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
        <button class="chip" onClick={() => (setDone(false), setStep(0), setAnswers({}))}>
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
          <button class="chip" disabled={busy} aria-pressed={answers[q.id] === o.id} onClick={() => pick(q.id, o.id)}>
            {o.label}
          </button>
        ))}
      </div>
      {step > 0 ? (
        <button class="link-btn" disabled={busy} onClick={() => setStep(step - 1)}>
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
