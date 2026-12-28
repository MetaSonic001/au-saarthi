import { useState } from "preact/hooks";
import type { Call } from "./api";
import { act, ago, Head, num, PageLink, plural, Tabs, useData, Wait, when } from "./ui";

/** Every answer with its time, model calls, cost, checks and mark. Customers' questions keep times and counts only;
 * a test session started here also keeps what the model was sent and wrote, for a few days, and has each answer marked. */

interface Row {
  id: string;
  request_id: string;
  at: string;
  test: string;
  status: string;
  total_ms: number;
  calls: number;
  model_ms: number;
  retries: number;
  score: { score: number; reason: string } | null;
  question: string;
  answer: string;
  cost_usd: number;
  sources: number;
}
interface ModelCall {
  purpose: string;
  reason: string;
  start_ms: number;
  ms: number;
  tools?: string[];
  prompt?: number;
  cached?: number;
  completion?: number;
  reasoning?: number;
  tries?: unknown[];
  error?: string;
}
interface Recent {
  items: Row[];
  sessions: { code: string; questions: number; last: string; open: boolean }[];
  summary: { questions: number; typical_ms: number | null; slowest_ms: number | null; calls: number | null; answered: number; score: number | null; scored: number; cost_usd: number };
}

const STATUS: Record<string, string> = { answered: "Answered", not_found: "Not found", redirected: "Sent to AU's team", refused: "Declined", search_only: "Search only" };
const DID: Record<string, string> = { read: "Read the question", write: "Wrote the answer", agent: "Assistant step", judge: "Marked the answer" };
const CHECK: Record<string, string> = {
  unsupported_number: "a figure was not in the cited source",
  claim_mismatch: "a statement did not match its source",
  no_cite: "a statement had no source",
  unknown_cite: "a source did not exist",
  too_many_cites: "one sentence cited too many sources",
  product_mismatch: "the source was about another product",
  wrong_tenure: "the rate was for another period",
  wrong_category: "the rate was for another kind of customer",
  bad_link: "a link was not approved",
  wrong_language: "it was in the wrong language",
  policy_violation: "it broke a wording rule",
  bad_json: "the reply was cut off",
};
const secs = (ms: number | null) => (ms == null ? "–" : `${(ms / 1000).toFixed(1)} s`);
const mark = (s: number | null) => (s == null ? "–" : `${Math.round(s * 100)}%`);

/** One line per model call, placed on the time the whole answer took. A gap is Saarthi's own work: search and checks. */
function Calls({ calls, total }: { calls: ModelCall[]; total: number }) {
  if (!calls.length) return <p class="quiet">No model call: answered from AU's tables, or repeated from an answer already checked.</p>;
  return (
    <ul class="calls">
      {calls.map((c, i) => (
        <li key={i} title={`${secs(c.start_ms)} to ${secs(c.start_ms + c.ms)} of ${secs(total)}`}>
          <span>
            {DID[c.purpose] ?? c.purpose}
            <small>
              {c.reason}
              {c.tools?.length ? ` → ${c.tools.join(", ")}` : ""}
              {(c.tries?.length ?? 0) > 1 ? ` · sent ${c.tries!.length} times` : ""}
              {c.error ? ` · ${c.error}` : ""}
            </small>
          </span>
          <span class="lane">
            <i style={{ left: `${(100 * c.start_ms) / total}%`, width: `${Math.min(100, (100 * c.ms) / total)}%` }} />
          </span>
          <span class="secs">{secs(c.ms)}</span>
          <small style={{ gridColumn: "1 / -1" }}>
            {num(c.prompt)} tokens in{c.cached ? ` (${num(c.cached)} reused)` : ""}, {num(c.completion)} out{c.reasoning ? `, ${num(c.reasoning)} of them thinking` : ""}
          </small>
        </li>
      ))}
    </ul>
  );
}

const TITLE: Record<string, string> = { prompt: "Sent to the model", model_output: "The model wrote", verify: "Checks", retrieve: "Passages found", look_for: "Second search", intent: "How the question was read", agent: "Assistant's lookups" };

