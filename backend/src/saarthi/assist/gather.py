"""What is known before the model is asked.

Nothing here calls the model. A question about a rate, a deposit or an EMI in plain words is answered from AU's tables at
once (`exact`). For every other question `evidence` puts together the passages, the named products' facts, a table of
every product when one has to be chosen, and the points on which AU's documents disagree.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from saarthi.agent import catalog
from saarthi.agent import state as slots
from saarthi.agent.ledger import EvidenceLedger
from saarthi.assist import identity
from saarthi.assist.gate import named_in, own_names
from saarthi.assist.shelf import Shelf
from saarthi.domain import Answer, Chunk, Lang, RetrievedChunk, source_kind
from saarthi.factsheets import store
from saarthi.factsheets.governance import ANNUAL_FEE, FOREX, LABELS, WAIVER_FIRST, WAIVER_LATER, Ruling
from saarthi.factsheets.store import Sheet
from saarthi.ingest.facts import stale_dates
from saarthi.lang import correct_spelling, hinglish_to_english
from saarthi.rag import goal_fastpath as goals
from saarthi.rag import intent, loan_rates, named_pages, rate_overview, savings_overview, tool_fastpaths
from saarthi.rag.compare import facets
from saarthi.rag.tenure import special_row

_CHOOSE = re.compile(
    r"\b(?:best|which|compare|comparison|lowest|highest|cheapest|recommend\w*|suggest\w*|should i|better|most|least|minimum|maximum|suits?|suitable|good|options?|"
    r"kaun\w*|konsa|sabse|chahiye|achh?a)\b|सबसे|कौन|अच्छ|चाहिए|बेहतर",
    re.I,
)
_RECOMMEND = re.compile(
    r"\b(?:best|which|recommend\w*|suggest\w*|should i|suits?|suitable|good|kaun\w*|konsa|sabse|chahiye|achh?a)\b|सबसे|कौन|अच्छ|चाहिए|बेहतर", re.I
)
_LEANS = re.compile(
    r"\b(?:it|its|that|this|these|those|them|they|same|both|one|ones|instead|also|and|what about|how about|uska|uski|iska|iski|yeh|woh|aur)\b|इस|उस|और|वह|यह",
    re.I,
)
_ACROSS = re.compile(
    r"\b(?:forex|mark-?\s?up|annual fee|joining fee)\b.{0,30}\bcredit cards\b|\bcredit cards\b.{0,30}\b(?:forex|mark-?\s?up|annual fee|joining fee)", re.I
)
_FOR_WHOM = re.compile(
    r"\b(?:and|what about|how about|if|aur|for|ke liye|a|an|the|my|senior(?: citizens?)?|regular|mother|father|parents?)\b|और|के लिए|सीनियर|सिटीजन|वरिष्ठ|नागरिक",
    re.I,
)
_SMALL_WORDS = frozenset("के की का को में पर से है हैं हो होगा होगी होती होता और लिए मुझे मेरे मेरी मेरा एक तो भी मिलेगा मिलेगी मिलता बताइए बताओ".split())
_SCRIPTS = (("Bengali", "\u0980", "\u09ff"), ("Punjabi", "\u0a00", "\u0a7f"), ("Gujarati", "\u0a80", "\u0aff"), ("Odia", "\u0b00", "\u0b7f"),
            ("Tamil", "\u0b80", "\u0bff"), ("Telugu", "\u0c00", "\u0c7f"), ("Kannada", "\u0c80", "\u0cff"), ("Malayalam", "\u0d00", "\u0d7f"))  # fmt: skip
_ALWAYS = ("annual_fee", "joining_fee", "fee_waiver", "eligibility", "secured_by", "minimum_balance")
_POINTS = {
    "forex_markup": r"forex|mark-?\s?up|foreign|international|abroad|overseas|travel|trip",
    "lounge": r"lounge|airport|travel|trip",
    "rewards": r"reward|points?\b|cashback|shopping|groc|dining|spend",
    "milestone": r"reward|milestone|voucher",
    "fuel": r"fuel|petrol|diesel",
    "offers": r"offer|movie|dining|shopping",
    "insurance": r"insur|cover\b",
    "debit_card": r"debit",
    "free_transactions": r"free|atm|transaction",
    "benefits": r"benefit|feature",
}
_WHO = re.compile(r"\bage\b|eligib|income|salary|who can|umar|पात्र|उम्र|आय", re.I)
_LIMITS = re.compile(r"income|salary|₹|\bRs|fixed deposit|existing|non-resident|\bNR[IE]\b|member|student|women|senior|minor|years or (?:above|more)", re.I)
MAX_SENTENCES, MAX_CHARS = 12, 320


@dataclass
class Query:
    """The question as the search reads it."""

    question: str
    english: str  # in English, with the product a follow-up is about
    lang: Lang
    reply_in: str = ""  # a language other than English, Hindi or Hinglish
    follows: bool = False
    named: list[Sheet] = field(default_factory=list)


@dataclass
class Evidence:
    ledger: EvidenceLedger
    text: str
    chunks: list[RetrievedChunk]
    pages: list[dict[str, Any]]
    products: list[Sheet]
    rulings: list[Ruling]
    figures: dict[tuple[str, str], float]
    choosing: bool
    unknown: str = ""  # a product name of the customer's that no AU page has


async def read(question: str, lang: Lang, sess: dict[str, Any], shelf: Shelf, topic: dict[str, Any] | None) -> Query:
    """The English search text. A follow-up that names no product of its own is about the last one."""
    reply_in = next((name for name, a, b in _SCRIPTS if sum(a <= c <= b for c in question) >= 3), "")
    plain = question if lang == Lang.EN and not reply_in else hinglish_to_english(question)
    english = correct_spelling(plain).strip() or question
    if topic and topic.get("search"):
        english = str(topic["search"])
    sheets = [s for s in await shelf.all_sheets() if s.id != s.family]
    cards = [s for s in sheets if s.kind == "card"]
    named = store.mentioned(sheets, f"{english} {question}", limit=4)
    if not named and re.search(r"\bcards?\b|कार्ड", f"{english} {question}", re.I):
        named = [s for s in named_in(cards, f"{english} {question}") if max(map(len, own_names(s))) > 2][:4]
    q = Query(question, english, lang, reply_in, named=named)
    subject = str(sess.get("subject") or "")
    own = catalog.find(english)
    if sess.get("turns") and subject and not named and (not own or _LEANS.search(question)) and len(question.split()) <= 14:
        q.follows = True
        q.english = f"{subject}: {english}"
        if not own or all(p.name.lower() in subject.lower() for p in own):
            q.named = store.mentioned(sheets, subject, limit=4)
    elif named or own:
        sess["subject"] = ", ".join([s.name for s in named] or [own[0].name])[:160]
    return q


# ---------------------------------------------------------------------- answers that need no model
def _paid_monthly(s: slots.BankingSlots) -> bool:
    """An FD that pays its interest every month. An RD is paid *into* every month, which is no such thing."""
    return s.product == "fd" and s.payout_mode == "monthly"


def _plain(question: str, lang: Lang) -> bool:
    """`intent.plain_ask`, for Hindi and Hinglish in their English wording too, when no word was lost in it."""
    if intent.plain_ask(question):
        return True
    if lang == Lang.EN or re.search(r"\bnahi\w*\b|नहीं|मत", question, re.I):
        return False
    hindi = re.findall(r"[\u0900-\u0963\u0966-\u097F]+", question)
    known = all(w in _SMALL_WORDS or hinglish_to_english(w).strip() for w in hindi)
    return known and intent.plain_ask(hinglish_to_english(question))


async def exact(q: Query, sess: dict[str, Any], cfg: dict[str, Any], reader: Any, trusted_link: Any) -> tuple[Answer, str] | None:
    """The answer from AU's own tables, only when the question can mean nothing else: rate, amount and tenure words alone.
    Returns the answer and which table gave it."""
    question, english, lang = q.question, q.english, q.lang
    if q.reply_in:
        return None
    before = slots.load_slots(sess)
    now = slots.extract_slots_from_text(question, "" if q.follows else english)
    if sess.get("turns") and slots.is_slot_followup(question, before, now, None) and before.product in ("fd", "rd") and not _paid_monthly(before):
        both = slots.merge_slots(before, now)
        months = both.tenure_months or (both.tenure_days or 0) / (365 / 12)
        rest = _FOR_WHOM.sub(" ", question)  # "and for a senior citizen?", "18 months ke liye": one detail changed, nothing else asked
        if both.product in ("fd", "rd") and both.amount and months and intent.plain_ask(f"{rest} FD rate"):
            if ans := await rate_overview.calculate(reader, cfg, (both.product, both.amount, months), lang, both.customer_category):
                slots.save_slots(sess, both)
                sess["_slots_touched"] = True
                return ans, "same sum, one change"
    if sess.get("turns") and before.product in ("fd", "rd") and before.tenure_months and not before.amount and not _paid_monthly(before):
        who, months = slots.extract_category(question), now.tenure_months or before.tenure_months  # "FD rate for 1 year", then "and for seniors?"
        if (who or now.tenure_months) and not now.amount and intent.plain_ask(f"{_FOR_WHOM.sub(' ', question)} FD rate"):
            if ans := await rate_overview.at_tenure(reader, cfg, (before.product, months), lang, who or before.customer_category):
                slots.save_slots(sess, slots.merge_slots(before, now))
                sess["_slots_touched"] = True
                return ans, "same rate, one change"
    link = {"trusted_link": trusted_link}
    if sess.get("turns") and _paid_monthly(before) and before.amount:  # "and for 2 years?", "how will I get it?" after a monthly income
        how = tool_fastpaths.payout_mechanics_asked(question, before.payout_mode)
        again = (before.amount, before.tenure_months) if how else tool_fastpaths.monthly_income_followup(question, english, before.amount, before.payout_mode)
        who = slots.extract_category(question) or before.customer_category
        if again and (a := await tool_fastpaths.build_monthly_income(
            reader, cfg, again, question, english, lang, category=who, followup=not how, mechanics=how, **link
        )):  # fmt: skip
            slots.save_slots(sess, before.model_copy(update={"tenure_months": again[1], "customer_category": who}))
            sess["_slots_touched"] = True
            return a, "same monthly income"

    async def goal(ask: goals.GoalAsk) -> tuple[Answer, str] | None:
        who = slots.extract_category(question) or before.customer_category
        if (a := await goals.build_goal(reader, cfg, ask, lang, category=who)) is None:
            return None
        slots.save_slots(sess, slots.BankingSlots(product="fd", amount=ask.principal, customer_category=who))
        sess["_slots_touched"], sess["goal"] = True, {"principal": ask.principal, "target": ask.target}
        return a, "goal"

    last = sess.pop("goal", None)  # "and in 3 years instead?": the same goal, another tenure
    if sess.get("turns") and last and now.tenure_months and not now.amount and intent.plain_ask(f"{_FOR_WHOM.sub(' ', question)} FD rate"):
        if done := await goal(goals.GoalAsk(last["principal"], last["target"], now.tenure_months)):
            return done
    if not q.follows and (wanted := goals.goal_asked(question)) and (done := await goal(wanted)):
        return done
    if not q.follows and (monthly := goals.rd_goal_asked(question)):
        who = slots.extract_category(question)
        if a := await goals.build_rd_goal(reader, cfg, monthly, lang, category=who):
            slots.save_slots(sess, slots.BankingSlots(product="rd", tenure_months=monthly[1], customer_category=who))
            sess["_slots_touched"] = True
            return a, "monthly saving for a goal"
    if not q.follows and len(intent.amount_spans(question)) == 1:  # "keep ₹11 lakh in savings or in an FD?" is worked out whole
        if (pair := tool_fastpaths.savings_vs_fd_asked(question, english)) and (
            a := await tool_fastpaths.build_savings_vs_fd(reader, cfg, pair, question, english, lang, **link)
        ):
            slots.save_slots(sess, slots.BankingSlots(product="fd", amount=pair[0], tenure_months=pair[1], customer_category=slots.extract_category(question)))
            sess["_slots_touched"] = True
            return a, "savings or FD"
        if (both_ways := tool_fastpaths.fd_vs_rd_asked(question, english)) and (
            a := await tool_fastpaths.build_fd_vs_rd(reader, cfg, both_ways, question, english, lang, **link)
        ):
            return a, "FD or RD"
        if target := tool_fastpaths.income_target_asked(question, english):  # "₹20,000 a month: how much do I deposit?"
            who = slots.extract_category(question)
            if a := await tool_fastpaths.build_income_target(reader, cfg, target, question, english, lang, category=who, **link):
                slots.save_slots(sess, slots.BankingSlots(product="fd", payout_mode="monthly", customer_category=who))
                sess["_slots_touched"] = True
                return a, "income wanted"
    if q.follows or not _plain(question, lang):
        return None
    english = correct_spelling(hinglish_to_english(question)) if lang != Lang.EN else english
    who = slots.extract_category(question)

    def keep(**known: Any) -> None:
        slots.save_slots(sess, slots.BankingSlots(customer_category=who, **known))
        sess["_slots_touched"] = True

    if (claim := rate_overview.claimed_rate(question)) and (a := await rate_overview.correct_claim(reader, cfg, claim, lang, who)):
        return a, "claimed rate"
    if ask := tool_fastpaths.emi_asked(question, english):
        keep(product="emi", amount=ask[0], loan_rate_pct=ask[1], tenure_months=float(ask[2]))
        return await tool_fastpaths.build_emi(cfg, ask, question, lang, **link), "emi"
    loan = tool_fastpaths.emi_without_rate_asked(question, english)
    if loan and loan[2] != "loan" and (a := await tool_fastpaths.build_emi_from_index([], cfg, loan, question, lang, reader=reader, **link)):
        keep(product="emi", amount=loan[0], tenure_months=float(loan[1]), loan_type=loan[2])
        return a, "emi at AU's rate"
    if ask_table := tool_fastpaths.loan_table_asked(question, english):
        return await tool_fastpaths.build_loan_table(cfg, ask_table, question, lang, **link), "loan table"
    if (income := tool_fastpaths.monthly_income_asked(question, english)) and (
        a := await tool_fastpaths.build_monthly_income(reader, cfg, income, question, english, lang, category=who, **link)
    ):
        keep(product="fd", amount=income[0], tenure_months=income[1], payout_mode="monthly")
        return a, "monthly income"
    if loan_rates.overview_asked(question) and (a := await loan_rates.build_overview(reader, cfg, lang)):
        return a, "loan rates"
    if a := await rate_overview.fixed_tenure_variant(reader, cfg, question, english, lang, who):
        return a, "special deposit"
    if (balance := savings_overview.savings_calc_asked(question, english)) is not None and (
        a := await savings_overview.build_savings_overview(reader, cfg, question, lang, balance=balance, **link)
    ):
        return a, "savings interest"
    if savings_overview.savings_rate_asked(question, english) and (a := await savings_overview.build_savings_overview(reader, cfg, question, lang, **link)):
        return a, "savings rates"
    calc = rate_overview.calc_asked(question, english)
    if not calc and now.product in ("fd", "rd") and now.amount and now.tenure_months and not _paid_monthly(now):
        calc = (now.product, now.amount, now.tenure_months)  # "₹2 lakh FD for 18 months": the sum is meant
    if calc and (a := await rate_overview.calculate(reader, cfg, calc, lang, who)):
        keep(product=calc[0], amount=calc[1], tenure_months=calc[2])
        return a, "deposit sum"
    if (many := rate_overview.compare_asked(question, english)) and (a := await rate_overview.compare(reader, cfg, many, lang, who)):
        keep(product=many[0], amount=many[1])
        return a, "deposit sums"
    if (term := rate_overview.tenure_rate_asked(question, english)) and (a := await rate_overview.at_tenure(reader, cfg, term, lang, who)):
        keep(product=term[0], tenure_months=term[1])
        return a, "rate at tenure"
    if (product := rate_overview.product_asked(question, english)) and (a := await rate_overview.build(reader, cfg, product, lang, who, question=question)):
        return a, "rate table"
    return None


def note_amount(question: str, sess: dict[str, Any]) -> None:
    """ "I want to put ₹2 lakh in an FD" leaves out the time: what was said is kept, so "for 18 months" completes it."""
    now = slots.extract_slots_from_text(question)
    if now.product in ("fd", "rd") and now.amount and not now.tenure_months and len(intent.amount_spans(question)) == 1:
        slots.save_slots(sess, now)
        sess["_slots_touched"] = True


# ---------------------------------------------------------------------- evidence for the model
def _chosen_family(q: Query) -> str:
    """The product family a choice is to be made from, when we hold every member's facts."""
    text = f"{q.english} {q.question}"
    if q.named or not (_CHOOSE.search(text) or _ACROSS.search(text)):
        return ""
    if re.search(r"\bdebit\b", text, re.I):
        return "debit_card"
    if re.search(r"\bcredit cards?\b|\bcards?\b|कार्ड", text, re.I):
        return "credit_card"
    own = next((p for p in catalog.find(q.english) if p.area == "accounts"), None)
    return own.id if own else ""


