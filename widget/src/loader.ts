/**
 * Tiny embed loader (~1 KB). Host pages add one tag:
 *   <script src="https://cdn.example/saarthi/loader.js" data-api="https://api.example" defer></script>
 * It shows the launcher immediately via the custom element and fetches the full bundle on idle or first interaction,
 * so the host page's performance is not affected.
 */
(function () {
  const me = document.currentScript as HTMLScriptElement | null;
  const base = me?.src ? me.src.replace(/[^/]+$/, "") : "/";
  const api = me?.dataset.api || "";
  let loaded = false;
  function load() {
    if (loaded) return;
    loaded = true;
    const s = document.createElement("script");
    s.src = base + "saarthi.js";
    s.async = true;
    s.crossOrigin = "anonymous";
    document.head.appendChild(s);
  }
  function mount() {
    if (!document.querySelector("au-saarthi")) {
      const el = document.createElement("au-saarthi");
      if (api) el.setAttribute("api", api);
      for (const k of ["mode", "lang", "primaryColor", "accentColor", "launcherLabel"]) {
        const v = me?.dataset[k];
        if (v) el.setAttribute(k.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase()), v);
      }
      document.body.appendChild(el);
    }
    // Citation links carry #saarthi=… : load at once so the cited sentence is highlighted.
    if (location.hash.includes("saarthi=")) return load();
    if ("requestIdleCallback" in window) (window as any).requestIdleCallback(load, { timeout: 3000 });
    else setTimeout(load, 1500);
    ["pointerdown", "keydown", "touchstart"].forEach((e) => addEventListener(e, load, { once: true, passive: true }));
  }
  (window as any).AUSaarthi = {
    ask(q?: string) {
      load();
      customElements.whenDefined("au-saarthi").then(() => (document.querySelector("au-saarthi") as any)?.open(q));
    },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
})();
