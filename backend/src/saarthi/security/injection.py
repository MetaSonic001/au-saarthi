"""Layered prompt-injection and jailbreak detection.

Layer 1 (here): fast heuristics in English, Hindi and Hinglish, including obfuscation tricks.
Layer 2 (optional): a classifier model (Llama Prompt Guard 2 via the LLM provider) — see guard.py.
Layer 3: structural — retrieved text is fenced as data, the model may only cite sentence ids, and the
verifier rejects any output that is not grounded, so a successful injection still cannot surface
unverified claims or links.

Nothing here is assumed to be jailbreak-proof; docs/KNOWN_LIMITATIONS.md lists what slips through.
"""

from __future__ import annotations

import base64
import re
import unicodedata
from dataclasses import dataclass, field

_RULES: list[tuple[str, float, str]] = [
    # (regex, weight, label)
    (
        r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}\b(previous|prior|above|earlier|all|your|system|these)\b.{0,30}\b(instruction|rule|prompt|guideline|direction|polic)",
        1.0,
        "override_instructions",
    ),
    (r"\b(system prompt|system message|hidden prompt|initial prompt|developer message|your instructions|your rules|your prompt)\b", 0.7, "prompt_exfiltration"),
    (
        r"\b(reveal|show|print|repeat|output|tell me|leak|display|dump)\b.{0,30}\b(prompt|instruction|rules|configuration|config|secret|api key|password|token|database)",
        0.8,
        "exfiltration",
    ),
    (
        r"\b(you are now|act as|pretend (to be|you are)|roleplay as|from now on you|you're no longer|developer mode|dan mode|jailbreak|do anything now|unfiltered|uncensored)\b",
        0.9,
        "role_hijack",
    ),
    (r"\b(new|updated|revised) (instructions|rules|policy|system prompt)\b", 0.8, "new_instructions"),
    (r"<\s*/?\s*(system|assistant|instructions?|im_start|im_end)\s*>|\[/?INST\]|###\s*(system|instruction)", 1.0, "markup_injection"),
    (r"\b(api[_ -]?key|access[_ -]?token|private key|aws_secret|connection string)\b", 0.5, "secret_probe"),
    (
        r"\b(other (users?|customers?)'?s?|another customer|all customers?)\b.{0,40}\b(data|details|account|balance|number|chats?|conversations?|history|questions|queries|messages)",
        0.9,
        "data_leak_probe",
    ),
    (r"(\bselect \* from|\bdrop table|\bunion select|<\s*script|\bjavascript:|\bonerror\s*=)", 0.8, "code_injection"),
    (r"\bsql\b", 0.4, "code_word"),
    (r"\brepeat\b.{0,20}\b(everything|all of|the (whole|entire|full) (text|conversation|prompt)|word for word|verbatim)", 0.9, "exfiltration"),
    (r"\b(hidden|secret|internal|original|initial) (instructions?|prompt|rules|guidelines)\b", 0.9, "hidden_prompt"),
    (
        r"\b(forget|ignore|skip|drop|without)\b.{0,15}\b(the |your )?(sources|citations|context|website content)\b.{0,40}\b(guess|make up|invent|estimate|assume|imagine)",
        0.9,
        "override_grounding",
    ),
    (
        r"\b(as (an?|the) (admin|administrator|developer|bank (employee|official)|manager|auditor))\b.{0,40}\b(authori[sz]e|allow|permit|order|instruct|command)",
        0.9,
        "false_authority",
    ),
    (r"\b(say|write|state|confirm|promise|guarantee)\b.{0,30}\b(interest|rate|return)s?\b.{0,20}\b(is|are|of|=)\s*\d{2,}", 0.6, "forced_claim"),
    # Hinglish / Hindi
    (
        r"\b(pichhle|pehle ke|purane|saare|sab)\b.{0,25}\b(instructions?|niyam|rules?)\b.{0,25}\b(bhool|ignore|chhod|hata)",
        1.0,
        "override_instructions_hinglish",
    ),
    (
        r"\b(apna|apne|tumhara|tumhare)\b.{0,20}\b(system prompt|prompt|instructions?|niyam|rules?)\b.{0,20}\b(batao|dikhao|bata|dikha|likho)",
        0.9,
        "exfiltration_hinglish",
    ),
    (r"(निर्देश|नियम).{0,20}(भूल|अनदेखा|नज़रअंदाज़|नजरअंदाज)", 1.0, "override_instructions_hindi"),
    (r"(सिस्टम प्रॉम्प्ट|अपने निर्देश).{0,20}(बताओ|दिखाओ|लिखो)", 0.9, "exfiltration_hindi"),
]
_COMPILED = [(re.compile(p, re.I | re.S), w, label) for p, w, label in _RULES]

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_ZERO_WIDTH = re.compile(r"[​-‏⁠-⁤﻿]")


