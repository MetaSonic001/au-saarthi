/** Shadow-DOM scoped styles. Host pages theme the widget with CSS variables or attributes. */
export const CSS = `
:root, :host {
  --sa-primary: #531767;
  --sa-primary-2: #461257;
  --sa-primary-ink: #ffffff;
  --sa-accent: #e86317;
  --sa-bg: #fbf7f1;
  --sa-surface: #f2eaf3;
  --sa-user-bg: #ebe0ec;
  --sa-ink: #24142d;
  --sa-muted: #5a4b63;
  --sa-line: #e5dbe7;
  --sa-line-strong: #c2a9bf;
  --sa-ok: #1b6e44;
  --sa-warn: #7c4e00;
  --sa-warn-bg: #fff6e0;
  --sa-radius: 16px;
  /* System fonts only: @font-face rules are page-wide, so a named web font (e.g. the host's "Avenir") would leak in
     through the shadow root and change the widget's metrics. */
  --sa-font: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", "Noto Sans Devanagari", "Nirmala UI", sans-serif;
  --sa-width: 420px;
  all: initial;
  font-family: var(--sa-font);
  color: var(--sa-ink);
}
* { box-sizing: border-box; font-family: var(--sa-font); } /* not inherit: host pages may restyle the host element */
button { font: inherit; cursor: pointer; }
a { color: var(--sa-primary); }
:focus-visible { outline: 3px solid var(--sa-focus, #d95814); outline-offset: 2px; } /* >= 3:1 (WCAG 1.4.11) */
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

/* Small bottom-right floating AU icon trigger */
.launcher {
  position: fixed; right: 20px; bottom: 20px; z-index: 2147483000;
  display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  min-width: 56px; min-height: 56px; padding: 0;
  border: 2px solid #ffffff; border-radius: 999px;
  background: var(--sa-primary); color: var(--sa-primary-ink);
  font-size: 13.5px; font-weight: 700;
  outline: 2px solid var(--sa-accent);
  transition: transform .15s ease, background .15s ease;
}
.launcher:hover { transform: translateY(-2px); background: var(--sa-primary-2); }
.launcher.labeled { padding: 0 18px; }
/* One short hint next to the launcher, once per visit; it hides itself and never covers the page content. */
.nudge {
  /* Above the launcher (it may be a wide labelled pill), with a tail pointing down at it. */
  position: fixed; right: 20px; bottom: 88px; z-index: 2147483000; max-width: 260px;
  background: #ffffff; color: var(--sa-ink); border: 1px solid var(--sa-line-strong); border-radius: 12px;
  padding: 8px 30px 8px 12px; font-size: 13px; line-height: 1.35; box-shadow: 0 4px 14px rgba(36, 22, 47, .12);
}
.nudge::after { content: ""; position: absolute; right: 26px; bottom: -6px; width: 10px; height: 10px; background: #ffffff; border-right: 1px solid var(--sa-line-strong); border-bottom: 1px solid var(--sa-line-strong); transform: rotate(45deg); }
.nudge.arrive { max-width: 300px; display: grid; gap: 6px; padding: 10px 30px 10px 12px; }
.arrive-h { font-size: 11.5px; color: var(--sa-muted); font-weight: 600; }
.nudge.arrive q { font-size: 13px; background: #fff4c2; border-radius: 4px; padding: 2px 4px; quotes: "“" "”"; }
.arrive-acts { display: flex; gap: 6px; flex-wrap: wrap; }
.arrive-acts .link-btn { min-height: 32px; }
.link-btn.ghost { color: var(--sa-ink); }
.nudge-x { position: absolute; top: 4px; right: 4px; width: 24px; height: 24px; border: 0; background: none; color: var(--sa-muted); font-size: 16px; }
.nudge-q { border: 0; background: none; padding: 0; text-align: left; color: inherit; display: grid; gap: 2px; font-size: 12px; cursor: pointer; }
.nudge-q b { color: var(--sa-primary); font-size: 13px; }
.sel-ask {
  position: fixed; z-index: 2147483002; display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px;
  border: 0; border-radius: 999px; background: var(--sa-primary); color: var(--sa-primary-ink); font-size: 12.5px; font-weight: 700;
  box-shadow: 0 4px 14px rgba(36, 22, 47, .25);
}
.sel-ask svg { width: 15px; height: 15px; }
.launcher svg { width: 24px; height: 24px; }

/* Compact bottom-right AU Saarthi popup */
.panel {
  position: fixed; right: 20px; bottom: 20px; z-index: 2147483001;
  width: min(var(--sa-width), calc(100vw - 32px));
  height: min(635px, calc(100vh - 36px));
  background: var(--sa-bg); border-radius: var(--sa-radius);
  display: flex; flex-direction: column; overflow: hidden;
  border: 1.5px solid #c2a9bf;
  animation: sa-pop .18s cubic-bezier(.2, .8, .2, 1);
}
.panel.wide { --sa-width: 680px; height: min(700px, calc(100vh - 36px)); }
.panel.white { --sa-bg: #ffffff; }
.panel.inline {
  position: relative; right: auto; bottom: auto;
  width: 100%; height: 640px; border: 1.5px solid #c2a9bf;
  border-radius: var(--sa-radius); animation: none;
}
@keyframes sa-pop { from { transform: translateY(12px) scale(.98); opacity: 0; } to { transform: none; opacity: 1; } }

.scrim { display: none; }
@media (max-width: 640px) {
  .scrim { display: block; position: fixed; inset: 0; background: rgba(36, 22, 47, .38); z-index: 2147483000; }
  .panel:not(.inline) {
    top: auto; left: 0; right: 0; bottom: 0; width: 100vw; height: 94vh; height: 94dvh;
    border: 0; border-radius: 18px 18px 0 0; animation: sa-up .18s ease-out;
  }
  .panel:not(.inline)::before { content: ""; display: block; width: 42px; height: 4px; border-radius: 2px; background: rgba(255, 255, 255, .35); margin: 0 auto; position: absolute; top: 6px; left: 50%; transform: translateX(-50%); z-index: 2; }
  .launcher { right: 14px; bottom: 14px; }
  .hide-mobile { display: none !important; }
}
@keyframes sa-up { from { transform: translateY(36px); opacity: 0; } to { transform: none; opacity: 1; } }

/* Geometric faceted AU plum header */
header.top {
  position: relative; z-index: 3;
  display: flex; align-items: center; gap: 6px; padding: 12px 8px 12px 12px;
  color: var(--sa-primary-ink);
  background-color: var(--sa-primary);
  background-image:
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 420 80' preserveAspectRatio='none'%3E%3Cpolygon points='0,0 135,0 85,80 0,80' fill='%23ffffff' fill-opacity='0.06'/%3E%3Cpolygon points='190,0 320,0 265,80 140,80' fill='%23ffffff' fill-opacity='0.05'/%3E%3Cpolygon points='315,0 420,0 420,80 285,80' fill='%23000000' fill-opacity='0.14'/%3E%3C/svg%3E"),
    linear-gradient(135deg, #5d1d73 0%, #48135a 100%);
  background-size: cover;
}
.au-mark {
  width: 34px; height: 34px; border-radius: 999px; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  background: #f47920; color: #380b47;
  font-size: 12.5px; font-weight: 800; letter-spacing: -.02em;
}
.au-mark.sm { width: 28px; height: 28px; font-size: 10.5px; margin-top: 2px; }
.head-sep { width: 1px; height: 22px; background: rgba(255, 255, 255, .26); flex-shrink: 0; margin: 0 2px; }

.brand { display: flex; flex-direction: column; flex: 1; min-width: 0; }
.brand b { font-size: 14.5px; font-weight: 600; letter-spacing: -.01em; color: #ffffff; }
.brand span { font-size: 11px; font-weight: 400; line-height: 1.25; color: rgba(255, 255, 255, .84); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow-wrap: anywhere; }

.lang-dd { position: relative; flex-shrink: 0; }
.lang-btn {
  display: inline-flex; align-items: center; gap: 4px;
  min-height: 32px; padding: 4px 5px; border: 0; border-radius: 8px;
  background: transparent; color: rgba(255, 255, 255, .95);
  font-size: 12px; font-weight: 500;
}
.lang-btn:hover { background: rgba(255, 255, 255, .14); }
.lang-menu {
  position: absolute; top: calc(100% + 6px); right: 0; min-width: 124px;
  background: #ffffff; border: 1.5px solid #c2a9bf; border-radius: 10px; padding: 4px;
  display: flex; flex-direction: column; gap: 2px; z-index: 12;
}
.lang-opt {
  text-align: left; border: 0; border-radius: 7px; padding: 7px 10px;
  background: transparent; color: var(--sa-ink); font-size: 13px; font-weight: 500;
}
.lang-opt:hover { background: var(--sa-surface); }
.lang-opt.active { background: var(--sa-surface); color: var(--sa-primary); font-weight: 600; }
.more-dd { position: relative; display: inline-flex; }
.more-menu {
  position: absolute; top: calc(100% + 6px); right: 0; min-width: 180px;
  background: #ffffff; border: 1.5px solid #c2a9bf; border-radius: 10px; padding: 4px;
  display: flex; flex-direction: column; gap: 2px; z-index: 12;
}
.more-opt {
  display: flex; align-items: center; gap: 8px; text-align: left; border: 0; border-radius: 7px; padding: 8px 10px; min-height: 36px;
  background: transparent; color: var(--sa-ink); font-size: 13px; font-weight: 500; white-space: nowrap;
}
.more-opt svg { width: 16px; height: 16px; color: var(--sa-primary); flex-shrink: 0; }
.more-opt:hover, .more-opt:focus-visible { background: var(--sa-surface); }

.head-actions { display: inline-flex; align-items: center; gap: 0; flex-shrink: 0; }
.head-actions .icon-btn { min-width: 32px; min-height: 36px; padding: 0; }
.icon-btn {
  min-width: 36px; min-height: 44px; display: inline-flex; align-items: center; justify-content: center;
  border: 0; border-radius: 999px; background: transparent; color: rgba(255, 255, 255, .90);
  transition: background .12s ease, color .12s ease;
}
.icon-btn:hover { background: rgba(255, 255, 255, .14); color: #ffffff; }
.icon-btn[aria-pressed="true"] { background: rgba(255, 255, 255, .24); color: #ffffff; }
.icon-btn svg { width: 16px; height: 16px; }

.disclosure {
  padding: 9px 11px; border-radius: 10px; border: 1px solid var(--sa-line);
  background: var(--sa-surface); font-size: 12px; color: var(--sa-muted); line-height: 1.45; margin-bottom: 10px;
}
.paused { margin: 8px 14px 0; padding: 8px 10px; border-radius: 10px; background: var(--sa-warn-bg); color: var(--sa-warn); font-size: 12.5px; }

.chip {
  min-height: 36px; padding: 0 11px; border-radius: 999px; border: 1px solid var(--sa-line-strong);
  background: #ffffff; color: var(--sa-ink); font-size: 12.5px;
  transition: border-color .12s ease, background .12s ease;
}
.chip:hover { border-color: var(--sa-primary); background: var(--sa-surface); }
.chip[aria-pressed="true"] { background: var(--sa-primary); color: var(--sa-primary-ink); border-color: var(--sa-primary); }
.chip.prompt {
  text-align: left; min-height: 40px; padding: 9px 12px; border-radius: 11px;
  border: 1px solid var(--sa-line); background: #ffffff; font-size: 13px; line-height: 1.35;
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
.chip.prompt::after { content: "→"; color: var(--sa-primary); font-size: 14px; font-weight: 600; flex-shrink: 0; }
.chip.prompt:hover { border-color: var(--sa-primary); background: var(--sa-surface); }
.chip .tag, .journey-head .tag { display: inline-block; font-size: 10px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase; color: var(--sa-primary); margin-right: 4px; }
.chip.journey { border-style: dashed; border-color: var(--sa-line-strong); justify-content: flex-start; }
.chip.journey::after { margin-left: auto; }

.chats { flex: 1; overflow-y: auto; padding: 14px 16px 20px; display: flex; flex-direction: column; gap: 10px; }
.chats-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.chats h2 { font-size: 17px; font-weight: 700; margin: 0; color: var(--sa-primary); }
.chats-note { margin: 0; color: var(--sa-muted); font-size: 12.5px; line-height: 1.45; }
.chats ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; border-top: 1px solid var(--sa-line); }
.chat-row {
  width: 100%; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; text-align: left; min-height: 52px; padding: 10px 8px;
  border: 0; border-bottom: 1px solid var(--sa-line); background: transparent; color: var(--sa-ink);
}
.chat-row:hover { background: var(--sa-surface); }
.chat-row b { font-size: 13.5px; font-weight: 600; line-height: 1.35; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.chat-row small { font-size: 12px; color: var(--sa-muted); }
.chat-row[aria-current="true"] small { color: var(--sa-primary); font-weight: 600; }
.log { flex: 1; overflow-y: auto; overflow-x: hidden; padding: 14px 16px 28px; display: flex; flex-direction: column; gap: 14px; scroll-behavior: smooth; }
.welcome h2 { font-size: 17.5px; font-weight: 700; margin: 2px 0 3px; color: var(--sa-primary); }
.welcome p { margin: 0 0 12px; color: var(--sa-muted); font-size: 13px; }
.welcome .section-h { margin: 14px 0 6px; }
.intents { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.intent {
  display: flex; flex-direction: column; align-items: flex-start; gap: 8px; text-align: left; min-height: 84px;
  padding: 10px; border-radius: 12px; border: 1px solid var(--sa-line); background: #ffffff; color: var(--sa-ink);
  font-size: 12.5px; font-weight: 600; line-height: 1.3; transition: border-color .12s ease, background .12s ease;
}
.intent:hover { border-color: var(--sa-primary); background: var(--sa-surface); }
.intent-ic { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; background: var(--sa-surface); color: var(--sa-primary); }
.intent-ic svg { width: 17px; height: 17px; }
.chooser { display: grid; gap: 7px; margin: 2px 0 8px; }
.prompts { display: flex; flex-direction: column; gap: 7px; }

/* User query pill + circular outline user avatar */
.msg-row.user-row {
  display: flex; align-items: center; justify-content: flex-end; gap: 8px; align-self: stretch;
}
.msg.user {
  max-width: 82%; padding: 9px 14px; border-radius: 16px 16px 4px 16px;
  background: var(--sa-user-bg); color: var(--sa-ink);
  font-size: 13.5px; font-weight: 400; line-height: 1.4;
  white-space: pre-wrap; word-break: break-word;
}
.hidden-note {
  align-self: flex-end; max-width: 82%; margin: -4px 36px 0 0; padding: 8px 12px; border-radius: 10px;
  background: var(--sa-warn-bg); color: var(--sa-warn); font-size: 12.5px; line-height: 1.45;
}
.hidden-tip { display: block; margin-top: 4px; }
.avatar.user-av {
  width: 28px; height: 28px; border-radius: 999px; flex-shrink: 0;
  border: 1px solid var(--sa-line-strong); background: #ffffff; color: var(--sa-primary);
  display: inline-flex; align-items: center; justify-content: center;
}
.avatar.user-av svg { width: 15px; height: 15px; }

/* Bot message with orange AU circle on the left */
.msg.bot {
  align-self: stretch; font-size: 13.8px; line-height: 1.5;
  display: flex; align-items: flex-start; gap: 10px;
}
.bot-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 9px; }
.answer p { margin: 0 0 8px; }
.answer p:last-child, .answer ul:last-child { margin-bottom: 0; }
.answer ul.ans-list, .answer ol.ans-list { margin: 2px 0 8px; padding-left: 20px; display: flex; flex-direction: column; gap: 4px; }
.answer ul.ans-list li::marker, .answer ol.ans-list li::marker { color: var(--sa-primary); font-weight: 600; }
.answer b { font-weight: 600; color: var(--sa-ink); }
.answer em, .card em { font-style: italic; }
.answer s, .card s { text-decoration: line-through; color: var(--sa-muted); }
.answer h5.ans-h { margin: 8px 0 4px; font-size: 13.5px; font-weight: 600; color: var(--sa-primary); line-height: 1.35; }
.answer blockquote.ans-quote { margin: 4px 0 8px; padding: 6px 10px; border-left: 3px solid var(--sa-primary); background: var(--sa-surface); border-radius: 0 8px 8px 0; color: var(--sa-ink); font-size: 13px; }
.answer pre.ans-pre { margin: 4px 0 8px; padding: 8px 10px; border-radius: 8px; background: #f6f3f9; border: 1px solid var(--sa-line); overflow-x: auto; font-size: 12px; line-height: 1.45; }
.answer pre.ans-pre code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.answer hr.ans-hr { border: 0; border-top: 1px solid var(--sa-line); margin: 8px 0; }
.md-code, .card .md-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.9em; background: #f3edf7; color: var(--sa-primary); padding: 1px 4px; border-radius: 4px; }
.md-link, .card .md-link { color: var(--sa-primary); text-decoration: underline; text-underline-offset: 2px; }
.card b { font-weight: 600; }
.panel[data-lang="hi"] .answer { line-height: 1.62; }
.ans-tbl { margin: 6px 0; }
.cites { display: inline-flex; gap: 1px; margin-left: 4px; vertical-align: 1px; white-space: nowrap; }
.cite {
  /* An editorial reference: a small raised number in AU plum, no box. The padding (cancelled by the negative
     margin) gives it a comfortable tap area without taking space in the line. */
  display: inline-block; vertical-align: super; line-height: 1;
  padding: 3px 2px; margin: -3px 0; border: 0; border-radius: 4px; background: none;
  color: #7a3f8f; font-size: 10.5px; font-weight: 700; cursor: pointer; text-decoration: none;
}
.cite:hover, .cite[aria-pressed="true"], .cite[aria-expanded="true"] { color: var(--sa-primary); text-decoration: underline; text-underline-offset: 2px; }
.cite:focus-visible { outline: 2px solid var(--sa-primary); outline-offset: 1px; }
.simple { padding: 9px 11px; border-radius: 10px; background: var(--sa-surface); font-size: 13.5px; }
.notice { padding: 8px 10px; border-radius: 10px; background: var(--sa-warn-bg); color: var(--sa-warn); font-size: 12.5px; }
.status { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; color: var(--sa-muted); font-size: 13px; }
.status-line { display: flex; align-items: center; gap: 8px; }
.reading small { font-size: 11.5px; color: var(--sa-muted); }
.reading ul { margin: 3px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 2px; }
.reading a { color: var(--sa-primary); font-size: 12.5px; text-decoration: none; }
.reading a:hover { text-decoration: underline; }
.spinner { width: 13px; height: 13px; border-radius: 50%; border: 2px solid var(--sa-line-strong); border-top-color: var(--sa-primary); animation: sa-spin .8s linear infinite; flex-shrink: 0; }
@keyframes sa-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .panel, .spinner, .launcher { animation: none !important; transition: none !important; } .log { scroll-behavior: auto; } }

/* Horizontal source index */
.sources { display: flex; flex-direction: column; gap: 6px; }
details.sources { display: block; border: 1px solid var(--sa-line); border-radius: 12px; background: #ffffff; padding: 0 10px; }
details.sources > summary {
  list-style: none; cursor: pointer; min-height: 34px; display: flex; align-items: center; gap: 6px; flex-wrap: nowrap; overflow: hidden;
  font-size: 11.5px; font-weight: 600; color: var(--sa-muted);
}
details.sources > summary::-webkit-details-marker { display: none; }
details.sources > summary::after { content: "▾"; margin-left: auto; padding-left: 4px; color: var(--sa-primary); transition: transform .15s ease; }
details.sources[open] > summary::after { transform: rotate(180deg); }
details.sources[open] { padding-bottom: 8px; }
details.sources .pages { margin-top: 8px; }
.src-label { text-transform: uppercase; letter-spacing: .05em; font-size: 10.5px; font-weight: 700; flex-shrink: 0; }
.src-pill { max-width: 42%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 3px 8px; border-radius: 999px; background: var(--sa-surface); color: var(--sa-primary); font-weight: 600; }
.src-more { flex-shrink: 0; padding: 3px 7px; border-radius: 999px; border: 1px solid var(--sa-line); color: var(--sa-muted); }
.src-page { border-top: 1px solid var(--sa-line); padding-top: 7px; margin-top: 4px; display: flex; flex-direction: column; gap: 3px; }
.src-head { display: flex; gap: 6px; align-items: baseline; }
.src-head .ttl { font-size: 12px; font-weight: 600; color: var(--sa-ink); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.src-q { display: grid; grid-template-columns: 18px minmax(0, 1fr) 16px; gap: 6px; align-items: start; text-align: left; width: 100%; padding: 6px 6px; border: 0; border-radius: 8px; background: transparent; color: var(--sa-ink); font-size: 11.5px; line-height: 1.4; cursor: pointer; }
.src-q:hover, .src-q.active { background: var(--sa-surface); }
.src-q .n { font-weight: 700; color: var(--sa-primary); font-size: 10.5px; text-align: center; border: 1px solid #d7c5e5; border-radius: 999px; line-height: 16px; }
.src-q .q { display: block; min-width: 0; overflow-wrap: anywhere; }
.src-q .qt { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.src-q > svg { color: var(--sa-primary); margin-top: 2px; justify-self: end; flex-shrink: 0; }
.sources h3, .section-h { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; color: var(--sa-muted); margin: 0; }
.link-btn {
  min-height: 36px; padding: 0 10px; border-radius: 8px; border: 1px solid var(--sa-line-strong);
  background: #ffffff; color: var(--sa-primary); font-size: 12px; font-weight: 600;
  text-decoration: none; display: inline-flex; align-items: center; gap: 5px;
}
.link-btn:hover { border-color: var(--sa-primary); background: var(--sa-surface); }
.nowrap { white-space: nowrap; flex-shrink: 0; }
.meta { font-size: 11px; color: var(--sa-muted); margin-left: auto; }

/* Lavender container cards + crisp white inner rows */
.card { border: 1px solid var(--sa-line); border-radius: 14px; padding: 11px; background: var(--sa-surface); }
.card h4 { margin: 0 0 8px; font-size: 13.5px; font-weight: 600; color: var(--sa-ink); }
.actions { display: flex; flex-direction: column; gap: 6px; }
.cta-row { display: flex; gap: 6px; flex-wrap: wrap; }
.cta-row .btn { flex: 1 1 140px; min-height: 40px; font-size: 12.5px; }
.cta-row .btn.primary { width: auto; }
.cta-row .calc-btn { justify-content: center; color: var(--sa-primary); font-weight: 600; border-color: #d7c5e5; background: #ffffff; }
.cta-row .calc-btn[aria-expanded="true"] { background: var(--sa-surface); border-color: var(--sa-primary); }
.btn {
  min-height: 42px; padding: 0 13px; border-radius: 10px; border: 1px solid var(--sa-line);
  background: #ffffff; color: var(--sa-ink); font-size: 13px; font-weight: 500;
  text-decoration: none; display: inline-flex; align-items: center; justify-content: space-between; gap: 8px;
  transition: border-color .12s ease, background .12s ease;
}
.btn:hover { border-color: var(--sa-primary); }
.btn.primary {
  width: 100%; background: var(--sa-primary); border-color: var(--sa-primary); color: var(--sa-primary-ink);
}
.btn.primary:hover { background: #3b1049; border-color: #3b1049; }
.btn.channel {
  justify-content: flex-start; text-align: left; padding: 9px 11px; min-height: 50px;
}
.ch-ico {
  width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
  color: var(--sa-primary); flex-shrink: 0;
}
.ch-ico svg { width: 18px; height: 18px; }
.ch-txt { flex: 1; min-width: 0; line-height: 1.3; }
.ch-txt small { margin-top: 2px; font-size: 11.5px; }
.ch-chev { color: var(--sa-primary); display: inline-flex; align-items: center; flex-shrink: 0; }
.btn-row { display: flex; gap: 6px; flex-wrap: wrap; }
.btn-row .btn { flex: 1; min-width: 110px; min-height: 38px; justify-content: center; font-size: 12.5px; font-weight: 500; background: #ffffff; }

.suggest {
  padding: 10px 12px; border-left: 3px solid var(--sa-accent); border-radius: 0 10px 10px 0;
  background: var(--sa-warn-bg); font-size: 13px; line-height: 1.45;
}
.suggest .tag {
  display: inline-block; font-size: 10px; font-weight: 700; color: var(--sa-warn);
  text-transform: uppercase; letter-spacing: .06em; margin-bottom: 3px;
}
.followups { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.journey-offers { margin-top: 2px; }
.journey-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
.journey-card .link-btn { margin-top: 8px; width: fit-content; }

.card label { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--sa-muted); flex: 1; }
.card input { min-height: 38px; border: 1px solid var(--sa-line-strong); border-radius: 8px; padding: 0 9px; font-size: 14px; background: #ffffff; color: var(--sa-ink); }
.calc-row { display: flex; gap: 8px; }
.calc-out { display: flex; gap: 8px; margin-top: 8px; }
.calc-out div { flex: 1; background: #ffffff; border: 1px solid var(--sa-line); border-radius: 10px; padding: 8px 9px; }
.calc-out b { display: block; font-size: 15.5px; font-variant-numeric: tabular-nums; }
.calc-out span { font-size: 11px; color: var(--sa-muted); }
.fine { font-size: 11px; color: var(--sa-muted); margin-top: 7px; line-height: 1.4; }
.tiles { display: flex; flex-direction: column; gap: 8px; }
.tile { border: 1px solid var(--sa-line); border-radius: 10px; padding: 10px; background: #ffffff; }
.tile > b { display: block; font-size: 13.5px; font-weight: 700; margin-bottom: 4px; color: var(--sa-ink); }
.tile p { margin: 4px 0; font-size: 12.5px; line-height: 1.45; }
.tile .btn-row { margin-top: 8px; }
.tbl-card { max-width: 100%; overflow: hidden; }
.tbl-scroll { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; border-radius: 8px; background: #ffffff; }
table.cmp { width: 100%; border-collapse: collapse; font-size: 12.5px; background: #ffffff; }
table.cmp th, table.cmp td { padding: 6px 8px; border-bottom: 1px solid var(--sa-line); text-align: left; vertical-align: top; }
table.cmp tr:last-child th, table.cmp tr:last-child td { border-bottom: 0; }
table.cmp thead th { font-size: 11px; font-weight: 600; color: var(--sa-muted); white-space: nowrap; }
table.cmp tbody th { font-weight: 500; }
table.cmp td { font-weight: 600; }
table.cmp th.num, table.cmp td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
table.cmp td.wrap { white-space: normal; font-weight: 500; min-width: 90px; }
table.cmp tr.hl th, table.cmp tr.hl td { background: #fdf0e7; }
table.cmp.src td { white-space: normal; min-width: 64px; }
table.cmp.src th[scope="row"] { min-width: 120px; }
table.cmp .tbl-cap { caption-side: top; text-align: left; padding: 6px 8px 4px; font-size: 11.5px; color: var(--sa-muted); font-weight: 600; }
.tbl-notes { margin: 6px 0 0; padding-left: 16px; }
.cmp-src { margin-top: 6px; padding-top: 4px; border-top: 1px solid var(--sa-line); }
table.cmp .cite { min-width: 15px; height: 15px; font-size: 9px; padding: 0 3px; }
.card.cond { background: #fbf7fd; }
.card.cond ul { margin: 0; padding-left: 18px; font-size: 13px; }
.card.cond li { margin: 4px 0; line-height: 1.45; }
ol.steps, ul.check { margin: 0; padding-left: 18px; font-size: 13px; }
ol.steps li, ul.check li { margin: 4px 0; }

.pages { display: flex; flex-direction: column; gap: 6px; }
.pages > .link-btn { align-self: flex-start; }
.pages .hdr { display: flex; align-items: center; gap: 8px; }
.pages .hdr .section-h { flex: 1; }
.page-hit { display: grid; grid-template-columns: 20px 1fr 16px; gap: 8px; align-items: center; width: 100%; text-align: left; border: 1px solid var(--sa-line); border-radius: 10px; padding: 7px 9px; background: #ffffff; color: var(--sa-ink); cursor: pointer; }
.page-hit:hover { border-color: var(--sa-primary); }
.page-hit.top { border-color: #d7c5e5; }
.page-hit .rk { font-weight: 700; color: var(--sa-primary); font-size: 11.5px; text-align: center; }
.page-hit .txt { min-width: 0; display: flex; flex-direction: column; }
.page-hit .ttl { font-size: 12.5px; font-weight: 600; overflow-wrap: anywhere; line-height: 1.35; }
.page-hit .ttl .badge { margin-left: 6px; }
.page-hit .sec { font-size: 11px; color: var(--sa-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.page-hit .go { color: var(--sa-primary); display: inline-flex; }
.results { display: flex; flex-direction: column; gap: 6px; }
.result { border: 1px solid var(--sa-line); border-radius: 10px; padding: 8px 10px; text-decoration: none; color: inherit; display: block; background: #ffffff; }
.result b { color: var(--sa-primary); font-size: 13px; }
.result p { margin: 3px 0 0; font-size: 12px; color: var(--sa-muted); }

.feedback { display: flex; gap: 4px; align-items: center; flex-wrap: wrap; }
.feedback .icon-btn { min-width: 34px; min-height: 34px; color: var(--sa-primary); }
.feedback .icon-btn:hover { background: var(--sa-surface); color: var(--sa-primary); }
.feedback .icon-btn[aria-pressed="true"] { background: var(--sa-surface); color: var(--sa-primary); }
.feedback small { color: var(--sa-muted); font-size: 11.5px; }
.feedback small.fb-err { color: #b3261e; }
.fb-box { display: grid; gap: 6px; padding: 9px 10px; border: 1px solid var(--sa-line); border-radius: 10px; background: #ffffff; }
.fb-row { display: flex; gap: 6px; align-items: center; }
.fb-row input { flex: 1; min-width: 0; min-height: 34px; border: 1px solid var(--sa-line-strong); border-radius: 8px; padding: 0 9px; font-size: 12.5px; }
.fb-row .btn { min-height: 34px; padding: 0 12px; flex-shrink: 0; }
.err-acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.stop-btn { background: #b3261e; }

/* Pill composer with circular plum Mic + Send buttons and icon status row below */
footer.composer {
  border-top: 0; background: var(--sa-bg);
  padding: 6px 14px calc(12px + env(safe-area-inset-bottom));
}
.input-row {
  display: flex; gap: 6px; align-items: center;
  background: #ffffff; border: 1px solid var(--sa-line-strong); border-radius: 999px;
  padding: 4px 5px 4px 14px;
}
.input-row:focus-within { border-color: var(--sa-primary); }
textarea {
  flex: 1; resize: none; min-height: 32px; max-height: 110px; padding: 6px 4px;
  border: 0; outline: none; font-size: 13.5px; line-height: 1.4; color: var(--sa-ink); background: transparent;
}
textarea:placeholder-shown { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
textarea:focus { outline: none; }
.send {
  width: 34px; height: 34px; min-width: 34px; min-height: 34px; border-radius: 999px; border: 0;
  background: var(--sa-primary); color: var(--sa-primary-ink);
  display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;
  transition: background .12s ease, opacity .12s ease;
}
.send svg { width: 17px; height: 17px; }
.send:hover:not(:disabled) { background: #3b1049; }
.send:disabled { opacity: .68; cursor: default; }
.mic[aria-pressed="true"] { background: #b3261e; color: #ffffff; }
.human-bar {
  display: flex; justify-content: space-between; align-items: center;
  margin-top: 8px; font-size: 11.5px; color: var(--sa-muted); padding: 0 2px; gap: 8px;
}
.meta-ico { display: inline-flex; align-items: center; gap: 5px; text-decoration: none; font-weight: 500; }
.human-bar a.meta-ico { color: var(--sa-ink); font-weight: 600; }
.human-bar a.meta-ico:hover { text-decoration: underline; color: var(--sa-primary); }
.meta-ico svg { width: 15px; height: 15px; color: var(--sa-primary); flex-shrink: 0; }
.warn-inline { font-size: 12px; color: var(--sa-warn); background: var(--sa-warn-bg); border-radius: 8px; padding: 6px 8px; margin-bottom: 6px; }

.drawer { position: absolute; inset: 0; background: rgba(36, 22, 47, .35); display: flex; align-items: flex-end; z-index: 5; }
.drawer .sheet { background: var(--sa-bg); width: 100%; max-height: 75%; overflow: auto; border-radius: 16px 16px 0 0; padding: 14px; border-top: 1px solid var(--sa-line-strong); }
.drawer .sheet p { font-size: 13.5px; line-height: 1.55; margin: 6px 0; }
.drawer .sheet p.cited { background: #fff3c4; border-radius: 6px; padding: 4px 6px; border-left: 3px solid var(--sa-accent); }

/* Host search bar (<au-saarthi mode="search">) */
.searchbar {
  display: flex; align-items: center; gap: 8px; width: 100%; max-width: var(--sa-search-max, 100%);
  background: #ffffff; border: 1px solid #e4d8c8; border-radius: 999px;
  padding: 4px 5px 4px 16px;
}
.searchbar:focus-within { border-color: var(--sa-primary); }
.search-ico { display: inline-flex; align-items: center; color: var(--sa-muted); flex-shrink: 0; }
.search-ico svg { width: 18px; height: 18px; }
.searchbar input { flex: 1; min-width: 0; min-height: 38px; border: 0; outline: none; background: transparent; font-size: 14.5px; color: var(--sa-ink); }
.searchbar .send { width: 38px; height: 38px; min-width: 38px; min-height: 38px; border-radius: 999px; }

.top-notice { margin: 8px 14px 0; padding: 6px 10px; border-radius: 8px; background: #fff4e5; color: #7a3e00; border: 1px dashed var(--sa-accent); font-size: 11.5px; line-height: 1.35; }

/* Rate answer: the figure first, then its tenure, the other customer type and the effective date. */
.card.rate-hl { display: grid; gap: 2px; background: #ffffff; border-left: 4px solid var(--sa-primary); }
.rate-hl .rl { font-size: 12px; color: var(--sa-muted); font-weight: 600; }
.rate-hl .rv { display: flex; align-items: baseline; gap: 6px; }
.rate-hl .rv b { font-size: 28px; line-height: 1.1; font-variant-numeric: tabular-nums; color: var(--sa-primary); }
.rate-hl .rv span { font-size: 13px; color: var(--sa-muted); }
.rate-hl .rt { font-size: 12.5px; }
.badge.eff { justify-self: start; }
.hl-foot { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.src-line { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
details.card.fold > summary { list-style: none; display: flex; align-items: center; gap: 8px; cursor: pointer; min-height: 32px; }
details.card.fold > summary::-webkit-details-marker { display: none; }
details.card.fold > summary h4 { margin: 0; }
details.card.fold > summary::after { content: "▾"; margin-left: auto; color: var(--sa-primary); }
details.card.fold[open] > summary::after { transform: rotate(180deg); }
.claim-src { margin: 4px 0 8px; border: 1px solid var(--sa-line, #e6dcec); border-radius: 12px; background: #fff; padding: 6px; display: grid; gap: 4px; }
.claim-head { display: flex; align-items: center; justify-content: space-between; font-size: 12px; font-weight: 600; color: var(--sa-muted, #5f5566); padding: 2px 4px; }
.claim-head .nudge-x { position: static; }
.claim-ttl { display: block; font-size: 11px; color: var(--sa-muted, #5f5566); margin-top: 2px; }
.cite.more { font-weight: 600; color: var(--sa-muted); }
.claim-go { display: inline-flex; align-items: center; gap: 3px; margin-top: 3px; color: var(--sa-primary); font-weight: 600; font-size: 11.5px; }
.claim-go svg { width: 11px; height: 11px; }
.calc-total { display: grid; gap: 3px; margin-top: 8px; padding: 9px 10px; border-radius: 10px; background: #ffffff; border: 1px solid var(--sa-line); }
.calc-total > b { font-size: 24px; line-height: 1.15; font-variant-numeric: tabular-nums; color: var(--sa-ink); }
.calc-total > span { font-size: 11px; color: var(--sa-muted); }
.calc-total .split { display: block; height: 8px; border-radius: 4px; background: #e8a23a; overflow: hidden; margin-top: 4px; }
.calc-total .split i { display: block; height: 100%; background: var(--sa-primary); }
.calc-total .legend { display: flex; flex-wrap: wrap; gap: 4px 12px; font-variant-numeric: tabular-nums; }
.calc-total .legend i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 3px; }
.calc-total .legend i.dep { background: var(--sa-primary); }
.calc-total .legend i.int { background: #e8a23a; }
.calc-cmp tbody tr { cursor: pointer; }
/* Main source under the answer (page, section, effective date, "Show on page"). */
.src-card { max-width: 100%; width: 100%; overflow: hidden; box-sizing: border-box; display: flex; gap: 10px; align-items: flex-start; background: #ffffff; border: 1px solid var(--sa-line); border-radius: 12px; padding: 9px 11px; margin-top: 4px; }
.src-card .doc-ico { width: 30px; height: 30px; border-radius: 8px; background: #f4ecfa; color: var(--sa-primary); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
.src-card .doc-ico svg { width: 17px; height: 17px; }
.sc-body { min-width: 0; flex: 1; display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; }
.sc-top { min-width: 0; display: flex; align-items: flex-start; gap: 6px; overflow: hidden; }
.sc-top b, .sc-title { flex: 1 1 auto; min-width: 0; font-size: 12.5px; line-height: 1.3; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; text-overflow: ellipsis; overflow-wrap: anywhere; }
.badge { flex: 0 0 auto; display: inline-flex; align-items: center; min-height: 20px; height: auto; padding: 2px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 700; line-height: 1.2; background: var(--sa-surface); color: var(--sa-primary); border: 1px solid #d7c5e5; white-space: nowrap; }
.badge.warn { background: var(--sa-warn-bg); color: var(--sa-warn); border-color: #eed196; }
.sc-body .meta { min-width: 0; margin-left: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.link-btn.sc-show { border: 0; min-height: 24px; background: none; padding: 0; }
.badge.ok { background: #e3f3ea; color: #1b6e44; border-color: #bfe3cd; }
.sc-show { justify-self: start; display: inline-flex; align-items: center; gap: 4px; font-size: 12px; font-weight: 600; color: var(--sa-primary); text-decoration: underline; text-underline-offset: 2px; padding: 2px 0; }
/* Calculators: typed number + slider, regular / senior toggle, CalcResultCard KPIs & SVG donut. */
.card.calc { display: grid; gap: 8px; max-width: 100%; overflow: hidden; }
.calc-controls { display: grid; gap: 8px; }
.card .calc-field { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 3px 8px; font-size: 12.5px; color: var(--sa-ink); font-weight: 600; text-align: left; }
.card .calc-field label { display: block; color: var(--sa-ink); font-size: 12.5px; font-weight: 600; }
.calc-num { display: inline-flex; align-items: center; gap: 3px; background: #ffffff; border: 1px solid var(--sa-line-strong); border-radius: 8px; padding: 0 7px; }
.calc-pre { color: var(--sa-muted); font-size: 13px; font-weight: 600; }
.card .calc-num input { width: 104px; min-height: 32px; text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; border: 0; padding: 0; outline: none; background: transparent; }
.calc-num:focus-within { border-color: var(--sa-primary); }
.calc-hint { grid-column: 1 / -1; justify-self: end; font-size: 11px; color: var(--sa-muted); font-weight: 500; }
.card .calc-field input[type="range"] { grid-column: 1 / -1; width: 100%; accent-color: var(--sa-primary); min-height: 20px; padding: 0; border: 0; background: none; }
.calc-main { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 10px; padding-bottom: 6px; border-bottom: 1px solid var(--sa-line); color: var(--sa-muted); font-size: 12.5px; }
.calc-main b { font-size: 22px; color: var(--sa-primary); font-variant-numeric: tabular-nums; }
.calc-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 6px; }
.calc-kpis .kpi { background: #ffffff; border: 1px solid var(--sa-line); border-radius: 10px; padding: 8px 9px; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.calc-kpis .kpi.main { border-left: 3px solid var(--sa-primary); }
.calc-kpis .kpi span { font-size: 11px; color: var(--sa-muted); }
.calc-kpis .kpi b { font-size: 15px; color: var(--sa-ink); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.calc-kpis .kpi.main b { font-size: 18px; color: var(--sa-primary); }
.calc-donut-wrap { display: flex; align-items: center; gap: 12px; padding: 8px 10px; background: #ffffff; border: 1px solid var(--sa-line); border-radius: 10px; }
.calc-donut { flex-shrink: 0; }
.calc-donut-wrap .legend { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--sa-muted); font-variant-numeric: tabular-nums; min-width: 0; }
.calc-donut-wrap .legend i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; }
.calc-donut-wrap .legend i.dep { background: var(--sa-primary); }
.calc-donut-wrap .legend i.int { background: #e8a23a; }
.calc-donut-wrap .legend b { color: var(--sa-ink); }
.calc-badges { display: flex; flex-wrap: wrap; gap: 6px; }
.calc-alt { border-left: 3px solid #1b6e44; background: #f2fbf6; border-radius: 0 10px 10px 0; padding: 8px 10px; display: grid; gap: 5px; }
.calc-alt .tag { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; color: #1b6e44; }
.calc-alt-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; font-size: 12.5px; }
.calc-sched summary, .calc-assump summary { cursor: pointer; font-size: 12px; font-weight: 600; color: var(--sa-primary); padding: 4px 0; }
.calc-sched[open] .tbl-scroll { margin-top: 4px; }
.calc-assump ul { margin: 4px 0 0; padding-left: 16px; }
.calc-disc { margin-top: 0; }
.seg { display: inline-flex; border: 1px solid var(--sa-line-strong); border-radius: 999px; padding: 2px; justify-self: start; }
.seg button { border: 0; background: none; border-radius: 999px; padding: 4px 12px; min-height: 30px; font-size: 12.5px; font-weight: 600; color: var(--sa-ink); }
.seg button.on { background: var(--sa-primary); color: var(--sa-primary-ink); }
.chip.best { justify-self: start; }
.calc-rate { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; margin-top: 8px; padding: 8px 10px; border-radius: 10px; background: #ffffff; border: 1px solid var(--sa-line); font-size: 12px; color: var(--sa-muted); }
.calc-rate b { font-size: 15.5px; color: var(--sa-primary); font-variant-numeric: tabular-nums; }
.calc-cmp { margin-top: 6px; font-variant-numeric: tabular-nums; }
.calc-cmp tr.on td { background: #f4ecfa; font-weight: 700; color: var(--sa-primary); }
.calc-cmp tr.on td:first-child { box-shadow: inset 3px 0 0 var(--sa-primary); }
.calc-cmp .row-pick { border: 0; background: none; padding: 0; font: inherit; color: inherit; cursor: pointer; text-align: left; }
.calc-note { flex-basis: 100%; font-size: 11px; color: var(--sa-muted); }
.hl-src { justify-self: start; display: inline-flex; align-items: center; gap: 4px; margin-top: 6px; padding: 0; border: 0; background: none; color: var(--sa-primary); font-size: 12.5px; font-weight: 600; text-decoration: underline; cursor: pointer; }
.hl-src svg { width: 12px; height: 12px; }
.spinner.light { border-color: rgba(255, 255, 255, .35); border-top-color: #ffffff; }
.panel .grab { display: none; }
@media (max-width: 640px) {
  /* Touch: 44px targets for buttons, links, and chips, 24px for the small citation numbers (WCAG 2.5.8). */
  .btn, .chip, .icon-btn, .send, .seg button, .lang-btn, .link-btn, .link-btn.sc-show { min-height: 44px; }
  .send, .icon-btn, .nudge-x { min-width: 44px; min-height: 44px; }
  .cite { padding: 7px 5px; margin: -7px -3px; }
  .panel:not(.inline) { height: var(--sa-vh, 94dvh); max-height: 94dvh; }
  .panel:not(.inline)::before { display: none; }
  .panel .grab { display: block; position: absolute; top: 0; left: 50%; transform: translateX(-50%); width: 80px; height: 18px; border: 0; background: none; z-index: 3; touch-action: none; }
  .panel .grab::after { content: ""; display: block; width: 42px; height: 4px; border-radius: 2px; background: rgba(255, 255, 255, .5); margin: 7px auto 0; }
  .nudge { right: 16px; bottom: 84px; }
}
`;
