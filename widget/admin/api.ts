import { useState } from "preact/hooks";

export type Call = (path: string, init?: RequestInit) => Promise<any>;

export const API = (window as any).SAARTHI_API || location.origin;

export function useKey(): [string, (k: string) => void] {
  const [k, setK] = useState(sessionStorage.getItem("saarthi-admin-key") || "");
  return [k, (v: string) => (sessionStorage.setItem("saarthi-admin-key", v), setK(v))];
}

// ---- Bank SSO (OIDC authorization code + PKCE). The session holds an ID token; there is no client secret. ----
const SSO_PREFIX = "sso:";

function b64url(bytes: ArrayBuffer | Uint8Array) {
  const a = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return btoa(String.fromCharCode(...a)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function ssoConfig(): Promise<any | null> {
  try {
    return (await (await fetch(`${API}/v1/auth/config`)).json()).oidc;
  } catch {
    return null;
  }
}

export async function ssoStart(cfg: any) {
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
export async function ssoFinish(): Promise<string | null> {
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
export const COOKIE_SESSION = "cookie-session";

export async function passwordLogin(username: string, password: string): Promise<string> {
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

export async function signOut(key: string) {
  if (key === COOKIE_SESSION) await fetch(`${API}/v1/admin/logout`, { method: "POST", credentials: "same-origin", headers: { "x-saarthi-admin": "1" } }).catch(() => {});
}

export async function call(key: string, path: string, init: RequestInit = {}) {
  const auth: Record<string, string> =
    key === COOKIE_SESSION ? { "x-saarthi-admin": "1" } : key.startsWith(SSO_PREFIX) ? { authorization: `Bearer ${key.slice(SSO_PREFIX.length)}` } : { "x-admin-key": key };
  const r = await fetch(`${API}/v1/admin${path}`, { ...init, credentials: "same-origin", headers: { "content-type": "application/json", ...auth, ...(init.headers || {}) } });
  if (r.status === 401) {
    sessionStorage.removeItem("saarthi-admin-key");
    location.reload();
  }
  if (!r.ok) {
    const text = await r.text();
    let detail: unknown;
    try {
      detail = JSON.parse(text).detail;
    } catch {
      /* not JSON */
    }
    throw new Error(typeof detail === "string" ? detail : `The server answered ${r.status}. ${text.slice(0, 200)}`);
  }
  return r.json();
}