def _wanted(text: str) -> list[str]:
    points = [a for a, pat in _POINTS.items() if a != "benefits" and re.search(pat, text, re.I)]
    asked = re.search(r"\bfees?\b|charge|waiv|फीस|शुल्क|eligib|\bage\b|income|balance", text, re.I)
    if not points and (_RECOMMEND.search(text) or not asked):
        points = ["rewards", "lounge", "benefits"]  # no need named: what each product gives is what sets it apart
    return [*_ALWAYS, *points]


async def _table(shelf: Shelf, ledger: EvidenceLedger, sheets: list[Sheet], text: str, figures: dict[tuple[str, str], float]) -> str:
    """Every product of a family on the points that matter, one line each: none can be missed."""
    wanted = _wanted(text)
    rulings = {(r.product.id, r.attribute): r for r in shelf.rulings({s.id for s in sheets})}
    lines = []
    for s in sorted(sheets, key=lambda s: (bool(s.only_for), figures.get((s.id, ANNUAL_FEE), 1) != 0, -len(s.facts))):
        # open to everyone and free first, and of those the ones AU says most about
        parts, seen = [], dict.fromkeys(wanted, 0)
        free = figures.get((s.id, ANNUAL_FEE)) == 0
        for attribute in (ANNUAL_FEE, WAIVER_FIRST, WAIVER_LATER, FOREX):
            r = rulings.get((s.id, attribute))
            if r and (attribute != FOREX or FOREX in wanted):
                parts.append(_ruled(r, ledger))
                seen["fee_waiver" if attribute in (WAIVER_FIRST, WAIVER_LATER) else attribute] = 9
        for f, sentence, chunk in await shelf.facts(s):
            if f.attribute == "eligibility" and not (_WHO.search(text) or _LIMITS.search(f.value)):
                continue  # "Resident Indian, 21 to 60" fits nearly everyone and settles no choice
            if f.attribute in seen and seen[f.attribute] < 2:
                seen[f.attribute] += 1
                parts.append(f"{f.attribute.replace('_', ' ')}: {f.value} [{ledger.add_source(sentence, chunk)}]")
        head = f"{s.name}{' (LIFETIME FREE)' if free else ''}{f' (ONLY FOR {s.only_for})' if s.only_for else ''}"
        if parts:
            lines.append(f"- {head} — " + "; ".join(parts))
    return "\n".join(lines)


