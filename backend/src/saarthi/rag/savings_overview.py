"""Deterministic savings-account rate overview and interest calculation fast path (fixes U1).

Reads AU's actual savings balance-slab table via `rate_tables.discover_savings_slabs`, NEVER headlines the
marketing "up to 7% p.a." line, and emits:
* Headline: retail range below ₹10 lakh + the rate for ₹10 lakh+ explaining incremental slabs.
* `table` card with every discovered slab row (Balance slab | Rate p.a.), effective date, and footnotes for the
  flat-rate exceptions (₹100–750 Cr and ₹750 Cr+).
* "calculated daily, credited monthly" note when present on the indexed page (cited).
* Worked incremental slab example (user's balance if provided, else ₹11,00,000 sample).
* `calc_result` card computed by `calculators.deposits.calc_savings_interest` with live slider metadata.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.calculators.deposits import calc_savings_interest
from saarthi.calculators.schemas import CalcResult, CitationRef
from saarthi.conversion import journeys as jr
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Chunk, Intent, Lang
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag.tenure import asked_category
from saarthi.rag.verify import calc_result_numbers, verify_answer

DEFAULT_SAVINGS_URL = "https://www.au.bank.in/interest-rates/savings-account-interest-rates"
SAMPLE_SAVINGS_BALANCE = 1_100_000.0  # ₹11 lakh demonstrates all 4 retail incremental slabs

_SAVINGS = re.compile(r"\b(savings?(?:\s+account)?|saving\s+account|sb\s+account)\b|बचत\s*खात|सेविंग्स?|बचत", re.I)
_RATE_WORD = re.compile(r"\b(rates?|interest|roi|slab|slabs|percentage|byaj|biaz|return|earn)\b|ब्याज|दर|दरें|कितना", re.I)
_DAILY_MONTHLY = re.compile(
    r"(?:calculated|computed)\s+(?:on\s+a\s+)?daily\b.{0,80}\bcredited\s+monthly\b|"
    r"daily\s+balance.{0,80}\bmonthly\b|"
    r"credited\s+(?:to\s+your\s+account\s+)?monthly\b",
    re.I,
)
_EXCLUDE_SAVINGS = re.compile(
    r"\b(fds?|fixed\s+deposits?|term\s+deposits?|rds?|recurring\s+deposits?|vs\.?|versus|compare|comparison|"
    r"credit\s+card|debit\s+card|loan|emi|nri|nre|nro|fcnr|current\s+account|salary\s+account|zero\s+balance|"
    r"minimum\s+balance|amb|mab|charges?|fees?|video\s+kyc|open\s+(?:a|an)\s+(?:new\s+)?savings|how\s+to\s+open|"
    r"minor|kids|junior|senior\s+citizen\s+savings\s+scheme|scss|sweep|auto[- ]?fd|mod|overdraft|tds|tax)\b",
    re.I,
)
_CALC_INTENT = re.compile(
    r"\b(interest\s+on|earn\s+on|calculate|calculator|how\s+much|kitna|kitni|get\s+on|return\s+on|on\s+₹?\d)\b|कितना|ब्याज\s+मिलेगा",
    re.I,
)


def savings_rate_asked(question: str, search_query: str = "") -> bool:
    """True for broad AU savings account interest-rate overview questions (EN / HI / Hinglish)."""
    text = f"{question} {search_query}"
    if not _SAVINGS.search(text) or not _RATE_WORD.search(text):
        return False
    if _EXCLUDE_SAVINGS.search(question) or ro.SPECIFIC_ASK.search(question):
        return False
    # If user explicitly gave an amount, handle via savings_calc_asked instead (which still shows full slabs).
    if ro.amount_asked(question) is not None:
        return False
    return True


def savings_calc_asked(question: str, search_query: str = "") -> float | None:
    """Return balance in INR if the user asks how much interest a specific balance earns in a savings account."""
    text = f"{question} {search_query}"
    if not _SAVINGS.search(text) or not (_RATE_WORD.search(text) or _CALC_INTENT.search(text)):
        return None
    if _EXCLUDE_SAVINGS.search(question):
        return None
    amt = ro.amount_asked(question)
    if amt is not None and amt > 0:
        return amt
    return None


def _short_slab_label(slab: rtab.SavingsSlab) -> str:
    """Compact human-readable slab label for the mobile-friendly table card."""

    def _fmt(v: float) -> str:
        if v >= 10_000_000:
            cr = v / 10_000_000
            return f"₹{cr:g} Cr"
        if v >= 100_000:
            lk = v / 100_000
            return f"₹{lk:g}L"
        return ro.inr(v)

    if slab.lo == 0 and slab.hi is not None:
        return f"< {_fmt(slab.hi)}"
    if slab.hi is None:
        return f"{_fmt(slab.lo)}+"
    return f"{_fmt(slab.lo)} – < {_fmt(slab.hi)}"


def _slab_to_dict(s: rtab.SavingsSlab) -> dict[str, Any]:
    return {
        "lo": s.lo,
        "hi": s.hi,
        "rate": s.rate,
        "label": _short_slab_label(s),
        "flat_above": s.rule != "incremental",
    }


def _find_sentence_chunk(chunks: list[Chunk], sentence_id: str) -> tuple[Any, Chunk] | None:
    for c in chunks:
        for s in c.sentences:
            if s.id == sentence_id:
                return s, c
    return None


def _find_daily_monthly(chunks: list[Chunk]) -> tuple[Any, Chunk] | None:
    for c in chunks:
        for s in c.sentences:
            if _DAILY_MONTHLY.search(s.text):
                return s, c
    return None


async def discover_slabs_for(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    extra_urls: list[str] | tuple[str, ...] = (),
) -> tuple[list[rtab.SavingsSlab], list[Chunk]]:
    """Find savings balance slabs from configured savings rates URL, official default URL, or retrieved pages."""
    hint = ((cfg.get("rate_tables") or {}).get("savings") or {}).get("url")
    seen: set[str] = set()
    for url in [u for u in [hint, DEFAULT_SAVINGS_URL, *extra_urls] if u]:
        if url in seen:
            continue
        seen.add(url)
        chunks = await reader.chunks(url)
        if not chunks:
            continue
        slabs = rtab.discover_savings_slabs(chunks)
        if len(slabs) >= 2:
            return slabs, chunks
    return [], []


def enrich_calc_result_for_widget(
    res: CalcResult,
    *,
    slabs: list[rtab.SavingsSlab] | None = None,
    interactive_kind: str | None = None,
    extra_interactive: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable CalcResult dict aligned with widget `CalcResultCard` expectations."""
    data = res.model_dump(mode="json")
    summary = data.setdefault("summary", {})
    if "effective_rate_pct" in summary and "effective_rate" not in summary:
        summary["effective_rate"] = summary["effective_rate_pct"]
    inter = dict(data.get("interactive") or {})
    if interactive_kind:
        inter["kind"] = interactive_kind
    if slabs is not None and "slabs" not in inter:
        inter["slabs"] = [_slab_to_dict(s) for s in slabs]
    if "balance" in inter and "amount" not in inter:
        inter["amount"] = inter["balance"]
    if extra_interactive:
        inter.update(extra_interactive)
    if inter:
        data["interactive"] = inter
    return data


