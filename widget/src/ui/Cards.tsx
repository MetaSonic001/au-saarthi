import { useMemo, useState } from "preact/hooks";
import { stripSourceIds } from "./logic";
import type { SaarthiApi } from "../api";
import { t } from "../i18n";
import type { ActionButton, Answer, Card, Lang } from "../types";
import { IChevron, IExternal, IHeadset, IPhone, IShield } from "./icons";

const inr = (n: number) => "₹" + Math.round(n).toLocaleString("en-IN");

/** Compound-interest illustration from the cited rate. Pure client-side arithmetic, clearly labelled. */
export function FdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const [amount, setAmount] = useState<number>(card.data.amount ?? 100000);
  const [years, setYears] = useState<number>(card.data.years ?? 1);
  const rate = Number(card.data.rate);
  const m = Number(card.data.compounding ?? 4);
  const monthly = card.data.mode === "monthly";
  const maturity = useMemo(() => amount * Math.pow(1 + rate / 100 / m, m * years), [amount, years, rate, m]);
  const payout = (amount * rate) / 100 / 12;
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="calc-row">
        <label>
          {t("calcAmount", lang)}
          <input type="number" inputMode="numeric" min={1000} step={1000} value={amount} onInput={(e) => setAmount(Math.max(0, Number((e.target as HTMLInputElement).value) || 0))} />
        </label>
        <label style={monthly ? { display: "none" } : undefined}>
          {t("calcYears", lang)}
          <input type="number" inputMode="decimal" min={0.25} max={10} step={0.25} value={years} onInput={(e) => setYears(Math.min(10, Math.max(0, Number((e.target as HTMLInputElement).value) || 0)))} />
        </label>
      </div>
      {monthly ? (
        <div class="calc-out" aria-live="polite">
          <div>
            <b>{inr(payout)}</b>
            <span>{t("monthlyPayout", lang)}</span>
          </div>
          <div>
            <b>{inr(payout * 12)}</b>
            <span>{t("yearlyPayout", lang)}</span>
          </div>
        </div>
      ) : (
        <div class="calc-out" aria-live="polite">
          <div>
            <b>{inr(maturity)}</b>
            <span>{t("calcMaturity", lang)}</span>
          </div>
          <div>
            <b>{inr(maturity - amount)}</b>
            <span>{t("calcInterest", lang)}</span>
          </div>
        </div>
      )}
      <p class="fine">
        {t("rateFrom", lang)}: <b>{card.data.rate_text}</b>
        {card.data.tenure ? ` (${card.data.tenure})` : ""}{" "}
        {card.data.citation_n ? (
          <button class="cite" onClick={() => onCite(card.data.citation_n)} aria-label={`Source ${card.data.citation_n}`}>
            {card.data.citation_n}
          </button>
        ) : null}
        <br />
        {card.data.disclaimer}
      </p>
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

export function Comparison({ card, onCite }: { card: Card; onCite: (n: number) => void }) {
  const cols: string[] = card.data.columns ?? [];
  return (
    <div class="card">
      <h4>{card.title}</h4>
      <div style={{ overflowX: "auto" }}>
        <table class="cmp">
          <thead>
            <tr>
              <th scope="col"></th>
              {cols.map((c) => (
                <th scope="col">{stripSourceIds(c)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(card.data.rows ?? []).map((r: any) => (
              <tr>
                <th scope="row">{stripSourceIds(r.label)}</th>
                {r.cells.map((c: any) => (
                  <td>
                    {stripSourceIds(c.text)} <CiteBtn n={c.cite} onCite={onCite} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function ListCard({ card, onCite }: { card: Card; onCite: (n: number) => void }) {
  const items = card.data.items ?? [];
  const Tag = card.type === "steps" ? "ol" : "ul";
  return (
    <div class="card">
      <h4>{card.title}</h4>
      <Tag class={card.type === "steps" ? "steps" : "check"}>
        {items.map((i: any) => (
          <li>
            {stripSourceIds(i.text)} <CiteBtn n={i.cite} onCite={onCite} />
          </li>
        ))}
      </Tag>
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
  const rate = Number(card.data.rate);
  const goal = card.data.mode === "goal";
  const [monthly, setMonthly] = useState<number>(card.data.monthly ?? 5000);
  const [target, setTarget] = useState<number>(card.data.target ?? 100000);
  const [months, setMonths] = useState<number>(card.data.months ?? 12);
  const f = useMemo(() => rdFactor(rate, Math.max(1, Math.round(months))), [rate, months]);
  const num = (e: Event, max: number) => Math.min(max, Math.max(0, Number((e.target as HTMLInputElement).value) || 0));
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="calc-row">
        {goal ? (
          <label>
            {t("rdTarget", lang)}
            <input type="number" inputMode="numeric" min={1000} step={1000} value={target} onInput={(e) => setTarget(num(e, 1e9))} />
          </label>
        ) : (
          <label>
            {t("rdMonthly", lang)}
            <input type="number" inputMode="numeric" min={100} step={100} value={monthly} onInput={(e) => setMonthly(num(e, 1e8))} />
          </label>
        )}
        <label>
          {t("rdMonths", lang)}
          <input type="number" inputMode="numeric" min={3} max={120} step={1} value={months} onInput={(e) => setMonths(Math.max(1, num(e, 120)))} />
        </label>
      </div>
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
      <p class="fine">
        {t("rateFrom", lang)}: <b>{card.data.rate_text}</b>
        {card.data.tenure ? ` (${card.data.tenure})` : ""} <CiteBtn n={card.data.citation_n} onCite={onCite} />
        <br />
        {card.data.disclaimer}
      </p>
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