def _ruled(r: Ruling, ledger: EvidenceLedger) -> str:
    """A settled figure, or every figure of an open disagreement."""
    label = LABELS[r.attribute]["en"]
    says = [(r.shown(s.value) if s.value or r.attribute == FOREX else "free", f"[{ledger.add_source(s.sentence, s.chunk)}]", s) for s in r.sources()]
    if r.unresolved:
        return f"{label}: DOCUMENTS DISAGREE, " + ", ".join(f"{v} in {s.series} {i}" for v, i, s in says)
    when = " (first year)" if r.attribute == WAIVER_FIRST else " (from the second year)" if r.attribute == WAIVER_LATER else ""
    return f"{label}{when}: {says[0][0]} {says[0][1]}"


def _in_order(sheets: list[Sheet], figures: dict[tuple[str, str], float], text: str) -> str:
    """The ranking a "lowest" needs, worked out here."""
    out = []
    for point, unit in ((ANNUAL_FEE, "₹{:g}"), (FOREX, "{:g}%")):
        if point not in _wanted(text):
            continue
        by: dict[float, list[str]] = {}
        for s in sheets:
            if (v := figures.get((s.id, point))) is not None:
                by.setdefault(v, []).append(s.name)
        if len(by) > 1:
            out.append(f"{LABELS[point]['en']}, lowest first: " + "; ".join(f"{unit.format(v)}: {', '.join(by[v])}" for v in sorted(by)))
    return "\n".join(out)


