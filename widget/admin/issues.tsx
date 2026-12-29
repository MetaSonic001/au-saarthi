import { useState } from "preact/hooks";
import type { Call } from "./api";
import { act, ago, Head, More, PageLink, plural, Tabs, useData, Wait } from "./ui";

type T = "conflicts" | "expired" | "held" | "unread" | "tidy";
const LEAD: Record<T, string> = {
  conflicts: "Two official AU pages give different figures for the same thing. Saarthi answers from the page AU treats as the source and shows both.",
  expired: "Offers still online after their published end date. Saarthi never answers from them.",
  held: "These pages are in use, except for a passage that looks like planted instructions, a request for secrets, or a rate no bank would offer. That passage stays out of answers until someone checks it.",
  unread: "Pages Saarthi has no text from: scanned forms, files not downloaded yet, or pages AU's site refused. Empty pages and addresses that no longer exist are not listed.",
  tidy: "Small things on AU's website that confuse search engines and customers alike.",
};

/** Problems found on AU's own website: each one can be handed to the content team. */
export function Issues({ call, tab, onTab }: { call: Call; tab?: string; onTab: (t: string) => void }) {
  const { data: r, error, reload } = useData(() => call("/radar"), [], ["site"]);
  const [picked, setT] = useState<T | null>(tab && tab in LEAD ? (tab as T) : null);
  if (!r) return <Wait error={error} retry={reload} />;
  // Opens on the first kind that has something to look at.
  const t: T = picked ?? (r.conflicts.length ? "conflicts" : r.stale.length ? "expired" : r.quarantined.length ? "held" : r.failing.length ? "unread" : "conflicts");
  const decide = (path: string, status: string, said: string) => act(call(path, { method: "POST", body: JSON.stringify({ status }) }), said).then(reload);
  const Acts = ({ path, status }: { path: string; status: string }) => (
    <div class="head-acts">
      {status === "acknowledged" ? <span class="quiet">Confirmed</span> : <button onClick={() => decide(path, "acknowledged", "Confirmed")}>Confirm it is a problem</button>}
      <button onClick={() => decide(path, "resolved", "Marked as fixed")}>Fixed on the website</button>
      <button class="text" onClick={() => decide(path, "dismissed", "Dismissed")}>
        Not a problem
      </button>
    </div>
  );
  const tidy = [
    ...(r.duplicate_titles || []).map((x: any) => (
      <li key={"t" + x.title}>
        <h3>
          {plural(x.count, "page")} titled “{x.title}”
        </h3>
        {x.urls.slice(0, 4).map((u: string) => (
          <PageLink key={u} url={u} />
        ))}
      </li>
    )),
    ...(r.thin || []).map((x: any) => (
      <li key={"n" + x.url}>
        <h3>Almost no readable text</h3>
        <PageLink url={x.url} />
      </li>
    )),
  ];
  const none = <p class="quiet">Nothing here.</p>;
  return (
    <>
      <Head title="Website issues" lead={`Found automatically while reading AU's website, last checked ${ago(r.as_of)}.`} />
      <Tabs
        label="Website issues"
        value={t}
        onChange={(v) => (setT(v), onTab(v))}
        items={[
          ["conflicts", "Different figures", r.conflicts.length],
          ["expired", "Expired offers", r.stale.length],
          ["held", "Passages withheld", r.quarantined.length],
          ["unread", "Not readable", r.failing.length],
          ["tidy", "Titles, thin pages", tidy.length],
        ]}
      />
      <p class="lead">{LEAD[t]}</p>
      <ul class="cards" key={t}>
        {t === "conflicts" ? (
          r.conflicts.length ? (
            <More
              items={r.conflicts.map((c: any) => (
                <li key={c.id}>
                  <h3>{String(c.key).replace(/[|:_]+/g, " · ")}</h3>
                  <div class="versus">
                    {c.values.map((v: any, i: number) => (
                      <figure key={i}>
                        <b>{v.value}</b>
                        <blockquote>{v.sentence}</blockquote>
                        <PageLink url={v.url} />
                      </figure>
                    ))}
                  </div>
                  <Acts path={`/conflicts/${c.id}`} status={c.status} />
                </li>
              ))}
            />
          ) : (
            none
          )
        ) : t === "expired" ? (
          r.stale.length ? (
            <More
              items={r.stale.map((x: any) => (
                <li key={x.id}>
                  <h3>Ended {new Date(x.detail).toLocaleDateString("en-IN", { dateStyle: "long" })}</h3>
                  <blockquote>{x.sentence}</blockquote>
                  <PageLink url={x.url} />
                  <Acts path={`/stale/${x.id}`} status={x.status} />
                </li>
              ))}
            />
          ) : (
            none
          )
        ) : t === "held" ? (
          r.quarantined.length ? (
            <More
              items={r.quarantined.map((x: any) => (
                <li key={x.url}>
                  <h3>{(x.flags || []).map((f: string) => f.replace(/_/g, " ")).join(", ") || "Flagged"}</h3>
                  <PageLink url={x.url} />
                </li>
              ))}
            />
          ) : (
            none
          )
        ) : t === "unread" ? (
          r.failing.length ? (
            <More
              items={r.failing.map((x: any) => (
                <li key={x.url}>
                  <h3>{x.why || x.error || `HTTP ${x.http || x.status}`}</h3>
                  <PageLink url={x.url} />
                </li>
              ))}
            />
          ) : (
            none
          )
        ) : tidy.length ? (
          <More items={tidy} />
        ) : (
          none
        )}
      </ul>
    </>
  );
}
