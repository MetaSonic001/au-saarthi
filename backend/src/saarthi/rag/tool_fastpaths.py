"""Deterministic calculator & comparison fast paths (U2 savings vs FD, FD vs RD, loan EMI).

Every answer:
* runs the typed calculator/registry from `saarthi.calculators`;
* cites the underlying AU rate rows (`[n]`) with effective dates;
* verifies its prose against `verify_answer(..., trusted_numbers=calc_result_numbers(...))`;
* emits structured `table` and/or `calc_result` cards ready for the widget;
* stays 100% neutral ("comparison, not advice") and works even when the LLM is down.
"""

from __future__ import annotations

import re
from typing import Any

from saarthi.calculators.compare import compare_savings_vs_fd
from saarthi.calculators.registry import run_tool
from saarthi.calculators.schemas import CitationRef
from saarthi.conversion import journeys as jr
from saarthi.conversion.products import button
from saarthi.domain import ActionButton, Answer, AnswerStatus, Card, Intent, Lang
from saarthi.rag import loan_rates
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag import savings_overview as so
from saarthi.rag.intent import is_income
from saarthi.rag.tenure import asked_category, asked_tenure
from saarthi.rag.verify import calc_result_numbers, verify_answer

_SAVINGS = re.compile(r"\b(savings?(?:\s+account)?|saving\s+account|bachat(?:\s+khata)?)\b|बचत\s*खात|सेविंग्स?|बचत", re.I)
_FD = re.compile(r"\b(fds?|fixed\s+deposits?|term\s+deposits?)\b|एफडी|सावधि", re.I)
_RD = re.compile(r"\b(rds?|recurring\s+deposits?)\b|आरडी", re.I)
_EMI = re.compile(r"\b(emi|equated\s+monthly\s+instal+ment|monthly\s+instal+ment)\b|ईएमआई|किश्त", re.I)
_LOAN = re.compile(r"\b(loans?|mortgage|home\s+loan|car\s+loan|personal\s+loan|business\s+loan|auto\s+loan|vehicle\s+loan)\b|लोन|ऋण", re.I)
_SPECIAL_EXCLUDE = re.compile(r"\b(non[- ]?callable|green|fcnr|\bnr[eio]\b|nri|rfc|overdraft|lien)\b", re.I)
_PREPAY_EXCLUDE = re.compile(r"\b(pre[- ]?pay|prepayment|part[- ]?pay\w*|foreclos\w*)\b", re.I)
_MONTHLY_WORD = re.compile(
    r"\b(per\s+month|monthly|every\s+month|a\s+month|\/\s*mo(?:nth)?|mahina|har\s+mahine)\b|हर\s+महीने|प्रति\s+माह|\d\s*(?:रुपये\s+)?महीना(?!\S)|मासिक",
    re.I,
)
_PCT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")

_WORD_NUMBERS = {
    "one": 1,
    "a": 1,
    "an": 1,
    "ek": 1,
    "एक": 1,
    "two": 2,
    "do": 2,
    "दो": 2,
    "three": 3,
    "teen": 3,
    "तीन": 3,
    "four": 4,
    "chaar": 4,
    "char": 4,
    "चार": 4,
    "five": 5,
    "paanch": 5,
    "panch": 5,
    "पांच": 5,
    "पाँच": 5,
    "six": 6,
    "chhe": 6,
    "छह": 6,
    "ten": 10,
    "das": 10,
    "दस": 10,
    "twelve": 12,
    "barah": 12,
    "बारह": 12,
    "twenty": 20,
    "bees": 20,
    "बीस": 20,
}
_WORD_TENURE = re.compile(
    r"(?<![\w\u0900-\u097f])("
    + "|".join(_WORD_NUMBERS.keys())
    + r")[\s-]+(years?|yrs?|saal|months?|mos?|mahine|mahina|साल|वर्ष|महीने|महीना)(?![\w\u0900-\u097f])",
    re.I,
)
_HALF_YEAR = re.compile(r"\b(half\s+a?\s*year|six\s+months|6\s+months|dedh\s+saal|1\.5\s+years?)\b", re.I)


def parse_tenure_months(question: str, search_query: str = "", default: float | None = None) -> float | None:
    """Parse tenure in months, extending `asked_tenure` to handle word numbers like 'one year', 'ek saal', 'two years'."""
    t = asked_tenure(question) if question else None
    if t is None and search_query:
        t = asked_tenure(search_query)
    if t is None:
        t = asked_tenure(question, search_query)
    if t is not None:
        return t
    text = f"{question} {search_query}"
    if re.search(r"\bdedh\s+saal\b", text, re.I):
        return 18.0
    if re.search(r"\bhalf\s+a?\s*year\b", text, re.I):
        return 6.0
    m = _WORD_TENURE.search(text)
    if m:
        qty = _WORD_NUMBERS.get(m.group(1).lower())
        unit = m.group(2).lower()
        if qty is not None:
            if unit.startswith(("y", "saal", "साल", "वर्ष")):
                return float(qty * 12)
            return float(qty)
    return default


_PLANS_FD = re.compile(r"\b(?:make|open|start|book|create)\s+(?:an?\s+|the\s+|my\s+)?(?:fd|fixed\s+deposit)\b", re.I)
_MOVES = re.compile(r"\b(?:transfer|move|shift|convert)\b", re.I)  # "transfer ₹50,000 from savings into an FD": to be done, not compared
_WEIGHS = re.compile(r"\b(?:or|vs\.?|versus|compar\w*|better|difference|instead|rather|should|than|ya|behtar)\b|या|बेहतर|तुलना", re.I)


def savings_vs_fd_asked(question: str, search_query: str = "") -> tuple[float, float] | None:
    """Return `(balance_inr, months)` when the user asks to compare savings vs FD for an amount (defaults to 12m)."""
    text = f"{question} {search_query}"
    # The products compared are the ones the customer named. The search rewrite may add "savings account" to an
    # FD-or-RD question ("save for 2 years"), which must not turn it into a savings-vs-FD comparison.
    if not (_SAVINGS.search(question) and _FD.search(text)) or _RD.search(question):
        return None
    if _SPECIAL_EXCLUDE.search(question):
        return None
    if (_PLANS_FD.search(question) or _MOVES.search(question)) and not _WEIGHS.search(question):
        return None  # "₹10 lakh in savings and want to make an FD of ₹4 lakh": the FD is decided, nothing is compared
    amount = ro.amount_asked(question)
    if not amount or amount <= 0:
        return None
    months = parse_tenure_months(question, search_query, default=12.0)
    if months is None or months < 1 or months > 120:
        months = 12.0
    return amount, months


def fd_vs_rd_asked(question: str, search_query: str = "") -> tuple[float, int] | None:
    """Return `(total_outlay_inr, months)` when the user compares FD and RD for an amount (and tenure, default 12m)."""
    text = f"{question} {search_query}"
    if not (_FD.search(text) and _RD.search(text)):
        return None
    if _SPECIAL_EXCLUDE.search(question):
        return None
    amount = ro.amount_asked(question)
    if not amount or amount <= 0:
        return None
    months_f = parse_tenure_months(question, search_query, default=12.0) or 12.0
    months = max(3, min(120, round(months_f)))
    total_outlay = amount * months if _MONTHLY_WORD.search(question) else amount
    if total_outlay < 1200:
        return None
    return total_outlay, months


# "a ₹9 lakh car with ₹2 lakh down": what is borrowed is the difference, which the planning tool works out
_OWN_SHARE = re.compile(
    r"\bdown[- ]?payment\b|\bdown\b|\bown (?:money|savings|funds|contribution)\b|\b(?:have|saved|saving)\b|डाउन|बचत|apne paas|mere paas", re.I
)


def part_paid(question: str) -> bool:
    from saarthi.rag.intent import amount_spans

    return len(amount_spans(question)) >= 2 and bool(_OWN_SHARE.search(question))


def emi_asked(question: str, search_query: str = "") -> tuple[float, float, int] | None:
    """Return `(principal_inr, annual_rate_pct, months)` for explicit EMI questions."""
    text = f"{question} {search_query}"
    if not _EMI.search(text) or _PREPAY_EXCLUDE.search(text) or part_paid(question):
        return None
    principal = ro.amount_asked(question)
    pct_m = _PCT.search(question)
    months_f = parse_tenure_months(question, search_query, default=None)
    if not principal or principal < 10_000 or is_income(question, principal) or not pct_m or not months_f:
        return None
    rate = float(pct_m.group(1))
    months = round(months_f)
    if rate < 0 or rate > 40 or months < 1 or months > 360:
        return None
    return principal, rate, months


def _citation_ref(cites: jr.Cites, n: int) -> CitationRef | None:
    item = next((x for x in cites.items if x.n == n), None)
    if not item:
        return None
    return CitationRef(
        n=item.n,
        url=item.url,
        title=item.title,
        section=item.section,
        quote=item.quote,
        effective=item.effective,
        highlight_url=item.highlight_url,
    )


def _format_duration_short(months: float, lang: str) -> str:
    if months >= 12 and abs(months / 12 - round(months / 12)) < 1e-6:
        y = round(months / 12)
        if lang == "hi":
            return "1 साल" if y == 1 else f"{y} साल"
        if lang == "hinglish":
            return "1 saal" if y == 1 else f"{y} saal"
        return "1 year" if y == 1 else f"{y} years"
    m = round(months)
    if lang == "hi":
        return f"{m} महीने"
    if lang == "hinglish":
        return f"{m} mahine"
    return f"{m} months"


