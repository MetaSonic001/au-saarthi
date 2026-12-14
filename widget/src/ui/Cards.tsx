import { useMemo, useState } from "preact/hooks";
import type { SaarthiApi } from "../api";
import { t } from "../i18n";
import type { ActionButton, Card, Lang } from "../types";

const inr = (n: number) => "₹" + Math.round(n).toLocaleString("en-IN");

/** Compound-interest illustration from the cited rate. Pure client-side arithmetic, clearly labelled. */
export function FdCalculator({ card, lang, onCite }: { card: Card; lang: Lang; onCite: (n: number) => void }) {
  const [amount, setAmount] = useState<number>(card.data.amount ?? 100000);
  const [years, setYears] = useState<number>(card.data.years ?? 1);
  const rate = Number(card.data.rate);
  const m = Number(card.data.compounding ?? 4);
  const maturity = useMemo(() => amount * Math.pow(1 + rate / 100 / m, m * years), [amount, years, rate, m]);
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="calc-row">
        <label>
          {t("calcAmount", lang)}
          <input type="number" inputMode="numeric" min={1000} step={1000} value={amount} onInput={(e) => setAmount(Math.max(0, Number((e.target as HTMLInputElement).value) || 0))} />
        </label>
        <label>
          {t("calcYears", lang)}
          <input type="number" inputMode="decimal" min={0.25} max={10} step={0.25} value={years} onInput={(e) => setYears(Math.min(10, Math.max(0, Number((e.target as HTMLInputElement).value) || 0)))} />
        </label>
      </div>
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
      <p class="fine">
        {t("rateFrom", lang)}: <b>{card.data.rate_text}</b>{" "}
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
                <th scope="col">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(card.data.rows ?? []).map((r: any) => (
              <tr>
                <th scope="row">{r.label}</th>
                {r.cells.map((c: any) => (
                  <td>
                    {c.text} <CiteBtn n={c.cite} onCite={onCite} />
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
            {i.text} <CiteBtn n={i.cite} onCite={onCite} />
          </li>
        ))}
      </Tag>
    </div>
  );
}

export function Channels({ card, onAction }: { card: Card; onAction: (a: ActionButton) => void }) {
  return (
    <div class="card" role="group" aria-label={card.title}>
      <h4>{card.title}</h4>
      <div class="actions">
        {(card.data.items ?? []).map((c: any) => (
          <a class="btn channel" href={c.url} target="_blank" rel="noopener noreferrer" onClick={() => onAction({ id: c.id, label: c.label, url: c.url, kind: "channel" })}>
            <span>
              {c.label}
              {c.hint ? <small style={{ display: "block", fontWeight: 400, color: "var(--sa-muted)" }}>{c.hint}</small> : null}
            </span>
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
