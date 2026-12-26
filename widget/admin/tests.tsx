import { useEffect, useMemo, useState } from "preact/hooks";
import type { Call } from "./api";
import { act, ago, confirmWith, Head, More, num, PageLink, plural, saveCsv, useData, Wait, when } from "./ui";

/** Every test in one place: what it checks, when it last ran, and each question or check with what came back.
 * Nothing here is typed by hand: names, descriptions, counts and scores come from the test files and saved runs. */

type Result = "right" | "partly" | "wrong" | "known";
interface Summary {
  id: string;
  started: string;
  seconds: number;
  code: string;
  note?: string;
  models: string[];
  cost_usd: number;
  total: number;
  counts: Record<Result, number>;
  score: number | null;
  part: boolean;
  error: string;
  median_s: number | null;
  slowest_s: number | null;
  metrics: { name: string; value: string; note: string }[];
  before: string | null;
  broke: string[];
  fixed: string[];
}
interface Suite {
  id: string;
  title: string;
  kind: string;
  what: string;
  marked: string;
  asks_model: boolean;
  minutes: number;
  files: { path: string; about: string; tests: number }[];
  count: number;
  cost_usd: number | null;
  last: Summary | null;
  history: Summary[];
}
interface Case {
  id: string;
  group: string;
  name: string;
  does?: string;
  result: Result;
  why?: string;
  lang?: string;
  input?: string;
  earlier?: string[];
  expected?: string;
  got?: string;
  code?: string;
  pages?: string[];
  where?: string;
  seconds?: number;
}
interface Running {
  suites: string[];
  at: number;
  suite: string | null;
  finished: number;
  total: number;
  counts: Partial<Record<Result, number>>;
  cost_usd: number;
  last: Case[];
}