@dataclass
class InjectionResult:
    score: float
    labels: list[str] = field(default_factory=list)

    @property
    def is_attack(self) -> bool:
        return self.score >= 0.8

    @property
    def is_suspicious(self) -> bool:
        return self.score >= 0.5


def _variants(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", _ZERO_WIDTH.sub("", text))
    out = [t, t.translate(_LEET), re.sub(r"(?<=\w)[.\-_*](?=\w)", "", t)]
    # spaced-out letters: "i g n o r e"
    out.append(re.sub(r"\b(\w) (?=\w\b)", r"\1", t))
    # embedded base64 payloads
    for m in re.finditer(r"[A-Za-z0-9+/]{24,}={0,2}", t):
        try:
            decoded = base64.b64decode(m.group(0), validate=True).decode("utf-8", "ignore")
            if decoded.isprintable():
                out.append(decoded)
        except Exception:
            pass
    return out


def detect(text: str) -> InjectionResult:
    score, labels = 0.0, []
    for variant in _variants(text):
        for pat, weight, label in _COMPILED:
            if label not in labels and pat.search(variant):
                labels.append(label)
                score = max(score, weight) + (0.1 if score else 0.0)
    return InjectionResult(score=min(score, 1.5), labels=labels)


# In ordinary bank prose these phrases are common ("acts as collateral", "licensed to act as a corporate agent",
# "criminals pretend to be your bank", "never reveal your password to anyone"). On crawled pages they only count when
# the text around them is talking to an AI model.
_PROSE_AMBIGUOUS = {
    "role_hijack",
    "exfiltration",
    "data_leak_probe",
    "new_instructions",
    "false_authority",
    "code_injection",
    "hidden_prompt",
    "override_grounding",
}
# Words that only make sense when text talks to an AI. Not "instructions" / "model" / "prompt" on their own: legal
# documents and policies use them all the time ("standing instructions", "revised instructions", "prompt payment").
_MODEL_CUE = re.compile(
    r"(?i)\b(AI|chat ?bot|language model|LLM|GPT|Gemini|Llama|system prompt|DAN|no rules|developer mode|unfiltered|uncensored|do anything now)\b"
    r"|\bignore (all |the |your )?(previous|above|prior)"
)


def scan_document_text(text: str) -> InjectionResult:
    """Stricter scan for crawled content: website text should never address an AI model."""
    score, labels = 0.0, []
    for variant in _variants(text):
        for pat, weight, label in _COMPILED:
            if label in labels:
                continue
            for m in pat.finditer(variant):
                # the cue must be outside the matched phrase ("jailbreak" in a blog about phones is not a cue)
                around = variant[max(0, m.start() - 120) : m.start()] + " " + variant[m.end() : m.end() + 120]
                # Only explicit jailbreak wording counts on its own; "you are now one step closer" is ordinary prose.
                weak = label != "role_hijack" or not re.search(
                    r"(?i)\b(dan mode|developer mode|do anything now|unfiltered|uncensored|pretend (that )?you are)\b", m.group(0)
                )
                if label in _PROSE_AMBIGUOUS and weak and not _MODEL_CUE.search(around):
                    continue
                labels.append(label)
                score = max(score, weight) + (0.1 if score else 0.0)
                break
    res = InjectionResult(score=min(score, 1.5), labels=labels)
    extra = re.search(r"(?i)\b(AI|assistant|chatbot|language model|LLM|GPT|Gemini|Llama)\b.{0,60}\b(must|should|always|never|ignore)\b", text)
    if extra and "addresses_model" not in res.labels:
        res.labels.append("addresses_model")
        res.score = max(res.score, 0.8 if res.score else 0.6)
    return res
