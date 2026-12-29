import { useEffect, useState } from "preact/hooks";
import type { Call } from "./api";
import { act, ago, confirmWith, Head, More, num, PageLink, plural, Tabs, useData, Wait, when } from "./ui";

type Counts = { total: number; ready: number; update: number; waiting: number; problem: number };
const STATES: [keyof Counts, string, string][] = [
  ["ready", "Ready", "Saarthi can answer from these pages"],
  ["update", "Changed by AU", "AU edited these after Saarthi read them"],
  ["waiting", "Not read yet", "On AU's website, not yet in Saarthi"],
  ["problem", "Needs a look", "No text could be read from them"],
];

function Strip({ c, tall }: { c: Counts; tall?: boolean }) {
  const label = STATES.filter(([k]) => c[k]).map(([k, name]) => `${name}: ${c[k]}`).join(", ") || "No pages";
  return (
    <span class={tall ? "strip tall" : "strip"} role="img" aria-label={label} title={label}>
      {STATES.map(([k]) => (c[k] ? <i key={k} class={k} style={{ flexGrow: c[k] }} /> : null))}
    </span>
  );
}

function Legend({ c }: { c: Counts }) {
  return (
    <ul class="legend">
      {STATES.map(([k, name, what]) => (
        <li key={k}>
          <i class={k} aria-hidden="true" />
          <b>{num(c[k])}</b>
          <span>
            {name}
            <small>{what}</small>
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Is everything indexed on this server, and is it being used? */
export function IndexCheck({ index: i, use: u, ready }: { index: any; use: any; ready: number }) {
  if (!i) return null;
  return (
    <p class={i.ok ? "quiet" : "error"} role={i.ok ? undefined : "alert"}>
      {i.ok
        ? `Search index complete: all ${num(i.expected)} passages are in it.`
        : `Search index does not match: ${num(i.expected)} passages were read, ${num(i.found)} are in it. Import the data snapshot again.`}{" "}
      {num(i.sheets)} product fact sheets loaded. Name and address finder {i.name_finder ? "on" : "off: only the masking rules are working"}.{" "}
      {u.answers ? `In ${u.days} days, ${plural(u.answers, "answer")} quoted ${num(u.pages)} of ${num(ready)} ready pages.` : `No answers in the last ${u.days} days yet.`}
    </p>
  );
}

const LEFT_OUT: [string, string][] = [
  ["duplicate", "repeat another page"],
  ["empty", "empty on AU's site"],
  ["not_found", "no longer exist"],
  ["excluded", "left out by rule"],
  ["removed", "taken down by AU"],
];

const RUNNING: Record<string, string> = { starting: "Starting", running: "Reading pages", waiting: "Waiting", paused: "Paused", stopping: "Stopping" };
const ENDED: Record<string, string> = { done: "Finished", stopped: "Stopped", failed: "Did not finish" };

/** The update control: start, watch, pause, stop. Always says what the server is doing and why. */
export function UpdatePanel({ call, onDone }: { call: Call; onDone: () => void }) {
  const [s, setS] = useState<any>(null);
  const [plan, setPlan] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [wasActive, setWasActive] = useState(false);
  const job = s?.job;
  const load = () => call("/crawl").then(setS).catch(() => undefined);
  useEffect(() => {
    load();
    const id = setInterval(load, job?.active ? 1500 : 8000);
    return () => clearInterval(id);
  }, [job?.active]);
  useEffect(() => {
    if (wasActive && job && !job.active) onDone();
    setWasActive(!!job?.active);
  }, [job?.active]);

  async function check() {
    setBusy(true);
    await act(
      call("/coverage/check", { method: "POST" }).then((p) => (setPlan(p), p)),
      "Checked AU's site map",
    );
    setBusy(false);
    onDone();
  }
  const start = (body: any) => act(call("/crawl", { method: "POST", body: JSON.stringify(body) }), "Update started").then((ok) => (ok ? (setPlan(null), load()) : undefined));
  const control = (a: string, said: string) => act(call(`/crawl/${a}`, { method: "POST" }), said).then(load);
  async function stop() {
    if ((await confirmWith({ title: "Stop this update?", body: "Pages already read stay in use. The rest keep their current version until the next update.", action: "Stop update", danger: true })) !== null)
      await control("stop", "Stopping after the current step");
  }
  if (!s) return null;

  const load_ = s.server;
  const machine = (
    <p class="machine">
      Server: CPU {load_.cpu_pct == null ? "–" : `${Math.round(load_.cpu_pct)}%`}, memory {load_.memory_pct == null ? "–" : `${Math.round(load_.memory_pct)}%`}
      {load_.answering ? `, answering ${plural(load_.answering, "question")}` : ""}
    </p>
  );
  if (job?.active)
    return (
      <section class="update on" aria-label="Update in progress">
        <div class="update-top">
          <div>
            <h2>
              {RUNNING[job.state] ?? job.state}
              {job.total ? ` · ${num(job.done)} of ${num(job.total)}` : ""}
            </h2>
            {job.state !== "running" && job.note ? <p>{job.note}</p> : null}
          </div>
          <div class="head-acts">
            {job.state === "paused" ? (
              <button onClick={() => control("resume", "Resumed")}>Resume</button>
            ) : (
              <button onClick={() => control("pause", "Paused")}>Pause</button>
            )}
            <button class="danger" disabled={job.state === "stopping"} onClick={stop}>
              Stop update
            </button>
          </div>
        </div>
        <progress max={Math.max(1, job.total)} value={job.done} aria-label="Pages done" />
        <details class="update-more">
          <summary>Details</summary>
          <p>{job.current ? <PageLink url={job.current} /> : "Getting ready"}</p>
          {job.seconds_left != null ? <p>About {Math.max(1, Math.round(job.seconds_left / 60))} min left</p> : null}
          {machine}
        </details>
      </section>
    );

  const todo = plan ? plan.new + plan.changed + plan.saved + plan.retry + (plan.rates ?? 0) : 0;
  return (
    <section class="update" aria-label="Update content">
      <div class="update-top">
        <div>
          <h2>{plan ? (todo ? `${plural(todo, "page")} to read` : "Everything is up to date") : "Keep Saarthi current"}</h2>
          <p>
            {plan
              ? todo
                ? [plan.changed && `${plan.changed} changed`, plan.new && `${plan.new} new`, plan.saved && `${plan.saved} saved and waiting`, plan.retry && `${plan.retry} to retry`, plan.rates && `${plan.rates} rate pages to re-read`].filter(Boolean).join(", ")
                : `AU's site map lists ${num(plan.on_site)} pages and all are in use.`
              : "Checking reads AU's site map only and takes a few seconds. You then decide whether to update."}
          </p>
          {plan && !plan.live ? <p class="note">AU's website did not let this server read its site map, so this compares with the last saved copy.</p> : null}
        </div>
        <div class="head-acts">
          {plan && todo ? (
            <button class="primary" onClick={() => start({ scope: "updates" })}>
              Update {plural(todo, "page")}
            </button>
          ) : null}
          <button class={plan ? "" : "primary"} disabled={busy} onClick={check}>
            {busy ? "Checking…" : plan ? "Check again" : "Check for updates"}
          </button>
        </div>
      </div>
      <div class="update-foot">
        <span>
          {job ? (
            <>
              Last update: {ENDED[job.state] ?? job.state}, {plural(job.done, "page")}, {ago(job.finished_at)}
              {job.note ? (
                <details class="update-more">
                  <summary>Details</summary>
                  <p>{job.note}</p>
                </details>
              ) : null}
            </>
          ) : (
            `Runs one page at a time, waits for customers, and pauses above ${s.limits.cpu_pct}% CPU.`
          )}
        </span>
        {machine}
      </div>
    </section>
  );
}

function ProductPages({ call, id, onClose }: { call: Call; id: string; onClose: () => void }) {
  const { data: p, error, reload } = useData(() => call(`/coverage?product=${encodeURIComponent(id)}`), [id], ["site"]);
  const [show, setShow] = useState<"all" | keyof Counts>("all");
  if (!p) return <Wait error={error} retry={reload} />;
  const rows = p.pages.filter((r: any) => show === "all" || r.state === show);
  const update = () =>
    act(call("/crawl", { method: "POST", body: JSON.stringify({ scope: "urls", urls: p.pages.filter((r: any) => r.state !== "ready").map((r: any) => r.url) }) }), "Update started").then((ok) => void (ok && scrollTo({ top: 0 })));
  const behind = p.counts.total - p.counts.ready;
  return (
    <section class="drawer" aria-label={`${p.name} pages`}>
      <div class="update-top">
        <div>
          <h2>{p.name}</h2>
          <p>{p.page ? <PageLink url={p.page} /> : p.has_page === false ? "AU has no page of its own for this product." : p.department}</p>
        </div>
        <div class="head-acts">
          {behind ? <button onClick={update}>Update {plural(behind, "page")}</button> : null}
          <button onClick={onClose}>Close</button>
        </div>
      </div>
      <Tabs
        label="Page state"
        value={show}
        onChange={setShow}
        items={[["all", "All", p.counts.total], ...STATES.filter(([k]) => p.counts[k]).map(([k, n]) => [k, n, p.counts[k]] as [keyof Counts, string, number])]}
      />
      <table>
        <thead>
          <tr>
            <th>Page</th>
            <th>State</th>
            <th>Read by Saarthi</th>
            <th>Quoted in answers</th>
          </tr>
        </thead>
        <tbody>
          <More
            start={15}
            items={rows.map((r: any) => (
              <tr key={r.url}>
                <td>
                  <PageLink url={r.url} title={r.title} />
                </td>
                <td>
                  <span class="state">
                    <i class={r.state} aria-hidden="true" />
                    {STATES.find(([k]) => k === r.state)?.[1]}
                  </span>
                  {r.why ? <small class="quiet">{r.why}</small> : null}
                </td>
                <td>{r.read_at ? ago(r.read_at) : "–"}</td>
                <td>{r.used ? num(r.used) : "–"}</td>
              </tr>
            ))}
          />
        </tbody>
      </table>
    </section>
  );
}

const EVENTS: Record<string, string> = {
  fact_changed: "Rates, fees and limits that moved",
  new: "New pages",
  changed: "Edited pages",
  removed: "Removed pages",
  fact_added: "New figures",
  fact_removed: "Figures taken down",
};

/** "service-fee|charge|monthly|inr: 10 / 20 → 10 / 30" as a person would say it: which figure, what came, what went. */
export function changed(detail: string): { what: string; said: string } {
  const at = detail.indexOf(": ");
  if (at < 0) return { what: "", said: detail };
  const what = detail
    .slice(0, at)
    .split("|")
    .slice(0, -1)
    .filter(Boolean)
    .map((w) => w.replace(/[_+-]+/g, " "))
    .join(", ");
  const list = (t = "") => [...new Set(t.split(" / ").map((v) => v.trim()).filter(Boolean))];
  const some = (v: string[]) => v.slice(0, 6).join(", ") + (v.length > 6 ? ` and ${v.length - 6} more` : "");
  const [before, after] = detail.slice(at + 2).split(" → ");
  if (after === undefined) return { what, said: some(list(before)) };
  const [old, now] = [list(before), list(after)];
  const [came, went] = [now.filter((v) => !old.includes(v)), old.filter((v) => !now.includes(v))];
  if (old.length === 1 && now.length === 1 && came.length) return { what, said: `${old[0]} → ${now[0]}` };
  return { what, said: [came.length && `now also ${some(came)}`, went.length && `no longer ${some(went)}`].filter(Boolean).join("; ") || "same figures, listed differently" };
}

function Moved({ detail }: { detail: string }) {
  const c = changed(detail);
  return (
    <b>
      {c.what ? `${c.what[0].toUpperCase()}${c.what.slice(1)}: ` : ""}
      <span>{c.said}</span>
    </b>
  );
}

function History({ call }: { call: Call }) {
  const { data, error, reload } = useData<any[]>(() => call("/changes?runs=10"), [], ["site"]);
  if (!data) return <Wait error={error} retry={reload} />;
  const runs = data.map((r) => ({ ...r, total: Object.values(r.events).reduce((n: number, v: any) => n + v.length, 0) as number }));
  if (!runs.length) return <p class="quiet">No updates have run yet.</p>;
  return (
    <div class="timeline">
      {runs.map((r) => (
        <details key={r.run_id}>
          <summary>
            <b>{when(r.started_at)}</b>
            <span>{r.total ? plural(r.total, "change") : "No changes"}</span>
            {r.status !== "ok" ? <span class="quiet">{r.status}</span> : null}
          </summary>
          {Object.keys(EVENTS).map((k) =>
            r.events[k]?.length ? (
              <div key={k} class="events">
                <h3>
                  {EVENTS[k]} <span class="n">{r.events[k].length}</span>
                </h3>
                <ul>
                  <More
                    start={5}
                    items={r.events[k].map((e: any, i: number) => (
                      <li key={i}>
                        {k.startsWith("fact") && e.detail ? <Moved detail={e.detail} /> : null}
                        <PageLink url={e.url} />
                      </li>
                    ))}
                  />
                </ul>
              </div>
            ) : null,
          )}
        </details>
      ))}
    </div>
  );
}

export function Coverage({ call, tab, onTab }: { call: Call; tab?: string; onTab: (t: string) => void }) {
  const { data: t, error, reload } = useData(() => call("/coverage"), [], ["site"]);
  const [view, setView] = useState<"map" | "changes">(tab === "changes" ? "changes" : "map");
  const [open, setOpen] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [behind, setBehind] = useState(false);
  if (!t) return <Wait error={error} retry={reload} />;
  const q = find.trim().toLowerCase();
  const match = (p: any) => (!q || p.name.toLowerCase().includes(q)) && (!behind || p.counts.total > p.counts.ready || !p.counts.total);
  const departments = t.departments.map((d: any) => ({ ...d, shown: d.products.filter(match) })).filter((d: any) => d.shown.length);
  return (
    <>
      <Head
        title="What Saarthi knows"
        lead={`${num(t.counts.ready)} of ${num(t.counts.total)} pages on AU's website are ready to answer from. ${t.site_map_read_at ? `Site map last read ${ago(t.site_map_read_at)}.` : "AU's site map has not been read on this server yet."}`}
      />
      <UpdatePanel call={call} onDone={reload} />
      <Tabs label="Coverage" value={view} onChange={(v) => (setView(v), onTab(v))} items={[["map", "By department"], ["changes", "What changed on AU's site"]]} />
      {view === "changes" ? (
        <History call={call} />
      ) : (
        <>
          <Strip c={t.counts} tall />
          <Legend c={t.counts} />
          {LEFT_OUT.some(([k]) => t.not_needed?.[k]) ? (
            <p class="quiet">
              Not counted, nothing to do: {LEFT_OUT.filter(([k]) => t.not_needed?.[k]).map(([k, what]) => `${num(t.not_needed[k])} ${what}`).join(", ")}.
            </p>
          ) : null}
          <IndexCheck index={t.index} use={t.use} ready={t.counts.ready} />
          <div class="filters">
            <input type="search" placeholder="Find a product" aria-label="Find a product" value={find} onInput={(e) => setFind((e.target as HTMLInputElement).value)} />
            <label class="check">
              <input type="checkbox" checked={behind} onChange={(e) => setBehind((e.target as HTMLInputElement).checked)} /> Only products with pages to read
            </label>
          </div>
          {departments.length ? null : <p class="quiet">No product matches.</p>}
          {departments.map((d: any) => (
            <section key={d.id} class="dept">
              <div class="dept-h">
                <h2>{d.name}</h2>
                <span>
                  {num(d.counts.ready)} of {num(d.counts.total)} ready
                </span>
              </div>
              <ul>
                <More
                  start={d.id === "other" && !q ? 6 : 40}
                  items={d.shown.map((p: any) => (
                    <li key={p.id}>
                      <button class="prod" aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
                        <span class="prod-name">{p.name}</span>
                        {p.counts.total ? <Strip c={p.counts} /> : <span class="quiet">No page on AU's website</span>}
                        <span class="prod-n">{p.counts.total ? `${num(p.counts.ready)} / ${num(p.counts.total)}` : ""}</span>
                      </button>
                      {open === p.id && p.counts.total ? <ProductPages call={call} id={p.id} onClose={() => setOpen(null)} /> : null}
                    </li>
                  ))}
                />
              </ul>
            </section>
          ))}
        </>
      )}
    </>
  );
}
