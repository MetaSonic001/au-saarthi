import { useEffect, useState } from "preact/hooks";
import type { Call } from "./api";
import { act, Bars, confirmWith, Head, More, num, PageLink, Period, plural, saveCsv, Tabs, useData, Wait, when } from "./ui";

const LANG: Record<string, string> = { en: "English", hi: "Hindi", hinglish: "Hinglish" };
const STATUS: Record<string, string> = { answered: "Answered", not_found: "Not found", redirected: "Sent to AU's team", refused: "Declined", search_only: "Search only" };

function List({ rows, empty }: { rows: { question: string; count: number }[]; empty: string }) {
  if (!rows?.length) return <p class="quiet">{empty}</p>;
  return (
    <ol class="asked">
      <More
        start={12}
        items={rows.map((r) => (
          <li key={r.question}>
            <span>{r.question}</span>
            <b title="times asked">{num(r.count)}</b>
          </li>
        ))}
      />
    </ol>
  );
}

function Gaps({ call }: { call: Call }) {
  const { data, error, reload } = useData(() => call("/radar"), [], ["questions", "site"]);
  if (!data) return <Wait error={error} retry={reload} />;
  return (
    <>
      <p class="lead">Banking questions Saarthi could not answer from AU's website, from the last 7 days or since Saarthi itself was last updated. Each one is a page AU could add, or a page Saarthi has not read yet.</p>
      {data.content_gaps?.length ? (
        <p>
          <button onClick={() => saveCsv("saarthi-unanswered", ["Question", "Times asked"], data.content_gaps.map((r: any) => [r.question, r.count]))}>Download for Excel</button>
        </p>
      ) : null}
      <List rows={data.content_gaps} empty="No unanswered banking questions since Saarthi was last updated." />
    </>
  );
}

function Asked({ call }: { call: Call }) {
  const [days, setDays] = useState(7);
  const { data: d, error, reload } = useData(() => call(`/insights?days=${days}`), [days], ["questions"]);
  if (!d) return <Wait error={error} retry={reload} />;
  return (
    <>
    <Period days={days} onChange={setDays} />
    <div class="split">
      <section>
        <h2>Asked most</h2>
        <List rows={d.top_questions} empty="No questions yet." />
      </section>
      <section>
        <h2>Sent to a person or secure channel</h2>
        <List rows={d.to_human} empty="None in this period." />
        <h2>By language</h2>
        <Bars
          unit="questions"
          empty="No questions yet."
          rows={Object.entries(d.by_language).map(([l, s]: any) => {
            const total = Object.values(s).reduce((a: number, b: any) => a + b, 0) as number;
            return { name: LANG[l] ?? l, value: total, note: total ? `${Math.round((100 * (s.answered ?? 0)) / total)}% answered` : "" };
          })}
        />
      </section>
    </div>
    </>
  );
}

function Products({ call }: { call: Call }) {
  const [days, setDays] = useState(7);
  const { data: d, error, reload } = useData(() => call(`/insights?days=${days}`), [days], ["questions"]);
  if (!d) return <Wait error={error} retry={reload} />;
  const rows = Object.entries(d.conversion?.products ?? {}).filter(([, v]: any) => v.start_shown || v.learn_shown) as [string, any][];
  return (
    <>
      <p class="lead">Which products people ask about, and how many go on to AU's own page or application form from an answer.</p>
      <Period days={days} onChange={setDays} />
      <section>
        <h2>Interest</h2>
        <Bars unit="answers" empty="No questions yet." rows={(d.products || []).map((p: any) => ({ name: p.area, value: p.count }))} />
      </section>
      <section>
        <h2>From answer to AU</h2>
        {rows.length ? (
          <table>
            <thead>
              <tr>
                <th>Product</th>
                <th class="r">Apply button shown</th>
                <th class="r">Opened</th>
                <th class="r">Page button shown</th>
                <th class="r">Opened</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(([p, v]) => (
                <tr key={p}>
                  <td>{p.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())}</td>
                  <td class="r">{num(v.start_shown)}</td>
                  <td class="r">{num(v.start_clicked)}</td>
                  <td class="r">{num(v.learn_shown)}</td>
                  <td class="r">{num(v.learn_clicked)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p class="quiet">No product buttons have been shown yet.</p>
        )}
      </section>
    </>
  );
}

/** The pages an answer was built on: stored as addresses, or as objects with one. */
const sources = (r: any): string[] => [...new Set((r.citations || []).map((c: any) => (typeof c === "string" ? c : c?.url)).filter(Boolean))] as string[];
const helpful = (n?: number | null) => (n ? (n > 0 ? "Helpful" : "Not helpful") : "");

function Pick({ label, value, onChange, items }: { label: string; value: string; onChange: (v: string) => void; items: [string, string][] }) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange((e.target as HTMLSelectElement).value)}>
      <option value="">{label}</option>
      {items.map(([id, name]) => (
        <option key={id} value={id}>
          {name}
        </option>
      ))}
    </select>
  );
}