def _savings_headline(
    slabs: list[rtab.SavingsSlab],
    lang: str,
    cite_refs: str,
) -> str:
    below_10l = [s for s in slabs if s.hi is not None and s.hi <= 1_000_000]
    above_10l = next((s for s in slabs if s.lo >= 1_000_000 and s.rule == "incremental"), None)
    lo_rate = min((s.rate for s in below_10l), default=slabs[0].rate)
    hi_rate = max((s.rate for s in below_10l), default=slabs[0].rate)
    above_txt = f"{above_10l.rate:.2f}%" if above_10l else ""

    if lang == "hi":
        if above_txt:
            return (
                f"AU बचत खाता दरें ₹10 लाख से कम पर **{lo_rate:.2f}%–{hi_rate:.2f}%** "
                f"और ₹10 लाख से ऊपर **{above_txt}** सालाना हैं (इंक्रीमेंटल स्लैब — हर हिस्से पर अपनी दर)। {cite_refs}"
            )
        return f"AU बचत खाता दरें **{lo_rate:.2f}%–{hi_rate:.2f}%** सालाना हैं (इंक्रीमेंटल स्लैब)। {cite_refs}"
    if lang == "hinglish":
        if above_txt:
            return (
                f"AU savings rates ₹10 lakh se kam par **{lo_rate:.2f}%–{hi_rate:.2f}%** "
                f"aur ₹10 lakh se upar **{above_txt}** p.a. hain (incremental slabs — har hisse par apni rate). {cite_refs}"
            )
        return f"AU savings rates **{lo_rate:.2f}%–{hi_rate:.2f}%** p.a. hain (incremental slabs). {cite_refs}"
    if above_txt:
        return (
            f"AU savings rates are **{lo_rate:.2f}%–{hi_rate:.2f}% p.a.** below ₹10 lakh "
            f"and **{above_txt} p.a.** above ₹10 lakh (incremental slabs — each slice earns its own rate). {cite_refs}"
        )
    return f"AU savings rates are **{lo_rate:.2f}%–{hi_rate:.2f}% p.a.** (incremental slabs). {cite_refs}"


