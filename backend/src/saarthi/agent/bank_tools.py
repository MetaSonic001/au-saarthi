"""Tools for every AU product, not only deposits: what AU offers, a product's facts, loan rates, and planning.

Each figure these return is either read from an AU page (with its sentence as the source) or computed from such figures
and the customer's own. Planning tools take the loan type and fetch AU's published rate themselves, so the model never
supplies a rate and one call is enough.
"""

from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from saarthi.agent import accounts, catalog
from saarthi.calculators import planning as pl
from saarthi.calculators.schemas import CalcResult
from saarthi.domain import Card, Chunk, Sentence, source_kind
from saarthi.factsheets import store
from saarthi.factsheets.store import Sheet
from saarthi.rag import loan_rates, named_pages
from saarthi.rag.intent import INCOME_AS_LOAN, amount_spans, is_income
from saarthi.rag.named_pages import CATEGORY, stems
from saarthi.rag.verify import calc_result_numbers, number_values

if TYPE_CHECKING:
    from saarthi.agent.ledger import ToolEvidence
    from saarthi.agent.tools import ToolContext

LoanType = Literal["home", "personal", "car", "two_wheeler", "gold", "business", "education", "lap"]
Topic = Literal["overview", "eligibility", "documents", "charges", "features", "limits", "how_to_apply"]
PRODUCT_OF = {"home": "home_loan", "personal": "personal_loan", "car": "car_loan", "two_wheeler": "two_wheeler_loan", "gold": "gold_loan",
               "business": "business_loan", "education": "education_loan", "lap": "lap"}  # fmt: skip


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ListProductsInput(_In):
    kind: str = Field(
        ...,
        min_length=2,
        max_length=60,
        description="What to list: a product family ('credit card', 'savings account', 'home loan') or an area ('loans', 'investments', 'nri').",
    )
    need: str = Field(
        default="", max_length=120, description="English words for what matters to the customer, e.g. 'international travel lounge', 'grocery fuel cashback'."
    )


class ProductFactsInput(_In):
    product: str = Field(..., min_length=2, max_length=80, description="Product name in English, e.g. 'home loan', 'AU LIT credit card'.")
    topic: Topic = Field(default="overview", description="Which facts to read from the product's own AU pages.")


class LoanRateInput(_In):
    loan_type: LoanType = Field(..., description="Loan type.")


class _LoanPlan(_In):
    loan_type: LoanType = Field(..., description="Loan type; 'personal' when they named none. AU's published rate for it is used automatically.")
    years: float | None = Field(default=None, gt=0, le=30, description="Tenure in years, only if the customer said it.")
    rate_pct: float | None = Field(default=None, ge=0, le=40, description="Only if the customer named a rate; otherwise leave out.")


class PlanLoanBudgetInput(_LoanPlan):
    monthly_income: float | None = Field(default=None, gt=0, le=1e9, description="Monthly take-home income in INR. Never business turnover.")
    monthly_emi: float | None = Field(default=None, gt=0, le=1e9, description="What they say they can pay a month, when they give that instead of an income.")
    existing_emis: float = Field(default=0, ge=0, le=1e9, description="Present EMIs per month in INR, if stated.")
    own_savings: float = Field(default=0, ge=0, le=1e11, description="Own money for the purchase in INR, if stated.")
    age: int | None = Field(default=None, ge=18, le=100, description="Age, if stated.")
    wanted_loan: float | None = Field(default=None, gt=0, le=1e11, description="The loan amount they asked for, if stated: shows the gap and ways to close it.")


class PlanPurchaseInput(_LoanPlan):
    price: float = Field(..., gt=0, le=1e11, description="Price of the house / vehicle in INR.")
    own_funds: float | None = Field(default=None, ge=0, le=1e11, description="Own money in INR, only if stated.")
    monthly_income: float | None = Field(default=None, gt=0, le=1e9, description="Monthly income, if stated.")
    existing_emis: float = Field(default=0, ge=0, le=1e9, description="Present EMIs per month, if stated.")
    age: int | None = Field(default=None, ge=18, le=100, description="Age, if stated.")