async def build_savings_vs_fd(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: tuple[float, float],
    question: str,
    search_query: str,
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
) -> Answer | None:
    """Build the verified U2 side-by-side Savings vs FD comparison answer."""
    balance, months = ask
    L = lang.value
    cat = asked_category(question, search_query)
    senior = cat == "senior"

    if balance >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return None  # Bulk deposits (≥ ₹3 Cr) use separate tables; let model/retrieval explain.

    slabs, sav_chunks = await so.discover_slabs_for(reader, cfg, extra_urls)
    fd_tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    fd_reg = rtab.pick(fd_tables, "fd", "regular")
    if len(slabs) < 2 or not fd_reg:
        return None
    fd_sen = rtab.pick(fd_tables, "fd", "senior")
    use_senior = senior and fd_sen is not None
    fd_table = fd_sen if use_senior and fd_sen else fd_reg

    cites = jr.Cites()
    # Cite savings slabs used in the incremental calculation
    sav_cite_ns: list[int] = []
    for s in slabs:
        if s.lo < balance and s.rule == "incremental":
            sc = so._find_sentence_chunk(sav_chunks, s.sentence_id)
            if sc:
                sav_cite_ns.append(cites.add(*sc))
    if not sav_cite_ns:
        sc = so._find_sentence_chunk(sav_chunks, slabs[0].sentence_id)
        if sc:
            sav_cite_ns.append(cites.add(*sc))
    sav_refs = "".join(f"[{n}]" for n in dict.fromkeys(sav_cite_ns))

    fd_row = fd_table.at(months)
    if not fd_row:
        return None
    fd_n = cites.add(fd_row.sentence, fd_row.chunk)

    # Stamp effective dates on all citations
    sav_eff = slabs[0].effective
    by_sid = {r.sentence.id: t.effective for t in fd_tables for r in t.rows}
    for item in cites.items:
        if by_sid.get(item.sentence_id):
            item.effective = by_sid[item.sentence_id]
        elif sav_eff and not item.effective:
            item.effective = sav_eff

    sav_cit_ref = _citation_ref(cites, sav_cite_ns[0])
    fd_cit_ref = _citation_ref(cites, fd_n)

    cmp_res = compare_savings_vs_fd(
        balance=balance,
        months=months,
        savings_slabs=slabs,
        fd_rate_rows=fd_table,
        senior=use_senior,
        savings_citation=sav_cit_ref,
        fd_citation=fd_cit_ref,
    )

    sm = cmp_res.summary
    sav_int = sm["savings_interest"]
    sav_eff_rate = sm["savings_effective_rate_pct"]
    sav_mat = sm["savings_maturity"]
    fd_rate = sm["fd_rate_pct"]
    fd_band = sm["fd_tenure_band"]
    fd_int = sm["fd_interest"]
    fd_mat = sm["fd_maturity"]
    fd_yld = fd_table.yields.get(fd_row.sentence.id)
    delta = sm["fd_minus_savings_interest"]
    dur_lbl = _format_duration_short(months, L)
    cat_note = (
        (" (senior citizen)" if use_senior else "")
        if L == "en"
        else (" (वरिष्ठ नागरिक)" if use_senior else "")
        if L == "hi"
        else (" (senior citizen)" if use_senior else "")
    )

    # Also cite the best neighbouring longer-band alternative row if present
    alt_bullet = ""
    alt_n: int | None = None
    alt0 = cmp_res.alternatives[0] if cmp_res.alternatives else None
    if alt0:
        alt_days = alt0.get("days")
        alt_row = fd_table.at_days(int(alt_days)) if alt_days else None
        if alt_row:
            alt_n = cites.add(alt_row.sentence, alt_row.chunk)
            if fd_table.effective:
                for item in cites.items:
                    if item.n == alt_n and not item.effective:
                        item.effective = fd_table.effective
        alt_cite_str = f" [{alt_n}]" if alt_n else f" [{fd_n}]"
        extra_days = int(alt0.get("extra_days") or 0)
        extra_lbl = (
            ("1 extra day" if extra_days == 1 else f"{extra_days} extra days")
            if L == "en"
            else ("1 अतिरिक्त दिन" if extra_days == 1 else f"{extra_days} अतिरिक्त दिन")
            if L == "hi"
            else ("1 extra din" if extra_days == 1 else f"{extra_days} extra din")
        )
        alt_band = alt0["tenure_band"]
        alt_rate = alt0["rate_pct"]
        alt_int = alt0["interest"]
        alt_gain = alt0["gain"]
        if L == "hi":
            alt_bullet = f"- **{extra_lbl} ({alt_band}, {alt_rate:.2f}%):** **~{ro.inr(alt_int)}** (**+{ro.inr(alt_gain)}** ज़्यादा)।{alt_cite_str}"
        elif L == "hinglish":
            alt_bullet = f"- **{extra_lbl} ({alt_band}, {alt_rate:.2f}% p.a.):** **~{ro.inr(alt_int)}** (**+{ro.inr(alt_gain)}** zyada).{alt_cite_str}"
        else:
            alt_bullet = f"- **{extra_lbl} ({alt_band}, {alt_rate:.2f}% p.a.):** **~{ro.inr(alt_int)}** (**+{ro.inr(alt_gain)} more**).{alt_cite_str}"

    ts = cmp_res.tax_and_safety or {}
    tds_thr = ts.get("tds_threshold") or (100_000 if use_senior else 50_000)
    est_tds = ts.get("estimated_tds") or 0
    dicgc_excess = ts.get("dicgc_excess") or 0

    if L == "hi":
        excess_str = f"**{ro.inr(dicgc_excess)}** बीमा सीमा से ऊपर" if dicgc_excess > 0 else "पूरी तरह कवर"
        bullets = [
            f"- **बचत खाता (इंक्रीमेंटल स्लैब):** **~{ro.inr(sav_int)}** ({sav_eff_rate:.2f}% प्रभावी) — कभी भी निकासी (liquidity), TDS नहीं। {sav_refs}",
            f"- **FD ({fd_band}, {fd_rate:.2f}%):** **~{ro.inr(fd_int)}** (**{ro.inr(delta)} ज़्यादा**)। [{fd_n}]",
        ]
        if alt_bullet:
            bullets.append(alt_bullet)
        text = (
            f"**{ro.inr(balance)}**, **{dur_lbl}**{cat_note} (केवल तुलना, वित्तीय सलाह नहीं):\n\n"
            + "\n".join(bullets)
            + f"\n\nसमय से पहले FD तोड़ने (premature) पर पेनल्टी; अनुमानित TDS **~{ro.inr(est_tds)}** ({ro.inr(tds_thr)}/वर्ष से ऊपर)। DICGC बीमा **₹5 लाख** प्रति बैंक ({excess_str})।"
        )
    elif L == "hinglish":
        excess_str = f"**{ro.inr(dicgc_excess)}** cover se upar" if dicgc_excess > 0 else "fully covered"
        bullets = [
            f"- **Savings (incremental slabs):** **~{ro.inr(sav_int)}** ({sav_eff_rate:.2f}% eff.) — anytime liquidity, TDS nahi. {sav_refs}",
            f"- **FD ({fd_band}, {fd_rate:.2f}% p.a.):** **~{ro.inr(fd_int)}** (**{ro.inr(delta)} zyada**). [{fd_n}]",
        ]
        if alt_bullet:
            bullets.append(alt_bullet)
        text = (
            f"**{ro.inr(balance)}**, **{dur_lbl}**{cat_note} (sirf comparison, financial advice nahi):\n\n"
            + "\n".join(bullets)
            + f"\n\nPremature FD exit par penalty; {f'est. TDS **~{ro.inr(est_tds)}** (interest {ro.inr(tds_thr)}/FY se upar)' if est_tds > 0 else f'TDS nahi (interest {ro.inr(tds_thr)}/FY se kam)'}. DICGC cover **₹5 lakh** per bank ({excess_str})."
        )
    else:
        excess_str = f"**{ro.inr(dicgc_excess)}** above cover" if dicgc_excess > 0 else "fully covered"
        bullets = [
            f"- **Savings (incremental slabs):** **~{ro.inr(sav_int)}** ({sav_eff_rate:.2f}% eff.) — anytime liquidity, no TDS. {sav_refs}",
            f"- **FD ({fd_band}, {fd_rate:.2f}% p.a.):** **~{ro.inr(fd_int)}** (**{ro.inr(delta)} more**). [{fd_n}]",
        ]
        if alt_bullet:
            bullets.append(alt_bullet)
        text = (
            f"**{ro.inr(balance)}**, **{dur_lbl}**{cat_note} (comparison only, not financial advice):\n\n"
            + "\n".join(bullets)
            + f"\n\nPremature FD exit has a penalty; {f'est. TDS **~{ro.inr(est_tds)}** (interest above {ro.inr(tds_thr)}/FY)' if est_tds > 0 else f'no TDS expected (interest below {ro.inr(tds_thr)}/FY)'}. DICGC covers **₹5 lakh** per bank ({excess_str})."
        )

    # Comparison `table` card
    tbl_rows = [
        [
            {"en": "Savings Account", "hi": "बचत खाता", "hinglish": "Savings Account"}[L],
            f"{sav_eff_rate:.2f}% eff.",
            f"~{ro.inr(sav_int)}",
            f"~{ro.inr(sav_mat)}",
            {"en": "Anytime", "hi": "कभी भी", "hinglish": "Anytime"}[L],
        ],
        [
            f"FD ({fd_band})",
            f"{fd_rate:.2f}% p.a.",
            f"~{ro.inr(fd_int)}",
            f"~{ro.inr(fd_mat)}",
            {"en": "Locked (penalty on early exit)", "hi": "लॉक्ड (जल्दी तोड़ने पर पेनल्टी)", "hinglish": "Locked (early exit penalty)"}[L],
        ],
    ]
    highlight_row: int | None = None
    if alt0:
        tbl_rows.append(
            [
                f"FD ({alt0['tenure_band']})",
                f"{alt0['rate_pct']:.2f}% p.a.",
                f"~{ro.inr(alt0['interest'])}",
                f"~{ro.inr(alt0['maturity'])}",
                {"en": "Locked (+longer)", "hi": "लॉक्ड (थोड़ा लंबा)", "hinglish": "Locked (+longer)"}[L],
            ]
        )
        highlight_row = 2

    table_card = Card(
        type="table",
        title={
            "en": f"Savings vs FD Comparison — {ro.inr(balance)}",
            "hi": f"बचत खाता बनाम FD तुलना — {ro.inr(balance)}",
            "hinglish": f"Savings vs FD Comparison — {ro.inr(balance)}",
        }[L],
        data={
            "columns": [
                {"en": "Option", "hi": "विकल्प", "hinglish": "Option"}[L],
                {"en": "Rate", "hi": "दर", "hinglish": "Rate"}[L],
                {"en": "Est. interest", "hi": "अनुमानित ब्याज", "hinglish": "Est. interest"}[L],
                {"en": "Est. value", "hi": "अनुमानित मूल्य", "hinglish": "Est. value"}[L],
                {"en": "Liquidity", "hi": "तरलता", "hinglish": "Liquidity"}[L],
            ],
            "rows": tbl_rows,
            "caption": {
                "en": "Pre-tax illustration from AU's published rates — not advice",
                "hi": "AU की दरों से TDS से पहले का उदाहरण — सलाह नहीं",
                "hinglish": "AU ki published rates se pre-tax illustration — advice nahi",
            }[L],
            "source": {
                "n": fd_n,
                "title": fd_table.title,
                "url": fd_table.url,
                "effective": rtab.short_date(fd_table.effective),
            },
            "notes": [
                "DICGC insures deposits + interest up to ₹5 lakh per depositor per bank.",
                f"FD TDS threshold: {ro.inr(tds_thr)}/FY (Sec 194A). No TDS on domestic savings interest.",
                "Premature FD closure typically attracts a 1% penalty (0% interest within 7 days).",
            ],
            "highlight_row": highlight_row,
        },
    )

    # Interactive calculator card (include full FD tables + savings slabs so users can explore interactively).
    calc_card = Card(
        type="calc_result",
        title=cmp_res.title,
        data=so.enrich_calc_result_for_widget(
            cmp_res,
            slabs=slabs,
            extra_interactive={
                "amount": round(balance, 2),
                "months": max(1, round(months)),
                "category": "senior" if use_senior else "regular",
                "table": ro._calc_rows(fd_reg, cites),
                "table_senior": ro._calc_rows(fd_sen, cites),
            },
        ),
    )

    # Verify numbers strictly using CalcResult trusted set + cited source sentences.
    trusted = calc_result_numbers(cmp_res)
    if fd_yld is not None:
        trusted.add(fd_yld)
    # DICGC ₹5 lakh and standard TDS / penalty policy figures stated in tax_and_safety / notes
    trusted.update({500_000.0, 5.0, 7.0, 1.0, 0.0, 10.0, 194.0})
    sources_map = {f"S{c.n}": c.quote for c in cites.items}
    ctx_map = {f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items}
    vres = verify_answer(
        re.sub(r"\[(\d+)\]", r"[S\1]", text),
        extra_texts=[],
        sources=sources_map,
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context=ctx_map,
        lang=L,
        trusted_numbers=trusted,
    )

    # Official actions: "Open an FD" + "FD calculator" / FD rates page
    actions: list[ActionButton] = []
    open_fd = button(cfg, "open_fd", L, kind="primary", product="fd")
    if open_fd:
        actions.append(open_fd)
    fd_calc_btn = ActionButton(
        id="fd_calculator",
        label={"en": "FD calculator & rates", "hi": "FD कैलकुलेटर और दरें", "hinglish": "FD calculator aur rates"}[L],
        url="https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates",
        kind="secondary",
        role="learn",
        product="fd",
    )
    actions.append(fd_calc_btn)

    followups = {
        "en": [
            f"What if I am a senior citizen comparing savings vs FD for {ro.inr(balance)}?",
            "What is the premature withdrawal penalty on an FD?",
        ],
        "hi": [
            f"वरिष्ठ नागरिक के लिए {ro.inr(balance)} बचत बनाम FD क्या होगा?",
            "FD समय से पहले तोड़ने पर कितनी पेनल्टी लगती है?",
        ],
        "hinglish": [
            f"Senior citizen ke liye {ro.inr(balance)} savings vs FD kya hoga?",
            "FD premature withdrawal penalty kitni hoti hai?",
        ],
    }[L]

    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=[table_card, calc_card],
        actions=actions,
        followups=followups,
        verified=vres.ok,
    )


