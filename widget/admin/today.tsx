import type { Call } from "./api";
import { act, ago, Bars, confirmWith, DayChart, Head, num, plural, useData, Wait } from "./ui";

export type Go = (page: string, tab?: string) => void;

export async function setAnswers(call: Call, on: boolean): Promise<boolean> {
  const reason = await confirmWith(
    on
      ? { title: "Turn AI answers back on?", action: "Turn on", reason: "Reason, for the audit log" }
      : {
          title: "Pause AI answers?",
          body: "Within seconds customers see search results and AU's official links instead of written answers. Nothing is lost, and you can turn it back on at any time.",
          action: "Pause answers",
          danger: true,
          reason: "Reason, for the audit log",
        },
  );
  if (reason === null) return false;
  return act(call("/features", { method: "POST", body: JSON.stringify({ name: "generation", value: on, note: reason }) }), on ? "AI answers are on" : "AI answers are paused");
}

/** The first page: is it working, what needs a person, and what customers wanted this week. */
export function Today({ call, go }: { call: Call; go: Go }) {
  const { data: d, error, reload } = useData(
    async () => {
      const [o, ins, radar, fixes] = await Promise.all([call("/overview"), call("/insights"), call("/radar"), call("/fixes?status=open")]);
      return { o, ins, radar, fixes };
    },
    [],
    ["questions", "site"],
  );
  const pages = useData(() => call("/coverage"), [], ["site"]);
  const cov = pages.data;
  if (!d || !cov) return <Wait error={error || pages.error} retry={() => (reload(), pages.reload())} />;
  const { o, ins, radar, fixes } = d;
  const f = ins.funnel;
  const on = o.generation_enabled && !o.breaker_open;
  const behind = cov.counts.update + cov.counts.waiting;
  const gaps = radar.content_gaps?.length ?? 0;
  const answered = f.questions ? Math.round((100 * f.answered_with_citations) / f.questions) : null;

  const needs: { n: number; what: string; why: string; act: string; to: () => void }[] = [
    { n: behind, what: `${plural(behind, "page")} on AU's website to read`, why: `${num(cov.counts.update)} changed, ${num(cov.counts.waiting)} not read yet`, act: "Review and update", to: () => go("coverage") },
    { n: gaps, what: `${plural(gaps, "banking question")} without an answer`, why: "Asked by customers in the last 7 days", act: "See the questions", to: () => go("customers", "gaps") },
    { n: radar.conflicts?.length ?? 0, what: `${plural(radar.conflicts?.length ?? 0, "figure")} that differ between AU pages`, why: "Two official pages show different values", act: "Compare them", to: () => go("issues", "conflicts") },
    { n: radar.stale?.length ?? 0, what: `${plural(radar.stale?.length ?? 0, "offer")} past the end date still online`, why: "Never used in answers", act: "See the pages", to: () => go("issues", "expired") },
    { n: fixes.suggestions?.length ?? 0, what: `${plural(fixes.suggestions?.length ?? 0, "answer")} from the wrong page`, why: "Reported by customers or the nightly check", act: "Correct them", to: () => go("customers", "fixes") },
    { n: radar.quarantined?.length ?? 0, what: `${plural(radar.quarantined?.length ?? 0, "page")} with a passage withheld`, why: "Text that looks like planted instructions, a request for secrets or an unlikely rate", act: "Check them", to: () => go("issues", "held") },
  ].filter((x) => x.n > 0);

  return (
    <>
      <Head title="Today" />
      <section class={on ? "health" : "health off"}>
        <div>
          <h2>{on ? "Saarthi is answering customers" : o.breaker_open ? "Answers paused themselves after repeated AI errors" : "AI answers are paused"}</h2>
          <p>
            {on
              ? `Content read ${ago(o.last_successful_crawl)}. Typical answer in ${o.week.p50_ms ? (o.week.p50_ms / 1000).toFixed(1) + " s" : "–"}.`
              : "Customers see search results and AU's official links."}
          </p>
        </div>
        {o.breaker_open ? (
          <button class="primary" onClick={() => act(call("/breaker/reset", { method: "POST" }), "Answers are on again").then(reload)}>
            Try again now
          </button>
        ) : (
          <button class={on ? "" : "primary"} onClick={() => setAnswers(call, !on).then((ok) => (ok ? reload() : undefined))}>
            {on ? "Pause AI answers" : "Turn answers on"}
          </button>
        )}
      </section>

      <div class="split">
        <section>
          <h2>Needs you</h2>
          {needs.length ? (
            <ul class="needs">
              {needs.map((x) => (
                <li key={x.what}>
                  <div>
                    <b>{x.what}</b>
                    <small>{x.why}</small>
                  </div>
                  <button onClick={x.to}>{x.act}</button>
                </li>
              ))}
            </ul>
          ) : (
            <p class="quiet">Nothing right now.</p>
          )}
        </section>
        <section>
          <h2>Last 7 days</h2>
          <dl class="figures">
            <div>
              <dt>Questions asked</dt>
              <dd>{num(f.questions)}</dd>
            </div>
            <div>
              <dt>Answered with a source</dt>
              <dd>{answered == null ? "–" : `${answered}%`}</dd>
            </div>
            <div>
              <dt>Went on to an AU page or form</dt>
              <dd>{num(f.buttons_clicked)}</dd>
            </div>
            <div>
              <dt>Model cost per question</dt>
              <dd>${(o.week.avg_cost_usd || 0).toFixed(4)}</dd>
            </div>
          </dl>
        </section>
      </div>
      <section>
        <div class="dept-h">
          <h2>Questions a day</h2>
          <button class="text" onClick={() => go("customers", "recent")}>
            Read the conversations
          </button>
        </div>
        <DayChart days={ins.by_day} />
      </section>
      <section>
        <div class="dept-h">
          <h2>What customers wanted</h2>
          <button class="text" onClick={() => go("customers", "products")}>
            See product interest
          </button>
        </div>
        <Bars unit="answers" empty="No customer questions this week. Interest by product appears here once people start asking." rows={(ins.products || []).slice(0, 6).map((p: any) => ({ name: p.area, value: p.count }))} />
      </section>
    </>
  );
}