_ENTIRE_SLAB_Q = re.compile(
    r"\b(entire|whole|full|all\s+of)\b.{0,30}\b(amount|balance|money)\b|\bwill\s+(?:the\s+)?(?:entire|whole|full)\b|"
    r"पूरे\s*(?:बैलेंस|पैसे|राशि)|poore\s+(?:balance|paise|amount)",
    re.I,
)


def _build_slab_footnotes(slabs: list[rtab.SavingsSlab], lang: str) -> list[str]:
    notes: list[str] = []
    base_r = slabs[0].rate
    s_100cr = next((s for s in slabs if s.rule == "flat_above_1l"), None)
    s_750cr = next((s for s in slabs if s.rule == "flat_above_750cr"), None)
    peak_r = max(s.rate for s in slabs)
    if s_100cr:
        notes.append(
            {
                "en": f"* ₹100 Cr to < ₹750 Cr: {base_r:.2f}% p.a. below ₹1 lakh, then flat {s_100cr.rate:.2f}% p.a. on the balance from ₹1 lakh to < ₹750 Cr.",
                "hi": f"* ₹100 करोड़ से < ₹750 करोड़: ₹1 लाख से कम पर {base_r:.2f}% सालाना, ₹1 लाख से < ₹750 करोड़ के पूरे बैलेंस पर फ्लैट {s_100cr.rate:.2f}% सालाना।",
                "hinglish": f"* ₹100 Cr se < ₹750 Cr: ₹1 lakh se kam par {base_r:.2f}% p.a., aur ₹1 lakh se < ₹750 Cr ke poore balance par flat {s_100cr.rate:.2f}% p.a.",
            }[lang]
        )
    if s_750cr:
        mid_r = s_100cr.rate if s_100cr else peak_r
        notes.append(
            {
                "en": f"^ ₹750 Cr & above: {base_r:.2f}% p.a. below ₹1 lakh, {mid_r:.2f}% p.a. on ₹1 lakh to < ₹750 Cr, and {s_750cr.rate:.2f}% p.a. on the balance ≥ ₹750 Cr.",
                "hi": f"^ ₹750 करोड़ और उससे ऊपर: ₹1 लाख से कम पर {base_r:.2f}%, ₹1 लाख से < ₹750 करोड़ पर {mid_r:.2f}%, और ≥ ₹750 करोड़ पर {s_750cr.rate:.2f}% सालाना।",
                "hinglish": f"^ ₹750 Cr aur usse upar: ₹1 lakh se kam par {base_r:.2f}%, ₹1 lakh se < ₹750 Cr par {mid_r:.2f}%, aur ≥ ₹750 Cr par {s_750cr.rate:.2f}% p.a.",
            }[lang]
        )
    if s_100cr:
        notes.append(
            {
                "en": f"The headline 'up to {peak_r:g}%' applies only to balances of ₹100 crore to under ₹750 crore; smaller balances earn the incremental slab rates above.",
                "hi": f"'{peak_r:g}% तक' केवल ₹100 करोड़ से < ₹750 करोड़ के बड़े बैलेंस पर लागू होता है — रिटेल बैलेंस को ऊपर दिए गए इंक्रीमेंटल स्लैब रेट मिलते हैं।",
                "hinglish": f"'Up to {peak_r:g}%' sirf ₹100 Cr se < ₹750 Cr ke balance par lagu hota hai; isse kam balance par upar diye incremental slabs lagte hain.",
            }[lang]
        )
    return notes


def _action_from_cfg(cfg: dict[str, Any], action_id: str, lang: str, kind: str = "primary") -> ActionButton | None:
    from saarthi.conversion.products import button

    return button(cfg, action_id, lang, kind=kind, product="savings")