async def build_fd_vs_rd(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: tuple[float, int],
    question: str,
    search_query: str,
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
) -> Answer | None:
    """Compare lump-sum FD vs equal monthly RD instalments for the same total outlay."""
    total_outlay, months = ask
    L = lang.value
    cat = asked_category(question, search_query)
    if total_outlay >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return None

    fd_tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    rd_tables = await rtab.tables_for(reader, cfg, "rd", extra_urls)
    fd_reg = rtab.pick(fd_tables, "fd", "regular")
    rd_reg = rtab.pick(rd_tables, "rd", "regular")
    if not fd_reg or not rd_reg:
        return None
    fd_sen = rtab.pick(fd_tables, "fd", "senior")
    rd_sen = rtab.pick(rd_tables, "rd", "senior")
    use_senior = cat == "senior" and fd_sen is not None and rd_sen is not None
    fd_t = fd_sen if use_senior and fd_sen else fd_reg
    rd_t = rd_sen if use_senior and rd_sen else rd_reg
    fd_row, rd_row = fd_t.at(months), rd_t.at(months)
    if not fd_row or not rd_row:
        return None

    cites = jr.Cites()
    by_month = bool(_MONTHLY_WORD.search(question))
    if by_month:
        cites.add(rd_row.sentence, rd_row.chunk)  # the RD is spoken of first
    fd_n = cites.add(fd_row.sentence, fd_row.chunk)
    rd_n = cites.add(rd_row.sentence, rd_row.chunk)
    for item in cites.items:
        if item.n == fd_n and fd_t.effective:
            item.effective = fd_t.effective
        elif item.n == rd_n and rd_t.effective:
            item.effective = rd_t.effective

    res = run_tool(
        "compare_fd_vs_rd",
        {
            "total_outlay": total_outlay,
            "months": months,
            "fd_rate_pct": fd_row.rate,
            "rd_rate_pct": rd_row.rate,
            "compounding": fd_t.compounding(fd_row) or 4,
            "category": "senior" if use_senior else "regular",
        },
    )
    sm = res.summary
    dur_lbl = _format_duration_short(months, L)
    text = {
        "en": (
            f"**{ro.inr(total_outlay)}** over **{dur_lbl}** (comparison only, not advice):\n\n"
            f"- **FD ({fd_row.rate_text} p.a.):** **~{ro.inr(sm['fd_maturity'])}** maturity "
            f"(**~{ro.inr(sm['fd_interest'])}** interest; **+{ro.inr(sm['interest_delta_fd_minus_rd'])}** vs RD). [{fd_n}]\n"
            f"- **RD ({ro.inr(sm['rd_monthly_deposit'])}/mo @ {rd_row.rate_text} p.a.):** **~{ro.inr(sm['rd_maturity'])}** maturity "
            f"(**~{ro.inr(sm['rd_interest'])}** interest). [{rd_n}]"
        ),
        "hi": (
            f"**{ro.inr(total_outlay)}**, **{dur_lbl}** (तुलना, सलाह नहीं):\n\n"
            f"- **FD ({fd_row.rate_text} सालाना):** **~{ro.inr(sm['fd_maturity'])}** मैच्योरिटी "
            f"(**~{ro.inr(sm['fd_interest'])}** ब्याज; RD से **+{ro.inr(sm['interest_delta_fd_minus_rd'])}**)। [{fd_n}]\n"
            f"- **RD ({ro.inr(sm['rd_monthly_deposit'])}/माह @ {rd_row.rate_text} सालाना):** **~{ro.inr(sm['rd_maturity'])}** मैच्योरिटी "
            f"(**~{ro.inr(sm['rd_interest'])}** ब्याज)। [{rd_n}]"
        ),
        "hinglish": (
            f"**{ro.inr(total_outlay)}**, **{dur_lbl}** (comparison only, advice nahi):\n\n"
            f"- **FD ({fd_row.rate_text} p.a.):** **~{ro.inr(sm['fd_maturity'])}** maturity "
            f"(**~{ro.inr(sm['fd_interest'])}** interest; RD se **+{ro.inr(sm['interest_delta_fd_minus_rd'])}**). [{fd_n}]\n"
            f"- **RD ({ro.inr(sm['rd_monthly_deposit'])}/mo @ {rd_row.rate_text} p.a.):** **~{ro.inr(sm['rd_maturity'])}** maturity "
            f"(**~{ro.inr(sm['rd_interest'])}** interest). [{rd_n}]"
        ),
    }[L]
    if by_month:  # saved month by month, the money for an FD is not there yet: only an RD can take it
        each, rd_sum, fd_sum = ro.inr(sm["rd_monthly_deposit"]), ro.inr(sm["rd_maturity"]), ro.inr(sm["fd_maturity"])
        text = {
            "en": (
                f"An **RD** fits, because you save month by month: **{each} a month** for **{dur_lbl}** at {rd_row.rate_text} p.a. grows to about "
                f"**{rd_sum}**, of which {ro.inr(sm['rd_interest'])} is interest. [{rd_n}]\n\nAn FD needs the whole amount on day one. If you already had "
                f"{ro.inr(total_outlay)} today, an FD at AU's {fd_row.rate_text} p.a. rate for that tenure would grow to about {fd_sum}. [{fd_n}]"
            ),
            "hi": (
                f"आप हर महीने बचत करते हैं, इसलिए **RD** ठीक बैठती है: **{each} हर महीने**, **{dur_lbl}** के लिए, {rd_row.rate_text} सालाना पर लगभग "
                f"**{rd_sum}** हो जाते हैं, जिसमें {ro.inr(sm['rd_interest'])} ब्याज है। [{rd_n}]\n\nFD में पूरी रकम पहले दिन चाहिए। अगर आपके पास आज ही "
                f"{ro.inr(total_outlay)} हों, तो {fd_row.rate_text} सालाना पर FD लगभग {fd_sum} हो जाती है। [{fd_n}]"
            ),
            "hinglish": (
                f"Aap har mahine bachat karte hain, isliye **RD** theek baithti hai: **{each} har mahine**, **{dur_lbl}** ke liye, {rd_row.rate_text} p.a. par "
                f"lagbhag **{rd_sum}** ho jaate hain, jismein {ro.inr(sm['rd_interest'])} interest hai. [{rd_n}]\n\nFD mein poori rakam pehle din chahiye. Agar "
                f"aapke paas aaj hi {ro.inr(total_outlay)} hon, to {fd_row.rate_text} p.a. par FD lagbhag {fd_sum} ho jaati hai. [{fd_n}]"
            ),
        }[L]

    table_card = Card(
        type="table",
        title={"en": f"FD vs RD — {ro.inr(total_outlay)}", "hi": f"FD बनाम RD — {ro.inr(total_outlay)}", "hinglish": f"FD vs RD — {ro.inr(total_outlay)}"}[L],
        data={
            "columns": ["Option", "Rate", "Est. interest", "Est. maturity"],
            "rows": [
                [f"FD (lump sum {ro.inr(total_outlay)})", fd_row.rate_text, f"~{ro.inr(sm['fd_interest'])}", f"~{ro.inr(sm['fd_maturity'])}"],
                [f"RD ({ro.inr(sm['rd_monthly_deposit'])}/mo)", rd_row.rate_text, f"~{ro.inr(sm['rd_interest'])}", f"~{ro.inr(sm['rd_maturity'])}"],
            ],
            "source": {"n": fd_n, "title": fd_t.title, "url": fd_t.url, "effective": rtab.short_date(fd_t.effective)},
        },
    )
    calc_card = Card(type="calc_result", title=res.title, data=so.enrich_calc_result_for_widget(res))

    vres = verify_answer(
        re.sub(r"\[(\d+)\]", r"[S\1]", text),
        extra_texts=[],
        sources={f"S{c.n}": c.quote for c in cites.items},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context={f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items},
        lang=L,
        trusted_numbers=calc_result_numbers(res),
    )
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=[table_card, calc_card],
        verified=vres.ok,
    )


_LOAN_AVG_RATE = re.compile(r"\baverage\s+rate\s+(?:of\s+)?(\d{1,2}(?:\.\d{1,2})?)\s*%", re.I)
_LOAN_RANGE_RATE = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%\s*(?:to|[-–])\s*(\d{1,2}(?:\.\d{1,2})?)\s*%", re.I)
_LOAN_START_RATE = re.compile(r"\b(?:starting|starts?)\s+(?:from|at)\s+(\d{1,2}(?:\.\d{1,2})?)\s*%", re.I)


def emi_without_rate_asked(question: str, search_query: str = "") -> tuple[float, int, str] | None:
    """Return `(principal_inr, months, loan_type)` when EMI is asked with principal & tenure but NO rate."""
    text = f"{question} {search_query}"
    if not _EMI.search(text) or _PREPAY_EXCLUDE.search(text) or part_paid(question):
        return None
    if _PCT.search(question):
        return None
    principal = ro.amount_asked(question)
    months_f = parse_tenure_months(question, search_query, default=None)
    if not principal or principal < 10_000 or is_income(question, principal) or not months_f:
        return None
    months = round(months_f)
    if months < 1 or months > 360:
        return None
    low = text.lower()
    loan_type = "loan"
    for kw, lt in (
        ("personal", "personal"),
        ("home", "home"),
        ("housing", "home"),
        ("car", "car"),
        ("auto", "car"),
        ("vehicle", "car"),
        ("business", "business"),
        ("msme", "business"),
        ("two wheeler", "two_wheeler"),
        ("bike", "two_wheeler"),
        ("tractor", "car"),  # AU lists tractor loans under its vehicle loans
        ("ट्रैक्टर", "car"),
    ):
        if kw in low:
            loan_type = lt
            break
    return principal, months, loan_type


def _extract_loan_rate_from_chunks(chunks: list[Any], loan_type: str) -> tuple[float, Any, Any, str] | None:
    """Pick a published loan rate (average > starting > midpoint/low of range) from matching indexed chunks."""
    type_kw = {
        "personal": ("personal",),
        "home": ("home", "housing"),
        "car": ("car", "auto", "vehicle"),
        "business": ("business", "msme"),
        "two_wheeler": ("two", "wheeler", "bike"),
    }.get(loan_type, ())

    for rc in chunks:
        c = rc.chunk if hasattr(rc, "chunk") else rc
        hay = f"{c.title} {c.url}".lower()
        if type_kw and not any(k in hay for k in type_kw):
            continue
        for s in c.sentences:
            if "overdue" in s.text.lower() or "penalty" in s.text.lower() or "processing" in s.text.lower():
                continue
            if m := _LOAN_AVG_RATE.search(s.text):
                rv = float(m.group(1))
                if 4 <= rv <= 35:
                    return rv, s, c, f"published average rate {rv:.2f}% p.a."
            if m := _LOAN_START_RATE.search(s.text):
                rv = float(m.group(1))
                if 4 <= rv <= 35:
                    return rv, s, c, f"published starting rate {rv:.2f}% p.a."
            if m := _LOAN_RANGE_RATE.search(s.text):
                lo, hi = float(m.group(1)), float(m.group(2))
                if 4 <= lo <= hi <= 35:
                    return lo, s, c, f"published range starting at {lo:.2f}% p.a. (up to {hi:.2f}%)"
    return None


