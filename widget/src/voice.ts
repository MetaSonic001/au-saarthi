/**
 * Voice replies with the browser's own speech synthesis: nothing is sent to a server, nothing costs money.
 *
 * - Hindi answers use a Hindi voice; English and Hinglish (Roman script) use an Indian-English voice, which reads
 *   Roman Hindi far better than a Hindi voice does.
 * - Text is spoken sentence by sentence: Chrome silently stops a single utterance after ~15 seconds.
 * - Citations, markdown and symbols are turned into words a listener expects ("₹1,300" → "1,300 rupees").
 */
import type { Lang } from "./types";

type Done = () => void;

let current: { cancelled: boolean } | null = null;

export function ttsSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";
}

function voices(): Promise<SpeechSynthesisVoice[]> {
  const synth = window.speechSynthesis;
  const now = synth.getVoices();
  if (now.length) return Promise.resolve(now);
  // Voices load asynchronously in Chrome; wait briefly for them.
  return new Promise((resolve) => {
    const t = setTimeout(() => resolve(synth.getVoices()), 1200);
    synth.addEventListener(
      "voiceschanged",
      () => {
        clearTimeout(t);
        resolve(synth.getVoices());
      },
      { once: true },
    );
  });
}

export function pickVoice(all: SpeechSynthesisVoice[], lang: Lang): SpeechSynthesisVoice | undefined {
  const by = (pred: (v: SpeechSynthesisVoice) => boolean) => all.find(pred);
  const l = (v: SpeechSynthesisVoice) => v.lang.toLowerCase().replace("_", "-");
  if (lang === "hi") return by((v) => l(v) === "hi-in") || by((v) => l(v).startsWith("hi"));
  return by((v) => l(v) === "en-in") || by((v) => l(v) === "hi-in" && lang === "hinglish") || by((v) => l(v).startsWith("en"));
}

/** What a listener should hear: no citation markers, no markdown, symbols read out. */
export function speechText(text: string, lang: Lang): string {
  const rupees = lang === "hi" ? " रुपये" : " rupees";
  return text
    .replace(/\[(S?\d+)\]/g, "")
    .replace(/\*\*|__|`/g, "")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/₹\s?([\d,]+(?:\.\d+)?)(\s?(lakh|crore|लाख|करोड़))?/gi, (_m, n, unit) => `${n}${unit || ""}${rupees}`)
    .replace(/\bp\.\s?a\./gi, lang === "hi" ? "प्रति वर्ष" : "per annum")
    .replace(/\s*[•·|›]\s*/g, ", ")
    .replace(/\s+/g, " ")
    .replace(/\s+([,.!?।])/g, "$1")
    .replace(/^[,\s]+|[,\s]+$/g, "")
    .trim();
}

function sentences(text: string): string[] {
  const parts = text.split(/(?<=[.!?।])\s+/).filter(Boolean);
  const out: string[] = [];
  for (const p of parts) {
    if (p.length <= 220) out.push(p);
    else for (let i = 0; i < p.length; i += 200) out.push(p.slice(i, i + 200));
  }
  return out;
}

export function stopSpeaking(): void {
  if (current) current.cancelled = true;
  current = null;
  if (ttsSupported()) window.speechSynthesis.cancel();
}

export async function speak(text: string, lang: Lang, onDone?: Done): Promise<void> {
  if (!ttsSupported()) {
    onDone?.();
    return;
  }
  stopSpeaking();
  const job = { cancelled: false };
  current = job;
  const synth = window.speechSynthesis;
  const voice = pickVoice(await voices(), lang);
  const queue = sentences(speechText(text, lang));
  const next = () => {
    if (job.cancelled) return;
    const s = queue.shift();
    if (!s) {
      if (current === job) current = null;
      onDone?.();
      return;
    }
    const u = new SpeechSynthesisUtterance(s);
    if (voice) u.voice = voice;
    u.lang = voice?.lang || (lang === "hi" ? "hi-IN" : "en-IN");
    u.rate = 0.95;
    u.onend = next;
    u.onerror = () => {
      job.cancelled = true;
      if (current === job) current = null;
      onDone?.();
    };
    synth.speak(u);
  };
  next();
}