async def build_savings_overview(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    question: str,
    lang: Lang,
    *,
    balance: float | None = None,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
) -> Answer | None:
    """Build the complete, verified U1 savings-rate overview (or savings interest calculation) answer."""
    slabs, chunks = await discover_slabs_for(reader, cfg, extra_urls)
    if len(slabs) < 2:
        return None

    L = lang.value
    cat = asked_category(question) or "regular"
    cites = jr.Cites()
    eff = slabs[0].effective

    # Add a citation for every slab row and map sentence ids to their text/n.
    slab_cite_ns: list[int] = []
    for s in slabs:
        sc = _find_sentence_chunk(chunks, s.sentence_id)
        if sc:
            n = cites.add(*sc)
        else:
            # Fallback shouldn't happen since slabs come from chunks
            n = 1
        slab_cite_ns.append(n)
    # Stamp effective date on all cited items from this page.
    if eff:
        for item in cites.items:
            if not item.effective:
                item.effective = eff

    # Headline cites the retail bands (< ₹10L and ₹10L–<₹25Cr)
    headline_ns = list(dict.fromkeys(n for s, n in zip(slabs, slab_cite_ns, strict=False) if s.rule == "incremental" and (s.lo < 10_000_000)))
    if not headline_ns:
        headline_ns = slab_cite_ns[:1]
    headline_refs = "".join(f"[{n}]" for n in headline_ns)

    # Check if the indexed page mentions daily calculation / monthly credit.
    dm_hit = _find_daily_monthly(chunks)
    dm_n: int | None = None
    if dm_hit:
        dm_n = cites.add(*dm_hit)
        if eff:
            for item in cites.items:
                if item.n == dm_n and not item.effective:
                    item.effective = eff

    # Run deterministic savings calculator for the user's balance or the ₹11L retail example.
    calc_balance = float(balance) if balance is not None and balance >= 0 else SAMPLE_SAVINGS_BALANCE
    first_cite_item = cites.items[0] if cites.items else None
    cit_ref = (
        CitationRef(
            n=first_cite_item.n,
            url=first_cite_item.url,
            title=first_cite_item.title,
            section=first_cite_item.section,
            quote=first_cite_item.quote,
            effective=eff,
            highlight_url=first_cite_item.highlight_url,
        )
        if first_cite_item
        else None
    )
    sav_res = calc_savings_interest(
        balance=calc_balance,
        slabs=slabs,
        category="senior" if cat == "senior" else "regular",
        citation=cit_ref,
    )
    if balance is None or balance < 0:
        # No amount was given: the card is a worked example the customer can change, and says so.
        ex = {"en": "Example", "hi": "उदाहरण", "hinglish": "Example"}[L]
        sav_res = sav_res.model_copy(update={"title": f"{ex}: {sav_res.title}"})

    ann_int = sav_res.summary["annual_interest"]
    eff_rate = sav_res.summary["effective_rate_pct"]
    monthly_int = sav_res.summary["monthly_interest"]

    headline = _savings_headline(slabs, L, headline_refs)
    if balance is None and ro.asks_highest(question):  # the top row of the whole table comes first, with the balance it needs
        top = max(slabs, key=lambda x: x.rate)
        headline = {
            "en": "AU's highest savings account rate is **{r:.2f}%** p.a., for a balance of {b}. [{n}] ",
            "hi": "AU की सबसे ऊँची बचत खाता दर **{r:.2f}%** सालाना है, {b} के बैलेंस पर। [{n}] ",
            "hinglish": "AU ka sabse zyada savings account rate **{r:.2f}%** p.a. hai, {b} ke balance par. [{n}] ",
        }[L].format(r=top.rate, b=_short_slab_label(top).replace("– <", "to under"), n=slab_cite_ns[slabs.index(top)]) + headline
    if balance is not None and balance >= 0 and balance < 1_000_000_000:
        if _ENTIRE_SLAB_Q.search(question):
            headline = {
                "en": (
                    f"**No** — incremental slabs apply, not a flat rate. On **{ro.inr(calc_balance)}**, "
                    f"you earn **~{ro.inr(ann_int)}/year** (**~{ro.inr(monthly_int)}/month**, **{eff_rate:.2f}%** effective). {headline_refs}"
                ),
                "hi": (
                    f"**नहीं** — पूरे बैलेंस पर एक दर नहीं, इंक्रीमेंटल स्लैब लगते हैं। **{ro.inr(calc_balance)}** पर "
                    f"**~{ro.inr(ann_int)}/साल** (**~{ro.inr(monthly_int)}/महीना**, **{eff_rate:.2f}%** प्रभावी) मिलेगा। {headline_refs}"
                ),
                "hinglish": (
                    f"**Nahi** — poore balance par flat rate nahi, incremental slabs lagte hain. **{ro.inr(calc_balance)}** par "
                    f"**~{ro.inr(ann_int)}/year** (**~{ro.inr(monthly_int)}/month**, **{eff_rate:.2f}%** effective) milega. {headline_refs}"
                ),
            }[L]
        else:
            headline = {
                "en": (
                    f"On **{ro.inr(calc_balance)}**, you earn **~{ro.inr(ann_int)}/year** "
                    f"(**~{ro.inr(monthly_int)}/month**, **{eff_rate:.2f}%** effective) under AU's incremental slabs. {headline_refs}"
                ),
                "hi": (
                    f"**{ro.inr(calc_balance)}** पर AU के इंक्रीमेंटल स्लैब से **~{ro.inr(ann_int)}/साल** "
                    f"(**~{ro.inr(monthly_int)}/महीना**, **{eff_rate:.2f}%** प्रभावी) मिलेगा। {headline_refs}"
                ),
                "hinglish": (
                    f"**{ro.inr(calc_balance)}** par AU ke incremental slabs se **~{ro.inr(ann_int)}/year** "
                    f"(**~{ro.inr(monthly_int)}/month**, **{eff_rate:.2f}%** effective) milega. {headline_refs}"
                ),
            }[L]
    dm_line = ""
    if dm_n is not None:
        dm_line = {
            "en": f"Interest is calculated daily and credited monthly. [{dm_n}]",
            "hi": f"ब्याज रोज़ गिना जाता है और हर महीने जमा होता है। [{dm_n}]",
            "hinglish": f"Interest roz calculate hota hai aur har mahine credit hota hai. [{dm_n}]",
        }[L]

    paragraphs = [headline]
    if dm_line:
        paragraphs.append(dm_line)
    text = "\n\n".join(paragraphs)

    # Full 8-row (all discovered slabs) table card
    table_rows = [[_short_slab_label(s), s.rate_text or f"{s.rate:.2f}%"] for s in slabs]
    eff_short = rtab.short_date(eff)
    src_obj = {
        "n": first_cite_item.n if first_cite_item else None,
        "title": slabs[0].title or "AU Savings Account Interest Rates",
        "url": slabs[0].url,
        "effective": eff_short,
    }
    table_card = Card(
        type="table",
        title={
            "en": "AU Savings Account Interest Rate Slabs (p.a.)",
            "hi": "AU बचत खाता ब्याज दर स्लैब (सालाना)",
            "hinglish": "AU Savings Account Interest Rate Slabs (p.a.)",
        }[L],
        data={
            "columns": [
                {"en": "Balance slab", "hi": "बैलेंस स्लैब", "hinglish": "Balance slab"}[L],
                {"en": "Rate (p.a.)", "hi": "दर (सालाना)", "hinglish": "Rate (p.a.)"}[L],
            ],
            "rows": table_rows,
            "caption": {
                "en": "Incremental slabs below ₹100 Cr · flat-rate exceptions marked * and ^",
                "hi": "₹100 करोड़ से कम पर इंक्रीमेंटल स्लैब · * और ^ अपवाद नीचे देखें",
                "hinglish": "₹100 Cr se kam par incremental slabs · * aur ^ exceptions neeche dekhein",
            }[L],
            "source": src_obj,
            "notes": _build_slab_footnotes(slabs, L),
        },
    )

    calc_card = Card(
        type="calc_result",
        title=sav_res.title,
        data=enrich_calc_result_for_widget(
            sav_res,
            slabs=slabs,
            interactive_kind="savings",
            extra_interactive={"amount": round(calc_balance, 2), "max_amount": 100_000_000},
        ),
    )

    # Verify prose numbers against cited sentences + CalcResult trusted computed outputs.
    sources_map = {f"S{c.n}": c.quote for c in cites.items}
    ctx_map = {f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items}
    text_s = re.sub(r"\[(\d+)\]", r"[S\1]", text)
    trusted = calc_result_numbers(sav_res)
    vres = verify_answer(
        text_s,
        extra_texts=[],
        sources=sources_map,
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context=ctx_map,
        lang=L,
        trusted_numbers=trusted,
    )

    actions: list[ActionButton] = []
    for aid, kind in (("open_savings", "primary"), ("savings_rates", "secondary")):
        b = _action_from_cfg(cfg, aid, L, kind=kind)
        if b:
            actions.append(b)

    followups = {
        "en": [
            f"Should I keep {ro.inr(calc_balance)} in savings or put it in an FD for 1 year?",
            "What are the FD interest rates?",
        ],
        "hi": [
            f"क्या {ro.inr(calc_balance)} बचत खाते में रखूँ या 1 साल की FD में?",
            "FD ब्याज दरें क्या हैं?",
        ],
        "hinglish": [
            f"Kya {ro.inr(calc_balance)} savings mein rakhu ya 1 saal ki FD mein?",
            "FD interest rates kya hain?",
        ],
    }[L]

    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=[calc_card, table_card] if balance is not None else [table_card, calc_card],
        actions=actions,
        followups=followups,
        verified=vres.ok,
    )