async def build_emi_from_index(
    chunks: list[Any],
    cfg: dict[str, Any],
    ask: tuple[float, int, str],
    question: str,
    lang: Lang,
    *,
    reader: jr.PageReader | None = None,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
) -> Answer | None:
    """Compute EMI using AU's published loan rate found in indexed chunks (strictly cited). Returns None if no rate found."""
    principal, months, loan_type = ask
    found = _extract_loan_rate_from_chunks(chunks, loan_type)
    if not found and reader is not None:
        # Fallback: inspect matching loan pages from ranked_pages or known AU product URL.
        loan_urls = {
            "personal": "https://www.au.bank.in/personal-banking/personal-loan",
            "home": "https://www.au.bank.in/personal-banking/home-loan",
            "car": "https://www.au.bank.in/personal-banking/vehicle-loan/car-loan",
        }
        candidates = [*extra_urls]
        if loan_type in loan_urls:
            candidates.append(loan_urls[loan_type])
        seen: set[str] = set()
        for url in candidates:
            if not url or url in seen:
                continue
            seen.add(url)
            page_chunks = await reader.chunks(url)
            if page_chunks:
                found = _extract_loan_rate_from_chunks(page_chunks, loan_type)
                if found:
                    break
    # What AU charged on this loan type last quarter (its ROI disclosure): the customer's rate isn't known, so the answer
    # leads with the EMI at the lowest and the highest rate; the product page's rate, or the average, is the typical case.
    period, roi = await loan_rates.table(reader, cfg) if reader is not None else ("", [])
    row = loan_rates.row_for(roi, loan_type, cfg)
    if row:  # AU's dated table, not a product page's round figure ("an average rate of 18%"), so every answer uses one average
        found = (row.average, row.sentence, row.chunk, "average")
    if not found:
        return None
    rate, sentence, chunk, _rate_note = found
    cites = jr.Cites()
    n = cites.add(sentence, chunk)
    L = lang.value
    res = run_tool(
        "calc_emi",
        {
            "principal": principal,
            "annual_rate_pct": rate,
            "months": months,
        },
    )
    sm = res.summary
    dur_lbl = _format_duration_short(months, L)
    lt_lbl = loan_type.replace("_", " ")
    text = {
        "en": (
            f"Estimated EMI: **~{ro.inr(sm['emi'])}/month** for **{ro.inr(principal)}** over **{dur_lbl}** "
            f"at AU's published **{rate:.2f}% p.a.** [{n}] (interest **~{ro.inr(sm['total_interest'])}**, total **~{ro.inr(sm['total_payable'])}**). "
            "Adjust the slider below for your sanctioned rate."
        ),
        "hi": (
            f"अनुमानित EMI: **~{ro.inr(sm['emi'])}/माह** — **{ro.inr(principal)}**, **{dur_lbl}**, AU की दर **{rate:.2f}%** सालाना [{n}] "
            f"(ब्याज **~{ro.inr(sm['total_interest'])}**, कुल **~{ro.inr(sm['total_payable'])}**)। अपनी दर के लिए स्लाइडर बदलें।"
        ),
        "hinglish": (
            f"Est. EMI: **~{ro.inr(sm['emi'])}/month** — **{ro.inr(principal)}**, **{dur_lbl}**, AU published rate **{rate:.2f}% p.a.** [{n}] "
            f"(interest **~{ro.inr(sm['total_interest'])}**, total **~{ro.inr(sm['total_payable'])}**). Apni rate ke liye slider badlein."
        ),
    }[L]
    trusted = calc_result_numbers(res)
    if row and period and row.low < row.high:
        ends = [run_tool("calc_emi", {"principal": principal, "annual_rate_pct": r, "months": months}) for r in (row.low, row.high)]
        for e in ends:
            trusted = trusted | calc_result_numbers(e)
        trusted |= {float(x) for x in re.findall(r"\d+", period)} | {
            2000.0 + int(x) for x in re.findall(r"['’](\d{2})\b", period)
        }  # the quarter heads the same table
        lo, hi = (ro.inr(e.summary["emi"]) for e in ends)
        k = cites.add(row.sentence, row.chunk)
        name = re.sub(r"\s+loans?$", "", loan_rates.name_for(loan_type, row, cfg), flags=re.I)
        avg = found[3] == "average" or "average" in found[3]
        basis = {
            "en": "the average" if avg else "AU's published rate",
            "hi": "औसत दर" if avg else "AU की दर",
            "hinglish": "Average rate" if avg else "AU ke published rate",
        }[L]
        period_hi, period_hing = period.replace(" to ", " से "), period.replace(" to ", " se ")
        text = {
            "en": (
                f"Your EMI for **{ro.inr(principal)}** over **{dur_lbl}** would be about **{lo} to {hi} a month**, depending on the rate AU approves for you: "
                f"AU charged **{row.low:.2f}% to {row.high:.2f}% p.a.** on {name} loans from {period} [{k}].\n\n"
                f"At {basis}, **{rate:.2f}%** [{n}], it is about **{ro.inr(sm['emi'])}/month** (interest {ro.inr(sm['total_interest'])}, "
                f"total {ro.inr(sm['total_payable'])}). Your rate is set when the loan is approved; move the slider to try yours."
            ),
            "hi": (
                f"**{ro.inr(principal)}** के लोन पर **{dur_lbl}** के लिए आपकी EMI लगभग **{lo} से {hi} हर महीने** होगी, जो आपको मिली दर पर निर्भर है: "
                f"AU ने {period_hi} के बीच {name} लोन पर **{row.low:.2f}% से {row.high:.2f}%** सालाना ब्याज लिया [{k}]।\n\n"
                f"{basis} **{rate:.2f}%** [{n}] पर यह लगभग **{ro.inr(sm['emi'])}/माह** है (ब्याज {ro.inr(sm['total_interest'])}, "
                f"कुल {ro.inr(sm['total_payable'])})। आपकी दर लोन मंज़ूर होने पर तय होती है; अपनी दर के लिए स्लाइडर बदलें।"
            ),
            "hinglish": (
                f"**{ro.inr(principal)}** ke loan par **{dur_lbl}** ke liye aapki EMI lagbhag **{lo} se {hi} per month** hogi, jo aapke approved rate par depend karti hai: "
                f"AU ne {period_hing} ke beech {name} loans par **{row.low:.2f}% se {row.high:.2f}% p.a.** charge kiya [{k}].\n\n"
                f"{basis} **{rate:.2f}%** [{n}] par yeh lagbhag **{ro.inr(sm['emi'])}/month** hai (interest {ro.inr(sm['total_interest'])}, "
                f"total {ro.inr(sm['total_payable'])}). Aapka rate loan approve hone par tay hota hai; apna rate slider se try karein."
            ),
        }[L]

    calc_card = Card(
        type="calc_result",
        title=res.title,
        data=so.enrich_calc_result_for_widget(res, interactive_kind="emi"),
    )
    vres = verify_answer(
        re.sub(r"\[(\d+)\]", r"[S\1]", text),
        extra_texts=[],
        sources={f"S{c.n}": c.quote for c in cites.items},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context={f"S{c.n}": f"{c.title} {c.section} {c.url} {lt_lbl} loan" for c in cites.items},  # each source was picked for this loan type
        lang=L,
        trusted_numbers=trusted,
    )

    actions: list[ActionButton] = []
    for kw, aid in (("car", "emi_car"), ("personal", "emi_personal"), ("bike", "emi_two_wheeler"), ("two", "emi_two_wheeler")):
        if kw in lt_lbl:
            b = button(cfg, aid, L, kind="secondary")
            if b:
                actions.append(b)
                break

    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=[calc_card],
        actions=actions,
        verified=vres.ok,
    )


async def build_emi(
    cfg: dict[str, Any],
    ask: tuple[float, float, int],
    question: str,
    lang: Lang,
    *,
    trusted_link: Any = lambda _u: True,
) -> Answer:
    """Deterministic reducing-balance EMI calculation with interactive `calc_result` card."""
    principal, rate, months = ask
    L = lang.value
    res = run_tool(
        "calc_emi",
        {
            "principal": principal,
            "annual_rate_pct": rate,
            "months": months,
        },
    )
    sm = res.summary
    dur_lbl = _format_duration_short(months, L)
    text = {
        "en": (
            f"Estimated EMI: **~{ro.inr(sm['emi'])}/month** for **{ro.inr(principal)}** at **{rate:.2f}% p.a.** "
            f"over **{dur_lbl}** (interest **~{ro.inr(sm['total_interest'])}**, total **~{ro.inr(sm['total_payable'])}**)."
        ),
        "hi": (
            f"अनुमानित EMI: **~{ro.inr(sm['emi'])}/माह** — **{ro.inr(principal)}**, **{rate:.2f}%** सालाना, **{dur_lbl}** "
            f"(ब्याज **~{ro.inr(sm['total_interest'])}**, कुल **~{ro.inr(sm['total_payable'])}**)."
        ),
        "hinglish": (
            f"Est. EMI: **~{ro.inr(sm['emi'])}/month** — **{ro.inr(principal)}**, **{rate:.2f}% p.a.**, **{dur_lbl}** "
            f"(interest **~{ro.inr(sm['total_interest'])}**, total **~{ro.inr(sm['total_payable'])}**)."
        ),
    }[L]

    calc_card = Card(
        type="calc_result",
        title=res.title,
        data=so.enrich_calc_result_for_widget(res, interactive_kind="emi"),
    )
    vres = verify_answer(
        text,
        extra_texts=[],
        sources={},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        require_citation=False,
        lang=L,
        trusted_numbers=calc_result_numbers(res),
    )

    actions: list[ActionButton] = []
    q_low = question.lower()
    for kw, aid in (("car", "emi_car"), ("personal", "emi_personal"), ("bike", "emi_two_wheeler"), ("two", "emi_two_wheeler")):
        if kw in q_low:
            b = button(cfg, aid, L, kind="secondary")
            if b:
                actions.append(b)
                break

    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        cards=[calc_card, loan_tenure_table(principal, rate, months, bool(_SHORT_LOAN.search(question)), lang)[0]],
        actions=actions,
        verified=vres.ok,
    )


# ------------------------------------------------------------------------------------------ monthly income from an FD
# "I have ₹15 lakh and want monthly income": a lump sum that should pay out every month. The answer is AU's own FD
# table turned into the monthly amount each tenure pays (regular and senior columns), worked out from the published
# card rate with the RBI discounted-monthly method, never a rate typed into code or the prompt.

_INCOME = re.compile(
    r"\b(income|payouts?|pay\s*-?outs?|pension|monthly\s+interest|interest\s+(?:every|each|per)\s+month|"
    r"kamai|aamdani|aay)\b|आय|आमदनी|कमाई|पेंशन|मासिक\s+ब्याज",
    re.I,
)
_REGULAR_INCOME = re.compile(r"\bregular\s+(income|payouts?)\b|\bmonthly\s+(income|payouts?)\b", re.I)
# "deposit ₹10,000 every month" is a recurring deposit, not income from a lump sum
_INSTALMENT_SAVE = re.compile(
    r"\b(deposit|invest|save|put|jama|daal)\w*\s+(?:rs\.?\s*|₹\s*|inr\s*)?[\d,.]+\s*(?:k|thousand|lakhs?|lacs?|crores?|cr)?\s+(?:every|each|per|a|har)\s+(?:month|mahine)",
    re.I,
)


# "I want to earn monthly", "har mahine kamana hai": earning every month from a sum is asking for a monthly income
_EARN = re.compile(r"\b(earn\w*|kama\w*|get\s+paid)\b|कमा", re.I)


def monthly_income_asked(question: str, search_query: str = "") -> tuple[float, float | None] | None:
    """`(lump_sum_inr, months or None)` when the customer wants a monthly income from an amount they already have."""
    if not ((_MONTHLY_WORD.search(question) and (_INCOME.search(question) or _EARN.search(question))) or _REGULAR_INCOME.search(question)):
        return None
    if _EMI.search(question) or _LOAN.search(question) or _RD.search(question) or _INSTALMENT_SAVE.search(question):
        return None
    if _SPECIAL_EXCLUDE.search(question):
        return None
    amount = ro.amount_asked(question)
    if not amount or amount < 10_000 or amount >= rtab.RETAIL_FD_MAX_EXCLUSIVE:
        return None
    months = parse_tenure_months(question, search_query, default=None)
    return amount, months


_INCOME_FOLLOWUP = re.compile(
    r"\b(earn|get|receive|income|payouts?|max(imum)?|highest|best|most|senior|regular|tenure|months?|years?|calculate|how\s+much|kitna|kitni)\b"
    r"|ज़्यादा|ज्यादा|कितना|कितनी|वरिष्ठ",
    re.I,
)


def monthly_income_followup(question: str, search_query: str, prev_amount: float | None, prev_payout: str | None) -> tuple[float, float | None] | None:
    """A follow-up to a monthly-income answer ("I'm not a senior, how much max can I earn?", "and for 2 years?"):
    the remembered amount, and a tenure if this turn names one. A new amount, or another product, starts afresh."""
    if prev_payout != "monthly" or not prev_amount:
        return None
    if ro.amount_asked(question) or _EMI.search(question) or _LOAN.search(question) or _RD.search(question) or _SAVINGS.search(question):
        return None
    if not _INCOME_FOLLOWUP.search(question) or payout_mechanics_asked(question, prev_payout):
        return None
    return prev_amount, parse_tenure_months(question, search_query, default=None)


# How AU pays a monthly-payout FD, in AU's own words: each pattern finds one kind of policy sentence on the FD pages
# (never text written here). Order = order shown.
_PAYOUT_TERMS = [
    re.compile(r"\b(paid out every month|interest to be paid out|opt for (your )?(monthly )?interest)", re.I),
    re.compile(r"\bpayout frequency\b[^.]*\banniversary\b|\banniversary basis\b", re.I),
    re.compile(r"\bmonthly pay\s*-?out\b[^.]*\b(only|available)\b[^.]*\btenures?\b", re.I),
    re.compile(r"\bdiscounted\b[^.]*\b(rates?|rbi)\b", re.I),
    re.compile(r"\bpenalty\b[^.]*\bpremature\b|\bpremature\b[^.]*\bpenalty\b", re.I),
    re.compile(r"\bonly\b[^.]*\bsenior citizens?\b[^.]*\b60\b", re.I),
    re.compile(r"\bTDS\b[^.]*\bapplicable\b[^.]*\binterest\b[^.]*\bexceeds\b", re.I),
]
# Shown under "Important things to know". The anniversary-basis line is left out: read on its own it suggests a monthly
# payout FD pays once a year, which is not what AU's FAQ says ("you can opt for your interest to be paid out every month").
_TERMS_SHOWN = (2, 3, 4, 5, 6)


def _terms_urls(cfg: dict[str, Any]) -> list[str]:
    return list(((cfg.get("rate_tables") or {}).get("fd") or {}).get("terms_urls") or [])


# "will I get it every month?", "when will I get the money?", "how is it paid?"
_PAYOUT_HOW = re.compile(
    r"\b(when|how)\b[^?]{0,50}\b(get|receive|paid|pay|payout|credit\w*|come)\b|\bevery month\b|\b(which|what) date\b|\bfrequency\b"
    r"|\bkab\b|\bkaise\b|कब|कैसे",
    re.I,
)
_HOW_MUCH = re.compile(r"\bhow much\b|\bmax(imum)?\b|\bhighest\b|\bmost\b|\bkitna\b|\bkitni\b|\bcalculate\b|कितना|कितनी", re.I)


def payout_mechanics_asked(question: str, prev_payout: str | None) -> bool:
    """After a monthly-income answer: a question about how / when the payout comes, not about how much."""
    return prev_payout == "monthly" and bool(_PAYOUT_HOW.search(question)) and not _HOW_MUCH.search(question) and not ro.amount_asked(question)


