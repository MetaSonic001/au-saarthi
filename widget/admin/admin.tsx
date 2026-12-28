import { render } from "preact";
import { useEffect, useState } from "preact/hooks";
import { Answers } from "./answers";
import { API, type Call, call, COOKIE_SESSION, passwordLogin, signOut, ssoConfig, ssoFinish, ssoStart, useKey } from "./api";
import { Coverage } from "./coverage";
import { Customers } from "./customers";
import { Issues } from "./issues";
import { startLive, useLive, usePulse } from "./live";
import { Settings } from "./settings";
import { Tests } from "./tests";
import { type Go, Today } from "./today";
import { Dialogs, Toasts } from "./ui";

/** The console for AU's own team: is it working, what do customers want, does it know the website, what to fix.
 * Pilot sign-in is a username and password (server-side session cookie); production signs in through AU's SSO. */

const PAGES: [string, string][] = [
  ["today", "Today"],
  ["customers", "Customers"],
  ["coverage", "What Saarthi knows"],
  ["issues", "Website issues"],
  ["answers", "Speed and accuracy"],
  ["tests", "Tests"],
  ["settings", "Settings"],
];

/** The address says which page and tab is open, so refresh, Back and a shared link all land in the same place. */
const here = () => {
  const [page, tab] = location.hash.slice(1).split("/");
  return { page: page || "today", tab: tab || undefined };
};

function Live() {
  const { ok } = usePulse();
  return (
    <p class={ok ? "live" : "live off"} role="status">
      <i aria-hidden="true" /> {ok ? "Live" : "Not connected, retrying"}
    </p>
  );
}

function Admin() {
  const [key, setKey] = useKey();
  const [at, setAt] = useState<{ page: string; tab?: string; n: number }>({ ...here(), n: 0 });
  const [user, setUser] = useState("");
  const [pass, setPass] = useState("");
  const [busy, setBusy] = useState(false);
  const [sso, setSso] = useState<any>(null);
  const [ssoErr, setSsoErr] = useState("");
  useEffect(() => {
    const back = () => setAt((x) => ({ ...here(), n: x.n + 1 }));
    addEventListener("popstate", back);
    return () => removeEventListener("popstate", back);
  }, []);
  // How many things wait on each page, next to its name. A failed count only means no number is shown.
  const [waiting, setWaiting] = useState<Record<string, number>>({});
  const count = () => {
    if (!key) return setWaiting({});
    const size = (x: any) => x?.length ?? 0;
    Promise.all([call(key, "/radar"), call(key, "/coverage"), call(key, "/fixes?status=open")])
      .then(([radar, cov, fixes]) =>
        setWaiting({
          customers: size(radar.content_gaps) + size(fixes.suggestions),
          coverage: cov.counts.update + cov.counts.waiting,
          issues: size(radar.conflicts) + size(radar.stale) + size(radar.quarantined),
        }),
      )
      .catch(() => {});
  };
  useEffect(count, [key]);
  useEffect(() => (key ? startLive((path) => call(key, path)) : undefined), [key]);
  useLive(["site"], count);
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
        <span class="mark" aria-hidden="true">AU</span>
        <h1>Saarthi console</h1>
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
  const callKey: Call = (path, init) => call(key, path, init);
  const page = PAGES.some(([id]) => id === at.page) ? at.page : "today";
  const go: Go = (p, tab) => {
    history.pushState(null, "", `#${p}${tab ? `/${tab}` : ""}`);
    setAt((x) => ({ page: p, tab, n: x.n + 1 }));
    window.scrollTo({ top: 0 });
  };
  const onTab = (tab: string) => history.pushState(null, "", `#${page}/${tab}`);
  return (
    <div class="shell">
      <aside>
        <div class="brand">
          <span class="mark" aria-hidden="true">
            AU
          </span>
          <b>Saarthi console</b>
        </div>
        <nav aria-label="Console">
          {PAGES.map(([id, label]) => (
            <button key={id} aria-current={page === id ? "page" : undefined} onClick={() => go(id)}>
              {label}
              {waiting[id] ? (
                <span class="waiting" aria-label={`${waiting[id]} to look at`}>
                  {waiting[id]}
                </span>
              ) : null}
            </button>
          ))}
        </nav>
        <Live />
        <button class="out" onClick={async () => (await signOut(key), setKey(""))}>
          Sign out
        </button>
      </aside>
      <main key={`${page}${at.n}`}>
        {page === "today" ? <Today call={callKey} go={go} /> : null}
        {page === "customers" ? <Customers call={callKey} tab={at.tab} onTab={onTab} /> : null}
        {page === "coverage" ? <Coverage call={callKey} tab={at.tab} onTab={onTab} /> : null}
        {page === "issues" ? <Issues call={callKey} tab={at.tab} onTab={onTab} /> : null}
        {page === "answers" ? <Answers call={callKey} tab={at.tab} onTab={onTab} /> : null}
        {page === "tests" ? <Tests call={callKey} suite={at.tab} open={(id) => go("tests", id)} /> : null}
        {page === "settings" ? <Settings call={callKey} tab={at.tab} onTab={onTab} /> : null}
      </main>
      <Dialogs />
      <Toasts />
    </div>
  );
}

render(<Admin />, document.getElementById("app")!);