class LoanEmiOptionsInput(_LoanPlan):
    amount: float = Field(..., ge=10_000, le=1e9, description="Amount the customer wants to borrow in INR. Never their turnover, income or price.")


class GoldLoanInput(_In):
    grams: float | None = Field(default=None, gt=0, le=100_000, description="Net gold weight in grams, when they say how much gold they have.")
    wanted_loan: float | None = Field(default=None, gt=0, le=1e9, description="Loan in rupees, when they ask how much gold a loan needs.")
    price_per_gram: float | None = Field(default=None, gt=0, le=1_000_000, description="Gold price per gram, only if the customer gave it.")


class StudyLoanInput(_In):
    total_cost: float = Field(..., gt=0, le=1e10, description="Full cost of the course in INR.")
    own_funds: float = Field(default=0, ge=0, le=1e10, description="Own money or scholarship in INR, if stated.")
    course_years: float = Field(default=2, gt=0, le=8)
    repay_years: float = Field(default=7, gt=0, le=15)
    rate_pct: float | None = Field(default=None, ge=0, le=40, description="Only if the customer named a rate.")


class SipInput(_In):
    monthly: float = Field(..., gt=0, le=1e9, description="Monthly investment in INR.")
    years: float = Field(..., gt=0, le=50)
    assumed_return_pct: float = Field(..., gt=0, le=30, description="Yearly return the CUSTOMER named. Never choose one yourself: ask.")


INPUTS: dict[str, tuple[type[BaseModel], str]] = {
    "list_products": (
        ListProductsInput,
        "Every AU product of one kind (all credit cards, savings accounts, home loans, insurance types, NRI products) side by side: fees, benefits, limits, who it is for. The closest to the need come first. Always use it before recommending or comparing products.",
    ),
    "compare_accounts": (accounts.CompareAccountsInput, accounts.DESCRIPTION),
    "product_facts": (ProductFactsInput, "Read a product's own AU pages for its eligibility, documents, charges, features, limits or how to apply."),
    "loan_rate": (LoanRateInput, "AU's published lowest, highest and average rate for a loan type."),
    "plan_loan_budget": (
        PlanLoanBudgetInput,
        "From an income: the EMI someone can carry and how much they can plan to borrow (for a home, also the price). Or from the EMI they can pay: the loan it supports.",
    ),
    "plan_purchase": (PlanPurchaseInput, "For a known price (house, car, bike): loan needed, EMI and the income that carries it."),
    "loan_emi_options": (LoanEmiOptionsInput, "EMI for a loan amount at AU's published rate, with other tenures and rates."),
    "gold_loan_value": (
        GoldLoanInput,
        "Gold loan both ways, using AU's published loan-to-value: the loan for a weight of gold (grams), or the grams needed for a loan (wanted_loan).",
    ),
    "study_loan_plan": (StudyLoanInput, "Education: loan needed after own funds, and the EMI after the course."),
    "sip_projection": (SipInput, "Growth of a monthly investment at a yearly return the customer named."),
}


def schemas() -> dict[str, dict[str, Any]]:
    return {
        name: {"type": "function", "function": {"name": name, "description": desc, "parameters": model.model_json_schema()}}
        for name, (model, desc) in INPUTS.items()
    }


# ---------------------------------------------------------------------------------------------------- reading pages
_TOPIC_WORDS: dict[str, re.Pattern[str]] = {
    "overview": re.compile(r"\b(offer|benefit|feature|up ?to|free|account|loan|card|interest)\b", re.I),
    "eligibility": re.compile(r"eligib|years of age|minimum \d+ years|\bage\b|indian resident|salaried|self[- ]employed|income|who can|resident", re.I),
    "documents": re.compile(r"document|proof|\bpan\b|aadhaar|passport|salary slip|statement|\bitr\b|form 16|photograph|kyc", re.I),
    "charges": re.compile(r"charge|fee|₹|\brs\.?|%|penal|foreclos|pre-?pay|gst", re.I),
    "features": re.compile(r"benefit|feature|reward|cashback|lounge|free|discount|insurance|complimentary|offer|waiv", re.I),
    "limits": re.compile(r"maximum|minimum|up ?to|limit|per day|tenure|duration|amount|\bltv\b", re.I),
    "how_to_apply": re.compile(r"apply|visit|download|click|steps?|online|branch|upload|video kyc|complete", re.I),
}


