import { useState } from "preact/hooks";
import type { Call } from "./api";
import { act, confirmWith, Head, More, num, Tabs, useData, Wait, when } from "./ui";

const FEATURE: Record<string, [string, string]> = {
  generation: ["AI answers", "Off: customers see search results and AU's official links only"],
  agent_loop: ["Calculations and planning", "Personal figures such as loan size, EMI and savings goals"],
  conversion_buttons: ["Product buttons", "Buttons that lead to AU's product pages and forms"],
  suggestions: ["Suggestions", "One labelled suggestion under some answers"],
  voice_input: ["Voice questions", "The microphone in the chat"],
  voice_output: ["Read answers aloud", "The speaker button on answers"],
  answer_cache: ["Reuse recent answers", "Faster and cheaper for repeated questions; cleared whenever content changes"],
  auto_breaker: ["Pause answers automatically on errors", "Switches to search results if the AI service keeps failing"],
};
const usd = (v?: number | null, dp = 2) => (v == null ? "–" : `$${v.toFixed(dp)}`);

function Switches({ call }: { call: Call }) {
  const { data: c, error, reload } = useData(() => call("/config"), [], ["site"]);
  if (!c) return <Wait error={error} retry={reload} />;
  async function set(name: string, value: boolean) {
    const title = FEATURE[name]?.[0] ?? name.replace(/_/g, " ");
    const note = await confirmWith({ title: `Turn ${title.toLowerCase()} ${value ? "on" : "off"}?`, action: value ? "Turn on" : "Turn off", danger: !value, reason: "Reason, for the audit log" });
    if (note !== null) await act(call("/features", { method: "POST", body: JSON.stringify({ name, value, note }) }), "Saved");
    reload();
  }
  return (
    <ul class="needs">
      {Object.entries(c.data.features || {}).map(([n, v]: any) => (
        <li key={n}>
          <div>
            <b>{FEATURE[n]?.[0] ?? n.replace(/_/g, " ").replace(/^./, (x: string) => x.toUpperCase())}</b>
            <small>{FEATURE[n]?.[1] ?? ""}</small>
          </div>
          <button role="switch" aria-checked={!!v} aria-label={FEATURE[n]?.[0] ?? n} class="switch" onClick={() => set(n, !v)}>
            <i /> {v ? "On" : "Off"}
          </button>
        </li>
      ))}
    </ul>
  );
}