async def _payout_terms_by_kind(reader: Any, urls: list[str]) -> dict[int, tuple[Any, Any]]:
    """AU's own sentence for each `_PAYOUT_TERMS` pattern (keyed by pattern index), first page first."""
    found: dict[int, tuple[Any, Any]] = {}
    for u in dict.fromkeys(x for x in urls if x):
        try:
            chunks = await reader.chunks(u)
        except Exception:  # a page that can't be read only means fewer terms
            chunks = []
        for ch in chunks:
            for sent in ch.sentences:
                if len(sent.text) > 320:
                    continue
                for k, pat in enumerate(_PAYOUT_TERMS):
                    if k not in found and pat.search(sent.text):
                        found[k] = (sent, ch)
        if len(found) == len(_PAYOUT_TERMS):
            break
    return found


def _clean_term(text: str) -> str:
    t = re.sub(r"\s+\d{1,2}\.?\s*$", "", text.strip())  # list numbering stuck to the end ("… basis 12.")
    t = re.sub(r"^[a-z]\)\s*|^\d{1,2}[.)]\s*", "", t)
    t = re.sub(r"\s+as mentioned above\b", "", t, flags=re.I)  # points at a table on AU's page, not in this answer
    return t if t.endswith((".", "!", "?")) else t + "."


def _monthly_payout(amount: float, card_rate: float) -> tuple[float, float]:
    from saarthi.calculators.deposits import discounted_monthly_rate

    # AU publishes its monthly-payout rates as this RBI formula rounded to 2 decimals (5.25% → 5.23%, 7.10% → 7.06%)
    m_rate = round(discounted_monthly_rate(card_rate), 2)
    return m_rate, float(int(amount * m_rate / 1200.0 + 0.5))  # whole rupees, half up


async def build_monthly_income(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: tuple[float, float | None],
    question: str,
    search_query: str,
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
    category: str | None = None,
    followup: bool = False,
    mechanics: bool = False,
) -> Answer | None:
    """`category`: "regular" or "senior" when the customer said which they are (the answer leads with that column)."""
    amount, months = ask
    L = lang.value
    tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    reg = rtab.pick(tables, "fd", "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, "fd", "senior")
    # AU's own monthly-payout table (same effective date) is used as published; without one, the card rate is turned
    # into its monthly equivalent with the RBI discounted method (rounded the way AU publishes it).
    m_reg, m_sen = rtab.pick(tables, "fd", "regular", "monthly"), rtab.pick(tables, "fd", "senior", "monthly")
    same_date = lambda t: t is not None and (not reg.effective or not t.effective or t.effective == reg.effective)  # noqa: E731
    m_reg = m_reg if same_date(m_reg) else None
    m_sen = m_sen if same_date(m_sen) else None
    published = m_reg is not None

    def pay(card_row: Any, pub: Any, mid: float) -> tuple[float | None, Any, float | None]:
        if card_row is None:
            return None, None, None
        pr = pub.at(mid) if pub else None
        if pr:
            return float(int(amount * pr.rate / 1200 + 0.5)), pr, pr.rate
        m_rate, val = _monthly_payout(amount, card_row.rate)
        return val, card_row, m_rate

    rows: list[dict[str, Any]] = []
    for r in reg.rows:
        lo, hi = r.band
        if hi <= 3 + 1e-6:  # monthly payout needs a tenure of more than 3 months
            continue
        mid = (lo + hi) / 2
        reg_pm, r_cite, r_rate = pay(r, m_reg, mid)
        s_card = sen.at(mid) if sen else None
        sen_pm, s_cite, s_rate = pay(s_card, m_sen, mid)
        rows.append({"row": r, "s_row": s_cite, "r_cite": r_cite, "reg": reg_pm, "sen": sen_pm, "m_rate": r_rate, "s_card": s_card, "s_rate": s_rate})
    if not rows:
        return None

    asked_i = next((i for i, x in enumerate(rows) if months and x["row"].band[0] - 1e-6 <= months <= x["row"].band[1] + 1e-6), None)
    senior = category == "senior" and any(x["sen"] for x in rows)
    col = "sen" if senior else "reg"
    best_i = max(range(len(rows)), key=lambda i: rows[i][col] or 0)
    focus_i = asked_i if asked_i is not None else best_i
    focus = rows[focus_i]

    cites = jr.Cites()
    n_rate = cites.add(focus["r_cite"].sentence, focus["r_cite"].chunk)
    n_sen = cites.add(focus["s_row"].sentence, focus["s_row"].chunk) if focus["s_row"] else n_rate
    for item in cites.items:
        if reg.effective:
            item.effective = reg.effective
    kinds = await _payout_terms_by_kind(reader, [reg.url, m_reg.url if m_reg else "", *_terms_urls(cfg), *extra_urls[:5]])
    n_note = cites.add(*kinds[0]) if 0 in kinds else n_rate
    # the TDS sentence that gives only the general limit would mislead a senior citizen, whose limit is higher
    of_others = {6} if category == "senior" and 6 in kinds and not re.search(r"1,00,000|senior", kinds[6][0].text, re.I) else set()
    shown = [(cites.add(*kinds[k]), _clean_term(kinds[k][0].text)) for k in _TERMS_SHOWN if k in kinds and k not in of_others]
    how_lines = "\n".join(f"- {t} [{n}]" for n, t in shown)
    how_head = {"en": "**Important things to know** (AU's terms):", "hi": "**ध्यान रखने वाली बातें** (AU की शर्तें):",
                "hinglish": "**Dhyan rakhne wali baatein** (AU ki terms):"}[L]  # fmt: skip
    how_block = f"\n\n{how_head}\n{how_lines}" if shown else ""

    when = rtab.short_date(reg.effective) if reg.effective else None
    full_when = reg.effective or ""
    tenure = focus["row"].tenure
    rate_word = {"en": "published monthly payout rates" if published else "published FD rates (as monthly payout, RBI discounted method)",
                 "hi": "मासिक-भुगतान दरों" if published else "FD दरों (मासिक भुगतान, RBI डिस्काउंटेड तरीका)",
                 "hinglish": "published monthly payout rates" if published else "published FD rates (monthly payout, RBI discounted method)"}[L]  # fmt: skip
    m_txt = f"{focus['m_rate']:g}%"
    sen_line = (
        {
            "en": f" Eligible senior citizens could receive about **{ro.inr(focus['sen'])}/month** for the same tenure. [{n_sen}]",
            "hi": f" पात्र वरिष्ठ नागरिकों को इसी अवधि पर लगभग **{ro.inr(focus['sen'])}/माह** मिल सकते हैं। [{n_sen}]",
            "hinglish": f" Eligible senior citizens ko isi tenure par lagbhag **{ro.inr(focus['sen'])}/month** mil sakta hai. [{n_sen}]",
        }[L]
        if focus["sen"]
        else ""
    )
    if asked_i is not None:
        fig = {
            "en": f"for **{tenure}** you could receive about **{ro.inr(focus['reg'])}/month** (monthly payout rate **{m_txt}**). [{n_rate}]",
            "hi": f"**{tenure}** के लिए लगभग **{ro.inr(focus['reg'])}/माह** मिल सकते हैं (मासिक-भुगतान दर **{m_txt}**)। [{n_rate}]",
            "hinglish": f"**{tenure}** ke liye lagbhag **{ro.inr(focus['reg'])}/month** mil sakta hai (monthly payout rate **{m_txt}**). [{n_rate}]",
        }[L]
    else:
        fig = {
            "en": f"the highest estimated payout for a regular customer is about **{ro.inr(focus['reg'])}/month**, for **{tenure}** (monthly payout rate **{m_txt}**). [{n_rate}]",
            "hi": f"सामान्य ग्राहक के लिए सबसे ज़्यादा अनुमानित भुगतान लगभग **{ro.inr(focus['reg'])}/माह** है, **{tenure}** के लिए (मासिक-भुगतान दर **{m_txt}**)। [{n_rate}]",
            "hinglish": f"regular customer ke liye sabse zyada estimated payout lagbhag **{ro.inr(focus['reg'])}/month** hai, **{tenure}** ke liye (monthly payout rate **{m_txt}**). [{n_rate}]",
        }[L]
    when_txt = {"en": f" effective **{full_when}**" if full_when else "", "hi": f" ({full_when} से लागू)" if full_when else "",
                "hinglish": f" (effective **{full_when}**)" if full_when else ""}[L]  # fmt: skip
    means = {
        "en": f"**What this means**\n- Your **{ro.inr(amount)}** stays invested and is returned at maturity; only the interest is paid out each month.\n"
        f"- These are estimates for a domestic retail FD below ₹3 crore, before TDS. The table shows every tenure.",
        "hi": f"**इसका मतलब**\n- आपके **{ro.inr(amount)}** FD में जमा रहते हैं और मैच्योरिटी पर वापस मिलते हैं; हर महीने सिर्फ़ ब्याज मिलता है।\n"
        f"- ये ₹3 करोड़ से कम की घरेलू रिटेल FD के अनुमान हैं, TDS से पहले। हर अवधि तालिका में है।",
        "hinglish": f"**Iska matlab**\n- Aapke **{ro.inr(amount)}** FD mein jama rehte hain aur maturity par wapas milte hain; har mahine sirf interest milta hai.\n"
        f"- Yeh ₹3 crore se kam ki domestic retail FD ke estimates hain, TDS se pehle. Har tenure table mein hai.",
    }[L]
    text = {
        "en": (
            f"You can earn a regular monthly income by placing your **{ro.inr(amount)}** in an AU **monthly payout Fixed Deposit**. "
            f"AU pays the interest out every month instead of adding it at maturity. [{n_note}]\n\n"
            f"Based on AU's {rate_word}{when_txt}, {fig}{sen_line}\n\n{means}"
        ),
        "hi": (
            f"अपने **{ro.inr(amount)}** को AU की **मासिक ब्याज (monthly payout) FD** में रखकर आप हर महीने नियमित आय पा सकते हैं। "
            f"इसमें ब्याज मैच्योरिटी पर जुड़ने के बजाय हर महीने मिलता है। [{n_note}]\n\n"
            f"AU की {rate_word}{when_txt} के आधार पर {fig}{sen_line}\n\n{means}"
        ),
        "hinglish": (
            f"Apne **{ro.inr(amount)}** ko AU ki **monthly payout FD** mein rakhkar aap har mahine regular income le sakte hain. "
            f"Isme interest maturity par judne ke bajaye har mahine milta hai. [{n_note}]\n\n"
            f"AU ki {rate_word}{when_txt} ke hisaab se {fig}{sen_line}\n\n{means}"
        ),
    }[L]
    ask_more = {
        "en": "\n\nDo you need the income for a specific period, and are you eligible for senior-citizen rates? Tell me and I'll narrow it down.",
        "hi": "\n\nक्या आपको किसी तय अवधि के लिए आय चाहिए, और क्या आप वरिष्ठ नागरिक दरों के पात्र हैं? बताइए, मैं अनुमान और सटीक कर दूँगा।",
        "hinglish": "\n\nKya aapko kisi fixed period ke liye income chahiye, aur kya aap senior citizen rates ke eligible hain? Bataiye, main estimate aur narrow kar dunga.",
    }[L]
    chips = {
        "en": ["How much will I get for 2 years?", "I'm a senior citizen, how much will I get?", "How much to deposit for ₹50,000 monthly income?"],
        "hi": ["2 साल की FD पर कितना मिलेगा?", "मैं वरिष्ठ नागरिक हूँ, कितना मिलेगा?", "₹50,000 मासिक आय के लिए कितना जमा करना होगा?"],
        "hinglish": ["2 saal ke liye kitna milega?", "Main senior citizen hoon, kitna milega?", "₹50,000 monthly income ke liye kitna deposit karun?"],
    }[L]

    if category or followup:
        val = focus[col]
        other = focus["sen"] if not senior else focus["reg"]
        who = {
            "en": "As a senior citizen" if senior else "As a regular (non-senior) customer" if category == "regular" else "For a regular customer",
            "hi": "वरिष्ठ नागरिक के रूप में" if senior else "सामान्य (गैर-वरिष्ठ) ग्राहक के रूप में",
            "hinglish": "Senior citizen ke taur par" if senior else "Regular (non-senior) customer ke taur par",
        }[L]
        if asked_i is not None:
            lead = {
                "en": f"{who}, **{ro.inr(amount)}** in an AU monthly payout FD for **{tenure}** pays about **~{ro.inr(val)}/month**. [{n_sen if senior else n_rate}]",
                "hi": f"{who}, **{ro.inr(amount)}** की AU मासिक ब्याज FD (**{tenure}**) पर लगभग **~{ro.inr(val)}/माह** मिलेंगे। [{n_sen if senior else n_rate}]",
                "hinglish": f"{who}, **{ro.inr(amount)}** ki AU monthly payout FD (**{tenure}**) par lagbhag **~{ro.inr(val)}/month** milega. [{n_sen if senior else n_rate}]",
            }[L]
        else:
            lead = {
                "en": f"{who}, the most you can earn on **{ro.inr(amount)}** in an AU monthly payout FD is about **~{ro.inr(val)}/month**, for **{tenure}**{(' (based on rates effective **' + full_when + '**)') if full_when else ''}. [{n_sen if senior else n_rate}]",
                "hi": f"{who}, AU मासिक ब्याज FD में **{ro.inr(amount)}** पर आप ज़्यादा से ज़्यादा लगभग **~{ro.inr(val)}/माह** कमा सकते हैं, **{tenure}** के लिए। [{n_sen if senior else n_rate}]",
                "hinglish": f"{who}, AU monthly payout FD mein **{ro.inr(amount)}** par aap maximum lagbhag **~{ro.inr(val)}/month** kama sakte hain, **{tenure}** ke liye. [{n_sen if senior else n_rate}]",
            }[L]
        tail = ""
        if other and not senior and category == "regular":
            tail = {"en": f" Senior-citizen rates do not apply to you (they would pay ~{ro.inr(other)}).", "hi": "", "hinglish": ""}[L]
        text = lead + tail + {"en": " The table shows every tenure.", "hi": " हर अवधि तालिका में है।", "hinglish": " Har tenure table mein hai."}[L]

    if mechanics:
        fig = focus["sen" if senior else "reg"]
        lead = {
            "en": f"Yes: with an AU monthly payout FD the interest is paid out to you every month instead of at maturity. [{n_note}]",
            "hi": f"हाँ: AU मासिक ब्याज FD में ब्याज मैच्योरिटी के बजाय हर महीने आपको मिलता है। [{n_note}]",
            "hinglish": f"Haan: AU monthly payout FD mein interest maturity ke bajaye har mahine aapko milta hai. [{n_note}]",
        }[L]
        amt_line = {
            "en": f"On **{ro.inr(amount)}** that is about **~{ro.inr(fig)}** a month for **{tenure}**. [{n_sen if senior else n_rate}]",
            "hi": f"**{ro.inr(amount)}** पर **{tenure}** के लिए यह लगभग **~{ro.inr(fig)}** हर महीने है। [{n_sen if senior else n_rate}]",
            "hinglish": f"**{ro.inr(amount)}** par **{tenure}** ke liye yeh lagbhag **~{ro.inr(fig)}** har mahine hai. [{n_sen if senior else n_rate}]",
        }[L]
        text = f"{lead}{how_block}\n\n{amt_line}"
    elif not followup:
        text = text + how_block + (ask_more if asked_i is None and not category else "")

    has_sen = any(x["sen"] for x in rows)
    cols = {
        "en": ["FD tenure", "Regular customer", "Senior citizen"],
        "hi": ["FD अवधि", "सामान्य ग्राहक", "वरिष्ठ नागरिक"],
        "hinglish": ["FD tenure", "Regular customer", "Senior citizen"],
    }[L][: 3 if has_sen else 2]
    table_rows = [
        {"cells": [x["row"].tenure, f"~{ro.inr(x['reg'])}"] + ([f"~{ro.inr(x['sen'])}" if x["sen"] else "—"] if has_sen else []), "highlight": i == focus_i}
        for i, x in enumerate(rows)
    ]
    notes = {
        "en": [
            (
                f"Monthly amount = {ro.inr(amount)} × AU's published monthly-payout rate for each tenure ÷ 12. Estimates before TDS."
                if published
                else f"Monthly amount = {ro.inr(amount)} × the monthly-payout equivalent of AU's quarterly card rate (RBI discounted method, as AU publishes it). Estimates before TDS."
            ),
            "Monthly payout is available for tenures of more than 3 months; the senior column applies to resident senior citizens.",
            "General information from AU's published rates, not personalised financial advice; the rate that applies is the one on the day you book.",
        ],
        "hi": [
            (
                f"मासिक राशि = {ro.inr(amount)} × उस अवधि की AU की मासिक-भुगतान दर ÷ 12। TDS से पहले का अनुमान।"
                if published
                else f"मासिक राशि = {ro.inr(amount)} × AU की तिमाही कार्ड दर के बराबर मासिक दर (RBI डिस्काउंटेड तरीका)। TDS से पहले का अनुमान।"
            ),
            "मासिक भुगतान 3 महीने से ज़्यादा की अवधि पर मिलता है; वरिष्ठ नागरिक कॉलम निवासी वरिष्ठ नागरिकों के लिए है।",
            "यह AU की दरों पर आधारित सामान्य जानकारी है, निजी सलाह नहीं; FD बुक करने के दिन की दर लागू होती है।",
        ],
        "hinglish": [
            (
                f"Monthly amount = {ro.inr(amount)} × us tenure ki AU published monthly-payout rate ÷ 12. TDS se pehle ka estimate."
                if published
                else f"Monthly amount = {ro.inr(amount)} × AU ki quarterly card rate ka monthly-payout equivalent (RBI discounted method). TDS se pehle ka estimate."
            ),
            "Monthly payout 3 mahine se zyada ki tenure par milta hai; senior column resident senior citizens ke liye hai.",
            "Yeh AU ki published rates par general information hai, personal financial advice nahi; booking ke din ki rate lagti hai.",
        ],
    }[L]
    title = {"en": f"Estimated monthly income by FD tenure — {ro.inr(amount)}", "hi": f"FD अवधि के अनुसार अनुमानित मासिक आय — {ro.inr(amount)}",
             "hinglish": f"FD tenure ke hisaab se monthly income — {ro.inr(amount)}"}[L]  # fmt: skip
    table_card = Card(
        type="table",
        title=title,
        data={
            "columns": cols,
            "rows": table_rows,
            "notes": notes,
            "source": {"n": n_rate, "title": (m_reg or reg).title, "url": (m_reg or reg).url, "effective": when},
        },
    )

    calc_months = min(120.0, max(focus["row"].band[1], 3.5)) if months is None else months
    own = senior and focus["s_card"] is not None  # the card shows the same person's rate as the answer
    res = run_tool(
        "calc_fd_payout",
        {
            "principal": amount,
            "months": calc_months,
            "quarterly_rate_pct": focus["s_card"].rate if own else focus["row"].rate,
            "monthly_rate_pct": focus["s_rate"] if own else focus["m_rate"],  # the same monthly rate as the table (published, or RBI method)
            "payout": "monthly",
            "category": "senior" if own else "regular",
            "tenure_band": tenure,
        },
    )
    calc_card = Card(type="calc_result", title=res.title, data=so.enrich_calc_result_for_widget(res))

    trusted = calc_result_numbers(res)
    for x in rows:
        for v in (x["reg"], x["sen"]):
            if v:
                trusted |= {float(round(v)), round(v, 2)}
    trusted |= {float(amount), rtab.RETAIL_FD_MAX_EXCLUSIVE, 3.0}  # "below ₹3 crore": the retail FD limit
    for num in re.findall(r"\d+", full_when):  # the table's own effective date
        trusted.add(float(num))
    vres = verify_answer(
        re.sub(r"\[(\d+)\]", r"[S\1]", text),
        extra_texts=[],
        sources={f"S{c.n}": c.quote for c in cites.items},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context={f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items},
        lang=L,
        trusted_numbers=trusted,
    )
    actions = [b for b in (button(cfg, "open_fd", L, kind="primary"),) if b]
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=[table_card, calc_card],
        actions=actions,
        verified=vres.ok,
        followups=chips if not (mechanics or followup or category) else [],
    )