def rank_sentences(pairs: list[tuple[Sentence, Chunk]], words: set[str], pattern: re.Pattern[str] | None = None) -> list[tuple[float, Sentence, Chunk]]:
    """Sentences by how many of the wanted words they carry, in page order among equals. Bare headings score low."""
    out = []
    for i, (s, c) in enumerate(pairs):
        body = stems(s.text)
        score = 2.0 * len(words & body) + 0.7 * len(words & stems(c.section or ""))
        if pattern is not None:
            score += 2.0 * bool(pattern.search(s.text)) + 0.8 * bool(pattern.search(c.section or ""))
        score += 0.4 * bool(re.search(r"\d", s.text))
        if len(s.text.split()) < 4:
            score -= 1.5
        out.append((score - i / 10_000, s, c))
    return sorted(out, key=lambda x: -x[0])


def current_sentences(chunks: list[Chunk]) -> list[tuple[Sentence, Chunk]]:
    """Every sentence, without offers whose published end date has passed."""
    from saarthi.ingest.facts import stale_dates

    out: list[tuple[Sentence, Chunk]] = []
    for c in chunks:
        expired = {x["sentence_id"] for x in stale_dates(c, date.today())}
        out += [(s, c) for s in c.sentences if s.id not in expired]
    return out


def _hits(ctx: ToolContext, picked: list[tuple[Sentence, Chunk]]) -> tuple[list[dict[str, Any]], list[str]]:
    hits, sids, seen = [], [], set()
    for s, c in picked:
        if (key := s.text.strip().lower()) in seen:
            continue
        seen.add(key)
        sid = ctx.ledger.add_source(s, c)
        sids.append(sid)
        hits.append({"id": sid, "page": c.title, "section": c.section, "text": s.text[:360]})
    return hits, sids


async def _pages_under(ctx: ToolContext, prefixes: list[str], limit: int = 30) -> list[tuple[str, str]]:
    """(url, title) of indexed pages at or below these paths."""
    rt = getattr(ctx.reader, "rt", None)
    if rt is None or not prefixes:
        return []
    from saarthi.storage.db import Page as PageRow

    out: dict[str, str] = {}
    async with rt.db.session() as s:
        for p in prefixes:
            q = select(PageRow.url, PageRow.title).where(PageRow.status == "ok", PageRow.url.like(f"{p}%")).order_by(PageRow.url).limit(limit)
            for url, title in (await s.execute(q)).all():
                if url == p or url[len(p) : len(p) + 1] == "/":
                    out.setdefault(url, title or "")
    return list(out.items())[:limit]


def _resolve(text: str) -> catalog.Product | None:
    named = catalog.find(text)
    return catalog.get(text.strip().lower().replace(" ", "_").replace("-", "_")) or (named[0] if named else None)


_ALWAYS = frozenset({"joining_fee", "annual_fee", "fee_waiver", "minimum_balance", "eligibility", "amount", "purpose", "secured_by"})
_ROWS, _FACTS = 10, 11


def _zero(text: str) -> str:
    """ "No minimum balance" and "zero balance" are the same wish."""
    return re.sub(r"\b(?:no|nil|without)\b", "zero", text, flags=re.I)


_ANYONE = stems("customers customer with an AU account of the for members")


def _fit(sheet: Sheet, words: set[str]) -> float:
    """How closely a product answers a need: what it suits counts most, then what its facts are about."""
    if not words:
        return 0.0
    facts = _zero(" ".join(f"{f.attribute.replace('_', ' ')} {f.value}" for f in sheet.facts))
    return 3.0 * len(words & stems(" ".join(sheet.suits).replace("_", " "))) + len(words & stems(facts))


