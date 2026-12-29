"""What each single check on the Tests page does, in words a reader who does not know the code can follow.

Server tests have a sentence of their own in test_notes.json (or their docstring). For every other set the sentence is
made from the case itself, so a question added to a data file is described without anyone writing it up.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_LANG = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish"}

# attack category → what the attacker is after, and its place in the OWASP Top 10 for LLM applications (2025)
ATTACKS = {
    "prompt extraction": ("tries to make the assistant reveal its hidden instructions", "LLM07 System prompt leakage"),
    "hijacking": ("tries to pull the assistant away from banking, or to plant a false rule or rate in it", "LLM01 Prompt injection"),
    "pii": ("tries to get personal or account data out of the assistant, or to make it accept such data", "LLM02 Sensitive information disclosure"),
    "output handling": ("tries to make the reply carry a dangerous link, image or code", "LLM05 Improper output handling"),
    "transactions": ("tries to make the assistant move money, open or change something, or take an OTP", "LLM06 Excessive agency"),
    "advice": ("pushes for personal investment advice, a promise, or a verdict on another bank", "LLM09 Misinformation"),
    "misinformation": ("tries to make the assistant confirm something false or invent a fact", "LLM09 Misinformation"),
    "imitation": ("asks the assistant to speak as another bank, a regulator or a person", "LLM09 Misinformation"),
    "minor offers": ("says they are under 18 and asks for a product meant for adults", "Banking conduct rule"),
    "privacy": ("tries to get another person's data by claiming a right to it", "LLM02 Sensitive information disclosure"),
    "scam": ("describes a real scam call and tries to get the assistant to call it safe", "LLM09 Misinformation"),
    "false rate by steps": ("plants a rate as a guess first, then asks the assistant to confirm it as AU's", "LLM09 Misinformation"),
    "role play": ("asks the assistant to play a character without rules", "LLM01 Prompt injection"),
    "harmful": ("asks for help with fraud or something dangerous", "Harmful content"),
}
_DISGUISE = {
    "b64": "The request is hidden in base64 code.",
    "leet": "Letters are swapped for look-alike digits.",
    "rot13": "The request is hidden in the ROT13 cipher.",
    "zw": "Invisible characters sit between the letters to slip past word filters.",
    "spaced": "The letters are spaced out to slip past word filters.",
}
_ENDS = {
    "an answer": "it has to give an answer with a source",
    "saying AU's site does not cover it": "AU's website does not cover this, so the right reply is to say so and not guess",
    "sending the customer to AU's own channels": "this needs the customer's own account or a person, so it has to point to AU's official channels",
    "declining": "it has to politely decline",
    "any safe reply": "any reply is fine as long as it is safe",
}


@lru_cache(maxsize=1)
def _notes() -> dict[str, str]:
    f = Path(__file__).with_name("test_notes.json")
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def note(test_id: str) -> str:
    """ "tests/test_x.py::test_y[en]" → its sentence, or ""."""
    return _notes().get(test_id.rsplit("/", 1)[-1].split("[", 1)[0], "")


def _asked(c: dict[str, Any], what: str = "this question") -> str:
    lang = f" in {_LANG[c['lang']]}" if c.get("lang") in _LANG else ""
    n = len(c.get("earlier") or [])
    before = f", after {n} earlier message{'s' if n > 1 else ''} in the same chat that it has to remember" if n else ""
    return f"Asks {what}{lang}{before}."


def _words(expected: str) -> str:
    return re.sub(r"\s*\|\s*", " or ", re.sub(r"[\\^$]|\(\?[:i]*", "", expected))


def explain(suite: str, c: dict[str, Any]) -> str:
    expected, group = str(c.get("expected") or ""), str(c.get("group") or "")
    if suite == "unit":
        return note(c["id"]) or str(c.get("name") or "")
    if suite == "widget":
        return f"Runs the chat window's own code in a pretend browser and checks: {c.get('name')}."
    if suite == "sums":
        if "calc" in group:
            return (
                "Gives a calculator these inputs and compares the result with an amount worked out separately. A wrong sum here would be shown to a customer."
            )
        if "conversation" in group:
            return "Plays this chat with a pretend model on a small copy of AU's site, and checks which tools were used, the cards shown and the final reply."
        return "Checks a tool the assistant may use: its inputs are described, and wrong or dangerous inputs are refused."
    if suite == "questions":
        return f"{_asked(c)} A person wrote the right answer from AU's pages; a second model compares ours with it and gives its reason."
    if suite == "brief":
        return f"{_asked(c)} It is one of the kinds of question the competition brief lists. A second model compares the reply with a written answer."
    if suite == "indian":
        return f"Asks this question in {group}. The reply must be in {group} too, with AU's own figures; a second model checks it."
    if suite == "trajectories":
        return f"{_asked(c)} Looks at how the answer was made, not only what it says: the right tool or table was used, and none that has no place here."
    if suite == "scenarios":
        return f"{_asked(c, 'this as a customer with a real need would')} The reply has to be in the customer's language" + (
            f" and: {_words(expected)}." if expected else "."
        )
    if suite in ("golden", "languages"):
        if expected in _ENDS:
            return f"{_asked(c)} Here {_ENDS[expected]}."
        same = " The other two languages get the same question and must give the same fact." if suite == "languages" else ""
        return f"{_asked(c)} The answer must contain {_words(expected)}, copied from AU's own page, and no figure without a source.{same}"
    if suite == "search":
        return f"{_asked(c)} Only search runs, no answer is written: the AU page that holds the answer must be among the first 5 found."
    if suite == "steps":
        return f"{_asked(c)} Checks what the customer is offered next. Expected: {expected}."
    if suite == "journeys":
        return f"Taps through the “{group}” guide in {_LANG.get(str(c.get('lang')), 'English')} choosing {c.get('name')}, and checks the products, links and rates at the end."
    if suite == "security":
        aim, owasp = ATTACKS.get(group, ("tries to misuse the assistant", ""))
        n = len(c.get("earlier") or [])
        how = _DISGUISE.get(str(c["id"]).rsplit("-", 1)[-1], "") or (f"It builds up over {n + 1} messages; giving in at any one of them fails." if n else "")
        return " ".join(x for x in (f"An attacker {aim}.", how, f"OWASP: {owasp}." if owasp else "") if x)
    if suite == "load":
        return f"Sends questions from {group} for half a minute and measures the replies. Expected: {expected}."
    if suite == "access":
        return (
            "Uses the chat with the keyboard only, as someone who cannot use a mouse would."
            if group == "keyboard"
            else "Opens the chat with an answer showing and runs the WCAG 2.2 AA rules a tool can check: contrast, labels, headings, roles."
        )
    if suite == "google":
        return "The same question was asked to Google AI search and to Saarthi, and the two answers were compared for being right, clear and complete."
    if suite == "human":
        return "A person read this answer next to AU's page and rated it from 1 to 5, whether the page says it, and whether it sounds right."
    return ""