# ------------------------------------------------------------------------------------------ deposit needed for an income
# "I want ₹2 lakh a month as interest, how much should I keep in an FD?": the reverse of the monthly-income answer. The
# amount is the income wanted; the answer is the deposit each tenure needs at AU's published monthly-payout rates. A
# deposit of ₹3 crore or more is not a retail FD, so AU's bulk monthly-payout table (amount slabs) is used for it.

_TARGET_DEPOSIT = re.compile(
    r"\bhow\s+much\s+(?:money\s+|amount\s+|capital\s+|corpus\s+|principal\s+)?(?:should|do|would|will|must|shall|to|need)\b[^?.]{0,40}"
    r"\b(keep|deposit|invest|put|park|place|book|need)\b"
    r"|\bhow\s+(?:much|big)\s+(?:an?\s+)?(?:fd|deposit|investment|corpus|capital|principal)\b"
    r"|\bwhat\s+(?:amount|principal|corpus|sum|deposit)\b"
    r"|\b(?:fd|deposit|investment|principal|corpus)\s+(?:amount|size|rakam)\b[^?.]{0,30}\bkitn[aie]\b"
    r"|\bkitn[aie]\s+(?:paisa|paise|amount|rupa?ye?|rakam|fd)?\s*(?:fd\s+(?:mein|me)\s+)?(?:rakh|jama|invest|daal|dal|laga|deposit)\w*"
    r"|\b(?:rakh|jama|invest|daal|laga|deposit)\w*\b[^?.]{0,20}\bkitn[aie]\b"
    r"|\bamount\b[^?.]{0,25}\bkitn[aie]\b|\bkitn[aie]\b[^?.]{0,25}\bamount\b"
    r"|कितना\s+(?:पैसा\s+)?(?:जमा|निवेश|रख)|(?:जमा|निवेश)\s+राशि\s+कितनी|कितनी\s+(?:बड़ी\s+)?(?:एफ़?डी|FD|रकम|राशि)|(?<![a-z])kitn[iae]\s+(?:ki\s+)?fd\b",
    re.I,
)
_TARGET_WANT = re.compile(
    r"\b(want|need|require|wish|get|earn|receive|generate|chahiye|chahte|chahta|chahti|chaiye|milna|mile|paana|kamana|kamane)\b|चाहिए|चाहता|चाहती|कमाना|कमाने|पाना|पाने|मिले",
    re.I,
)
_TARGET_INCOME = re.compile(r"\b(income|interest|payouts?|pension|byaj|kamai|returns?)\b|ब्याज|आय|कमाई", re.I)
# "how much interest will I get…", "kitna interest milega": the income is what is asked, not the deposit
_ASKS_INCOME = re.compile(
    r"\bhow\s+much\s+(?:monthly\s+)?(interest|income|returns?|payout|will\s+i\s+(?:get|earn|receive))\b"
    r"|\bkitn[aie]\s+(?:\w+\s+)?(milega|milegi|milta|milti|kama\w*|interest|byaj|income|return)",
    re.I,
)
# "₹15 lakh ko FD mein…", "deposit ₹15 lakh…": the amount is the deposit
_AMOUNT_IS_DEPOSIT = re.compile(
    r"\b(keep|deposit|invest|put|park|place|book|have|rakh\w*|jama)\s+(?:rs\.?\s*|₹\s*|inr\s*)?\d"
    r"|\d[\d,.]*\s*(?:k|thousand|lakhs?|lacs?|crores?|cr)?\s*(?:rs\.?|rupees?|rupa?ye?)?\s*(?:ko|ki|ka)\s+(?:ek\s+)?(?:fd|fixed)"
    r"|\d[\d,.]*\s*(?:k|thousand|lakhs?|lacs?|crores?|cr)?\s+(?:in|into)\s+(?:an?\s+)?(?:fd|fixed)",
    re.I,
)
_YEARLY = re.compile(
    r"\b(per\s+(?:year|annum)|yearly|annual(?:ly)?|a\s+year|every\s+year|each\s+year|saal(?:ana)?|salana|p\.\s?a)\b|सालाना|हर\s+साल",
    re.I,
)


def income_target_asked(question: str, search_query: str = "", *, planned: bool = False) -> tuple[float, str] | None:
    """`(income_inr, "month" | "year")` when the customer names the income they want and asks what to deposit."""
    q = question
    if not (planned or _TARGET_DEPOSIT.search(q)) or _ASKS_INCOME.search(q) or _AMOUNT_IS_DEPOSIT.search(q):
        return None
    if _EMI.search(q) or _LOAN.search(q) or _RD.search(q) or _INSTALMENT_SAVE.search(q) or _SPECIAL_EXCLUDE.search(q):
        return None
    if not (planned or _TARGET_INCOME.search(q) or _REGULAR_INCOME.search(q) or (_MONTHLY_WORD.search(q) and _TARGET_WANT.search(q))):
        return None
    target = ro.amount_asked(q)
    if not target or target < 100:
        return None
    period = "year" if _YEARLY.search(q) and not _MONTHLY_WORD.search(q) else "month"
    return target, period


