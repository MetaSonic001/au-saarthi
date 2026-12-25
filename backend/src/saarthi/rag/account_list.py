""" "Which savings accounts does AU offer?", "which of them need no minimum balance?": every account that has a page of
its own on AU's site, each with the sentence that page states about the balance to keep.

A search returns the passages closest to the question, so the answer named the two or three accounts it happened to
find. A list is complete only when it is read from the site's structure; nothing here is typed in.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from saarthi.conversion import journeys as jr
from saarthi.domain import Answer, AnswerStatus, Card, Intent, Lang

BASE = "https://www.au.bank.in/personal-banking"
_KINDS = {
    "savings": (f"{BASE}/savings-account", re.compile(r"\bsavings?\b|\bbachat\b|बचत|सेविंग", re.I)),
    "current": (f"{BASE}/current-account", re.compile(r"\bcurrent\b|\bchalu\b|चालू|करंट", re.I)),
}
_ACCOUNT = re.compile(r"\baccounts?\b|\bkhat[aey]\w*|खात|अकाउंट", re.I)
_WHICH = re.compile(r"\b(?:which|what|list|show|all|kaun\w*|kon\w*|kitne|sabhi|saare)\b|कौन|सभी|सूची", re.I)
_OFFERED = re.compile(
    r"\b(?:offers?|offered|available|have|has|there|types?|kinds?|list|provides?|hain|milte|deta|dete|sabhi|saare)\b|हैं|देता|मिलते|प्रकार|सूची", re.I
)
_ZERO = re.compile(
    r"\b(?:zero|no|nil|without|bina)\b.{0,16}\bbalance\b|\bbalance\b.{0,24}\b(?:nahi|not (?:needed|required)|zero)\b|ज़?ीरो बैलेंस|बिना.{0,14}बैलेंस|शून्य", re.I
)
_THEM = re.compile(r"\b(?:them|these|those|inme|inmein|isme|unme|unmein)\b|इनमें|उनमें", re.I)
# These ask for something other than the list
_OTHER = re.compile(
    r"\b(?:interest|rates?|best|suit\w*|right|for (?:me|my)|students?|seniors?|women|kids?|minor|salary|nri|nre|nro|documents?|charges?|fees?|highest|cards?|"
    r"difference|compare|better|open|kholna|between|locker|business)\b|ब्याज|दस्तावेज़|शुल्क|सबसे|वरिष्ठ|महिला",
    re.I,
)
_BALANCE = re.compile(r"\b(?:balance|AMB|AQB)\b", re.I)
_STATES = re.compile(r"\b(?:zero|no|nil|minimum|average|waive\w*|maintain\w*)\b", re.I)
_SKIP = re.compile(r"\?$|:$|^\W*e\.g\.|cash deposit|free limit|complimentary limit|family member|charged at|times of|as per program|not maintained", re.I)
_NONE = re.compile(r"^\W*(?:no|zero|nil|keep transacting with no|a zero)\b|\b(?:zero|no|without a) (?:minimum |average )?(?:monthly )?balance\b", re.I)
_CAPS = {"au": "AU", "bsbda": "BSBDA", "nri": "NRI", "zero2one": "Zero2One"}


def asked(q: str, last: str | None) -> tuple[str, bool] | None:
    """`(kind, only those without a balance to keep)`; `last` is the list shown in the previous answer."""
    zero = bool(_ZERO.search(q))
    kinds = [k for k, (_, pat) in _KINDS.items() if pat.search(q)]
    if len(kinds) > 1 or not _WHICH.search(q) or _OTHER.search(q) or len(q.split()) > 14:
        return None
    if not kinds:
        return (last, True) if last and zero and _THEM.search(q) else None
    if not _ACCOUNT.search(q) or not (zero or _OFFERED.search(q)):
        return None
    if re.search(r"\baccount\b", q, re.I) and not zero and not re.search(r"\b(?:types?|kinds?|list|kaun\w* kaun\w*)\b", q, re.I):
        return None  # "What savings account does ... have": one account, not the list
    return kinds[0], zero


def _name(url: str) -> str:
    words = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].split("-")
    name = " ".join(_CAPS.get(w, w.capitalize()) for w in words)
    return re.sub(r"^(Savings|Current) Account Value$", r"Value \1 Account", re.sub(r"^AU ", "", name))


def _balance_line(chunks: list[Any]) -> tuple[Any, Any] | None:
    fits = [
        (s, c) for c in chunks for s in c.sentences if len(s.text) <= 170 and _BALANCE.search(s.text) and _STATES.search(s.text) and not _SKIP.search(s.text)
    ]
    return next(((s, c) for s, c in fits if re.search(r"\d|\b(?:zero|no|nil|waive\w*)\b", s.text, re.I)), None)


async def stated(reader: Any, kind: str) -> list[tuple[str, tuple[Any, Any] | None]]:
    """(account, the sentence its page has about the balance to keep) for every account with a page of its own, each account
    once: AU has two pages for some ("Royale Chartered Accountants" and "Royale Savings Chartered Accountants")."""
    from saarthi.storage.db import Page

    root, rt = _KINDS[kind][0], getattr(reader, "rt", None)
    if rt is None:
        return []
    async with rt.db.session() as s:
        q = select(Page.url).where(Page.status == "ok", Page.chunk_count > 0, Page.url.like(f"{root}/%")).order_by(Page.url)
        urls = [u for (u,) in (await s.execute(q)).all() if u.count("/") == root.count("/") + 1]
    pages = await asyncio.gather(*(reader.chunks(u) for u in urls))
    seen: dict[frozenset[str], tuple[str, tuple[Any, Any] | None]] = {}
    for u, ch in zip(urls, pages, strict=True):
        name, line = _name(u), _balance_line(ch)
        key = frozenset(re.sub(r"\b(?:savings?|accounts?)\b", " ", name.lower()).split()) or frozenset([name])
        if ch and (key not in seen or (line and not seen[key][1])):
            seen[key] = (name, line)
    return list(seen.values())


async def answer(reader: Any, ask: tuple[str, bool], lang: Lang) -> Answer | None:
    kind, zero = ask
    root = _KINDS[kind][0]
    found = await stated(reader, kind)
    found.sort(key=lambda x: x[1] is None)
    total = len(found)
    if zero:
        found = [(n, ln) for n, ln in found if ln and _NONE.search(ln[0].text) and not re.search(r"₹|INR|Rs", ln[0].text)]
    if len(found) < 2:
        return None
    L, cites = lang.value, jr.Cites()
    silent = {"en": "Not stated on its page", "hi": "पेज पर नहीं बताया", "hinglish": "Page par nahi bataya"}[L]
    rows = [
        {
            "label": n,
            "cells": [{"text": ln[0].text.strip(" ·•*"), "cite": cites.add(ln[0], ln[1])} if ln else {"text": silent, "cite": None}],
            "highlight": False,
        }
        for n, ln in found
    ]
    word = {"savings": {"en": "savings", "hi": "बचत", "hinglish": "savings"}, "current": {"en": "current", "hi": "चालू", "hinglish": "current"}}[kind][L]
    if zero:
        text = {
            "en": f"**{len(found)}** of the {total} {word} accounts on AU's website say there is no minimum balance to keep. Some are for certain customers or have a condition, so check the account's page before you choose.",
            "hi": f"AU की वेबसाइट के {total} {word} खातों में से **{len(found)}** में न्यूनतम बैलेंस नहीं रखना पड़ता। कुछ खाते खास ग्राहकों के लिए हैं या उनमें शर्त है, इसलिए चुनने से पहले खाते का पेज देखें।",
            "hinglish": f"AU ki website ke {total} {word} accounts mein se **{len(found)}** mein minimum balance nahi rakhna padta. Kuch accounts khaas customers ke liye hain ya unmein shart hai, isliye chunne se pehle account ka page dekhein.",
        }[L]
    else:
        text = {
            "en": f"AU's website has **{total}** {word} accounts. The table shows what each page says about the balance to keep.",
            "hi": f"AU की वेबसाइट पर **{total}** {word} खाते हैं। तालिका में हर खाते के पेज पर लिखी बैलेंस की शर्त है।",
            "hinglish": f"AU ki website par **{total}** {word} accounts hain. Table mein har account ke page par likhi balance ki shart hai.",
        }[L]
    head = {"en": ("Account", "Balance to keep"), "hi": ("खाता", "कितना बैलेंस रखना है"), "hinglish": ("Account", "Kitna balance rakhna hai")}[L]
    title = {"en": f"AU {word} accounts", "hi": f"AU के {word} खाते", "hinglish": f"AU ke {word} accounts"}[L]
    card = Card(
        type="comparison",
        title=title,
        data={"columns": [head[1]], "rows": rows, "first_column": head[0], "source": {"title": title, "url": root, "effective": None}},
    )
    return Answer(status=AnswerStatus.ANSWERED, intent=Intent.INFORMATION, lang=lang, text=text, citations=cites.items, cards=[card], verified=True)
