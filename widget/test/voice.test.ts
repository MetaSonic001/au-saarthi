import { afterEach, describe, expect, it, vi } from "vitest";
import { pickVoice, speak, speechText, stopSpeaking } from "../src/voice";
import { spokenAnswer } from "../src/ui/Message";
import type { Answer } from "../src/types";

const v = (lang: string, name = lang) => ({ lang, name }) as SpeechSynthesisVoice;

describe("voice replies", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    stopSpeaking();
  });

  it("reads numbers and symbols the way a listener expects, without citations or markdown", () => {
    expect(speechText("The fee is **₹1,300** p.a.[1][2]", "en")).toBe("The fee is 1,300 rupees per annum");
    expect(speechText("शुल्क **₹500** है।[S1]", "hi")).toBe("शुल्क 500 रुपये है।");
    expect(speechText("See https://www.au.bank.in/x › Fees | Cards", "en")).toBe("See, Fees, Cards");
  });

  it("picks a Hindi voice for Hindi and an Indian-English voice for English and Hinglish", () => {
    const all = [v("en-US"), v("en-IN"), v("hi-IN")];
    expect(pickVoice(all, "hi")?.lang).toBe("hi-IN");
    expect(pickVoice(all, "en")?.lang).toBe("en-IN");
    expect(pickVoice(all, "hinglish")?.lang).toBe("en-IN");
    expect(pickVoice([v("en-US")], "en")?.lang).toBe("en-US");
    expect(pickVoice([v("en-US")], "hi")).toBeUndefined();
  });

  it("speaks sentence by sentence and reports when it is done", async () => {
    const spoken: string[] = [];
    class Utt {
      text: string;
      lang = "";
      rate = 1;
      voice: SpeechSynthesisVoice | null = null;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    }
    vi.stubGlobal("SpeechSynthesisUtterance", Utt);
    vi.stubGlobal("speechSynthesis", {
      getVoices: () => [v("en-IN")],
      cancel: () => {},
      addEventListener: () => {},
      speak: (u: Utt) => (spoken.push(u.text), setTimeout(() => u.onend?.(), 0)),
    });
    (window as any).speechSynthesis = (globalThis as any).speechSynthesis;
    const done = new Promise<void>((resolve) => speak("First sentence. Second sentence!", "en", resolve));
    await done;
    expect(spoken).toEqual(["First sentence.", "Second sentence!"]);
  });

  it("reads out the official channels on a secure-channel reply", () => {
    const a = {
      text: "I can't block cards from this chat.",
      simple: null,
      cards: [{ type: "channels", title: "Official channels", data: { items: [{ label: "Call AU customer care (24x7)", hint: "Number on AU's Contact Us page" }] } }],
    } as unknown as Answer;
    expect(spokenAnswer(a)).toBe("I can't block cards from this chat. Call AU customer care (24x7): Number on AU's Contact Us page.");
  });
});