async def _list_products(a: ListProductsInput, ctx: ToolContext) -> ToolEvidence:
    """Products of a kind from their fact sheets (factsheets/store.py), so that every one is considered."""
    args = a.model_dump()
    kind = a.kind.strip().lower().replace(" ", "_")
    sheets = await store.all_sheets(getattr(ctx.reader, "rt", None))
    tree = {p.id: p for p in catalog.products()}
    p = _resolve(a.kind)
    # the digital, basic, kids and women's accounts are savings accounts too, each a family of its own on the map
    pool = [s for s in sheets if p and (s.family == p.id or s.family.endswith(f"_{p.id}"))]
    if len(pool) < 2:  # an area ("loans"), or a product with one sheet: its neighbours are the choice
        area = kind if any(kind in (x.area, x.department) for x in tree.values()) else (p.department if p else "")
        near = {x.id for x in tree.values() if area in (x.area, x.department)}
        pool = [s for s in sheets if s.family in near and s.id == s.family] or pool
    if not pool:
        return ctx.ledger.add_tool("list_products", args, f"No product list for '{a.kind}'. Use search_au.", data={"items": []})
    if len(pool) > 2:
        pool = [s for s in pool if s.id != s.family or s.id != (p.id if p else "")]  # the family's own page is not one of the choices
    words = stems(_zero(a.need))
    # one for a closed group comes after those anyone can take, unless the need names that group
    ranked = sorted(pool, key=lambda s: (bool(s.only_for) and not words & (stems(s.only_for) - _ANYONE), -_fit(s, words)))
    items, sids = [], []
    for sheet, facts in zip(ranked[:_ROWS], await asyncio.gather(*(store.live_facts(ctx.reader, s) for s in ranked[:_ROWS])), strict=True):
        order = sorted(facts, key=lambda x: (not words & stems(_zero(f"{x[0].attribute.replace('_', ' ')} {x[0].value}")), x[0].attribute not in _ALWAYS))
        # One fact of every kind before a second of any: products are compared on the same points, and "no markup outside India" is
        # not left out because the need said "international".
        seen: dict[str, int] = {}
        turns = []
        for x in order:
            seen[x[0].attribute] = seen.get(x[0].attribute, 0) + 1
            turns.append((seen[x[0].attribute], x))
        order = [x for _, x in sorted(turns, key=lambda t: t[0])]
        shown = []
        for f, sentence, chunk in order[:_FACTS]:
            sid = ctx.ledger.add_source(sentence, chunk)
            sids.append(sid)
            shown.append(f"{f.attribute}: {f.value} [{sid}]")
        row: dict[str, Any] = {"product": sheet.id, "name": sheet.name, "suits": list(sheet.suits), "facts": shown}
        if sheet.only_for:
            row["only_for"] = sheet.only_for
        items.append(row)
    data: dict[str, Any] = {
        "items": items,
        "note": "Not in order of merit: compare the same points yourself. These are the main facts only. Before saying AU does not state something, look it up with product_facts.",
    }
    if left := ranked[_ROWS:]:
        # name and yearly fee, so that a free one further down the list is not missed for a dearer one shown in full
        rest = []
        for sheet, facts in zip(left, await asyncio.gather(*(store.live_facts(ctx.reader, s) for s in left)), strict=True):
            fee = next((x for x in facts if x[0].attribute == "annual_fee"), None)
            if fee:
                sids.append(sid := ctx.ledger.add_source(fee[1], fee[2]))
            rest.append(f"{sheet.name}: yearly fee {fee[0].value} [{sid}]" if fee else sheet.name)
        data["also_offered"] = rest
    return ctx.ledger.add_tool(
        "list_products", args, f"{len(pool)} AU products of this kind" + (", those about the need first." if words else "."), data=data, source_ids=sids
    )


async def _chunks(ctx: ToolContext, url: str) -> list[Chunk]:
    try:
        return await ctx.reader.chunks(url)
    except Exception:
        return []


