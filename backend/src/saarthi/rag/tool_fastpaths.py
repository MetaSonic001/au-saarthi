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
from saarthi.rag import rate_overview as ro
from saarthi.rag import rate_tables as rtab
from saarthi.rag import savings_overview as so
from saarthi.rag.tenure import asked_category, asked_tenure
from saarthi.rag.verify import calc_result_numbers, verify_answer

_SAVINGS = re.compile(r"\b(savings?(?:\s+account)?|saving\s+account|bachat(?:\s+khata)?)\b|बचत\s*खात|सेविंग्स?|बचत", re.I)
_FD = re.compile(r"\b(fds?|fixed\s+deposits?|term\s+deposits?)\b|एफडी|सावधि", re.I)
_RD = re.compile(r"\b(rds?|recurring\s+deposits?)\b|आरडी", re.I)
_EMI = re.compile(r"\b(emi|equated\s+monthly\s+instal+ment|monthly\s+instal+ment)\b|ईएमआई|किश्त", re.I)
_LOAN = re.compile(r"\b(loans?|mortgage|home\s+loan|car\s+loan|personal\s+loan|business\s+loan|auto\s+loan|vehicle\s+loan)\b|लोन|ऋण", re.I)
_SPECIAL_EXCLUDE = re.compile(r"\b(non[- ]?callable|green|fcnr|\bnr[eio]\b|nri|rfc|overdraft|lien)\b", re.I)
_PREPAY_EXCLUDE = re.compile(r"\b(pre[- ]?pay|prepayment|part[- ]?pay\w*|foreclos\w*)\b", re.I)
_MONTHLY_WORD = re.compile(r"\b(per\s+month|monthly|every\s+month|a\s+month|\/\s*mo(?:nth)?|mahina|har\s+mahine)\b|हर\s+महीने|प्रति\s+माह", re.I)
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
    r"\b(" + "|".join(_WORD_NUMBERS.keys()) + r")\s+(years?|yrs?|saal|months?|mos?|mahine|mahina|साल|वर्ष|महीने|महीना)\b",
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


def savings_vs_fd_asked(question: str, search_query: str = "") -> tuple[float, float] | None:
    """Return `(balance_inr, months)` when the user asks to compare savings vs FD for an amount (defaults to 12m)."""
    text = f"{question} {search_query}"
    if not (_SAVINGS.search(text) and _FD.search(text)):
        return None
    if _SPECIAL_EXCLUDE.search(question):
        return None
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


def emi_asked(question: str, search_query: str = "") -> tuple[float, float, int] | None:
    """Return `(principal_inr, annual_rate_pct, months)` for explicit EMI questions."""
    text = f"{question} {search_query}"
    if not _EMI.search(text) or _PREPAY_EXCLUDE.search(text):
        return None
    principal = ro.amount_asked(question)
    pct_m = _PCT.search(question)
    months_f = parse_tenure_months(question, search_query, default=None)
    if not principal or principal < 10_000 or not pct_m or not months_f:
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


def _slab_breakdown_text(rows: list[dict[str, Any]]) -> str:
    parts = []
    for r in rows:
        p = r.get("principal") or 0
        rate = r.get("rate_pct")
        interest = r.get("interest") or 0
        if p > 0 and rate is not None:
            parts.append(f"{ro.inr(p)} × {rate:.2f}% = {ro.inr(interest)}")
    return " + ".join(parts)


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
    cat_note = (" (senior citizen)" if use_senior else "") if L == "en" else (" (वरिष्ठ नागरिक)" if use_senior else "") if L == "hi" else (" (senior citizen)" if use_senior else "")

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
            "1 extra day" if extra_days == 1 else f"{extra_days} extra days"
        ) if L == "en" else (
            "1 अतिरिक्त दिन" if extra_days == 1 else f"{extra_days} अतिरिक्त दिन"
        ) if L == "hi" else (
            "1 extra din" if extra_days == 1 else f"{extra_days} extra din"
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
            + f"\n\nPremature FD exit par penalty; est. TDS **~{ro.inr(est_tds)}** ({ro.inr(tds_thr)}/FY se upar). DICGC cover **₹5 lakh** per bank ({excess_str})."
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
            + f"\n\nPremature FD exit has a penalty; est. TDS **~{ro.inr(est_tds)}** (above {ro.inr(tds_thr)}/FY). DICGC covers **₹5 lakh** per bank ({excess_str})."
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
                "hi": "AU की प्रकाशित दरों से कर-पूर्व उदाहरण — सलाह नहीं",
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
    if not _EMI.search(text) or _PREPAY_EXCLUDE.search(text):
        return None
    if _PCT.search(question):
        return None
    principal = ro.amount_asked(question)
    months_f = parse_tenure_months(question, search_query, default=None)
    if not principal or principal < 10_000 or not months_f:
        return None
    months = round(months_f)
    if months < 1 or months > 360:
        return None
    low = text.lower()
    loan_type = "loan"
    for kw, lt in (("personal", "personal"), ("home", "home"), ("housing", "home"), ("car", "car"), ("auto", "car"), ("vehicle", "car"), ("business", "business"), ("msme", "business"), ("two wheeler", "two_wheeler"), ("bike", "two_wheeler")):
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
            f"अनुमानित EMI: **~{ro.inr(sm['emi'])}/माह** — **{ro.inr(principal)}**, **{dur_lbl}**, AU की प्रकाशित दर **{rate:.2f}%** सालाना [{n}] "
            f"(ब्याज **~{ro.inr(sm['total_interest'])}**, कुल **~{ro.inr(sm['total_payable'])}**)। अपनी दर के लिए स्लाइडर बदलें।"
        ),
        "hinglish": (
            f"Est. EMI: **~{ro.inr(sm['emi'])}/month** — **{ro.inr(principal)}**, **{dur_lbl}**, AU published rate **{rate:.2f}% p.a.** [{n}] "
            f"(interest **~{ro.inr(sm['total_interest'])}**, total **~{ro.inr(sm['total_payable'])}**). Apni rate ke liye slider badlein."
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
        context={f"S{c.n}": f"{c.title} {c.section} {c.url}" for c in cites.items},
        lang=L,
        trusted_numbers=calc_result_numbers(res),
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
        cards=[calc_card],
        actions=actions,
        verified=vres.ok,
    )