function Detail({ call, id }: { call: Call; id: string }) {
  const { data: d, error, reload } = useData(() => call(`/traces/${id}`), [id]);
  if (!d) return <Wait error={error} retry={reload} />;
  const failed: string[] = d.steps.flatMap((s: any) => s.checks_failed ?? []);
  return (
    <div class="drawer">
      <p class="answer">{d.answer || "No answer text was kept."}</p>
      <dl class="t-facts">
        <dt>Mark</dt>
        <dd>{d.score ? `${mark(d.score.score)}. ${d.score.reason}` : "Only answers in a test session are marked"}</dd>
        <dt>Checks</dt>
        <dd>{failed.length ? `Rewritten because ${[...new Set(failed)].map((c) => CHECK[c] ?? c).join("; ")}` : "Nothing to rewrite"}</dd>
        <dt>Asked</dt>
        <dd>
          {when(d.at)} · request {d.request_id}
        </dd>
      </dl>
      <h3>Where the time went</h3>
      <Calls calls={d.calls} total={Math.max(1, d.total_ms)} />
      {d.evidence.length ? (
        <>
          <h3>Sources quoted</h3>
          <ul class="asked">
            {d.evidence.map((e: any) => (
              <li key={e.n}>
                <span>
                  {e.quote}
                  <br />
                  <PageLink url={e.url} title={e.title} />
                </span>
                <b>{e.n}</b>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {d.detail ? (
        <>
          <h3>Everything it did</h3>
          {d.detail
            .filter((s: any) => TITLE[s.stage])
            .map((s: any, i: number) => (
              <details key={i}>
                <summary>
                  {secs(s.ms)} {TITLE[s.stage]}
                </summary>
                <pre class="tall">
                  {s.stage === "prompt"
                    ? s.messages.map((m: any) => `${m.role.toUpperCase()}\n${typeof m.content === "string" ? m.content : JSON.stringify(m.content, null, 1)}`).join("\n\n")
                    : JSON.stringify({ ...s, stage: undefined, ms: undefined }, null, 1)}
                </pre>
              </details>
            ))}
        </>
      ) : null}
    </div>
  );
}

function Totals({ s }: { s: Recent["summary"] }) {
  const rows: [string, string][] = [
    ["Questions", num(s.questions)],
    ["Typical time", secs(s.typical_ms)],
    ["Slowest", secs(s.slowest_ms)],
    ["Model calls each", s.calls == null ? "–" : String(s.calls)],
    ["Answered", s.questions ? `${Math.round((100 * s.answered) / s.questions)}%` : "–"],
    ...(s.scored ? ([["Average mark", mark(s.score)]] as [string, string][]) : []),
    ["Cost", `$${s.cost_usd.toFixed(4)}`],
  ];
  return (
    <dl class="figures wide">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function List({ call, rows, marked }: { call: Call; rows: Row[]; marked: boolean }) {
  const [open, setOpen] = useState("");
  if (!rows.length) return <p class="quiet">Nothing asked yet.</p>;
  const cols = marked ? 6 : 5;
  return (
    <table>
      <thead>
        <tr>
          <th>Question</th>
          <th>Result</th>
          <th class="num">Time</th>
          <th class="num">Model calls</th>
          <th class="num">Cost</th>
          {marked ? <th class="num">Mark</th> : null}
        </tr>
      </thead>
      <tbody>
        {rows.flatMap((r) => [
          <tr key={r.id} class="openable" onClick={() => setOpen(open === r.id ? "" : r.id)}>
            <td>
              <button class="q" aria-expanded={open === r.id}>
                {r.question || "Question not kept"}
              </button>
              <small class="quiet">{ago(r.at)}</small>
            </td>
            <td>{STATUS[r.status] ?? r.status}</td>
            <td class="num">{secs(r.total_ms)}</td>
            <td class="num">
              {r.calls}
              {r.retries ? <small class="quiet">{plural(r.retries, "retry", "retries")}</small> : null}
            </td>
            <td class="num">${r.cost_usd.toFixed(4)}</td>
            {marked ? <td class="num">{mark(r.score?.score ?? null)}</td> : null}
          </tr>,
          open === r.id ? (
            <tr key={`${r.id}d`}>
              <td colSpan={cols}>
                <Detail call={call} id={r.id} />
              </td>
            </tr>
          ) : null,
        ])}
      </tbody>
    </table>
  );
}

export function Answers({ call, tab, onTab }: { call: Call; tab?: string; onTab: (t: string) => void }) {
  const [view, setView] = useState<"customers" | "tests">(tab === "tests" ? "tests" : "customers");
  const [code, setCode] = useState("");
  const { data, error, reload } = useData<Recent>(() => call(`/traces?limit=100${view === "tests" ? `&tests_only=true&test=${code}` : ""}`), [view, code], ["questions"]);
  const start = async () => {
    let made = "";
    const ok = await act(call("/traces/sessions", { method: "POST" }).then((d) => (made = d.code)), "Test session started");
    if (ok) setCode(made);
    await reload();
  };
  const session = data?.sessions.find((s) => s.code === code);
  return (
    <>
      <Head title="Speed and accuracy" lead="How long each answer took, what it did in that time, and how good it was.">
        {view === "tests" ? (
          <button class="primary" onClick={start}>
            Start a test session
          </button>
        ) : null}
      </Head>
      <Tabs
        label="Whose questions"
        value={view}
        onChange={(v) => (setView(v), setCode(""), onTab(v))}
        items={[
          ["customers", "Customers"],
          ["tests", "Test sessions"],
        ]}
      />
      {view === "tests" ? (
        <>
          <p class="lead">
            Questions asked in a test session keep the prompts, passages and checks for 3 days, and a model marks each answer against its sources. The mark is a guide, not proof: the same
            kind of model wrote the answer. Use made-up details, not a customer's.
          </p>
          {data?.sessions.length ? (
            <div class="filters">
              <label>
                Session{" "}
                <select value={code} onChange={(e) => setCode((e.target as HTMLSelectElement).value)}>
                  <option value="">All sessions</option>
                  {code && !session ? <option value={code}>{code} · new</option> : null}
                  {data.sessions.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.code} · {plural(s.questions, "question")} · {ago(s.last)}
                    </option>
                  ))}
                </select>
              </label>
              {session?.open ? <button onClick={() => act(call(`/traces/sessions/${code}/end`, { method: "POST" }), "Test session ended").then(reload)}>End this session</button> : null}
            </div>
          ) : null}
          {code && (!session || session.open) ? (
            <div class="note">
              <p>Open the chat with this code; every question in that tab is recorded here for the next 4 hours.</p>
              <p>
                <a href={`/static/demo.html?saarthi_test=${code}`} target="_blank" rel="noopener">
                  Demo page
                </a>{" "}
                ·{" "}
                <a href={`https://www.au.bank.in/?saarthi_test=${code}`} target="_blank" rel="noopener">
                  AU's website
                </a>{" "}
                (needs the Saarthi browser extension)
              </p>
            </div>
          ) : null}
        </>
      ) : null}
      {data ? (
        <>
          <Totals s={data.summary} />
          <List call={call} rows={data.items} marked={view === "tests"} />
        </>
      ) : (
        <Wait error={error} retry={reload} />
      )}
    </>
  );
}