const NAMES: Record<Result, string> = { right: "Passed", partly: "Partly right", wrong: "Failed", known: "Known gap or skipped" };
const SIGN: Record<Result, string> = { right: "", partly: "–", wrong: "×", known: "" };
const ORDER: Result[] = ["wrong", "partly", "known", "right"];
const LANG: Record<string, string> = { en: "English", hi: "Hindi", hinglish: "Hinglish" };
const pct = (n: number | null) => (n == null ? "–" : `${n}%`);
const time = (s: number) => (s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`);
const money = (n: number | null) => (n == null ? "cost not known yet" : n === 0 ? "free" : `about $${n < 0.1 ? n.toFixed(3) : n.toFixed(2)}`);

function Mark({ r }: { r: Result }) {
  return (
    <span class="state">
      <i class={`t-${r}`} aria-hidden="true">
        {SIGN[r]}
      </i>
      {NAMES[r]}
    </span>
  );
}

/** Shares of one run on one bar; the words beside it carry the numbers. */
function Share({ counts, total }: { counts: Record<Result, number>; total: number }) {
  const said = ORDER.filter((r) => counts[r]).map((r) => `${NAMES[r]} ${num(counts[r])}`);
  return (
    <span class="strip" role="img" aria-label={said.join(", ")} title={said.join(" · ")}>
      {[...ORDER].reverse().map((r) => (counts[r] ? <i key={r} class={`t-${r}`} style={{ flexGrow: counts[r] / total }} /> : null))}
    </span>
  );
}

function Progress({ run, suites, stop }: { run: Running; suites: Suite[]; stop?: () => void }) {
  const name = suites.find((s) => s.id === run.suite)?.title ?? "Starting";
  return (
    <section class="update on" aria-live="off">
      <div class="update-top">
        <div>
          <h2>Running: {name}</h2>
          <p>
            {num(run.finished)} of about {num(run.total)} done
            {run.suites.length > 1 ? ` · part ${run.at + 1} of ${run.suites.length}` : ""} · {num(run.counts.wrong ?? 0)} failed · ${run.cost_usd.toFixed(3)} spent
          </p>
        </div>
        {stop ? <button onClick={stop}>Stop</button> : null}
      </div>
      <progress max={Math.max(run.total, run.finished, 1)} value={run.finished} aria-label={name} />
      <ul class="t-live">
        {run.last.map((c) => (
          <li key={c.id}>
            <Mark r={c.result} /> <span>{c.name}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Tests({ call, suite, open }: { call: Call; suite?: string; open: (id?: string) => void }) {
  const { data, error, reload } = useData<{ why_not: string; running: Running | null; groups: { id: string; title: string; about: string }[]; suites: Suite[] }>(() => call("/tests"), []);
  const [run, setRun] = useState<Running | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  useEffect(() => setRun(data?.running ?? null), [data]);
  useEffect(() => {
    if (!run) return;
    const id = setTimeout(
      () =>
        call("/tests/running")
          .then((d) => (d.running ? setRun(d.running) : (setRun(null), reload())))
          .catch(() => setRun({ ...run })),
      1500,
    );
    return () => clearTimeout(id);
  }, [run]);
  if (!data) return <Wait error={error} retry={reload} />;
  const start = async (ids: string[]) => {
    const them = data.suites.filter((s) => ids.includes(s.id));
    const cost = them.some((s) => s.cost_usd == null) ? null : them.reduce((n, s) => n + (s.cost_usd ?? 0), 0);
    const count = them.reduce((n, s) => n + s.count, 0);
    const mins = them.reduce((n, s) => n + s.minutes, 0);
    const ok = await confirmWith({
      title: `Run ${them.length === 1 ? them[0].title.toLowerCase() : plural(them.length, "set")}?`,
      body: `${count ? `${num(count)} checks, about` : "About"} ${Math.ceil(mins)} min. Model cost: ${money(cost)}.`,
      action: "Run",
    });
    if (ok == null) return;
    if (await act(call("/tests/run", { method: "POST", body: JSON.stringify({ suites: ids }) }).then(setRun), "Tests started")) setPicked([]);
  };
  const stop = () => act(call("/tests/stop", { method: "POST" }).then(() => (setRun(null), reload())), "Stopped. Finished sets are saved.");
  const live = run ? <Progress run={run} suites={data.suites} stop={data.why_not ? undefined : stop} /> : null;
  const one = data.suites.find((s) => s.id === suite);
  if (one)
    return (
      <>
        {live}
        <SuitePage key={one.last?.id ?? one.id} call={call} s={one} back={() => open()} start={data.why_not || run ? undefined : () => start([one.id])} />
      </>
    );
  const done = data.suites.flatMap((s) => (s.last ? [s.last] : []));
  const sum = (r: Result) => done.reduce((n, x) => n + x.counts[r], 0);
  const newest = done.map((x) => x.started).sort().pop();
  const total = done.reduce((n, x) => n + x.total, 0);
  return (
    <>
      <Head title="Tests" lead={done.length ? `${num(total)} checks in ${done.length} sets. Last run ${ago(newest)}.` : "No results yet."}>
        {data.why_not ? null : (
          <button class="primary" disabled={!!run || !picked.length} onClick={() => start(picked)}>
            {picked.length ? `Run ${plural(picked.length, "set")}` : "Tick sets to run"}
          </button>
        )}
      </Head>
      {live}
      {data.why_not ? <p class="note">{data.why_not}</p> : null}
      {done.length ? (
        <ul class="legend">
          {(["right", "partly", "wrong", "known"] as Result[]).map((r) => (
            <li key={r}>
              <i class={`t-${r}`} aria-hidden="true">
                {SIGN[r]}
              </i>
              <b>{num(sum(r))}</b>
              <span>
                {NAMES[r]}
                <small>{r === "right" ? "everything expected was there" : r === "partly" ? "the main point, but a detail missing" : r === "wrong" ? "open the set to see each one" : "listed gaps, not counted as passed"}</small>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {data.groups.map((g) => (
        <section key={g.id}>
          <h2>{g.title}</h2>
          <p class="quiet">{g.about}</p>
          <ul class="t-sets">
            {data.suites
              .filter((s) => s.kind === g.id)
              .map((s) => (
                <li key={s.id}>
                  {data.why_not ? null : (
                    <input
                      type="checkbox"
                      aria-label={`Run ${s.title}`}
                      checked={picked.includes(s.id)}
                      onChange={() => setPicked((p) => (p.includes(s.id) ? p.filter((x) => x !== s.id) : [...p, s.id]))}
                    />
                  )}
                  <button class="t-set" onClick={() => open(s.id)}>
                    <span class="t-name">
                      <b>{s.title}</b>
                      <small>{s.what}</small>
                    </span>
                    {s.last ? (
                      <>
                        <span class="t-bar">
                          <Share counts={s.last.counts} total={s.last.total} />
                          <small>
                            {num(s.last.counts.right)} of {num(s.last.total)} passed · {when(s.last.started)}
                            {s.last.broke.length ? ` · ${num(s.last.broke.length)} newly failing` : ""}
                          </small>
                        </span>
                        <span class="t-score">{pct(s.last.score)}</span>
                      </>
                    ) : (
                      <span class="t-bar">
                        <small>{s.count ? `${plural(s.count, "check")}, not run yet` : "Not run yet"}</small>
                      </span>
                    )}
                  </button>
                </li>
              ))}
          </ul>
        </section>
      ))}
    </>
  );
}

function SuitePage({ call, s, back, start }: { call: Call; s: Suite; back: () => void; start?: () => void }) {
  const [id, setId] = useState(s.last?.id ?? s.history[0]?.id ?? "");
  const { data, error, reload } = useData<Summary & { groups: Record<string, string>; cases: Case[] }>(() => (id ? call(`/tests/${s.id}/${id}`) : Promise.resolve(null as any)), [id]);
  const [only, setOnly] = useState<Result | "">("");
  const [lang, setLang] = useState("");
  const [find, setFind] = useState("");
  const [seen, setSeen] = useState<string | null>(null);
  const cases = data?.cases ?? [];
  const shown = useMemo(() => {
    const words = find.toLowerCase().split(/\s+/).filter(Boolean);
    return cases.filter((c) => (!only || c.result === only) && (!lang || c.lang === lang) && words.every((w) => `${c.id} ${c.name} ${c.group}`.toLowerCase().includes(w)));
  }, [cases, only, lang, find]);
  const langs = [...new Set(cases.flatMap((c) => (c.lang ? [c.lang] : [])))];
  const byGroup = useMemo(() => {
    const m = new Map<string, Case[]>();
    for (const c of shown) m.set(c.group, [...(m.get(c.group) ?? []), c]);
    return [...m].sort((a, b) => a[0].localeCompare(b[0]));
  }, [shown]);
  const look = (c: Case) => {
    setSeen(c.id);
    requestAnimationFrame(() => document.getElementById("t-case")?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  };
  const now = cases.find((c) => c.id === seen);
  const csv = () =>
    saveCsv(`saarthi-tests-${s.id}`, ["Result", "Group", "Test or question", "Language", "What it does", "Should say", "Answer", "Why", "Seconds", "File"], cases.map((c) => [NAMES[c.result], c.group, c.name, LANG[c.lang ?? ""] ?? "", c.does, c.expected, c.got, c.why, c.seconds, c.where]));
  return (
    <>
      <button class="text" onClick={back}>
        ← All tests
      </button>
      <Head title={s.title} lead={s.what}>
        {cases.length ? <button onClick={csv}>Save for Excel</button> : null}
        {start ? (
          <button class="primary" onClick={start}>
            {id ? "Run again" : "Run"}
          </button>
        ) : null}
      </Head>
      <dl class="t-facts">
        <dt>How it is marked</dt>
        <dd>{s.marked}</dd>
        <dt>Test files</dt>
        <dd>
          {s.files.length > 3 ? (
            <details open={!data}>
              <summary>
                {plural(s.files.length, "file")} in {s.files[0].path.split("/").slice(0, -1).join("/")}
              </summary>
              <ul class="t-files">
                {s.files.map((f) => (
                  <li key={f.path}>
                    <code>{f.path.split("/").pop()}</code>
                    {f.tests ? <small class="quiet"> {plural(f.tests, "test")}</small> : null}
                    {f.about ? <p>{f.about}</p> : null}
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            s.files.map((f) => <code key={f.path}>{f.path} </code>)
          )}
        </dd>
        {data ? (
          <>
            <dt>Run</dt>
            <dd>
              {when(data.started)}
              {data.seconds ? `, took ${time(data.seconds)}` : ""}
              {data.cost_usd ? `, $${data.cost_usd.toFixed(3)} of model use` : ""}
              {data.part ? " (part of the set only)" : ""}
            </dd>
            {data.models.length ? (
              <>
                <dt>Model</dt>
                <dd>{data.models.join(", ")}</dd>
              </>
            ) : null}
            <dt>Code version</dt>
            <dd>
              <code>{data.code || "not known"}</code>
              {data.code.endsWith("+") ? " with changes not yet committed" : ""}
            </dd>
          </>
        ) : null}
      </dl>
      {!id ? <p class="quiet">Not run yet.</p> : !data ? <Wait error={error} retry={reload} /> : null}
      {data ? (
        <>
          {data.note ? <p class="note">{data.note}</p> : null}
          {data.error ? <p class="note bad">This run stopped early: {data.error}</p> : null}
          <dl class="figures wide">
            <div>
              <dt>Passed</dt>
              <dd>{pct(data.score)}</dd>
              <small class="quiet">
                {num(data.counts.right)} of {num(data.total - data.counts.known)}
              </small>
            </div>
            {data.metrics.map((m) => (
              <div key={m.name}>
                <dt>{m.name}</dt>
                <dd>{m.value}</dd>
                <small class="quiet">{m.note}</small>
              </div>
            ))}
            {data.models.length && data.median_s != null ? (
              <div>
                <dt>Typical time</dt>
                <dd>{data.median_s} s</dd>
                <small class="quiet">slowest {data.slowest_s} s, in a batch</small>
              </div>
            ) : null}
          </dl>
          <History runs={s.history} at={id} pick={setId} />
          {data.before ? (
            <p class="t-change">
              Since the run before: <b>{num(data.fixed.length)}</b> fixed, <b>{num(data.broke.length)}</b> newly failing.
              {data.broke.map((x) => cases.find((c) => c.id === x)).map((c) => (c ? <button key={c.id} class="text left" onClick={() => look(c)}>{c.name}</button> : null))}
            </p>
          ) : null}
          <div class="filters">
            <input type="search" placeholder="Find a test or question" aria-label="Find a test or question" value={find} onInput={(e) => setFind((e.target as HTMLInputElement).value)} />
            <select aria-label="Result" value={only} onChange={(e) => setOnly((e.target as HTMLSelectElement).value as Result | "")}>
              <option value="">All results</option>
              {ORDER.filter((r) => data.counts[r]).map((r) => (
                <option key={r} value={r}>
                  {NAMES[r]} ({num(data.counts[r])})
                </option>
              ))}
            </select>
            {langs.length > 1 ? (
              <select aria-label="Language" value={lang} onChange={(e) => setLang((e.target as HTMLSelectElement).value)}>
                <option value="">All languages</option>
                {langs.map((l) => (
                  <option key={l} value={l}>
                    {LANG[l] ?? l}
                  </option>
                ))}
              </select>
            ) : null}
            <span class="quiet">{plural(shown.length, "check")}. One square each: click it to see what was asked and what came back.</span>
          </div>
          {now ? <CaseView c={now} close={() => setSeen(null)} /> : null}
          <div class="t-groups">
            <More
              start={60}
              items={byGroup.map(([g, list]) => {
                return (
                  <div key={g} class="t-group">
                    <div>
                      <b>{g}</b>
                      <small class="quiet">
                        {num(list.filter((c) => c.result === "right").length)} of {num(list.filter((c) => c.result !== "known").length)}
                      </small>
                      {data.groups[g] ? <p>{data.groups[g]}</p> : null}
                    </div>
                    <div class="t-squares">
                      {list.map((c) => (
                        <button key={c.id} tabIndex={-1} aria-hidden="true" class={`t-${c.result}${c.id === seen ? " on" : ""}`} title={`${NAMES[c.result]}: ${c.name}`} onClick={() => look(c)}>
                          {SIGN[c.result]}
                        </button>
                      ))}
                    </div>
                  </div>
                );
              })}
            />
          </div>
          <h2>Each check</h2>
          <More
            start={15}
            items={shown.map((c) => (
              <button key={c.id} class="t-row" aria-expanded={c.id === seen} onClick={() => look(c)}>
                <Mark r={c.result} />
                <span>
                  {c.name}
                  {c.does && c.does !== c.name ? <small class="quiet">{c.does}</small> : c.input && !c.got ? <small class="quiet">{c.input.slice(0, 120)}</small> : null}
                </span>
                <small class="quiet">{c.group}</small>
              </button>
            ))}
          />
        </>
      ) : null}
    </>
  );
}

/** The score of each saved run, oldest first. Pick one to open it. */
function History({ runs, at, pick }: { runs: Summary[]; at: string; pick: (id: string) => void }) {
  if (runs.length < 2) return null;
  return (
    <section>
      <h2>Earlier runs</h2>
      <div class="t-runs">
        {[...runs].reverse().map((r) => (
          <button key={r.id} aria-pressed={r.id === at} onClick={() => pick(r.id)} title={`${when(r.started)}: ${pct(r.score)} of ${num(r.total)}, code ${r.code}`}>
            <span class="t-col">
              <i style={{ height: `${r.score ?? 0}%` }} />
            </span>
            <b>{pct(r.score)}</b>
            <small>
              {new Date(r.started).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
              {r.part ? " (part)" : ""}
            </small>
          </button>
        ))}
      </div>
    </section>
  );
}

function CaseView({ c, close }: { c: Case; close: () => void }) {
  return (
    <section class="drawer" id="t-case" aria-label="Test details">
      <div class="update-top">
        <Mark r={c.result} />
        <button class="text" onClick={close}>
          Close
        </button>
      </div>
      {c.earlier?.length ? <p class="quiet">Asked before, in the same chat: {c.earlier.map((q) => `“${q}”`).join(", then ")}</p> : null}
      <h3>{c.name}</h3>
      <dl class="t-facts">
        {c.does ? (
          <>
            <dt>What this test does</dt>
            <dd>{c.does}</dd>
          </>
        ) : null}
        {c.input ? (
          <>
            <dt>Input</dt>
            <dd>{c.input}</dd>
          </>
        ) : null}
        {c.expected ? (
          <>
            <dt>{c.got ? "Should say" : "Expected"}</dt>
            <dd>{c.expected}</dd>
          </>
        ) : null}
        {c.got ? (
          <>
            <dt>Came back</dt>
            <dd class="answer">{c.got.replace(/\*\*/g, "")}</dd>
          </>
        ) : null}
        {c.why ? (
          <>
            <dt>Why this mark</dt>
            <dd>{c.why}</dd>
          </>
        ) : null}
        {c.pages?.length ? (
          <>
            <dt>AU pages used</dt>
            <dd>
              {c.pages.map((u) => (
                <div key={u}>
                  <PageLink url={u} />
                </div>
              ))}
            </dd>
          </>
        ) : null}
        <dt>Where</dt>
        <dd>
          <code>{c.where}</code>
          {c.seconds != null ? `, ${c.seconds} s` : ""}
        </dd>
      </dl>
      {c.code ? (
        <details>
          <summary>Show the test's code</summary>
          <pre>{c.code}</pre>
        </details>
      ) : null}
    </section>
  );
}
