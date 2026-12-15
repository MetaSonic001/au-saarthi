/** Shadow-DOM scoped styles. Host pages theme the widget with CSS variables or attributes. */
export const CSS = `
:host {
  --sa-primary: #5b2a86;
  --sa-primary-ink: #ffffff;
  --sa-accent: #f26f21;
  --sa-bg: #ffffff;
  --sa-surface: #f6f4f9;
  --sa-ink: #1d1a22;
  --sa-muted: #5f5a68;
  --sa-line: #e4e0ea;
  --sa-ok: #1f7a4d;
  --sa-warn: #8a5a00;
  --sa-warn-bg: #fff6e0;
  --sa-radius: 14px;
  --sa-font: system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", "Noto Sans Devanagari", sans-serif;
  --sa-width: 420px;
  all: initial;
  font-family: var(--sa-font);
  color: var(--sa-ink);
}
* { box-sizing: border-box; font-family: var(--sa-font); } /* not inherit: host pages may restyle the host element */
button { font: inherit; cursor: pointer; }
a { color: var(--sa-primary); }
:focus-visible { outline: 3px solid var(--sa-focus, #e0601a); outline-offset: 2px; } /* >= 3:1 on white and surface (WCAG 1.4.11) */
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

.launcher {
  position: fixed; right: 20px; bottom: 20px; z-index: 2147483000;
  display: flex; align-items: center; gap: 8px; min-height: 52px; padding: 0 20px;
  border: 0; border-radius: 999px; background: var(--sa-primary); color: var(--sa-primary-ink);
  font-size: 15px; font-weight: 600; box-shadow: 0 8px 24px rgba(40, 20, 60, .28);
}
.launcher svg { width: 20px; height: 20px; }

.panel {
  position: fixed; top: 0; right: 0; bottom: 0; z-index: 2147483001;
  width: min(var(--sa-width), 100vw); background: var(--sa-bg);
  display: flex; flex-direction: column; border-left: 1px solid var(--sa-line);
  box-shadow: -12px 0 36px rgba(40, 20, 60, .16);
  animation: sa-in .18s ease-out;
}
.panel.wide { --sa-width: 760px; }
.panel.inline { position: relative; width: 100%; height: 640px; border: 1px solid var(--sa-line); border-radius: var(--sa-radius); box-shadow: none; animation: none; }
@keyframes sa-in { from { transform: translateX(24px); opacity: 0; } to { transform: none; opacity: 1; } }

@media (max-width: 640px) {
  .panel:not(.inline) {
    top: auto; left: 0; width: 100vw; height: 88vh; border-left: 0;
    border-radius: 18px 18px 0 0; animation: sa-up .2s ease-out;
  }
  .panel:not(.inline)::before { content: ""; display: block; width: 44px; height: 5px; border-radius: 3px; background: var(--sa-line); margin: 8px auto 0; }
  .launcher { right: 12px; bottom: 12px; }
  .hide-mobile { display: none !important; }
}
@keyframes sa-up { from { transform: translateY(40px); opacity: 0; } to { transform: none; opacity: 1; } }

header.top { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--sa-line); }
.brand { display: flex; flex-direction: column; flex: 1; min-width: 0; }
.brand b { font-size: 16px; }
.brand span { font-size: 12px; color: var(--sa-muted); }
.icon-btn { min-width: 44px; min-height: 44px; display: inline-flex; align-items: center; justify-content: center; border: 0; border-radius: 10px; background: transparent; color: var(--sa-ink); }
.icon-btn:hover { background: var(--sa-surface); }
.icon-btn svg { width: 20px; height: 20px; }

.disclosure { margin: 10px 14px 0; padding: 8px 10px; border-radius: 10px; background: var(--sa-surface); font-size: 12px; color: var(--sa-muted); line-height: 1.45; }
.paused { margin: 10px 14px 0; padding: 8px 10px; border-radius: 10px; background: var(--sa-warn-bg); color: var(--sa-warn); font-size: 13px; }

.langs { display: flex; gap: 6px; padding: 10px 14px 0; flex-wrap: wrap; }
.chip { min-height: 36px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--sa-line); background: var(--sa-bg); color: var(--sa-ink); font-size: 13px; }
.chip[aria-pressed="true"] { background: var(--sa-primary); color: var(--sa-primary-ink); border-color: var(--sa-primary); }
.chip.prompt { text-align: left; min-height: 40px; border-radius: 12px; }

.log { flex: 1; overflow-y: auto; padding: 12px 14px 20px; display: flex; flex-direction: column; gap: 14px; scroll-behavior: smooth; }
.welcome h2 { font-size: 18px; margin: 6px 0 4px; }
.welcome p { margin: 0 0 12px; color: var(--sa-muted); font-size: 14px; }
.prompts { display: flex; flex-direction: column; gap: 8px; }

.msg.user { align-self: flex-end; max-width: 85%; padding: 10px 14px; border-radius: 16px 16px 4px 16px; background: var(--sa-primary); color: var(--sa-primary-ink); font-size: 15px; line-height: 1.45; white-space: pre-wrap; word-break: break-word; }
.msg.bot { align-self: stretch; font-size: 15px; line-height: 1.55; }
.ai-label { font-size: 11px; color: var(--sa-muted); display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }
.ai-label .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--sa-ok); }
.answer p { margin: 0 0 8px; }
.cite { display: inline-flex; align-items: center; justify-content: center; min-width: 22px; height: 20px; margin: 0 2px; padding: 0 5px; border-radius: 6px; border: 1px solid var(--sa-primary); background: transparent; color: var(--sa-primary); font-size: 11px; font-weight: 700; vertical-align: 2px; }
.cite:hover, .cite[aria-expanded="true"] { background: var(--sa-primary); color: var(--sa-primary-ink); }
.simple { margin: 8px 0; padding: 10px 12px; border-radius: 10px; background: var(--sa-surface); font-size: 14px; }
.notice { margin: 8px 0; padding: 8px 10px; border-radius: 10px; background: var(--sa-warn-bg); color: var(--sa-warn); font-size: 13px; }
.status { display: flex; align-items: center; gap: 8px; color: var(--sa-muted); font-size: 14px; }
.spinner { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--sa-line); border-top-color: var(--sa-primary); animation: sa-spin .8s linear infinite; }
@keyframes sa-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .panel, .spinner { animation: none !important; } .log { scroll-behavior: auto; } }

.sources { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.sources h3, .section-h { font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--sa-muted); margin: 6px 0 2px; }
.source { border: 1px solid var(--sa-line); border-radius: 12px; padding: 8px 10px; background: var(--sa-bg); }
.source.active { border-color: var(--sa-primary); box-shadow: 0 0 0 2px rgba(91, 42, 134, .12); }
.source .head { display: flex; gap: 8px; align-items: baseline; }
.source .n { font-weight: 700; color: var(--sa-primary); font-size: 12px; }
.source .ttl { font-size: 13px; font-weight: 600; flex: 1; }
.source .sec { font-size: 12px; color: var(--sa-muted); }
.source q { display: block; margin: 6px 0; padding-left: 10px; border-left: 3px solid #ffe08a; font-size: 13px; quotes: none; background: #fffbea; border-radius: 0 6px 6px 0; padding: 6px 8px; }
.source .row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.link-btn { min-height: 36px; padding: 0 10px; border-radius: 8px; border: 1px solid var(--sa-line); background: var(--sa-bg); color: var(--sa-primary); font-size: 13px; text-decoration: none; display: inline-flex; align-items: center; gap: 4px; }
.meta { font-size: 11px; color: var(--sa-muted); margin-left: auto; }

.actions { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.btn { min-height: 44px; padding: 0 16px; border-radius: 12px; border: 1px solid var(--sa-line); background: var(--sa-bg); color: var(--sa-ink); font-size: 14px; font-weight: 600; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; gap: 6px; text-align: center; }
.btn.primary { background: var(--sa-primary); border-color: var(--sa-primary); color: var(--sa-primary-ink); }
.btn.channel { justify-content: flex-start; }
.btn-row { display: flex; gap: 8px; flex-wrap: wrap; }
.btn-row .btn { flex: 1; min-width: 120px; font-weight: 500; }

.suggest { margin-top: 12px; padding: 10px 12px; border: 1px dashed var(--sa-line); border-radius: 12px; font-size: 14px; }
.suggest .tag { display: inline-block; font-size: 11px; font-weight: 700; color: var(--sa-muted); text-transform: uppercase; margin-bottom: 4px; }
.followups { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }

.card { margin-top: 10px; border: 1px solid var(--sa-line); border-radius: 12px; padding: 12px; background: var(--sa-surface); }
.card h4 { margin: 0 0 8px; font-size: 14px; }
.card label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--sa-muted); flex: 1; }
.card input { min-height: 40px; border: 1px solid var(--sa-line); border-radius: 8px; padding: 0 10px; font-size: 15px; background: var(--sa-bg); color: var(--sa-ink); }
.calc-row { display: flex; gap: 10px; }
.calc-out { display: flex; gap: 10px; margin-top: 10px; }
.calc-out div { flex: 1; background: var(--sa-bg); border-radius: 10px; padding: 8px 10px; }
.calc-out b { display: block; font-size: 17px; }
.calc-out span { font-size: 12px; color: var(--sa-muted); }
.fine { font-size: 11px; color: var(--sa-muted); margin-top: 8px; line-height: 1.4; }
.tiles { display: flex; flex-direction: column; gap: 10px; }
.tile { border: 1px solid var(--sa-line); border-radius: 12px; padding: 10px; background: var(--sa-bg); }
.tile > b { display: block; font-size: 14px; margin-bottom: 4px; }
.tile p { margin: 4px 0; font-size: 13px; }
.tile .btn-row { margin-top: 8px; }
.chip .tag, .journey-head .tag { display: inline-block; font-size: 10px; font-weight: 700; letter-spacing: .02em; text-transform: uppercase; color: var(--sa-primary); margin-right: 4px; }
.chip.journey { border-style: dashed; }
.journey-offers { margin-top: 10px; }
.journey-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
table.cmp { width: 100%; border-collapse: collapse; font-size: 13px; background: var(--sa-bg); border-radius: 8px; overflow: hidden; }
table.cmp th, table.cmp td { padding: 6px 8px; border-bottom: 1px solid var(--sa-line); text-align: left; vertical-align: top; }
ol.steps, ul.check { margin: 0; padding-left: 20px; font-size: 14px; }
ol.steps li, ul.check li { margin: 4px 0; }

.pages { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.pages .hdr { display: flex; align-items: baseline; gap: 8px; }
.pages .hdr .section-h { flex: 1; }
.page-hit { display: grid; grid-template-columns: 22px 1fr; gap: 2px 8px; border: 1px solid var(--sa-line); border-radius: 12px; padding: 8px 10px; background: var(--sa-bg); }
.page-hit.top { border-color: var(--sa-primary); }
.page-hit .rk { grid-row: span 4; font-weight: 700; color: var(--sa-primary); font-size: 13px; text-align: center; }
.page-hit .ttl { font-size: 13px; font-weight: 600; }
.page-hit .sec { font-size: 12px; color: var(--sa-muted); }
.page-hit p { margin: 2px 0; font-size: 12.5px; color: var(--sa-ink, inherit); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.page-hit .row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.badge { font-size: 11px; padding: 1px 7px; border-radius: 999px; background: #eef7ee; color: #1e6b2c; border: 1px solid #cfe7d2; }
.pick { border: 1px dashed var(--sa-primary); border-radius: 12px; padding: 8px 10px; font-size: 13px; }
.results { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
.result { border: 1px solid var(--sa-line); border-radius: 12px; padding: 10px; text-decoration: none; color: inherit; display: block; }
.result b { color: var(--sa-primary); font-size: 14px; }
.result p { margin: 4px 0 0; font-size: 13px; color: var(--sa-muted); }

.feedback { display: flex; gap: 4px; align-items: center; margin-top: 8px; }
.feedback .icon-btn { min-width: 36px; min-height: 36px; color: var(--sa-muted); }
.feedback .icon-btn[aria-pressed="true"] { color: var(--sa-primary); background: var(--sa-surface); }
.feedback small { color: var(--sa-muted); font-size: 12px; }

footer.composer { border-top: 1px solid var(--sa-line); padding: 10px 12px calc(10px + env(safe-area-inset-bottom)); }
.human-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 13px; }
.input-row { display: flex; gap: 6px; align-items: flex-end; }
textarea { flex: 1; resize: none; min-height: 44px; max-height: 140px; padding: 11px 12px; border-radius: 12px; border: 1px solid var(--sa-line); font-size: 15px; line-height: 1.35; color: var(--sa-ink); background: var(--sa-bg); }
.send { min-width: 44px; min-height: 44px; border-radius: 12px; border: 0; background: var(--sa-primary); color: var(--sa-primary-ink); display: inline-flex; align-items: center; justify-content: center; }
.send:disabled { opacity: .5; cursor: default; }
.mic[aria-pressed="true"] { background: #ffe9e9; color: #b3261e; }
.warn-inline { font-size: 12px; color: var(--sa-warn); background: var(--sa-warn-bg); border-radius: 8px; padding: 6px 8px; margin-bottom: 6px; }

.drawer { position: absolute; inset: 0; background: rgba(20, 10, 30, .35); display: flex; align-items: flex-end; z-index: 5; }
.drawer .sheet { background: var(--sa-bg); width: 100%; max-height: 75%; overflow: auto; border-radius: 16px 16px 0 0; padding: 14px; }
.drawer .sheet p { font-size: 14px; line-height: 1.55; margin: 6px 0; }
.drawer .sheet p.cited { background: #fff3c4; border-radius: 6px; padding: 4px 6px; box-shadow: inset 3px 0 0 #f2b600; }
.searchbar { display: flex; gap: 8px; max-width: 720px; }
.searchbar input { flex: 1; min-height: 48px; border-radius: 12px; border: 1px solid var(--sa-line); padding: 0 14px; font-size: 16px; }
.demo-notice{margin:8px 12px 0;padding:6px 10px;border-radius:8px;background:#fff4e5;color:#7a3e00;border:1px dashed #f26f21;font-size:12px;line-height:1.35}
`;
