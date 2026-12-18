const $ = (id) => document.getElementById(id);
const DEFAULT_API = "https://d2qj2mhcqwtupj.cloudfront.net";

async function check(base) {
  const s = $("status");
  s.textContent = "checking…";
  s.className = "";
  try {
    const r = await fetch(base.replace(/\/$/, "") + "/readyz", { credentials: "omit" });
    const j = await r.json();
    s.textContent = j.ready ? "Connected" : "Unavailable";
    s.className = j.ready ? "ok" : "bad";
  } catch {
    s.textContent = "Offline";
    s.className = "bad";
  }
}

chrome.storage.local.get({ enabled: true, apiBase: DEFAULT_API, learn: false, captureToken: "", learned: {} }).then(({ enabled, apiBase, learn, captureToken, learned }) => {
  $("enabled").checked = enabled;
  $("learn").checked = learn;
  $("token").value = captureToken;
  $("learned").textContent = `Indexed pages in this browser: ${Object.keys(learned).length}`;
  $("api").value = apiBase;
  check(apiBase);
});

$("save").addEventListener("click", async () => {
  const apiBase = ($("api").value || DEFAULT_API).trim().replace(/\/$/, "");
  const u = new URL(apiBase);
  const local = ["127.0.0.1", "localhost"].includes(u.hostname);
  if (!local && !(await chrome.permissions.request({ origins: [`${u.origin}/*`] }))) {
    $("status").textContent = "permission needed for that host";
    $("status").className = "bad";
    return;
  }
  await chrome.storage.local.set({ enabled: $("enabled").checked, apiBase, learn: $("learn").checked, captureToken: $("token").value.trim() });
  check(apiBase);
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab?.url?.startsWith("https://www.au.bank.in/")) chrome.tabs.reload(tab.id);
});