function Recent({ call }: { call: Call }) {
  const [typed, setTyped] = useState("");
  const [f, setF] = useState({ q: "", status: "", lang: "", feedback: "" });
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const id = setTimeout(() => setF((x) => (x.q === typed.trim() ? x : { ...x, q: typed.trim() })), 350);
    return () => clearTimeout(id);
  }, [typed]);
  const query = new URLSearchParams({ limit: "200", ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) });
  const { data, error, reload } = useData<any[]>(() => call(`/interactions?${query}`), [f.q, f.status, f.lang, f.feedback], open ? [] : ["questions"]); // no new rows while someone is reading an answer
  const filtered = Object.values(f).some(Boolean);
  if (!data) return <Wait error={error} retry={reload} />;
  const save = () =>
    saveCsv(
      "saarthi-conversations",
      ["When", "Question", "Answer", "Result", "Language", "Customer said", "Seconds", "Sources"],
      data.map((r) => [when(r.at), r.question, r.answer, STATUS[r.status] ?? r.status, LANG[r.lang] ?? r.lang, helpful(r.feedback), +(r.latency_ms / 1000).toFixed(1), sources(r).join(" ")]),
    );
  return (
    <>
      <p class="lead">Personal details are masked before anything is stored, and conversations are deleted after 30 days. Open a question to read the answer and its sources.</p>
      <div class="filters">
        <input type="search" placeholder="Search questions" aria-label="Search questions" value={typed} onInput={(e) => setTyped((e.target as HTMLInputElement).value)} />
        <Pick label="Any result" value={f.status} onChange={(status) => setF({ ...f, status })} items={Object.entries(STATUS)} />
        <Pick label="Any language" value={f.lang} onChange={(lang) => setF({ ...f, lang })} items={Object.entries(LANG)} />
        <Pick label="Any rating" value={f.feedback} onChange={(feedback) => setF({ ...f, feedback })} items={[["1", "Helpful"], ["-1", "Not helpful"]]} />
        {filtered ? (
          <button class="text" onClick={() => (setTyped(""), setF({ q: "", status: "", lang: "", feedback: "" }))}>
            Clear
          </button>
        ) : null}
        <button class="push" disabled={!data.length} onClick={save}>
          Download for Excel
        </button>
      </div>
      <p class="quiet count" role="status">
        {data.length >= 200 ? "The latest 200 are shown. Search to find older ones." : plural(data.length, "conversation")}
      </p>
      {data.length ? (
        <table class="chats" key={query.toString()}>
          <thead>
            <tr>
              <th>Question</th>
              <th>Result</th>
              <th class="r">Time</th>
              <th>When</th>
            </tr>
          </thead>
          <tbody>
            <More
              start={25}
              items={data.map((r) => (
                <tr key={r.id}>
                  <td>
                    <button class="text left" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>
                      {r.question}
                    </button>
                    {open === r.id ? (
                      <div class="answer">
                        {(r.answer || "No text was shown.").replace(/\*\*|\s?\[[ST]?\d+\]/g, "")}
                        {sources(r).length ? (
                          <div class="from">
                            <b>From</b>
                            {sources(r).map((u) => (
                              <PageLink key={u} url={u} />
                            ))}
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </td>
                  <td>
                    <span class="state">
                      <i class={`end-${r.status === "answered" ? "answered" : r.status === "redirected" ? "team" : "missed"}`} aria-hidden="true" />
                      {STATUS[r.status] ?? r.status}
                    </span>
                    <small class="quiet">
                      {LANG[r.lang] ?? r.lang}
                      {r.feedback ? `, marked ${helpful(r.feedback).toLowerCase()}` : ""}
                    </small>
                  </td>
                  <td class="r">{(r.latency_ms / 1000).toFixed(1)} s</td>
                  <td>{when(r.at)}</td>
                </tr>
              ))}
            />
          </tbody>
        </table>
      ) : (
        <p class="quiet">{filtered ? "No conversation matches these filters." : "No questions yet."}</p>
      )}
    </>
  );
}

function Fixes({ call }: { call: Call }) {
  const { data: r, error, reload } = useData(() => call("/fixes?status=open"), [], ["questions", "site"]);
  if (!r) return <Wait error={error} retry={reload} />;
  const active = r.pins.filter((p: any) => p.active);
  async function approve(g: any) {
    const note = await confirmWith({ title: "Use this page for questions like this?", body: "It moves up in the search for similar questions. Answers are still checked against the page, and you can undo this.", action: "Use this page", reason: "Reason, for the audit log" });
    if (note !== null) await act(call(`/fixes/${g.ids[0]}`, { method: "POST", body: JSON.stringify({ decision: "approve", url: null, note }) }), "Saved").then(reload);
  }
  const reject = (g: any) => act(call(`/fixes/${g.ids[0]}`, { method: "POST", body: JSON.stringify({ decision: "reject", url: null, note: "" }) }), "Removed from the list").then(reload);
  return (
    <>
      <p class="lead">Customers who said the page was wrong, and answers the nightly check scored low.</p>
      {r.suggestions.length ? (
        <ul class="cards">
          <More
            items={r.suggestions.map((g: any) => (
              <li key={g.ids[0]}>
                <h3>{g.question}</h3>
                <dl>
                  <dt>Saarthi used</dt>
                  <dd>
                    <PageLink url={g.shown_url} />
                  </dd>
                  <dt>Better page</dt>
                  <dd>{g.chosen_url ? <PageLink url={g.chosen_url} /> : "None of the pages offered fitted: this may be missing from AU's website."}</dd>
                </dl>
                <div class="head-acts">
                  {g.chosen_url ? (
                    <button class="primary" onClick={() => approve(g)}>
                      Use this page
                    </button>
                  ) : null}
                  <button onClick={() => reject(g)}>Leave as it is</button>
                  <small class="quiet">Reported {plural(g.count, "time")}</small>
                </div>
              </li>
            ))}
          />
        </ul>
      ) : (
        <p class="quiet">No corrections waiting.</p>
      )}
      {active.length ? (
        <section>
          <h2>Corrections in use</h2>
          <ul class="needs">
            {active.map((p: any) => (
              <li key={p.id}>
                <div>
                  <b>{p.query}</b>
                  <PageLink url={p.url} />
                </div>
                <button onClick={() => act(call(`/pins/${p.id}/disable`, { method: "POST" }), "Correction removed").then(reload)}>Undo</button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}

type T = "gaps" | "asked" | "products" | "recent" | "fixes";
const TABS: [T, string][] = [["recent", "Conversations"], ["gaps", "Unanswered"], ["asked", "Asked most"], ["products", "Product interest"], ["fixes", "Corrections"]];
export function Customers({ call, tab, onTab }: { call: Call; tab?: string; onTab: (t: string) => void }) {
  const [t, setT] = useState<T>(TABS.find(([id]) => id === tab)?.[0] ?? "recent");
  return (
    <>
      <Head title="Customers" lead="What people ask, where answers fall short, and what they do next." />
      <Tabs
        label="Customers"
        value={t}
        onChange={(v) => (setT(v), onTab(v))}
        items={TABS}
      />
      {t === "gaps" ? <Gaps call={call} /> : t === "asked" ? <Asked call={call} /> : t === "products" ? <Products call={call} /> : t === "recent" ? <Recent call={call} /> : <Fixes call={call} />}
    </>
  );
}