function Spend({ call }: { call: Call }) {
  const { data: d, error, reload } = useData(() => call("/spend?days=14"), [], ["questions"]);
  if (!d) return <Wait error={error} retry={reload} />;
  const max = Math.max(0.0001, ...d.series.map((r: any) => r.cost_usd));
  return (
    <>
      {d.capped ? <p class="note bad">Today's budget is used up. Customers see search results and official links until midnight.</p> : null}
      <dl class="figures wide">
        <div>
          <dt>Today</dt>
          <dd>{usd(d.today_usd)}</dd>
        </div>
        <div>
          <dt>Daily limit</dt>
          <dd>{d.daily_cap_usd > 0 ? usd(d.daily_cap_usd) : "None"}</dd>
        </div>
        <div>
          <dt>This month</dt>
          <dd>{usd(d.month_to_date_usd)}</dd>
        </div>
        <div>
          <dt>Per written answer</dt>
          <dd>{usd(d.avg_cost_per_model_answer_usd, 4)}</dd>
        </div>
      </dl>
      <h2>Model cost a day</h2>
      <table>
        <thead>
          <tr>
            <th>Day</th>
            <th class="r">Questions</th>
            <th>Cost</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {[...d.series].reverse().map((r: any) => (
            <tr key={r.day}>
              <td>{r.day}</td>
              <td class="r">{num(r.questions)}</td>
              <td>{usd(r.cost_usd, 3)}</td>
              <td class="wide">
                <span class="bar-track">
                  <i style={{ width: `${(100 * r.cost_usd) / max}%` }} />
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p class="quiet">
        Estimated from the model's price list, test runs included. One person can ask {d.limits.per_session_per_minute} questions a minute; one network address {d.limits.per_ip_per_day || "unlimited"} a day.
        {d.limits.model_questions_per_minute
          ? ` If a flood comes from many addresses, at most ${d.limits.model_questions_per_minute} questions a minute reach the AI model, and one hour can use at most $${d.limits.hourly_cap_usd} of the budget; the rest are answered from rate tables, calculators and official pages.`
          : ""}
        {d.aws?.enabled && !d.aws.error ? ` AWS this month: ${usd(d.aws.month_to_date_usd)}.` : ""}
      </p>
    </>
  );
}

function Versions({ call }: { call: Call }) {
  const { data: d, error, reload } = useData(async () => ({ cfg: await call("/config"), idx: await call("/index") }), [], ["site"]);
  if (!d) return <Wait error={error} retry={reload} />;
  const back = async (what: string, path: string) => {
    if ((await confirmWith({ title: `Go back to ${what}?`, body: "Customers see the change within a minute. You can switch again at any time.", action: "Go back" })) !== null) await act(call(path, { method: "POST" }), "Switched").then(reload);
  };
  return (
    <>
      <h2>Settings</h2>
      <table>
        <tbody>
          <More
            start={8}
            items={d.cfg.history.map((h: any) => (
              <tr key={h.id}>
                <td>Version {h.id}</td>
                <td>
                  {h.note}
                  <small class="quiet">
                    {h.author}, {when(h.created_at)}
                  </small>
                </td>
                <td class="r">{h.active ? <b>In use</b> : <button onClick={() => back(`settings version ${h.id}`, `/config/${h.id}/rollback`)}>Go back to this</button>}</td>
              </tr>
            ))}
          />
        </tbody>
      </table>
      <h2>Website content</h2>
      <table>
        <tbody>
          {d.idx.map((i: any) => (
            <tr key={i.name}>
              <td>{i.name.replace("saarthi_v", "Version ")}</td>
              <td>
                {num(i.pages)} pages, {num(i.chunks)} passages<small class="quiet">{when(i.created_at)}</small>
              </td>
              <td class="r">{i.active ? <b>In use</b> : <button onClick={() => back(`content ${i.name}`, `/index/${i.name}/activate`)}>Go back to this</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Audit({ call }: { call: Call }) {
  const { data, error, reload } = useData<any[]>(() => call("/audit?limit=100"), [], ["site"]);
  if (!data) return <Wait error={error} retry={reload} />;
  return (
    <table>
      <thead>
        <tr>
          <th>When</th>
          <th>Who</th>
          <th>What</th>
          <th>Details</th>
        </tr>
      </thead>
      <tbody>
        <More
          start={20}
          items={data.map((a, i) => (
            <tr key={i}>
              <td>{when(a.at)}</td>
              <td>{a.actor}</td>
              <td>{a.action.replace(/[._]/g, " ")}</td>
              <td class="quiet">
                {Object.entries(a.detail || {})
                  .filter(([, v]) => v !== null && v !== "" && v !== false)
                  .map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`)
                  .join(", ")
                  .slice(0, 200)}
              </td>
            </tr>
          ))}
        />
      </tbody>
    </table>
  );
}

type T = "switches" | "spend" | "versions" | "audit";
export function Settings({ call, tab, onTab }: { call: Call; tab?: string; onTab: (t: string) => void }) {
  const [t, setT] = useState<T>((tab as T) || "switches");
  return (
    <>
      <Head title="Settings" lead="Every change here is written to the audit log with your name." />
      <Tabs label="Settings" value={t} onChange={(v) => (setT(v), onTab(v))} items={[["switches", "Features"], ["spend", "Cost"], ["versions", "Undo a change"], ["audit", "Audit log"]]} />
      {t === "switches" ? <Switches call={call} /> : t === "spend" ? <Spend call={call} /> : t === "versions" ? <Versions call={call} /> : <Audit call={call} />}
    </>
  );
}