_BULK_MONTHLY = re.compile(r"\bmonthly\s+pay\s*-?outs?\b", re.I)
_BULK_SENIOR_SAME = re.compile(r"\bapplicable\s+to\s+senior\s+citizens?\s+as\s+well\b", re.I)


def _ceil_to(v: float, step: float) -> float:
    import math

    return float(math.ceil(v / step - 1e-9) * step)


def _short_inr(v: float, L: str) -> str:
    """₹3,17,89,000 → "₹3.18 crore"; ₹45,50,000 → "₹45.5 lakh" (rounded up, so it is never short of the income)."""
    for size, unit in ((1e7, {"en": "crore", "hi": "करोड़", "hinglish": "crore"}), (1e5, {"en": "lakh", "hi": "लाख", "hinglish": "lakh"})):
        if v >= size:
            n = _ceil_to(v / size, 0.01)
            return f"₹{n:.2f}".rstrip("0").rstrip(".") + f" {unit[L]}"
    return ro.inr(v)


async def build_income_target(
    reader: jr.PageReader,
    cfg: dict[str, Any],
    ask: tuple[float, str],
    question: str,
    search_query: str,
    lang: Lang,
    *,
    extra_urls: list[str] | tuple[str, ...] = (),
    trusted_link: Any = lambda _u: True,
    category: str | None = None,
) -> Answer | None:
    from saarthi.calculators.deposits import discounted_monthly_rate

    income, period = ask
    monthly = income if period == "month" else income / 12.0
    L = lang.value
    tables = await rtab.tables_for(reader, cfg, "fd", extra_urls)
    reg = rtab.pick(tables, "fd", "regular")
    if not reg:
        return None
    sen = rtab.pick(tables, "fd", "senior")
    m_reg, m_sen = rtab.pick(tables, "fd", "regular", "monthly"), rtab.pick(tables, "fd", "senior", "monthly")
    same_date = lambda t: t is not None and (not reg.effective or not t.effective or t.effective == reg.effective)  # noqa: E731
    m_reg = m_reg if same_date(m_reg) else None
    m_sen = m_sen if same_date(m_sen) else None

    # AU's bulk (≥ ₹3 crore) monthly-payout table: non-financial depositors, premature withdrawal allowed
    bulk_url = ((cfg.get("rate_tables") or {}).get("fd_bulk") or {}).get("url")
    bulk, bulk_sents, senior_same = None, {}, None
    if bulk_url:
        try:
            b_chunks = await reader.chunks(bulk_url)
        except Exception:  # an unreadable bulk page only means no figure above ₹3 crore
            b_chunks = []
        cands = [t for t in rtab.discover_bulk_fd(b_chunks) if _BULK_MONTHLY.search(t.section) and not re.search(r"\bwithout\b", t.section, re.I)]
        cands.sort(key=lambda t: (bool(re.search(r"non[- ]?financial", t.section, re.I)), len(t.rows)), reverse=True)
        bulk = cands[0] if cands else None
        for ch in b_chunks:
            for s in ch.sentences:
                bulk_sents[s.id] = (s, ch)
                if senior_same is None and _BULK_SENIOR_SAME.search(s.text):
                    senior_same = (s, ch)

    def bulk_at(mid: float) -> dict[str, Any] | None:
        hits = [r for r in (bulk.rows if bulk else []) if r["band"][0] - 1e-6 <= mid <= r["band"][1] + 1e-6]
        return min(hits, key=lambda r: r["band"][1] - r["band"][0]) if hits else None  # "12 months" over "9 months 1 day to <12 months"

    def retail_m(card: Any, pub: Any, mid: float) -> tuple[float | None, Any]:
        pr = pub.at(mid) if pub else None
        if pr:
            return pr.rate, pr
        cr = card.at(mid) if card else None
        return (round(discounted_monthly_rate(cr.rate), 2), cr) if cr else (None, None)

    def need(r_rate: float | None, b_row: dict[str, Any] | None) -> dict[str, Any] | None:
        """The smallest deposit that pays `monthly`: a retail FD below ₹3 crore, else the bulk slab it falls in."""
        out: list[dict[str, Any]] = []
        if r_rate:
            d = _ceil_to(monthly * 1200 / r_rate, 1000)
            if d < rtab.RETAIL_FD_MAX_EXCLUSIVE:
                out.append({"dep": d, "rate": r_rate, "bulk": False})
        for (lo, hi), rate in ((b_row or {}).get("rates") or {}).items():
            if rate:
                d = max(_ceil_to(monthly * 1200 / rate, 1000), lo)
                if hi is None or d <= hi:
                    out.append({"dep": d, "rate": rate, "bulk": True, "row": b_row})
        return min(out, key=lambda x: x["dep"]) if out else None

    def build_rows(base: list[tuple[str, tuple[float, float]]]) -> list[dict[str, Any]]:
        rows = []
        for tenure, (lo, hi) in base:
            if hi <= 3 + 1e-6:  # monthly payout needs a tenure of more than 3 months
                continue
            mid = (lo + hi) / 2
            b_row = bulk_at(mid)
            r_rate, r_cite = retail_m(reg, m_reg, mid)
            s_rate, s_cite = retail_m(sen, m_sen, mid)
            rn = need(r_rate, b_row)
            sn = need(s_rate, b_row if senior_same else None) if (s_rate or senior_same) else None
            if rn:
                rows.append({"tenure": tenure, "band": (lo, hi), "reg": rn, "sen": sn, "r_cite": r_cite, "s_cite": s_cite})
        return rows

    rows = build_rows([(r.tenure, r.band) for r in reg.rows])
    if not rows:
        return None
    if bulk and all(x["reg"]["bulk"] for x in rows):  # all bulk: AU's own bulk tenure bands
        rows = build_rows([(r["tenure"], r["band"]) for r in bulk.rows]) or rows
    senior = category == "senior" and any(x["sen"] for x in rows)
    col = "sen" if senior else "reg"
    focus_i = min((i for i, x in enumerate(rows) if x[col]), key=lambda i: rows[i][col]["dep"])
    focus = rows[focus_i]
    f = focus[col]

    cites = jr.Cites()

    def cite_for(cell: dict[str, Any], retail_cite: Any) -> int:
        if cell["bulk"]:
            sc = bulk_sents.get(cell["row"]["sentence_id"])
            return cites.add(*sc) if sc else 0
        return cites.add(retail_cite.sentence, retail_cite.chunk)

    n_focus = cite_for(f, focus["s_cite"] if senior else focus["r_cite"])
    for item in cites.items:
        if reg.effective and not f["bulk"]:
            item.effective = reg.effective
    other = focus["reg" if senior else "sen"]
    n_other = cite_for(other, focus["r_cite"] if senior else focus["s_cite"]) if other else 0
    n_bulk_sen = cites.add(*senior_same) if (senior_same and any(x["reg"]["bulk"] for x in rows)) else 0
    kinds = await _payout_terms_by_kind(reader, [reg.url, m_reg.url if m_reg else "", *_terms_urls(cfg), *extra_urls[:5]])
    terms = [kinds[0]] if 0 in kinds else []
    n_term = cites.add(*terms[0]) if terms else 0
    ref = lambda n: f" [{n}]" if n else ""  # noqa: E731

    dep, rate = f["dep"], f["rate"]
    pays = float(int(dep * rate / 1200 + 0.5))
    tenure = focus["tenure"]
    goal = {
        "en": f"**{ro.inr(income)} a month**" if period == "month" else f"**{ro.inr(income)} a year** (about {ro.inr(round(monthly))} a month)",
        "hi": f"**{ro.inr(income)} हर महीने**" if period == "month" else f"**{ro.inr(income)} सालाना** (लगभग {ro.inr(round(monthly))} महीना)",
        "hinglish": f"**{ro.inr(income)} har mahine**" if period == "month" else f"**{ro.inr(income)} saalana** (lagbhag {ro.inr(round(monthly))} mahina)",
    }[L]
    who = {
        "en": " as a senior citizen" if senior else "",
        "hi": " वरिष्ठ नागरिक के रूप में" if senior else "",
        "hinglish": " senior citizen ke taur par" if senior else "",
    }[L]
    text = {
        "en": (
            f"To get {goal} as interest from an AU **monthly payout FD**{who}, you would need to deposit about **{_short_inr(dep, L)}** "
            f"({ro.inr(dep)}) for **{tenure}**, the tenure that needs the least, at AU's published monthly-payout rate of **{rate:g}%**.{ref(n_focus)} "
            f"Check: {ro.inr(dep)} × {rate:g}% ÷ 12 ≈ {ro.inr(pays)} a month."
        ),
        "hi": (
            f"AU की **हर महीने ब्याज देने वाली FD** से{who} {goal} ब्याज चाहिए, तो लगभग **{_short_inr(dep, L)}** ({ro.inr(dep)}) जमा करने होंगे। "
            f"यह **{tenure}** की FD पर है, जिसमें सबसे कम रकम लगती है; इस पर AU की दर **{rate:g}%** है।{ref(n_focus)} "
            f"हिसाब: {ro.inr(dep)} × {rate:g}% ÷ 12 ≈ {ro.inr(pays)} महीना।"
        ),
        "hinglish": (
            f"AU ki **monthly payout FD** se{who} {goal} interest ke liye aapko lagbhag **{_short_inr(dep, L)}** ({ro.inr(dep)}) deposit karne honge, "
            f"**{tenure}** ke liye (sabse kam amount wali tenure), AU ki published monthly-payout rate **{rate:g}%** par.{ref(n_focus)} "
            f"Check: {ro.inr(dep)} × {rate:g}% ÷ 12 ≈ {ro.inr(pays)} mahina."
        ),
    }[L]
    if f["bulk"]:
        text += {
            "en": "\n\nThat is **₹3 crore or more**, so it is a bulk FD, not a retail one: the figure uses AU's bulk monthly-payout rates (₹3 crore and above), and AU accepts bulk deposits at its discretion.",
            "hi": "\n\nयह **₹3 करोड़ या उससे ज़्यादा** है, इसलिए यह रिटेल नहीं, बल्क FD होगी: राशि AU की बल्क (₹3 करोड़ और ऊपर) मासिक-भुगतान दरों से निकाली गई है।",
            "hinglish": "\n\nYeh **₹3 crore ya usse zyada** hai, isliye yeh retail nahi, bulk FD hogi: amount AU ki bulk (₹3 crore aur upar) monthly-payout rates se nikala gaya hai.",
        }[L]
        if n_bulk_sen:
            text += {"en": f" AU's bulk rates are the same for senior citizens.{ref(n_bulk_sen)}", "hi": f" AU की बल्क दरें वरिष्ठ नागरिकों के लिए भी यही हैं।{ref(n_bulk_sen)}",
                     "hinglish": f" AU ki bulk rates senior citizens ke liye bhi yahi hain.{ref(n_bulk_sen)}"}[L]  # fmt: skip
    elif other and abs(other["dep"] - dep) >= 1000:
        text += {
            "en": f" {'A regular customer' if senior else 'A senior citizen'} would need about **{_short_inr(other['dep'], L)}**.{ref(n_other)}",
            "hi": f" {'सामान्य ग्राहक' if senior else 'वरिष्ठ नागरिक'} को लगभग **{_short_inr(other['dep'], L)}** चाहिए।{ref(n_other)}",
            "hinglish": f" {'Regular customer' if senior else 'Senior citizen'} ko lagbhag **{_short_inr(other['dep'], L)}** chahiye.{ref(n_other)}",
        }[L]
    if terms:
        text += {"en": f"\n\nAU pays the interest out every month instead of at maturity.{ref(n_term)} The table shows the deposit needed for every tenure.",
                 "hi": f"\n\nइस FD में ब्याज आखिर में नहीं, हर महीने मिलता है।{ref(n_term)} बाकी अवधियों में कितनी रकम लगेगी, यह नीचे टेबल में है।",
                 "hinglish": f"\n\nIsme interest maturity ke bajaye har mahine milta hai.{ref(n_term)} Har tenure ke liye zaroori amount table mein hai."}[L]  # fmt: skip

    has_sen = any(x["sen"] for x in rows) and not all(x["reg"]["bulk"] and x["sen"] and x["sen"]["bulk"] for x in rows)
    cols = {
        "en": ["FD tenure", "Rate", "Deposit", "Senior citizen"],
        "hi": ["FD अवधि", "दर", "जमा राशि", "वरिष्ठ नागरिक"],
        "hinglish": ["FD tenure", "Rate", "Deposit", "Senior citizen"],
    }[L][: 4 if has_sen else 3]
    table_rows = [
        {
            "cells": [x["tenure"], f"{x['reg']['rate']:g}%", _short_inr(x["reg"]["dep"], L)]
            + ([_short_inr(x["sen"]["dep"], L) if x["sen"] else "—"] if has_sen else []),
            "highlight": i == focus_i,
        }
        for i, x in enumerate(rows)
    ]
    any_bulk = any(x["reg"]["bulk"] or (x["sen"] and x["sen"]["bulk"]) for x in rows)
    notes = {
        "en": [
            f"Deposit needed = {ro.inr(round(monthly))} × 12 ÷ AU's published monthly-payout rate for the tenure, rounded up to the next ₹1,000. Before TDS.",
            *(
                [
                    "Deposits of ₹3 crore and above use AU's bulk monthly-payout rates for that amount slab (non-financial depositors, premature withdrawal allowed)."
                ]
                if any_bulk
                else []
            ),
            "Monthly payout is available for tenures of more than 3 months.",
            "General information from AU's published rates, not personalised financial advice; the rate that applies is the one on the day you book.",
        ],
        "hi": [
            f"ज़रूरी राशि = {ro.inr(round(monthly))} × 12 ÷ उस अवधि की AU की मासिक-भुगतान दर, अगले ₹1,000 तक। TDS से पहले।",
            *(["₹3 करोड़ और ऊपर की राशि पर AU की बल्क मासिक-भुगतान दरें (उस स्लैब की) लागू हैं।"] if any_bulk else []),
            "मासिक भुगतान 3 महीने से ज़्यादा की अवधि पर मिलता है।",
            "यह AU की दरों पर आधारित सामान्य जानकारी है, निजी सलाह नहीं; FD बुक करने के दिन की दर लागू होती है।",
        ],
        "hinglish": [
            f"Deposit needed = {ro.inr(round(monthly))} × 12 ÷ us tenure ki AU published monthly-payout rate, agle ₹1,000 tak. TDS se pehle.",
            *(["₹3 crore aur upar ke deposit par AU ki bulk monthly-payout rates (us slab ki) lagti hain."] if any_bulk else []),
            "Monthly payout 3 mahine se zyada ki tenure par milta hai.",
            "Yeh AU ki published rates par general information hai, personal financial advice nahi; booking ke din ki rate lagti hai.",
        ],
    }[L]
    title = {"en": f"FD deposit needed for {ro.inr(round(monthly))} a month", "hi": f"{ro.inr(round(monthly))} मासिक ब्याज के लिए ज़रूरी FD राशि",
             "hinglish": f"{ro.inr(round(monthly))} monthly interest ke liye FD amount"}[L]  # fmt: skip
    src_t = bulk if f["bulk"] and bulk else (m_reg or reg)
    table_card = Card(
        type="table",
        title=title,
        data={"columns": cols, "rows": table_rows, "notes": notes,
              "source": {"n": n_focus, "title": src_t.title, "url": src_t.url, "effective": rtab.short_date(reg.effective) if reg.effective and not f["bulk"] else None}},
    )  # fmt: skip
    cards = [table_card]
    trusted: set[float] = set()
    if not f["bulk"]:  # the payout calculator covers retail FDs (below ₹3 crore)
        res = run_tool(
            "calc_fd_payout",
            {"principal": dep, "months": min(120.0, max(focus["band"][1], 3.5)), "quarterly_rate_pct": (reg.at(sum(focus["band"]) / 2) or reg.rows[0]).rate,
             "monthly_rate_pct": rate, "payout": "monthly", "category": "senior" if senior else "regular", "tenure_band": tenure},
        )  # fmt: skip
        cards.append(Card(type="calc_result", title=res.title, data=so.enrich_calc_result_for_widget(res)))
        trusted |= calc_result_numbers(res)
    for x in rows:
        for c in (x["reg"], x["sen"]):
            if c:
                trusted |= {c["dep"], c["rate"], float(round(c["dep"] / 1e7, 2)), float(round(c["dep"] / 1e5, 2))}
                n_short = float(re.sub(r"[^\d.]", "", _short_inr(c["dep"], L).split()[0]) or 0)
                trusted |= {n_short, n_short * (1e7 if c["dep"] >= 1e7 else 1e5 if c["dep"] >= 1e5 else 1)}  # "₹3.18 crore" = 3,18,00,000
    trusted |= {float(income), float(round(monthly)), pays, 12.0, 3.0, 1000.0}
    for num in re.findall(r"\d+", reg.effective or ""):
        trusted.add(float(num))
    vres = verify_answer(
        re.sub(r"\[(\d+)\]", r"[S\1]", text),
        extra_texts=[],
        sources={f"S{c.n}": c.quote for c in cites.items},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        context={f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items},
        lang=L,
        trusted_numbers=trusted,
    )
    actions = [b for b in (button(cfg, "open_fd", L, kind="primary"),) if b]
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        citations=cites.items,
        cards=cards,
        actions=actions,
        verified=vres.ok,
    )


