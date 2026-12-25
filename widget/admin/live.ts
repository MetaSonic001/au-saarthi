import { useEffect, useRef, useState } from "preact/hooks";
import type { Call } from "./api";

/** Keeps the console live. One small request asks "has anything changed?"; a screen loads its data again only when
 * its part did. Nothing runs while the browser tab is hidden, and it catches up as soon as the tab is opened again. */

const EVERY_MS = 5000;
const GAP_MS = 10000; // a busy day changes something every second; no screen loads more often than this

export type Part = "questions" | "site";
interface Pulse {
  questions: string;
  site: string;
  ok: boolean;
}

let pulse: Pulse = { questions: "", site: "", ok: true };
const heard = new Set<(p: Pulse) => void>();
const tell = (p: Pulse) => ((pulse = p), heard.forEach((f) => f(p)));

export function startLive(call: Call): () => void {
  let timer = 0;
  let stopped = false;
  const look = async () => {
    clearTimeout(timer);
    if (stopped || document.hidden) return;
    try {
      const p = await call("/pulse");
      if (!stopped) tell({ ...p, ok: true });
    } catch {
      if (!stopped) tell({ ...pulse, ok: false });
    }
    clearTimeout(timer);
    if (!stopped) timer = window.setTimeout(look, EVERY_MS);
  };
  look();
  document.addEventListener("visibilitychange", look);
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", look);
  };
}

export function usePulse(): Pulse {
  const [p, setP] = useState(pulse);
  useEffect(() => {
    heard.add(setP);
    setP(pulse);
    return () => void heard.delete(setP);
  }, []);
  return p;
}

/** Calls `again` when a part of the data changed since the last load. Pass no parts to hold still. */
export function useLive(parts: Part[], again: () => void) {
  const p = usePulse();
  const stamp = parts.map((x) => p[x]).join("|");
  const seen = useRef<string | null>(null);
  const last = useRef(Date.now());
  const run = useRef(again);
  run.current = again;
  useEffect(() => {
    if (!parts.length || !stamp.replace(/\|/g, "")) return;
    if (seen.current === null) return void (seen.current = stamp); // the first load has just happened
    if (seen.current === stamp) return;
    const id = setTimeout(() => {
      seen.current = stamp;
      last.current = Date.now();
      run.current();
    }, Math.max(0, last.current + GAP_MS - Date.now()));
    return () => clearTimeout(id);
  }, [stamp]);
}
