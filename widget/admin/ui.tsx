import { type Part, useLive } from "./live";
import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

/** Small pieces shared by the console's pages. */

/** The server stores UTC and may leave the zone out; without it a browser would read the time as local. */
const at = (d: string) => new Date(/T.*(Z|[+-]\d\d:?\d\d)$/.test(d) || !d.includes("T") ? d : `${d}Z`);
export const when = (d?: string | null) => (d ? at(d).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "never");

export function ago(d?: string | null): string {
  if (!d) return "never";
  const min = Math.max(0, (Date.now() - at(d).getTime()) / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${Math.round(min)} min ago`;
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`;
  return `${Math.round(min / 1440)} days ago`;
}

export const num = (n?: number | null) => (n == null ? "–" : n.toLocaleString("en-IN"));
export const plural = (n: number, one: string, many = one + "s") => `${num(n)} ${n === 1 ? one : many}`;

export const shortPath = (u?: string | null) => {
  if (!u) return "–";
  try {
    const x = new URL(u);
    return decodeURI(x.pathname) || x.hostname;
  } catch {
    return u;
  }
};

export function PageLink({ url, title }: { url: string; title?: string }) {
  return (
    <a class="page-link" href={url} target="_blank" rel="noopener noreferrer" title={url}>
      {title ? <b>{title}</b> : null}
      <span>{shortPath(url)}</span>
    </a>
  );
}

/** Loads data for a page: shows what is happening, and an error a person can act on. */
/** Loads a screen's data, and again whenever one of the `live` parts changes on the server. */
export function useData<T = any>(load: () => Promise<T>, deps: any[] = [], live: Part[] = []): { data: T | null; error: string; reload: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const alive = useRef(true);
  const turn = useRef(0);
  const reload = () => {
    const mine = ++turn.current; // a slow answer to an older request must not replace a newer one
    const current = () => alive.current && mine === turn.current;
    return load()
      .then((d) => void (current() && (setData(d), setError(""))))
      .catch((e) => void (current() && setError(String(e.message || e))));
  };
  useEffect(() => {
    alive.current = true;
    reload();
    return () => {
      alive.current = false;
    };
  }, deps);
  useLive(live, reload);
  return { data, error, reload };
}

export function Wait({ error, retry }: { error?: string; retry?: () => void }) {
  if (!error) return <p class="quiet" role="status">Loading…</p>;
  return (
    <div class="note bad" role="alert">
      <p>This could not be loaded. {error}</p>
      {retry ? <button onClick={retry}>Try again</button> : null}
    </div>
  );
}

export function Head({ title, lead, children }: { title: string; lead?: ComponentChildren; children?: ComponentChildren }) {
  return (
    <div class="head">
      <div>
        <h1>{title}</h1>
        {lead ? <p>{lead}</p> : null}
      </div>
      {children ? <div class="head-acts">{children}</div> : null}
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items, label }: { value: T; onChange: (v: T) => void; items: [T, string, number?][]; label: string }) {
  return (
    <div class="tabs" role="tablist" aria-label={label}>
      {items.map(([id, name, n]) => (
        <button key={id} role="tab" aria-selected={value === id} onClick={() => onChange(id)}>
          {name}
          {n != null ? <span class="n">{num(n)}</span> : null}
        </button>
      ))}
    </div>
  );
}

/** Bars on one shared scale: a ranking a person reads top to bottom. */
export function Bars({ rows, unit, empty }: { rows: { name: string; value: number; note?: string }[]; unit: string; empty: string }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  if (!rows.length) return <p class="quiet">{empty}</p>;
  return (
    <ul class="bars">
      {rows.map((r) => (
        <li key={r.name} title={`${r.name}: ${num(r.value)} ${unit}${r.note ? ` · ${r.note}` : ""}`}>
          <span class="bar-name">{r.name}</span>
          <span class="bar-track">
            <i style={{ width: `${(100 * r.value) / max}%` }} />
          </span>
          <span class="bar-value">
            {num(r.value)}
            {r.note ? <small> {r.note}</small> : null}
          </span>
        </li>
      ))}
    </ul>
  );
}

const ENDS = [
  ["answered", "Answered"],
  ["team", "Sent to AU's team"],
  ["missed", "Not answered"],
] as const;
export type Day = { day: string; answered: number; team: number; missed: number };
const dayName = (d: string, long = false) => new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", long ? { weekday: "long", day: "numeric", month: "long" } : { day: "numeric", month: "short" });
const topOf = (n: number) => {
  const step = 10 ** Math.floor(Math.log10(Math.max(n, 4)));
  return [1, 1.2, 1.6, 2, 3, 4, 6, 8, 10].map((k) => k * step).find((x) => x >= n && x % 2 === 0) ?? n;
};

/** Questions a day, split by how they ended. Hover or focus a day for its numbers; the table has them all. */
export function DayChart({ days }: { days: Day[] }) {
  const [table, setTable] = useState(false);
  const total = (d: Day) => d.answered + d.team + d.missed;
  const peak = Math.max(...days.map(total), 0);
  if (!peak) return <p class="quiet">No customer questions in this period.</p>;
  const top = topOf(peak);
  const every = Math.ceil(days.length / 10);
  return (
    <>
      <div class="chart-top">
        <ul class="key">
          {ENDS.map(([k, name]) => (
            <li key={k}>
              <i class={`end-${k}`} aria-hidden="true" /> {name}
            </li>
          ))}
        </ul>
        <button class="text" onClick={() => setTable(!table)}>
          {table ? "Show as a chart" : "Show as a table"}
        </button>
      </div>
      {table ? (
        <table>
          <thead>
            <tr>
              <th>Day</th>
              {ENDS.map(([k, name]) => (
                <th key={k} class="r">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...days].reverse().map((d) => (
              <tr key={d.day}>
                <td>{dayName(d.day, true)}</td>
                {ENDS.map(([k]) => (
                  <td key={k} class="r">
                    {num(d[k])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div class="days">
          <div class="scale" aria-hidden="true">
            {[top, top / 2, 0].map((v) => (
              <span key={v}>{num(v)}</span>
            ))}
          </div>
          <div class="plot">
            {days.map((d, i) => {
              const said = `${dayName(d.day, true)}: ${ENDS.map(([k, name]) => `${name} ${num(d[k])}`).join(", ")}`;
              return (
                <div key={d.day} class="day" tabIndex={0} role="img" aria-label={said}>
                  <div class="stack">
                    {[...ENDS].reverse().map(([k]) => (d[k] ? <i key={k} class={`end-${k}`} style={{ height: `${(100 * d[k]) / top}%` }} /> : null))}
                  </div>
                  <span class="day-name">{(days.length - 1 - i) % every ? "" : dayName(d.day)}</span>
                  <div class={i > days.length / 2 ? "tip left" : "tip"} aria-hidden="true">
                    <b>{dayName(d.day, true)}</b>
                    {ENDS.map(([k, name]) => (
                      <span key={k}>
                        <i class={`end-${k}`} /> {name} <b>{num(d[k])}</b>
                      </span>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}

/** Last 7 or 30 days. Conversations are deleted after 30 days, so there is nothing older to show. */
export function Period({ days, onChange }: { days: number; onChange: (d: number) => void }) {
  return (
    <div class="period" role="group" aria-label="Period">
      {[7, 30].map((d) => (
        <button key={d} aria-pressed={days === d} onClick={() => onChange(d)}>
          Last {d} days
        </button>
      ))}
    </div>
  );
}

/** Save rows as a CSV file that opens in Excel, Hindi included. */
export function saveCsv(name: string, head: string[], rows: (string | number | null | undefined)[][]) {
  const cell = (v: string | number | null | undefined) => {
    const s = String(v ?? "");
    return `"${(typeof v !== "number" && /^[=+\-@\t\r]/.test(s) ? "'" + s : s).replace(/"/g, '""')}"`; // a leading = would run as a formula
  };
  const url = URL.createObjectURL(new Blob(["\ufeff" + [head, ...rows].map((r) => r.map(cell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: `${name}-${new Date().toISOString().slice(0, 10)}.csv` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function More({ children, start = 10, items }: { children?: ComponentChildren; start?: number; items: ComponentChildren[] }) {
  const [n, setN] = useState(start);
  return (
    <>
      {items.slice(0, n)}
      {children}
      {items.length > n ? (
        <button class="more" onClick={() => setN(n + 30)}>
          Show {Math.min(30, items.length - n)} more of {num(items.length - n)}
        </button>
      ) : null}
    </>
  );
}

interface Ask {
  title: string;
  body?: string;
  action: string;
  danger?: boolean;
  reason?: string; // label of a reason box; required when set
  done: (reason: string | null) => void;
}
let open: ((a: Ask) => void) | null = null;

/** Ask before something that customers notice. Resolves to the reason ("" when none is asked for), or null. */
export const confirmWith = (a: Omit<Ask, "done">) => new Promise<string | null>((done) => (open ? open({ ...a, done }) : done(null)));

export function Dialogs() {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [text, setText] = useState("");
  const ref = useRef<HTMLDialogElement>(null);
  open = (a) => (setText(""), setAsk(a));
  useEffect(() => {
    if (ask && !ref.current?.open) ref.current?.showModal();
  }, [ask]);
  if (!ask) return null;
  const end = (v: string | null) => (ref.current?.close(), ask.done(v), setAsk(null));
  return (
    <dialog ref={ref} aria-labelledby="dlg-h" onCancel={(e) => (e.preventDefault(), end(null))}>
      <form onSubmit={(e) => (e.preventDefault(), end(text.trim()))}>
        <h2 id="dlg-h">{ask.title}</h2>
        {ask.body ? <p>{ask.body}</p> : null}
        {ask.reason ? (
          <label>
            {ask.reason}
            <input required minLength={3} maxLength={400} value={text} onInput={(e) => setText((e.target as HTMLInputElement).value)} />
          </label>
        ) : null}
        <div class="dlg-acts">
          <button type="button" onClick={() => end(null)}>
            Cancel
          </button>
          <button class={ask.danger ? "danger" : "primary"}>{ask.action}</button>
        </div>
      </form>
    </dialog>
  );
}

let push: ((m: { text: string; bad?: boolean }) => void) | null = null;
export const toast = (text: string, bad = false) => push?.({ text, bad });

/** Run a change, say what happened, and pass the error on in plain words. */
export async function act(work: Promise<any>, done: string): Promise<boolean> {
  try {
    await work;
    toast(done);
    return true;
  } catch (e: any) {
    toast(String(e.message || e), true);
    return false;
  }
}

export function Toasts() {
  const [m, setM] = useState<{ text: string; bad?: boolean } | null>(null);
  const t = useRef<any>();
  push = (x) => {
    clearTimeout(t.current);
    setM(x);
    t.current = setTimeout(() => setM(null), x.bad ? 9000 : 4000);
  };
  return (
    <div class="toasts" role="status" aria-live="polite">
      {m ? <div class={m.bad ? "toast bad" : "toast"}>{m.text}</div> : null}
    </div>
  );
}