async def _fuel_caps(shelf: Shelf, sheets: list[Sheet], figures: dict[tuple[str, str], float], text: str) -> str:
    """For "best for fuel": who gives back most, of the products anyone can get."""
    if "fuel" not in _wanted(text):
        return ""
    caps: list[tuple[float, bool, str]] = []
    for s in sheets:
        said = " ".join(f.value for f, *_ in await shelf.facts(s) if f.attribute == "fuel")
        if not s.only_for and (m := re.search(r"(?:up ?to|maximum)\s*(?:₹|Rs\.?)\s*([\d,]+)", said, re.I)):
            caps.append((float(m[1].replace(",", "")), figures.get((s.id, ANNUAL_FEE)) == 0, s.name))
    caps.sort(key=lambda c: (-c[0], c[2]))
    groups = [(label, [c for c in caps if c[1] is free]) for label, free in (("lifetime free cards", True), ("cards with a fee", False))]
    return "\n".join(f"fuel surcharge waived, highest first, {label}: " + "; ".join(f"₹{c:g}: {n}" for c, _, n in cs) for label, cs in groups if cs)


async def evidence(q: Query, shelf: Shelf, retriever: Any, reader: Any, cfg: dict[str, Any], context_k: int) -> Evidence:
    ledger = EvidenceLedger()
    text = f"{q.english} {q.question}"
    family = _chosen_family(q)
    members = await shelf.family(family) if family else []
    if len(members) < 3:
        members = []
    products = members or q.named
    figures = await shelf.figures(products)
    parts: list[str] = []

    extra = [str(c["search"]) for c in cfg.get("companion_searches", []) if any(re.search(p, text, re.I) for p in c.get("patterns", []))]
    fc = facets(q.question) or facets(q.english) or ([q.english, *dict.fromkeys(extra)] if extra else [])
    queries = [q.english] if q.english.lower() == q.question.lower() else [q.english, q.question]
    pages: list[dict[str, Any]] = []
    k = 3 if members else context_k + (2 if fc else 0)
    chunks, own, exact_product = await asyncio.gather(
        retriever.search(queries, q.english, k=k, pages_out=pages, facets=fc),
        named_pages.own_passages(shelf.rt, reader, q.english, facets(q.question) or facets(q.english)),
        _of_that_product(q, retriever),
    )
    chunks = [*exact_product, *(c for c in chunks if c.chunk.id not in {x.chunk.id for x in exact_product})]
    if own and not members:  # a product they name is answered from its own page first
        top, had = max((c.score for c in chunks), default=0.0), {c.id for c in own}
        best = max([retriever.gate, *(c.rerank_score or -99 for c in chunks)])
        chunks = [*(RetrievedChunk(chunk=c, score=top, rerank_score=best) for c in own), *(c for c in chunks if c.chunk.id not in had)]
    unknown = await named_pages.unknown(shelf.rt, q.english, [c.chunk for c in chunks])

    rulings = shelf.rulings({s.id for s in products})
    if members:
        parts.append(f"EVERY AU PRODUCT OF THIS KIND ({len(members)}); nothing else is offered\n{await _table(shelf, ledger, members, text, figures)}")
        if order := "\n".join(x for x in (_in_order(members, figures, text), await _fuel_caps(shelf, members, figures, text)) if x):
            parts.append(f"IN ORDER\n{order}")
    for s in q.named:
        settled = [r for r in rulings if r.product.id == s.id and not r.unresolved]
        covered = {"fee_waiver" if r.attribute in (WAIVER_FIRST, WAIVER_LATER) else r.attribute for r in settled if r.outranked}
        live = await shelf.facts(s)
        stated = {f.attribute for f, *_ in live}
        lines = [f"- {f.attribute.replace('_', ' ')}: {f.value} [{ledger.add_source(x, c)}]" for f, x, c in live if f.attribute not in covered]
        for r in settled:
            if r.outranked or ("fee_waiver" if r.attribute in (WAIVER_FIRST, WAIVER_LATER) else r.attribute) not in stated:
                lines.append(f"- {_ruled(r, ledger)}")
        if lines:
            parts.append(f"{s.name.upper()}{f' (ONLY FOR {s.only_for})' if s.only_for else ''}\n" + "\n".join(lines))
    if open_ := [r for r in rulings if r.unresolved and not members]:
        parts.append("DOCUMENTS DISAGREE: give both figures\n" + "\n".join(f"- {r.product.name}, {_ruled(r, ledger)}" for r in open_))
    parts.append("FROM AU'S PAGES\n" + "\n".join(_passage(rc.chunk, ledger, text, products, shelf) for rc in chunks))
    choosing = bool(members) and bool(_RECOMMEND.search(text))
    return Evidence(ledger, "\n\n".join(parts), chunks, pages, products, rulings, figures, choosing, unknown)


