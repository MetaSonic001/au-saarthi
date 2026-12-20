import { render } from "preact";
import { useEffect, useState } from "preact/hooks";

/** Saarthi admin console. Proof of concept: username + password (server-side session cookie). Production: the
 * bank's SSO (OIDC bearer token), already supported below. Team scripts may still use X-Admin-Key. */

const API = (window as any).SAARTHI_API || location.origin;

function useKey(): [string, (k: string) => void] {
  const [k, setK] = useState(sessionStorage.getItem("saarthi-admin-key") || "");
  return [k, (v: string) => (sessionStorage.setItem("saarthi-admin-key", v), setK(v))];
}

// ---- Bank SSO (OIDC authorization code + PKCE). The session holds an ID token; there is no client secret. ----
const SSO_PREFIX = "sso:";

function b64url(bytes: ArrayBuffer | Uint8Array) {
  const a = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return btoa(String.fromCharCode(...a)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function ssoConfig(): Promise<any | null> {
  try {
    return (await (await fetch(`${API}/v1/auth/config`)).json()).oidc;
  } catch {
    return null;
  }
}

async function ssoStart(cfg: any) {
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(32)));
  const state = b64url(crypto.getRandomValues(new Uint8Array(16)));
  const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  sessionStorage.setItem("saarthi-pkce", JSON.stringify({ verifier, state }));
  const u = new URL(cfg.authorization_endpoint);
  const redirect = location.origin + location.pathname;
  Object.entries({ response_type: "code", client_id: cfg.client_id, redirect_uri: redirect, scope: cfg.scope, state, code_challenge: challenge, code_challenge_method: "S256" }).forEach(
    ([k, v]) => u.searchParams.set(k, String(v)),
  );
  location.assign(u.toString());
}

/** Called on load: finishes the redirect from the IdP and returns "sso:<id_token>" for the session. */
async function ssoFinish(): Promise<string | null> {
  const q = new URLSearchParams(location.search);
  const code = q.get("code");
  if (!code) return null;
  const saved = JSON.parse(sessionStorage.getItem("saarthi-pkce") || "{}");
  sessionStorage.removeItem("saarthi-pkce");
  history.replaceState(null, "", location.pathname);
  if (!saved.state || saved.state !== q.get("state")) throw new Error("sign-in state mismatch; try again");
  const cfg = await ssoConfig();
  if (!cfg) throw new Error("SSO not configured");
  const body = new URLSearchParams({ grant_type: "authorization_code", client_id: cfg.client_id, code, redirect_uri: location.origin + location.pathname, code_verifier: saved.verifier });
  const r = await fetch(cfg.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body });
  if (!r.ok) throw new Error(`sign-in failed (${r.status})`);
  const tok = await r.json();
  return SSO_PREFIX + tok.id_token;
}

// A password sign-in keeps no secret in the page: the session lives in an HttpOnly cookie; this marker only says so.
const COOKIE_SESSION = "cookie-session";

async function passwordLogin(username: string, password: string): Promise<string> {
  const r = await fetch(`${API}/v1/admin/login`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "content-type": "application/json", "x-saarthi-admin": "1" },
    body: JSON.stringify({ username, password }),
  });
  if (!r.ok) {
    let msg = `Sign-in failed (${r.status})`;
    try {
      msg = (await r.json()).detail || msg;
    } catch {}
    throw new Error(msg);
  }
  return COOKIE_SESSION;
}

async function signOut(key: string) {
  if (key === COOKIE_SESSION) await fetch(`${API}/v1/admin/logout`, { method: "POST", credentials: "same-origin", headers: { "x-saarthi-admin": "1" } }).catch(() => {});
}