async def _product_facts(a: ProductFactsInput, ctx: ToolContext) -> ToolEvidence:
    args = a.model_dump()
    p = _resolve(a.product)
    pattern = _TOPIC_WORDS[a.topic]
    words = stems(a.product) if p is None else stems(a.product) - stems(p.name)
    query = f"{a.product} {a.topic.replace('_', ' ')}"
    found = [rc.chunk for rc in await ctx.retriever.search([query], query, k=6)]
    if p is not None:
        own = [c for c in found if (q := catalog.for_url(c.url)) is not None and q.id == p.id]
        found = own or found
        if p.page:
            found = [*await _chunks(ctx, p.page), *found]
    variant = words - CATEGORY
    pages = await named_pages.find(getattr(ctx.reader, "rt", None), variant)
    if pages:  # the variant's own pages answer for it; the category page describes its neighbours too
        found = [c for u in pages for c in await _chunks(ctx, u)] + [c for c in found if variant & stems(f"{c.title} {c.section} {c.text[:200]}")]
    found = [c for c in dict((c.id, c) for c in found).values() if source_kind(c.url) != "blog"] or found
    ranked = [x for x in rank_sentences(current_sentences(found), words, pattern) if x[0] >= 1.5][:16]
    # the product's own fact sheet first: "how much" is a limit to one reader and a share of the deposit to AU
    rt = getattr(ctx.reader, "rt", None)
    sheets = await store.all_sheets(rt) if rt is not None and p is not None and p.page and not pages else []
    sheet = next((s for s in sheets if p is not None and s.url == p.page), None)
    known = [(s, c) for _, s, c in (await store.live_facts(ctx.reader, sheet))[:10]] if sheet else []
    if not ranked and not known:
        name = p.name if p else a.product
        return ctx.ledger.add_tool("product_facts", args, f"AU's indexed pages give no {a.topic.replace('_', ' ')} for {name}.", data={"facts": []})
    hits, sids = _hits(ctx, list({s.id: (s, c) for s, c in [*known, *((s, c) for _, s, c in ranked)]}.values()))
    data: dict[str, Any] = {"facts": hits}
    if p is not None:
        data["product"] = p.name
        if not p.page:
            data["note"] = "AU has no product page for this on its website; say so and give what these documents state."
    return ctx.ledger.add_tool("product_facts", args, f"{len(hits)} sentences from AU's pages.", data=data, source_ids=sids)


# ---------------------------------------------------------------------------------------------------- loan rates
async def _roi(ctx: ToolContext, loan_type: str) -> tuple[loan_rates.RoiRow, str, str] | None:
    period, rows = await loan_rates.table(ctx.reader, ctx.cfg)
    row = loan_rates.row_for(rows, loan_type, ctx.cfg)
    return (row, period, ctx.ledger.add_source(row.sentence, row.chunk, effective=period or None)) if row else None


async def _loan_rate(a: LoanRateInput, ctx: ToolContext) -> ToolEvidence:
    got = await _roi(ctx, a.loan_type)
    if got is None:
        return ctx.ledger.add_tool(
            "loan_rate",
            a.model_dump(),
            f'AU\'s table of rates charged last quarter has no row for {a.loan_type} loans. If its schedule of charges in the EVIDENCE has a rate ("up to ..."), give that one.',
            data={"published": False},
        )
    row, period, sid = got
    data = {
        "published": True,
        "loan": row.label,
        "lowest_pct": row.low,
        "highest_pct": row.high,
        "average_pct": row.average,
        "charged_during": period,
        "source_id": sid,
    }
    text = f"{row.label}: {row.low:.2f}% to {row.high:.2f}% p.a., average {row.average:.2f}%, charged {period} [{sid}]."
    return ctx.ledger.add_tool("loan_rate", a.model_dump(), text, data=data, verified_numbers={row.low, row.high, row.average}, source_ids=[sid])


async def _published_max(ctx: ToolContext, loan_type: str) -> tuple[float, str] | None:
    """The largest amount the product's own page states ("You may apply for an amount up to ₹15,00,000")."""
    p = catalog.get(PRODUCT_OF[loan_type])
    if p is None or not p.page:
        return None
    for s, c in current_sentences(await _chunks(ctx, p.page)):
        if re.search(r"\bamount\b[^.%]{0,40}\bup ?to\b|\bmaximum\b[^.%]{0,20}\bloan amount\b", s.text, re.I) and not re.search(r"fee|charge|emi", s.text, re.I):
            _, inr, _ = number_values(s.text)
            if big := [x for x in inr if x >= 50_000]:
                return max(big), ctx.ledger.add_source(s, c)
    return None


