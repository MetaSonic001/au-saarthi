import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

/** Small pieces shared by the console's pages. */

export const when = (d?: string | null) => (d ? new Date(d).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "never");

export function ago(d?: string | null): string {
  if (!d) return "never";
  const min = Math.max(0, (Date.now() - new Date(d).getTime()) / 60000);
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
export function useData<T = any>(load: () => Promise<T>, deps: any[] = []): { data: T | null; error: string; reload: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const alive = useRef(true);
  const reload = () =>
    load()
      .then((d) => void (alive.current && (setData(d), setError(""))))
      .catch((e) => void (alive.current && setError(String(e.message || e))));
  useEffect(() => {
    alive.current = true;
    reload();
    return () => {
      alive.current = false;
    };
  }, deps);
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
