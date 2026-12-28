"""What to offer after an answer: at most one next step, never to a minor, never after "Not now", never pushed."""

from __future__ import annotations

import re
from typing import Any

from saarthi.conversion import journeys as jr
from saarthi.conversion import products as prod
from saarthi.conversion.cards import suggestion_for
from saarthi.domain import ActionButton, Answer, AnswerStatus, Intent
from saarthi.factsheets.store import Sheet
from saarthi.lang import content_terms
from saarthi.rag.router import RouteDecision, lives_abroad

_APPLY = re.compile(r"\bappl(?:y|ying|ication)\b|\bopen(?:ing)?\b|apply kar|आवेदन", re.I)


def journeys_on(cfg: dict[str, Any]) -> bool:
    return bool(cfg.get("features", {}).get("journeys", True))


def prompts(cfg: dict[str, Any], about: str | list[str] | None, lang: str) -> list[str]:
    """Ready questions for the page or the subject, in the reply's language: the first text a rule fits wins."""
    rules = cfg.get("page_prompts", [])
    texts = [t for t in ([about] if isinstance(about, str) else about or []) if t]
    rule = next((p for t in texts for p in rules[:-1] if re.search(p["pattern"], t, re.I)), rules[-1] if rules else {})
    return rule.get(f"prompts_{lang}") or rule.get("prompts", [])


def repeats(a: str, b: str) -> bool:
    ta, tb = content_terms(a), content_terms(b)
    return bool(ta) and len(ta & tb) / len(ta) >= 0.6


def next_step(
    ans: Answer, question: str, decision: RouteDecision, cfg: dict[str, Any], sess: dict[str, Any], suggested: Sheet | None, *, quiet: bool = False
) -> None:
    """The start button of the product they asked about and its page, or the page of the one the answer suggested, or a
    guided journey."""
    if ans.intent != Intent.INFORMATION or ans.status not in (AnswerStatus.ANSWERED, AnswerStatus.NOT_FOUND, AnswerStatus.SEARCH_ONLY):
        return
    channels = [a for a in ans.actions if a.kind == "channel"]
    picked = [a for a in ans.actions if a.kind != "channel"]
    if sess.get("minor") or not cfg.get("features", {}).get("conversion_buttons", True):
        ans.actions, ans.journeys, ans.suggestion = channels, [], None
        return
    lang = ans.lang.value
    question = prod.leave_out_refused(cfg, question)
    not_found = ans.status == AnswerStatus.NOT_FOUND
    nud = cfg.get("nudges", {})
    suppressed = set(sess.get("not_now", []))
    declined = len(suppressed) >= int(nud.get("max_not_now", 2))
    shown: dict[str, int] = sess.setdefault("start_shown", {})
    products = cfg.get("products") or {}

    if suggested:
        pid, _ = prod.detect_product(cfg, suggested.name, "", [suggested.url])
        page = ActionButton(
            id=f"page:{suggested.id}",
            label=suggested.name,
            url=prod.with_tracking(suggested.url, cfg, pid, "agent"),
            kind="primary",
            role="learn",
            product=pid or "",
        )
        steps = [page] if page.id not in suppressed and not declined and not quiet else []
        start = prod.button(cfg, (products.get(pid or "") or {}).get("start") or "", lang, kind="primary", product=pid)
        if steps and start and _APPLY.search(question) and start.id not in suppressed:
            steps = [start, page.model_copy(update={"kind": "secondary"})]
            shown[start.id] = shown.get(start.id, 0) + 1
        ans.actions, ans.suggestion, ans.journeys = [*steps, *channels], None, []
        return

    urls = [c.url for c in ans.citations] or [r["url"] for r in ans.search_results] or [p.url for p in ans.pages]
    # nothing was found: the closest pages are about something else, so they do not decide what to offer
    pid, _ = prod.detect_product(cfg, question, ans.search_query or "", [] if not_found else urls)
    if pid in ("fd", "rd", "savings") and lives_abroad(question):
        pid = "nri"  # the forms of these are for people living in India
    named = bool(pid) and prod.detect_product(cfg, question)[0] == pid
    start_id = (products.get(pid or "") or {}).get("start")
    allow_start = (
        not quiet and (not not_found or named) and not ans.conflicts and not declined and shown.get(start_id or "", 0) < int(nud.get("max_start_repeats", 3))
    )
    ans.actions = [
        *prod.next_steps(
            cfg, pid, lang, suppressed=suppressed, allow_start=allow_start, picked=picked, limit=int(nud.get("max_buttons", 2)), learn_first=not_found
        ),
        *channels,
    ]
    for a in ans.actions:
        if a.role == "start":
            shown[a.id] = shown.get(a.id, 0) + 1
    seen: list[str] = sess.setdefault("suggested", [])
    offered = any(a.kind != "channel" for a in ans.actions)  # one offer at a time
    if cfg.get("features", {}).get("suggestions", True) and ans.status == AnswerStatus.ANSWERED and not (offered or declined or quiet or ans.conflicts):
        ans.suggestion = suggestion_for(pid or "", question, {a.id for a in ans.actions} | suppressed | set(seen), cfg, lang)
        if ans.suggestion and ans.suggestion.action:
            seen.append(ans.suggestion.action.id)  # each idea once in a chat
    if journeys_on(cfg) and not (offered or ans.suggestion or declined or quiet) and jr.journeys(cfg):
        jid = decision.journey or (products.get(pid or "") or {}).get("journey")
        offer = prod.journey_offer(cfg, jid, lang) if jid else {"id": "goals", "title": prod.GOALS_TITLE.get(lang, prod.GOALS_TITLE["en"])}
        if offer and f"journey:{offer['id']}" not in suppressed | set(seen):
            ans.journeys = [offer]
            seen.append(f"journey:{offer['id']}")