async function call(key: string, path: string, init: RequestInit = {}) {
  const auth: Record<string, string> =
    key === COOKIE_SESSION ? { "x-saarthi-admin": "1" } : key.startsWith(SSO_PREFIX) ? { authorization: `Bearer ${key.slice(SSO_PREFIX.length)}` } : { "x-admin-key": key };
  const r = await fetch(`${API}/v1/admin${path}`, { ...init, credentials: "same-origin", headers: { "content-type": "application/json", ...auth, ...(init.headers || {}) } });
  if (r.status === 401) {
    sessionStorage.removeItem("saarthi-admin-key");
    location.reload();
  }
  if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 300)}`);
  return r.json();
}

const fmt = (d?: string | null) => (d ? new Date(d).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—");

function Stat({ label, value, tone }: { label: string; value: any; tone?: "ok" | "warn" | "bad" }) {
  return (
    <div class={`stat ${tone || ""}`}>
      <span>{label}</span>
      <b>{value ?? "—"}</b>
    </div>
  );
}

function Overview({ k, refresh }: { k: string; refresh: number }) {
  const [o, setO] = useState<any>(null);
  const [err, setErr] = useState("");
  const [scope, setScope] = useState("all");
  const [target, setTarget] = useState("");
  const [rebuild, setRebuild] = useState(false);
  const load = () => call(k, "/overview").then(setO).catch((e) => setErr(String(e)));
  useEffect(() => {
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [refresh]);

  async function crawl() {
    const body: any = { scope, rebuild };
    if (scope === "prefix") body.prefix = target;
    if (scope === "urls") body.urls = target.split(/\s+/).filter(Boolean);
    try {
      await call(k, "/crawl", { method: "POST", body: JSON.stringify(body) });
      load();
    } catch (e) {
      alert(e);
    }
  }
  async function kill(on: boolean) {
    const note = prompt(on ? "Reason for resuming AI answers?" : "Reason for pausing AI answers (kill switch)?");
    if (!note) return;
    await call(k, "/features", { method: "POST", body: JSON.stringify({ name: "generation", value: on, note }) });
    load();
  }
  if (err) return <p class="err">{err}</p>;
  if (!o) return <p>Loading…</p>;
  const fresh = o.last_successful_crawl && Date.now() - new Date(o.last_successful_crawl).getTime() < 26 * 3600e3;
  return (
    <>
      <section class="kill">
        <div>
          <h2>AI answers are {o.generation_enabled ? "ON" : "PAUSED"}</h2>
          <p>
            Kill switch: pausing stops all generated answers within seconds. Saarthi then shows search results and official links only. Every change is
            audited.
            {o.breaker_open ? <b class="bad"> The automatic breaker is open (high LLM error rate).</b> : null}
          </p>
        </div>
        {o.generation_enabled ? (
          <button class="danger" onClick={() => kill(false)}>
            Pause AI answers
          </button>
        ) : (
          <button class="primary" onClick={() => kill(true)}>
            Resume AI answers
          </button>
        )}
        {o.breaker_open ? <button onClick={() => call(k, "/breaker/reset", { method: "POST" }).then(load)}>Reset breaker</button> : null}
      </section>
      <div class="stats">
        <Stat label="Indexed pages" value={o.pages.ok ?? 0} />
        <Stat label="Chunks" value={o.chunks} />
        <Stat label="Last good crawl" value={fmt(o.last_successful_crawl)} tone={fresh ? "ok" : "bad"} />
        <Stat label="Blocked / errors" value={(o.pages.blocked ?? 0) + (o.pages.error ?? 0)} tone={(o.pages.blocked ?? 0) + (o.pages.error ?? 0) ? "warn" : "ok"} />
        <Stat label="Duplicates" value={o.pages.duplicate ?? 0} />
        <Stat label="Quarantined" value={o.pages.quarantined ?? 0} tone={o.pages.quarantined ? "warn" : undefined} />
        <Stat label="Open conflicts" value={o.open_conflicts} tone={o.open_conflicts ? "warn" : "ok"} />
        <Stat label="Stale items" value={o.open_stale} tone={o.open_stale ? "warn" : "ok"} />
        <Stat label="Chats (7 d)" value={o.week.chats} />
        <Stat label="p50 / p95 latency" value={`${o.week.p50_ms ? Math.round(o.week.p50_ms) : "—"} / ${o.week.p95_ms ? Math.round(o.week.p95_ms) : "—"} ms`} />
        <Stat label="Avg cost / chat" value={`$${(o.week.avg_cost_usd || 0).toFixed(5)}`} />
        <Stat label="Index / config" value={`${o.index_version} · v${o.config_version}`} />
      </div>
      <section>
        <h3>Refresh content</h3>
        <div class="row">
          <select value={scope} onChange={(e) => setScope((e.target as HTMLSelectElement).value)}>
            <option value="all">Whole site (sitemap)</option>
            <option value="prefix">One section (path prefix)</option>
            <option value="urls">Specific URLs</option>
          </select>
          {scope !== "all" ? <input placeholder={scope === "prefix" ? "/personal-banking/term-deposits" : "https://www.au.bank.in/…  (space separated)"} value={target} onInput={(e) => setTarget((e.target as HTMLInputElement).value)} /> : null}
          <label>
            <input type="checkbox" checked={rebuild} onChange={(e) => setRebuild((e.target as HTMLInputElement).checked)} /> Full rebuild as new index version
          </label>
          <button class="primary" disabled={o.crawl_running} onClick={crawl}>
            {o.crawl_running ? "Crawl running…" : "Start crawl"}
          </button>
        </div>
        <p class="muted">The nightly job runs automatically (EventBridge Scheduler at 02:00 IST in AWS). Unchanged pages are skipped by sitemap lastmod and HTTP validators.</p>
      </section>
      <section>
        <h3>Recent runs</h3>
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Started</th>
              <th>Trigger</th>
              <th>Status</th>
              <th>Discovered</th>
              <th>Fetched</th>
              <th>New / changed</th>
              <th>Blocked</th>
              <th>Removed</th>
              <th>Seconds</th>
            </tr>
          </thead>
          <tbody>
            {o.runs.map((r: any) => (
              <tr>
                <td>{r.id}</td>
                <td>{fmt(r.started_at)}</td>
                <td>{r.trigger}</td>
                <td class={r.status === "ok" ? "ok" : r.status === "running" ? "" : "warn"}>{r.status}</td>
                <td>{r.stats?.discovered}</td>
                <td>{r.stats?.fetched}</td>
                <td>
                  {r.stats?.new} / {r.stats?.changed}
                </td>
                <td>{r.stats?.blocked}</td>
                <td>{r.stats?.removed}</td>
                <td>{r.stats?.seconds}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {o.runs[0]?.errors?.length ? <pre class="err">{o.runs[0].errors.join("\n")}</pre> : null}
      </section>
    </>
  );
}

function Radar({ k }: { k: string }) {
  const [r, setR] = useState<any>(null);
  const load = () => call(k, "/radar").then(setR);
  useEffect(() => {
    load();
  }, []);
  if (!r) return <p>Loading…</p>;
  const set = (id: string, status: string) => call(k, `/conflicts/${id}`, { method: "POST", body: JSON.stringify({ status }) }).then(load);
  const setStale = (id: number, status: string) => call(k, `/stale/${id}`, { method: "POST", body: JSON.stringify({ status }) }).then(load);
  const review = (status: string) => (status === "acknowledged" ? "confirmed by a reviewer" : "awaiting review");
  const List = ({ title, items, render: R, note }: any) => (
    <section>
      <h3>
        {title} <span class="count">{items.length}</span>
      </h3>
      {note ? <p class="muted">{note}</p> : null}
      {items.length ? <ul class="list">{items.map(R)}</ul> : <p class="muted">None 🎉</p>}
    </section>
  );
  const cov = r.coverage || {};
  return (
    <>
      <p class="muted">
        Flags are raised automatically from the crawl of {fmt(r.as_of)} and re-checked on every start-up and crawl. A
        reviewer confirms or dismisses each one; dismissed and fixed flags are kept in the audit log.
      </p>
      <section>
        <h3>Coverage</h3>
        <div class="stats">
          <Stat label="Pages indexed" value={cov.indexed} tone="ok" />
          <Stat label="Known pages (in scope)" value={cov.known_pages} />
          <Stat label="Coverage" value={`${cov.coverage_pct ?? 0}%`} tone={(cov.coverage_pct ?? 0) >= 95 ? "ok" : "warn"} />
          <Stat label="Waiting to be fetched" value={r.pending?.length ?? 0} tone={r.pending?.length ? "warn" : "ok"} />
        </div>
        <p class="muted">
          {Object.entries(cov.pages_by_status || {})
            .map(([k, v]) => `${k}: ${v}`)
            .join(" · ")}
        </p>
      </section>
      <List
        title="Banking questions Saarthi couldn't answer (last 7 days)"
        note="Customer questions (not test runs) with no reliable answer in the indexed pages, and not answered since. Refused secrets (OTP, card, password), investment advice and off-topic questions are left out. Check each against the website before treating it as missing content."
        items={r.content_gaps || []}
        render={(x: any) => (
          <li>
            <b>{x.count}×</b> {x.question}
          </li>
        )}
      />
      <List
        title="Conflicting values"
        note="The same tenure row has different rates on two official AU pages (blogs, reports and examples are not compared). Saarthi answers from the authoritative page and shows both values with sources."
        items={r.conflicts}
        render={(c: any) => (
          <li>
            <code>{c.key}</code> <span class={c.severity === "high" ? "bad" : "warn"}>{c.severity}</span> · {review(c.status)}
            <ul>
              {c.values.map((v: any) => (
                <li>
                  <b>{v.value}</b> on{" "}
                  <a href={v.url} target="_blank">
                    {v.url}
                  </a>
                  <br />
                  <small>“{v.sentence}”</small>
                </li>
              ))}
            </ul>
            <button onClick={() => set(c.id, "acknowledged")}>Confirm</button> <button onClick={() => set(c.id, "dismissed")}>Not an issue</button>{" "}
            <button onClick={() => set(c.id, "resolved")}>Fixed on the site</button>
          </li>
        )}
      />
      <List
        title="Offers past their end date"
        note="An offer or validity period on a customer-facing page whose end date has passed (start dates, examples and historical reports are not counted). Never used as evidence for answers."
        items={r.stale}
        render={(x: any) => (
          <li>
            <a href={x.url} target="_blank">
              {x.url}
            </a>{" "}
            — ended {x.detail} · {review(x.status)}
            <br />
            <small>“{x.sentence}”</small>
            <br />
            <button onClick={() => setStale(x.id, "acknowledged")}>Confirm</button> <button onClick={() => setStale(x.id, "dismissed")}>Not an issue</button>{" "}
            <button onClick={() => setStale(x.id, "resolved")}>Fixed on the site</button>
          </li>
        )}
      />
      <List
        title="Quarantined pages (possible injected instructions)"
        items={r.quarantined}
        render={(x: any) => (
          <li>
            <a href={x.url} target="_blank">
              {x.url}
            </a>{" "}
            <small>{JSON.stringify(x.flags)}</small>
          </li>
        )}
      />
      <List
        title="Removed from the website"
        note="Gone from the sitemap in two consecutive crawls. Saarthi no longer uses them; check that nothing still links to them."
        items={r.removed || []}
        render={(x: any) => <li>{x.url} — last seen {fmt(x.last_crawled)}</li>}
      />
      <List
        title="Pages with little readable text"
        note="One passage or less of text was found at the last crawl. Some are short by design; others render their text with JavaScript. Check each page before asking for changes."
        items={r.thin || []}
        render={(x: any) => (
          <li>
            <a href={x.url} target="_blank">
              {x.url}
            </a>{" "}
            — {x.chunks} passage(s)
          </li>
        )}
      />
      <List
        title="Same title on different pages"
        note="Confusing in search results and for customers choosing a page."
        items={r.duplicate_titles || []}
        render={(x: any) => (
          <li>
            <b>{x.title}</b> ({x.count})<br />
            <small>{x.urls.join(" · ")}</small>
          </li>
        )}
      />
      <List title="Pages that failed at the last crawl" items={r.failing} render={(x: any) => <li>{x.url} — {x.status} {x.http || ""} <small>{x.error}</small></li>} />
      <List title="Not refreshed in 48 hours" items={r.not_refreshed_48h} render={(x: any) => <li>{x.url} — {fmt(x.last_crawled)}</li>} />
      <List title="Exact duplicates" items={r.duplicates} render={(x: any) => <li>{x.url} → {x.duplicate_of}</li>} />
      <List title="Near duplicates" items={r.near_duplicates} render={(x: any) => <li>{x.url} ≈ {x.near_duplicate_of}</li>} />
    </>
  );
}

const path = (u?: string | null) => {
  if (!u) return "—";
  try {
    return new URL(u).pathname;
  } catch {
    return u;
  }
};

const KIND_LABEL: Record<string, string> = {
  fact_changed: "Rates, fees & limits changed",
  fact_added: "New values published",
  fact_removed: "Values no longer on the page",
  new: "New pages",
  changed: "Updated pages",
  removed: "Removed pages",
};

function Changes({ k }: { k: string }) {
  const [runs, setRuns] = useState<any[] | null>(null);
  useEffect(() => {
    call(k, "/changes?runs=10").then(setRuns);
  }, []);
  if (!runs) return <p>Loading…</p>;
  if (!runs.length) return <p class="muted">No crawls yet.</p>;
  return (
    <>
      <p class="muted">
        What changed on the website at each crawl. Saarthi answers from the new content as soon as the crawl finishes (cached answers are retired
        automatically). Value changes are the ones to double-check: a rate that moved should match the bank's rate circular.
      </p>
      {runs.map((r) => {
        const total = Object.values(r.events).reduce((n: number, v: any) => n + v.length, 0) as number;
        return (
          <section>
            <h3>
              Crawl #{r.run_id} · {fmt(r.started_at)} · {r.trigger} · <span class={r.status === "ok" ? "ok" : "warn"}>{r.status}</span>{" "}
              <span class="count">{total}</span>
            </h3>
            {total === 0 ? <p class="muted">No changes.</p> : null}
            {["fact_changed", "new", "changed", "removed", "fact_added", "fact_removed"].map((kind) =>
              r.events[kind]?.length ? (
                <details open={kind === "fact_changed" || kind === "removed"}>
                  <summary>
                    {KIND_LABEL[kind]} ({r.events[kind].length})
                  </summary>
                  <ul class="list">
                    {r.events[kind].slice(0, 200).map((e: any) => (
                      <li>
                        <a href={e.url} target="_blank">
                          {path(e.url)}
                        </a>
                        {e.detail ? <div>{kind === "fact_changed" ? <b>{e.detail}</b> : <small>{e.detail}</small>}</div> : null}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null,
            )}
          </section>
        );
      })}
    </>
  );
}

function Fixes({ k }: { k: string }) {
  const [status, setStatus] = useState("open");
  const [r, setR] = useState<any>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => call(k, `/fixes?status=${status}`).then(setR).catch((e) => setErr(String(e)));
  useEffect(() => {
    setR(null);
    load();
  }, [status]);
  if (!r) return <p>{err || "Loading…"}</p>;
  const decide = async (id: number, decision: "approve" | "reject", url?: string) => {
    const note = decision === "approve" ? prompt("Why approve? (kept in the audit log)") : prompt("Why reject? (optional)") ?? "";
    if (note === null) return;
    setBusy(true);
    setErr("");
    try {
      await call(k, `/fixes/${id}`, { method: "POST", body: JSON.stringify({ decision, url: url || null, note: note || "" }) });
      await load();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };
  const disable = (id: number) => call(k, `/pins/${id}/disable`, { method: "POST" }).then(load);
  return (
    <>
      <section>
        <h3>
          Fix suggestions <span class="count">{r.suggestions.length}</span>
        </h3>
        <p class="muted">
          Users who said Saarthi picked the wrong page (and chose another), plus answers the nightly judge scored low. Approving pins the page for
          questions like this one: it ranks higher, with no change to answer checks. Every decision is audit-logged and pins can be switched off.
        </p>
        <div class="row">
          {["open", "approved", "rejected"].map((s) => (
            <button class={status === s ? "on" : ""} onClick={() => setStatus(s)}>
              {s}
            </button>
          ))}
        </div>
        <p>
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const j = await call(k, "/judge", { method: "POST", body: JSON.stringify({ days: 1, sample: 10, gap: 3 }) });
                alert(`Judged ${j.judged} answers, flagged ${j.flagged}, mean score ${j.mean_score ?? "—"}`);
                await load();
              } catch (e) {
                setErr(String(e));
              } finally {
                setBusy(false);
              }
            }}
          >
            Run judge on today's answers
          </button>{" "}
          <span class="muted">Normally runs nightly on a sample. Uses a different model from the answer model.</span>
        </p>
        {err ? <p class="bad">{err}</p> : null}
        {r.suggestions.length ? (
          <table>
            <thead>
              <tr>
                <th>Question</th>
                <th>Saarthi chose</th>
                <th>Suggested page</th>
                <th>Signals</th>
                {status === "open" ? <th></th> : null}
              </tr>
            </thead>
            <tbody>
              {r.suggestions.map((g: any) => (
                <tr>
                  <td>
                    {g.question}
                    {g.search_query && g.search_query !== g.question ? <div class="muted">searched: {g.search_query}</div> : null}
                    <div class="muted">{g.lang} · {fmt(g.last_at)}</div>
                  </td>
                  <td>
                    <a href={g.shown_url} target="_blank">
                      {path(g.shown_url)}
                    </a>
                  </td>
                  <td>
                    {g.chosen_url ? (
                      <a href={g.chosen_url} target="_blank">
                        {path(g.chosen_url)}
                      </a>
                    ) : (
                      <span class="warn">none of the listed pages → content gap?</span>
                    )}
                  </td>
                  <td>
                    <b>{g.count}×</b> {g.sources.join(" + ")}
                    {g.min_score != null ? <div class="muted">judge score {g.min_score}</div> : null}
                    {g.reasons.map((x: string) => (
                      <div class="muted">
                        <small>{x}</small>
                      </div>
                    ))}
                  </td>
                  {status === "open" ? (
                    <td>
                      {g.chosen_url ? (
                        <button class="primary" disabled={busy} onClick={() => decide(g.ids[0], "approve")}>
                          Approve & pin
                        </button>
                      ) : null}{" "}
                      <button disabled={busy} onClick={() => decide(g.ids[0], "reject")}>
                        Reject
                      </button>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p class="muted">Nothing here.</p>
        )}
      </section>
      <section>
        <h3>
          Active ranking pins <span class="count">{r.pins.filter((p: any) => p.active).length}</span>
        </h3>
        {r.pins.length ? (
          <ul class="list">
            {r.pins.map((p: any) => (
              <li>
                <b>{p.query}</b> → <a href={p.url} target="_blank">{path(p.url)}</a> <span class="muted">+{p.boost} · by {p.by} · {fmt(p.at)}</span>{" "}
                {p.active ? <button onClick={() => disable(p.id)}>Switch off</button> : <span class="muted">off</span>}
                {p.note ? <div class="muted">“{p.note}”</div> : null}
              </li>
            ))}
          </ul>
        ) : (
          <p class="muted">No pins yet.</p>
        )}
      </section>
    </>
  );
}

function Insights({ k }: { k: string }) {
  const [d, setD] = useState<any>(null);
  const [rows, setRows] = useState<any[]>([]);
  useEffect(() => {
    call(k, "/insights").then(setD);
    call(k, "/interactions?limit=30").then(setRows);
  }, []);
  if (!d) return <p>Loading…</p>;
  const f = d.funnel;
  return (
    <>
      <div class="stats">
        <Stat label="Questions (7 d)" value={f.questions} />
        <Stat label="Answered with sources" value={f.answered_with_citations} />
        <Stat label="Buttons shown" value={f.buttons_shown} />
        <Stat label="Buttons clicked" value={f.buttons_clicked} />
        <Stat label="“Not now”" value={f.not_now} />
        <Stat label="Blocked attacks" value={d.safety.attack ?? 0} />
        <Stat label="Secure-channel redirects" value={d.safety.secure_channel ?? 0} />
        <Stat label="Out of scope" value={d.safety.out_of_scope ?? 0} />
      </div>
      {d.quality ? (
        <div class="stats">
          <Stat label="Passed claim check" value={d.quality.verified_rate == null ? "—" : `${Math.round(d.quality.verified_rate * 100)}%`} tone={d.quality.verified_rate >= 0.95 ? "ok" : "warn"} />
          <Stat label="Judge score (mean)" value={d.quality.judge_mean ?? "—"} />
          <Stat label="Latency p50 / p90" value={d.quality.latency_ms.p50 == null ? "—" : `${(d.quality.latency_ms.p50 / 1000).toFixed(1)} s / ${(d.quality.latency_ms.p90 / 1000).toFixed(1)} s`} />
          <Stat label="Sources opened" value={d.quality.citation_open_rate == null ? d.quality.citation_opens : `${d.quality.citation_opens} (${Math.round(d.quality.citation_open_rate * 100)}%)`} />
        </div>
      ) : null}
      <div class="cols2">
        <section>
          <h3>Most asked (answered)</h3>
          <ul class="list">
            {(d.top_questions || []).map((u: any) => (
              <li>
                {u.question} <span class="count">{u.count}</span>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h3>Product interest (where answers came from)</h3>
          <ul class="list">
            {(d.products || []).map((u: any) => (
              <li>
                {u.area} <span class="count">{u.count}</span>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h3>Questions that went to a person or secure channel</h3>
          <ul class="list">
            {(d.to_human || []).map((u: any) => (
              <li>
                {u.question} <span class="count">{u.count}</span>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h3>Calculators</h3>
          <ul class="list">
            {Object.entries(d.calculators || {}).map(([a, c]: any) => (
              <li>
                {a.replace(/_/g, " ")} <span class="count">{c.used}/{c.shown} used</span>
              </li>
            ))}
            {Object.keys(d.calculators || {}).length ? null : <li class="muted">No calculator offers yet.</li>}
          </ul>
        </section>
      </div>
      <section>
        <h3>By language</h3>
        <table>
          <thead>
            <tr>
              <th>Language</th>
              <th>Answered</th>
              <th>Not found</th>
              <th>Redirected</th>
              <th>Refused</th>
              <th>Feedback (avg, n)</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(d.by_language).map(([l, s]: any) => (
              <tr>
                <td>{l}</td>
                <td>{s.answered ?? 0}</td>
                <td>{s.not_found ?? 0}</td>
                <td>{s.redirected ?? 0}</td>
                <td>{s.refused ?? 0}</td>
                <td>{d.feedback_by_language[l] ? `${d.feedback_by_language[l].avg} (${d.feedback_by_language[l].n})` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h3>Top unanswered questions (content gaps)</h3>
        <ul class="list">
          {d.unanswered.map((u: any) => (
            <li>
              {u.question} <span class="count">{u.count}</span>
            </li>
          ))}
        </ul>
      </section>
      {d.conversion ? (
        <section>
          <h3>Conversion: product buttons (AU's own journeys)</h3>
          <table>
            <thead>
              <tr>
                <th>Product</th>
                <th>Start shown</th>
                <th>Start clicked</th>
                <th>Start CTR</th>
                <th>Page shown</th>
                <th>Page clicked</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(d.conversion.products ?? {}).map(([p, v]: [string, any]) => (
                <tr>
                  <td>{p}</td>
                  <td>{v.start_shown}</td>
                  <td>{v.start_clicked}</td>
                  <td>{Math.round((v.start_ctr ?? 0) * 1000) / 10}%</td>
                  <td>{v.learn_shown}</td>
                  <td>{v.learn_clicked}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>Guided journeys</h3>
          <table>
            <thead>
              <tr>
                <th>Journey</th>
                <th>Offered</th>
                <th>Started</th>
                <th>Completed</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(d.conversion.journeys ?? {}).map(([j, v]: [string, any]) => (
                <tr>
                  <td>{j}</td>
                  <td>{v.offered}</td>
                  <td>{v.started}</td>
                  <td>{v.completed}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}
      <section>
        <h3>Nudge log (shown → clicked)</h3>
        <table>
          <thead>
            <tr>
              <th>Action</th>
              <th>Slot</th>
              <th>Shown</th>
              <th>Clicked</th>
            </tr>
          </thead>
          <tbody>
            {d.nudges.map((n: any) => (
              <tr>
                <td>{n.action_id}</td>
                <td>{n.slot}</td>
                <td>{n.shown}</td>
                <td>{n.clicked}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h3>Recent interactions (masked)</h3>
        <table>
          <thead>
            <tr>
              <th>When</th>
              <th>Lang</th>
              <th>Status</th>
              <th>Question</th>
              <th>ms</th>
              <th>$</th>
              <th>👍/👎</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr title={r.answer}>
                <td>{fmt(r.at)}</td>
                <td>{r.lang}</td>
                <td>{r.status}</td>
                <td>{r.question}</td>
                <td>{Math.round(r.latency_ms)}</td>
                <td>{r.cost_usd?.toFixed(5)}</td>
                <td>{r.feedback ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}

function Spend({ k }: { k: string }) {
  const [d, setD] = useState<any>(null);
  useEffect(() => {
    call(k, "/spend?days=14").then(setD);
  }, []);
  if (!d) return <p>Loading…</p>;
  const usd = (v: number | null | undefined, dp = 2) => (v == null ? "—" : `$${v.toFixed(dp)}`);
  const pct = d.daily_cap_usd > 0 ? Math.min(100, Math.round((d.today_usd / d.daily_cap_usd) * 100)) : null;
  const max = Math.max(0.0001, ...d.series.map((r: any) => r.cost_usd));
  const aws = d.aws || {};
  return (
    <>
      <div class="stats">
        <Stat label={`Model spend today (${d.day})`} value={usd(d.today_usd, 3)} tone={d.capped ? "bad" : pct != null && pct >= 80 ? "warn" : "ok"} />
        <Stat label="Daily cap" value={d.daily_cap_usd > 0 ? `${usd(d.daily_cap_usd)}${pct != null ? ` · ${pct}% used` : ""}` : "off"} />
        <Stat label="Month to date (model)" value={usd(d.month_to_date_usd, 3)} />
        <Stat label="Avg cost per model answer" value={d.avg_cost_per_model_answer_usd == null ? "—" : `$${d.avg_cost_per_model_answer_usd.toFixed(5)}`} />
        <Stat label="AWS month to date" value={aws.enabled ? (aws.error ? "unavailable" : usd(aws.month_to_date_usd)) : "not connected"} />
      </div>
      {d.capped ? (
        <p class="warnbox">
          Today's model budget is used up: answers are search-only (sources and quotes) until midnight IST. Raise
          SAARTHI_LLM_DAILY_BUDGET_USD to lift it.
        </p>
      ) : null}
      <div class="cols2">
        <section>
          <h3>Last {d.window_days} days (model cost, estimated)</h3>
          <table>
            <thead>
              <tr>
                <th>Day</th>
                <th>Questions</th>
                <th>Model answers</th>
                <th>Search-only</th>
                <th>Cost</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {[...d.series].reverse().map((r: any) => (
                <tr>
                  <td>{r.day}</td>
                  <td>{r.questions}</td>
                  <td>{r.model_answers}</td>
                  <td>{r.search_only}</td>
                  <td>{usd(r.cost_usd, 4)}</td>
                  <td style="width:120px">
                    <div class="bar" style={`width:${Math.round((r.cost_usd / max) * 100)}%`} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p class="muted">{d.note} Includes test runs: they use the model too.</p>
        </section>
        <section>
          <h3>Guards in force</h3>
          <ul class="list">
            <li>Daily model budget: {d.daily_cap_usd > 0 ? `${usd(d.daily_cap_usd)}, then search-only until midnight IST` : "off"}</li>
            <li>Questions per chat session: {d.limits.per_session_per_minute} a minute</li>
            <li>
              Questions per network address: {d.limits.per_ip_per_minute} a minute, {d.limits.per_ip_per_day} a day
            </li>
            <li>
              Model: {d.llm.answer_model} (fast: {d.llm.fast_model}) via {d.llm.provider}
            </li>
          </ul>
          <h3>AWS cost</h3>
          {!aws.enabled ? (
            <p class="muted">
              Not connected. Set SAARTHI_AWS_COST_EXPLORER=true and give the server role ce:GetCostAndUsage to show the
              month's AWS bill by service here.
            </p>
          ) : aws.error ? (
            <p class="muted">{aws.error}</p>
          ) : (
            <>
              <ul class="list">
                {(aws.services || []).map((x: any) => (
                  <li>
                    {x.service} <span class="count">{usd(x.usd)}</span>
                  </li>
                ))}
              </ul>
              <p class="muted">
                {aws.month} · {aws.filter}. {aws.note} Looked up {fmt(aws.fetched_at)}; one shared lookup every{" "}
                {aws.next_refresh_hours} hours (each costs $0.01).
              </p>
            </>
          )}
        </section>
      </div>
    </>
  );
}

function Versions({ k }: { k: string }) {
  const [cfg, setCfg] = useState<any>(null);
  const [idx, setIdx] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [bench, setBench] = useState<any>(null);
  const load = () => {
    call(k, "/config").then(setCfg);
    call(k, "/index").then(setIdx);
    call(k, "/audit?limit=50").then(setAudit);
    call(k, "/benchmark").then(setBench);
  };
  useEffect(load, []);
  if (!cfg) return <p>Loading…</p>;
  const feats = cfg.data.features || {};
  const toggle = async (name: string, value: boolean) => {
    const note = prompt(`Reason for setting ${name} = ${value}?`);
    if (note) await call(k, "/features", { method: "POST", body: JSON.stringify({ name, value, note }) }).then(load);
  };
  return (
    <>
      <section>
        <h3>Feature flags (config v{cfg.version})</h3>
        <ul class="list">
          {Object.entries(feats).map(([n, v]: any) => (
            <li>
              <label>
                <input type="checkbox" checked={!!v} onChange={(e) => toggle(n, (e.target as HTMLInputElement).checked)} /> {n}
              </label>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3>Config versions</h3>
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>When</th>
              <th>By</th>
              <th>Note</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {cfg.history.map((h: any) => (
              <tr>
                <td>v{h.id}</td>
                <td>{fmt(h.created_at)}</td>
                <td>{h.author}</td>
                <td>{h.note}</td>
                <td>{h.active ? <b class="ok">active</b> : <button onClick={() => confirm(`Roll back to config v${h.id}?`) && call(k, `/config/${h.id}/rollback`, { method: "POST" }).then(load)}>Roll back</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h3>Index versions</h3>
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Created</th>
              <th>Pages</th>
              <th>Chunks</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {idx.map((i) => (
              <tr>
                <td>{i.name}</td>
                <td>{fmt(i.created_at)}</td>
                <td>{i.pages}</td>
                <td>{i.chunks}</td>
                <td>{i.active ? <b class="ok">active</b> : <button onClick={() => confirm(`Switch answers to ${i.name}?`) && call(k, `/index/${i.name}/activate`, { method: "POST" }).then(load)}>Activate</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h3>Benchmark</h3>
        {bench?.available ? <pre>{JSON.stringify(bench.summary ?? bench, null, 2).slice(0, 4000)}</pre> : <p class="muted">Run `saarthi eval` to produce a report.</p>}
      </section>
      <section>
        <h3>Audit log</h3>
        <table>
          <thead>
            <tr>
              <th>When</th>
              <th>Who</th>
              <th>Action</th>
              <th>Detail</th>
            </tr>
          </thead>
          <tbody>
            {audit.map((a) => (
              <tr>
                <td>{fmt(a.at)}</td>
                <td>{a.actor}</td>
                <td>{a.action}</td>
                <td>
                  <code>{JSON.stringify(a.detail)}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}

function Admin() {
  const [key, setKey] = useKey();
  const [tab, setTab] = useState("overview");
  const [user, setUser] = useState("");
  const [pass, setPass] = useState("");
  const [busy, setBusy] = useState(false);
  const [sso, setSso] = useState<any>(null);
  const [ssoErr, setSsoErr] = useState("");
  useEffect(() => {
    ssoConfig().then(setSso);
    // A cookie session survives a reload of this tab; ask the server whether it is still good.
    if (!key || key === COOKIE_SESSION)
      fetch(`${API}/v1/admin/session`, { credentials: "same-origin" })
        .then((r) => r.json())
        .then((d) => setKey(d.signed_in ? COOKIE_SESSION : key === COOKIE_SESSION ? "" : key))
        .catch(() => {});
    ssoFinish()
      .then((t) => t && setKey(t))
      .catch((e) => setSsoErr(String(e.message || e)));
  }, []);
  if (!key) {
    return (
      <form
        class="login"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setSsoErr("");
          try {
            setKey(await passwordLogin(user.trim(), pass));
          } catch (err: any) {
            setSsoErr(String(err.message || err));
          } finally {
            setPass("");
            setBusy(false);
          }
        }}
      >
        <h1>AU Saarthi admin</h1>
        {sso ? (
          <p>
            <button type="button" class="primary" onClick={() => ssoStart(sso)}>
              Sign in with bank SSO
            </button>
          </p>
        ) : null}
        {ssoErr ? <p class="bad">{ssoErr}</p> : null}
        <label>
          Username
          <input autoComplete="username" required value={user} onInput={(e) => setUser((e.target as HTMLInputElement).value)} />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" required value={pass} onInput={(e) => setPass((e.target as HTMLInputElement).value)} />
        </label>
        <button class="primary" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p class="muted note">
          <b>Pilot sign-in.</b> For production, this console signs in through AU's single sign-on (SSO, via OIDC: Azure AD / Entra ID, Okta, ADFS
          or Cognito), with MFA and AU's own admin group. The server already accepts SSO tokens; only AU's identity-provider details are needed.
        </p>
      </form>
    );
  }
  const tabs: [string, string][] = [
    ["overview", "Crawl & kill switch"],
    ["radar", "Content radar"],
    ["changes", "What changed"],
    ["fixes", "Fix suggestions"],
    ["insights", "Quality & funnel"],
    ["spend", "Spend & limits"],
    ["versions", "Config, index & audit"],
  ];
  return (
    <div class="shell">
      <header>
        <b>AU Saarthi · Admin</b>
        <nav>
          {tabs.map(([id, label]) => (
            <button class={tab === id ? "on" : ""} onClick={() => setTab(id)}>
              {label}
            </button>
          ))}
        </nav>
        <button onClick={async () => (await signOut(key), setKey(""))}>Sign out</button>
      </header>
      <main>
        {tab === "overview" && <Overview k={key} refresh={0} />}
        {tab === "radar" && <Radar k={key} />}
        {tab === "changes" && <Changes k={key} />}
        {tab === "fixes" && <Fixes k={key} />}
        {tab === "insights" && <Insights k={key} />}
        {tab === "spend" && <Spend k={key} />}
        {tab === "versions" && <Versions k={key} />}
      </main>
    </div>
  );
}

render(<Admin />, document.getElementById("app")!);
