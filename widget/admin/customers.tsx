import { useState } from "preact/hooks";
import type { Call } from "./api";
import { act, Bars, confirmWith, Head, More, num, PageLink, plural, Tabs, useData, Wait, when } from "./ui";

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
  const { data, error, reload } = useData(() => call("/radar"));
  if (!data) return <Wait error={error} retry={reload} />;
  return (
    <>
      <p class="lead">Banking questions with no reliable answer on AU's website in the last 7 days. Each one is a page AU could add, or a page Saarthi has not read yet.</p>
      <List rows={data.content_gaps} empty="Every banking question this week had an answer." />
    </>
  );
}

function Asked({ call }: { call: Call }) {
  const { data: d, error, reload } = useData(() => call("/insights"));
  if (!d) return <Wait error={error} retry={reload} />;
  return (
    <div class="split">
      <section>
        <h2>Asked most</h2>
        <List rows={d.top_questions} empty="No questions yet." />
      </section>
      <section>
        <h2>Sent to a person or secure channel</h2>
        <List rows={d.to_human} empty="None this week." />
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
  );
}

function Products({ call }: { call: Call }) {
  const { data: d, error, reload } = useData(() => call("/insights"));
  if (!d) return <Wait error={error} retry={reload} />;
  const rows = Object.entries(d.conversion?.products ?? {}).filter(([, v]: any) => v.start_shown || v.learn_shown) as [string, any][];
  return (
    <>
      <p class="lead">Which products people ask about, and how many go on to AU's own page or application form from an answer.</p>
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

function Recent({ call }: { call: Call }) {
  const { data, error, reload } = useData<any[]>(() => call("/interactions?limit=60"));
  const [open, setOpen] = useState<number | null>(null);
  if (!data) return <Wait error={error} retry={reload} />;
  return (
    <>
      <p class="lead">Personal details are masked before anything is stored. Open a row to read the answer the customer got.</p>
      <table>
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
            start={20}
            items={data.map((r, i) => (
              <tr key={i}>
                <td>
                  <button class="text left" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)}>
                    {r.question}
                  </button>
                  {open === i ? <p class="answer">{r.answer || "No text was shown."}</p> : null}
                </td>
                <td>
                  {STATUS[r.status] ?? r.status}
                  <small class="quiet">{LANG[r.lang] ?? r.lang}{r.feedback ? (r.feedback > 0 ? ", marked helpful" : ", marked not helpful") : ""}</small>
                </td>
                <td class="r">{(r.latency_ms / 1000).toFixed(1)} s</td>
                <td>{when(r.at)}</td>
              </tr>
            ))}
          />
        </tbody>
      </table>
      {data.length ? null : <p class="quiet">No questions yet.</p>}
    </>
  );
}

function Fixes({ call }: { call: Call }) {
  const { data: r, error, reload } = useData(() => call("/fixes?status=open"));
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
export function Customers({ call, tab }: { call: Call; tab?: string }) {
  const [t, setT] = useState<T>((tab as T) || "gaps");
  return (
    <>
      <Head title="Customers" lead="What people ask, where answers fall short, and what they do next." />
      <Tabs
        label="Customers"
        value={t}
        onChange={setT}
        items={[
          ["gaps", "Unanswered"],
          ["asked", "Asked most"],
          ["products", "Product interest"],
          ["recent", "Conversations"],
          ["fixes", "Corrections"],
        ]}
      />
      {t === "gaps" ? <Gaps call={call} /> : t === "asked" ? <Asked call={call} /> : t === "products" ? <Products call={call} /> : t === "recent" ? <Recent call={call} /> : <Fixes call={call} />}
    </>
  );
}