async def _of_that_product(q: Query, retriever: Any) -> list[RetrievedChunk]:
    """Tax and repatriation of an NRE, NRO or FCNR product: the passages about that product, which AU's general deposit pages
    otherwise push down the list."""
    rule = identity.asked_rule(f"{q.english} {q.question}")
    if not rule:
        return []
    who, kind = rule
    found = await retriever.search([q.english], q.english, k=24)

    def states_it(c: Chunk) -> bool:
        place = f"{c.title} {c.section} {c.url}"
        return any(identity.is_about(s.text, place, w, kind) and identity.asked_rule(f"{s.text} {w}") for s in c.sentences for w in who)

    fit = [rc for rc in found if states_it(rc.chunk)]
    return sorted(fit, key=lambda rc: (source_kind(rc.chunk.url) == "pdf", -(rc.rerank_score or rc.score)))[:3]  # a form's small print comes last


def _passage(c: Chunk, ledger: EvidenceLedger, asked: str, products: list[Sheet], shelf: Shelf) -> str:
    """One passage, each sentence with its id. Offers past their date and special deposit rates nobody asked for are left out."""
    expired = {x["sentence_id"] for x in stale_dates(c, date.today())}
    kept = [s for s in c.sentences if s.id not in expired and not special_row(c, s.text, asked)][:MAX_SENTENCES]
    ids = [ledger.add_source(s, c) for s in kept]
    for sid in ids:  # prose spreads one fact over neighbouring sentences; a table row stands on its own
        ledger.neighbours[sid] = [ledger.sid_map[x]["text"] for x in ids if x != sid and " | " not in ledger.sid_map[x]["text"]]
    only = next((s.name for s in shelf.sheets if s.url == c.url and s.id != s.family), "")
    kind = {"blog": "blog", "pdf": "document"}.get(source_kind(c.url), "page")
    dated = f", updated {c.last_modified:%d %b %Y}" if c.last_modified else ""
    head = f"# {c.title} › {c.section} ({kind}{dated}{f', about {only} only' if only else ''})"
    return "\n".join([head, *(f"[{i}] {s.text[:MAX_CHARS]}" for i, s in zip(ids, kept, strict=True))])