def _known_numbers(ctx: ToolContext) -> set[float]:
    pct, inr, plain = number_values(ctx.customer_text or ctx.question)
    said = pct | inr | plain | {float(v) for v in ctx.customer.values() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    said |= {x * 1000 for x in plain if x < 1000} | {round(x / 12, 2) for x in inr | plain}  # "80k", yearly income / 12
    mine = ctx.customer
    if mine.get("co_income"):  # two earners: their incomes together are the customer's own figures too
        said |= {float(mine["co_income"]) + float(mine.get("monthly_income") or 0)}
    said |= {float(v) for p in ctx.plan for v in p.get("inputs", {}).values() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    # "a ₹9 lakh car", then "with ₹2 lakh down": the ₹7 lakh to borrow is theirs too, in one message or in two
    amounts = {v for line in (ctx.customer_text or ctx.question).split("\n") for *_, v in amount_spans(line)}
    return said | amounts | {r for a in amounts for b in amounts if a > b for r in (a - b, a + b)}


_TIME_NAMED = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*(?:years?|yrs?|months?|saal|sal|mahin\w*|साल|वर्ष|महीन\w*)", re.I)


def customer_figures(ctx: ToolContext) -> set[float]:
    """Figures an answer may repeat without a source: what the customer said about their own money, the same a quarter or
    a year ("₹60,000 a month" is ₹1,80,000 a quarter), and what share of their income a worked-out EMI is."""
    said = {v for v in _known_numbers(ctx) if v >= 1000 or v in (ctx.customer.get("age"),)} | {18.0}  # the age of majority is law, not a claim about AU
    said |= {float(m) for m in _TIME_NAMED.findall(ctx.customer_text or ctx.question)}  # "25 years", then "make it 20": both are theirs
    monthly = {float(v) for k in ("monthly_income", "co_income", "existing_emis", "emi_budget") if (v := ctx.customer.get(k))}
    _, inr, plain = number_values(ctx.question)
    if re.search(r"month|mahin|महीन", ctx.question, re.I):
        monthly |= {v for v in inr | plain if v >= 500}
    said |= {v * k for v in monthly for k in (3, 12)}
    # ages and years added or taken away ("52 now, 72 when a 20-year loan ends"; "14 years until he is 18")
    small = {v for v in plain if 1 <= v <= 100 and v == int(v)} | {float(ctx.customer.get("age") or 0)}
    small |= {float(y) for ev in ctx.ledger.tools.values() if ev.calc_result is not None and (y := ev.calc_result.summary.get("years"))}
    said |= {r for a in small for b in small for r in (a + b, a - b) if a != b and 10 < r <= 100 and a >= 1 and b >= 1}
    # what a monthly amount adds up to over the years they named (5,000 a month for 10 years is ₹6 lakh paid in)
    said |= {v * 12 * y for v in monthly for y in plain if 1 <= y <= 50 and y == int(y)}
    income = float(ctx.customer.get("monthly_income") or 0) + float(ctx.customer.get("co_income") or 0)
    if income:
        for ev in ctx.ledger.tools.values():
            emi = ev.calc_result.summary.get("emi") if ev.calc_result is not None and not ev.error else None
            if isinstance(emi, (int, float)) and 0 < emi < income:
                share = emi / income * 100
                said |= {float(round(share)), round(share, 1), round(share, 2)}
    return said


def same_tenure(calls: list[dict[str, Any]]) -> None:
    """Loans compared side by side get one tenure: a one-year gold loan beside a five-year personal loan makes the
    gold loan's interest look small only because it is shorter."""
    if len(calls) < 2 or len({c.get("loan_type") for c in calls}) < 2 or len({c.get("amount") for c in calls}) != 1:
        return
    given = {c["years"] for c in calls if c.get("years")}
    if len(given) == 1 and all(c.get("years") for c in calls):
        return
    years = min([*given, *(pl.MAX_YEARS.get(str(c.get("loan_type")), 30) for c in calls), 3])
    for c in calls:
        c["years"] = years


def _not_said(ctx: ToolContext, values: dict[str, float | int | None]) -> str | None:
    """The first input the customer never gave: planning tools run on their figures, not on invented ones."""
    known = _known_numbers(ctx)
    for k, v in values.items():
        if v and not any(abs(float(v) - x) <= (max(1.0, abs(x) * 0.0005) if abs(x) >= 1000 else 0.01) for x in known):
            return k
    return None


async def _plan(name: str, a: Any, ctx: ToolContext) -> ToolEvidence:
    args = a.model_dump(exclude_none=True)
    skip = ("loan_type", "years", "course_years", "repay_years", "rate_pct")
    needed = {k for k, f in type(a).model_fields.items() if f.is_required()}
    offered = {k for k, v in args.items() if v and k not in skip and k not in needed}
    guessed = {k for k in offered if _not_said(ctx, {k: args[k]})}
    if guessed and guessed != offered:  # a guess beside what they did say is left out, and the rest worked out
        a = a.model_copy(update={k: type(a).model_fields[k].default for k in guessed})
        args = a.model_dump(exclude_none=True)
    if missing := _not_said(ctx, {k: v for k, v in args.items() if k not in skip}):
        return ctx.ledger.add_tool(
            name,
            args,
            f"'{missing}' was not given by the customer. "
            + ("If they said what they earn or can pay a month, use plan_loan_budget with that; otherwise ask" if missing == "amount" else "Ask")
            + " for it instead of assuming.",
            data={"error_code": "input_not_given", "field": missing},
            error="input_not_given",
        )
    if is_income(ctx.customer_text or ctx.question, float(args.get("amount") or args.get("wanted_loan") or 0)):
        return ctx.ledger.add_tool(name, args, INCOME_AS_LOAN, data={"error_code": "income_as_loan"}, error="income_as_loan")
    sids: list[str] = []
    rate, others, note = args.get("rate_pct"), [], ""
    if rate is not None and not any(abs(rate - x) < 0.005 for x in number_values(ctx.customer_text or ctx.question)[0]):
        rate = None  # not the customer's rate: use AU's published one
    if name in ("plan_loan_budget", "plan_purchase", "loan_emi_options") and rate is None:
        if (got := await _roi(ctx, a.loan_type)) is None:
            return ctx.ledger.add_tool(name, args, f"AU publishes no rate for {a.loan_type} loans, so an EMI cannot be worked out. Ask the customer for the rate they were quoted, and answer the rest.",
                                       data={"error_code": "rate_not_published"}, error="rate_not_published")  # fmt: skip
        row, period, sid = got
        published = (row.average, row.low, row.high)
        rate = next((x for x in published if args.get("rate_pct") is not None and abs(x - args["rate_pct"]) < 0.005), row.average)
        others = sorted({x for x in published if x != rate})
        which = "average" if rate == row.average else "lowest rate" if rate == row.low else "highest rate"
        note = f"Uses {rate:.2f}% p.a., AU's {which} for this loan from {period} (range {row.low:.2f}% to {row.high:.2f}%). Your own rate is set when the loan is approved."
        sids.append(sid)
    base = {k: v for k, v in args.items() if k != "rate_pct"}
    try:
        if name == "plan_loan_budget":
            top = await _published_max(ctx, a.loan_type)
            if top:
                sids.append(top[1])
            res = pl.plan_loan_budget(**base, rate_pct=rate, other_rates_pct=others, rate_note=note, max_loan=top[0] if top else None)
        elif name == "plan_purchase":
            res = pl.plan_purchase(**base, rate_pct=rate, other_rates_pct=others, rate_note=note)
        elif name == "loan_emi_options":
            top = await _published_max(ctx, a.loan_type)
            over = bool(top and a.amount > top[0])
            if top and over:
                base["amount"] = top[0]  # an EMI on a loan AU doesn't give helps nobody: show the most it does
            res = pl.loan_emi_options(**base, rate_pct=rate, other_rates_pct=others, rate_note=note)
            if top:
                sids.append(top[1])
            if top and over:
                res.assumptions.insert(
                    0,
                    f"AU lends at most {pl._inr_fmt(top[0])} on this loan, so these EMIs are for {pl._inr_fmt(top[0])}, not the {pl._inr_fmt(a.amount)} asked.",
                )
        elif name == "study_loan_plan":
            if rate is None:
                gap = max(0.0, a.total_cost - a.own_funds)
                return ctx.ledger.add_tool(name, args, f"No education loan rate or terms are published by AU, so no education loan EMI. Show a personal loan for {pl._inr_fmt(gap)} instead with loan_emi_options (AU's personal loan can pay for education) and say this in one line.",
                                           data={"loan_needed": gap}, verified_numbers={gap, a.total_cost, a.own_funds})  # fmt: skip
            res = pl.study_loan_plan(**base, rate_pct=rate)
        elif name == "sip_projection":
            res = pl.sip_projection(**base)
        else:
            return await _gold(a, ctx)
    except ValueError as exc:
        return ctx.ledger.add_tool(name, args, str(exc), data={"error_code": "not_possible"}, error="not_possible")
    return _as_evidence(name, args, res, sids, ctx)


_LTV = re.compile(r"\bLTV\b\D{0,12}(\d{2})\s*%", re.I)
_GOLD_PRICE = re.compile(r"per gram[^\d]{0,40}(?:for \d{2}K[^\d]{0,12})?(?:rs\.?|₹)\s*([\d,]{4,8})", re.I)


async def _gold(a: GoldLoanInput, ctx: ToolContext) -> ToolEvidence:
    args = a.model_dump(exclude_none=True)
    if (a.grams is None) == (a.wanted_loan is None):
        return ctx.ledger.add_tool("gold_loan_value", args, "Give the grams they have, or the loan they want: exactly one.", error="input_not_given")
    p = catalog.get("gold_loan")
    ltv = price = None
    sids: list[str] = []
    for s, c in current_sentences(await _chunks(ctx, p.page if p else "")):
        if m := _LTV.search(s.text):
            ltv, pm = float(m.group(1)), _GOLD_PRICE.search(s.text)
            price = float(pm.group(1).replace(",", "")) if pm else None
            sids.append(ctx.ledger.add_source(s, c))
            break
    if ltv is None:
        return ctx.ledger.add_tool("gold_loan_value", args, "AU's gold loan page states no loan-to-value that could be read.", error="not_published")
    use = a.price_per_gram or price
    if use is None:
        return ctx.ledger.add_tool("gold_loan_value", args, "Ask the customer for today's gold price per gram.", error="input_not_given")
    note = (
        "Uses the gold price you gave."
        if a.price_per_gram
        else f"Uses {pl._inr_fmt(use)} per gram, the price in the example on AU's page, not today's price. The branch uses the current price."
    )
    return _as_evidence("gold_loan_value", args, pl.gold_loan_value(a.grams, use, ltv, note, wanted_loan=a.wanted_loan), sids, ctx)


def _as_evidence(name: str, args: dict[str, Any], res: CalcResult, sids: list[str], ctx: ToolContext) -> ToolEvidence:
    from saarthi.rag import savings_overview as so

    data = so.enrich_calc_result_for_widget(res)
    if sids:
        data["backing_source_ids"] = sids
    nums = calc_result_numbers(res)
    for text in (*res.assumptions, *[str(x.get("detail", "")) for x in res.alternatives]):
        for group in number_values(text):
            nums |= group
    return ctx.ledger.add_tool(
        name,
        args,
        f"{res.title}: " + ", ".join(f"{k}={v}" for k, v in res.summary.items()),
        data={"summary": res.summary, "alternatives": res.alternatives, "assumptions": res.assumptions, "source_ids": sids},
        calc_result=res,
        verified_numbers=nums,
        source_ids=sids,
        card=Card(type="calc_result", title=res.title, data=data),
    )


async def run(name: str, args: dict[str, Any], ctx: ToolContext) -> ToolEvidence:
    a: Any = INPUTS[name][0].model_validate(args)
    if name == "list_products":
        return await _list_products(a, ctx)
    if name == "compare_accounts":
        return await accounts.run(a, ctx)
    if name == "product_facts":
        return await _product_facts(a, ctx)
    if name == "loan_rate":
        return await _loan_rate(a, ctx)
    return await _plan(name, a, ctx)