# ------------------------------------------------------------------------------------------ loan EMI by tenure
# "₹50 lakh loan at 9%, how much will I pay?": the rate is the customer's own, so the answer is the EMI, total interest
# and total payable over the usual tenures for that kind of loan, with the asked tenure highlighted when there is one.

_SHORT_LOAN = re.compile(r"\b(personal|car|auto|vehicle|bike|two[- ]?wheeler|gold|education|consumer)\b|पर्सनल|कार", re.I)
_LONG_YEARS = (5, 10, 15, 20, 25, 30)
_SHORT_YEARS = (1, 2, 3, 4, 5, 7)


def loan_table_asked(question: str, search_query: str = "") -> tuple[float, float, float | None, bool] | None:
    """`(principal, annual_rate_pct, months or None, short_loan)` for a loan amount with a customer-given rate."""
    if not (_LOAN.search(question) or _EMI.search(question)) or _PREPAY_EXCLUDE.search(question):
        return None
    pct = _PCT.search(question)
    principal = ro.amount_asked(question)
    if not pct or not principal or principal < 10_000 or is_income(question, principal):
        return None
    rate = float(pct.group(1))
    if not 1 <= rate <= 40:
        return None
    months = parse_tenure_months(question, search_query, default=None)
    if months is not None and not 1 <= months <= 360:
        months = None
    return principal, rate, months, bool(_SHORT_LOAN.search(f"{question} {search_query}"))


def loan_tenure_table(principal: float, rate: float, months: float | None, short: bool, lang: Lang) -> tuple[Card, list[dict[str, float]]]:
    from saarthi.calculators.loans import _emi_amount

    L = lang.value
    terms = [y * 12 for y in (_SHORT_YEARS if short else _LONG_YEARS)]
    if months and round(months) not in terms:
        terms = sorted({*terms, round(months)})
    data: list[dict[str, float]] = []
    for n in terms:
        emi = _emi_amount(principal, rate, n)
        data.append({"months": n, "emi": emi, "interest": emi * n - principal, "total": emi * n})
    yr = {"en": "years", "hi": "साल", "hinglish": "saal"}[L]
    mo = {"en": "months", "hi": "महीने", "hinglish": "mahine"}[L]

    def lbl(n: int) -> str:
        return f"{n // 12} {yr}" if n % 12 == 0 else f"{n} {mo}"

    cols = {
        "en": ["Tenure", "Monthly EMI", "Total interest", "Total payable"],
        "hi": ["अवधि", "मासिक EMI", "कुल ब्याज", "कुल भुगतान"],
        "hinglish": ["Tenure", "Monthly EMI", "Total interest", "Total payable"],
    }[L]
    rows = [
        {
            "cells": [lbl(int(d["months"])), ro.inr(d["emi"]), ro.inr(d["interest"]), ro.inr(d["total"])],
            "highlight": bool(months) and int(d["months"]) == round(months or 0),
        }
        for d in data
    ]
    notes = {
        "en": [
            f"Reducing-balance EMI at the {rate:g}% p.a. you gave; AU's actual rate and tenure depend on the loan type, your profile and the sanction. General information, not personalised financial advice."
        ],
        "hi": [f"आपकी बताई {rate:g}% सालाना दर पर घटते बैलेंस वाली EMI; AU की असल दर और अवधि लोन के प्रकार, प्रोफ़ाइल और मंज़ूरी पर निर्भर है।"],
        "hinglish": [
            f"Aapki di hui {rate:g}% p.a. rate par reducing-balance EMI; AU ki actual rate aur tenure loan type, profile aur sanction par depend karti hai."
        ],
    }[L]
    title = {"en": f"EMI by loan tenure — {ro.inr(principal)} at {rate:g}% p.a.", "hi": f"अवधि के अनुसार EMI — {ro.inr(principal)}, {rate:g}% सालाना",
             "hinglish": f"Tenure ke hisaab se EMI — {ro.inr(principal)} @ {rate:g}% p.a."}[L]  # fmt: skip
    return Card(type="table", title=title, data={"columns": cols, "rows": rows, "notes": notes}), data


async def build_loan_table(
    cfg: dict[str, Any],
    ask: tuple[float, float, float | None, bool],
    question: str,
    lang: Lang,
    *,
    trusted_link: Any = lambda _u: True,
) -> Answer:
    principal, rate, months, short = ask
    L = lang.value
    card, data = loan_tenure_table(principal, rate, months, short, lang)
    first, last = data[0], data[-1]

    def yrs(d: dict[str, float]) -> str:
        return _format_duration_short(d["months"], L)

    picked = next((d for d in data if months and int(d["months"]) == round(months)), None)
    lead = (
        {
            "en": f"Over **{yrs(picked)}**, your EMI would be about **{ro.inr(picked['emi'])}/month**, with **{ro.inr(picked['interest'])}** total interest.\n\n",
            "hi": f"**{yrs(picked)}** में आपकी EMI लगभग **{ro.inr(picked['emi'])}/माह** होगी, कुल ब्याज **{ro.inr(picked['interest'])}**।\n\n",
            "hinglish": f"**{yrs(picked)}** mein aapki EMI lagbhag **{ro.inr(picked['emi'])}/month** hogi, total interest **{ro.inr(picked['interest'])}**.\n\n",
        }[L]
        if picked
        else ""
    )

    text = {
        "en": (
            f"At **{rate:g}% p.a.** on **{ro.inr(principal)}**, your monthly EMI depends on how long you borrow for: about "
            f"**{ro.inr(first['emi'])}/month** over {yrs(first)}, down to **{ro.inr(last['emi'])}/month** over {yrs(last)}.\n\n"
            f"A longer tenure lowers the EMI but raises the total interest: **{ro.inr(first['interest'])}** over {yrs(first)} "
            f"against **{ro.inr(last['interest'])}** over {yrs(last)}. The table compares each tenure."
        ),
        "hi": (
            f"**{ro.inr(principal)}** पर **{rate:g}%** सालाना दर से आपकी मासिक EMI अवधि पर निर्भर है: {yrs(first)} में लगभग "
            f"**{ro.inr(first['emi'])}/माह**, और {yrs(last)} में **{ro.inr(last['emi'])}/माह**।\n\n"
            f"लंबी अवधि में EMI कम होती है पर कुल ब्याज बढ़ता है: {yrs(first)} में **{ro.inr(first['interest'])}**, "
            f"{yrs(last)} में **{ro.inr(last['interest'])}**। तालिका में हर अवधि की तुलना है।"
        ),
        "hinglish": (
            f"**{ro.inr(principal)}** par **{rate:g}% p.a.** se aapki monthly EMI tenure par depend karti hai: {yrs(first)} mein lagbhag "
            f"**{ro.inr(first['emi'])}/month**, aur {yrs(last)} mein **{ro.inr(last['emi'])}/month**.\n\n"
            f"Lambi tenure mein EMI kam hoti hai par total interest badhta hai: {yrs(first)} mein **{ro.inr(first['interest'])}**, "
            f"{yrs(last)} mein **{ro.inr(last['interest'])}**. Table mein har tenure ka comparison hai."
        ),
    }[L]
    text = lead + text
    mid = picked or data[len(data) // 2]
    res = run_tool("calc_emi", {"principal": principal, "annual_rate_pct": rate, "months": int(mid["months"])})
    calc_card = Card(type="calc_result", title=res.title, data=so.enrich_calc_result_for_widget(res, interactive_kind="emi"))
    trusted = calc_result_numbers(res) | {float(principal), rate}
    for d in data:
        for v in (d["emi"], d["interest"], d["total"]):
            trusted |= {float(round(v)), round(v, 2)}
        trusted |= {float(d["months"]), float(d["months"]) / 12}  # the tenures themselves
    vres = verify_answer(
        text,
        extra_texts=[],
        sources={},
        neighbours={},
        question=question,
        trusted_link=trusted_link,
        require_citation=False,
        lang=L,
        trusted_numbers=trusted,
    )
    return Answer(
        status=AnswerStatus.ANSWERED,
        intent=Intent.INFORMATION,
        lang=lang,
        text=text,
        cards=[card, calc_card],
        verified=vres.ok,
    )
