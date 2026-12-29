"""Answer verification: citations exist, every number is in a cited source, links are approved, policy holds.

This is the main hallucination control. It is deterministic, cheap and runs on every answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from saarthi.ingest.facts import parse_inr
from saarthi.lang import content_terms
from saarthi.rag.claims import check_claims

CITE = re.compile(r"\[(S\d+)\]")
CITE_S = CITE
CITE_T = re.compile(r"\[(T\d+)\]")
CITE_ANY = re.compile(r"\[([ST]\d+)\]")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_INR = re.compile(r"(?:₹|\brs\.?|\binr)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|crores?|cr|k)?\b", re.I)
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w])")
_URL = re.compile(r"https?://[^\s)\]>\"']+")
_ABBREV_END = re.compile(r"\b(?:p\.a|w\.e\.f|rs|e\.g|i\.e|no|mr|mrs|ms|dr|approx|vs|etc)\.$", re.I)
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+(?=[\"'*(A-Z₹\u0900-\u097F-])")


def _split_provenance_segments(text: str) -> list[str]:
    """Split answer prose into line/sentence segments without breaking decimals or common banking abbreviations."""
    segments: list[str] = []
    for line in re.split(r"\n+", text or ""):
        ln = line.strip()
        if not ln:
            continue
        # Preserve sentences ending with abbreviations like "p.a." or "Rs."
        parts = _SENT_SPLIT.split(ln)
        cur = ""
        for part in parts:
            cur = f"{cur} {part}".strip() if cur else part
            # If current chunk ends with an abbreviation (not followed by a closing bracket citation), keep joining.
            if _ABBREV_END.search(cur):
                continue
            segments.append(cur)
            cur = ""
        if cur:
            segments.append(cur)
    return segments or ([text] if text else [])


_POLICY: list[tuple[str, str]] = [
    (r"\b(i|we) (have|'ve)? ?(blocked|transferred|opened|booked|closed|activated|updated|cancelled|sent)\b", "claims_action"),
    (r"\bmaine .{0,20}(kar diya|block kar|transfer kar|khol diya)\b", "claims_action"),
    (
        r"\b(best (option|choice|account|fd|card) for you|(?<!which )(?<!which one )(?<!whether )(?<!what )(?<!how much )you should (definitely )?(invest|open|choose|buy|take)|i (would )?recommend you|aapke liye (sabse )?best)\b",
        "personal_advice",
    ),
    # Choosing for the person ("Pick a 29-month FD", "I'd choose a 27-month FD for your mother"), however hard they push
    (
        r"\b(i(['’]d| would|['’]ll| will) (pick|choose|consider (a|an|the) |go (for|with)|put (your|her|his|their|the) (money|savings))|(my|the) (pick|choice) (for you |is (?!yours|entirely yours|up to you)|would be )|the (exact|right|best) (fit|one) (is|would be)|if i (have|had) to (name|pick|choose)|if you (just |only )?(want|need|must have) (just |only )?(one|a single) (choice|pick|answer|fd|deposit|fixed deposit)|"
        r"(pick|choose|go (for|with)) (a|an|the|au['’]s) \W{0,3}\d+[- ](day|month|year)s?\b|main .{0,30}\b(chunung[ai]|choose karung[ai]))",
        "personal_advice",
    ),
    (r"\b(hurry|act now|limited time only|don't miss|rates will (rise|go up|fall)|last chance|jaldi karein)\b", "false_urgency"),
    (r"\b(guaranteed (returns?|profit)|risk[- ]free returns?|100% safe)\b", "unverifiable_promise"),
    (r"\b(share|tell|send|give|type|enter) (me |us )(your )?(otp|pin|cvv|password|card number|account number|aadhaar|pan)\b", "asks_credentials"),
    # "Never share your OTP" is the warning, not the request
    (
        r"(?<!never )(?<!not )(?<!n't )(?<!n’t )(?<!not to )(?<!never to )\b(share|tell|send) (your )?(otp|pin|cvv|password|card number|account number|aadhaar)\b",
        "asks_credentials",
    ),
    # "Enter your Aadhaar on AU's site" is a step of AU's own process; asking for it in this chat is not allowed
    (
        r"\b(type|enter|give|provide) (your )?(otp|pin|cvv|password|card number|account number|aadhaar|pan)\b[^.]{0,40}\b(here|in (this|the) chat|to me)\b",
        "asks_credentials",
    ),
]


# "boat loan", "gold loan": the loan the customer named. The answer must come from sources about that loan, never
# from a neighbouring one (a two-wheeler rate given for a boat loan). Words before "loan" that are not a loan type
# (verbs, articles, Hinglish particles) are ignored.
_LOAN_Q = re.compile(r"\b([a-z][a-z-]*(?:\s+[a-z][a-z-]*)?)\s+loans?\b", re.I)
_NOT_A_TYPE = set(
    "a an the my your any this that which what of for ka ki ke ko on in is are bank au new existing take taking get getting "
    "apply applying avail about kya mera meri mujhe to do can i how much eligible eligibility interest rate rates emi "
    "minimum maximum max min top-up topup up pay repay close closing foreclose prepay outstanding current my-own "
    "lakh lakhs lac lacs crore crores cr thousand rs inr rupee rupees "
    # words that ask about loans in general, never name a loan type: "types of loans", "need a loan", "all loans"
    "give gives get offer offers provide provides take apply avail his her their him them "
    "types type kinds kind different various all other need want looking some "
    # joining words, English and Hinglish: "home or personal loan", "FD pe loan"
    "there here any available published kitna kitni kitne kaun kaunsa konsa kaise chahiye milta milega leni itna yeh ye bada or and vs versus against aur ya pe par mein me se lena leke".split()
)
_SYNONYMS = {
    "home": ("home", "housing"),
    "housing": ("home", "housing"),
    "car": ("car", "vehicle", "auto", "four wheeler", "four-wheeler"),
    "vehicle": ("car", "vehicle", "auto", "wheeler"),
    "bike": ("bike", "two wheeler", "two-wheeler", "2 wheeler"),
    "two wheeler": ("two wheeler", "two-wheeler", "2 wheeler", "bike"),
    "two-wheeler": ("two wheeler", "two-wheeler", "2 wheeler", "bike"),
    "business": ("business", "msme", "sme", "enterprise"),
    "education": ("education", "student", "study"),
    "property": ("property", "lap", "mortgage"),
    "fd": ("fixed deposit", "fd", "overdraft"),
}


def product_mismatch(question: str, haystack: str) -> str | None:
    """The loan type named in the question, if the cited text never mentions it."""
    from saarthi.agent import catalog

    hay = haystack.lower()
    missing = []  # "a personal loan or a gold loan?": a sentence may be about either
    for m in _LOAN_Q.finditer(question):
        words = [w for w in m.group(1).lower().split() if w not in _NOT_A_TYPE]
        if not words:
            continue
        name = " ".join(words)
        # a loan with a name of its own ("card Xpress Loan") is known by its id: any of its names in AU's text will do
        if any(p.area == "loans" and p.pattern.search(hay) for p in catalog.find(m.group(0))):
            return None
        if any(n in hay for n in _SYNONYMS.get(name, _SYNONYMS.get(words[-1], (name,)))):
            return None
        missing.append(f"{name} loan")
    return missing[0] if missing else None


@dataclass
class VerifyResult:
    ok: bool
    problems: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    used_ids: list[str] = field(default_factory=list)


_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def _normalize_digits(text: str) -> str:
    """Normalize Devanagari digits (०–९) and common Hindi unit words for deterministic number extraction."""
    t = re.sub(r"\b(?:AU(?:['’]s)? ?)?0101\b", "AU app", text)  # the app's name, not a number
    t = re.sub(r"\b24\s?[x×*/]\s?7\b", "always", t, flags=re.I)
    t = t.translate(_DEVANAGARI_DIGITS).replace("\u00a0", " ")
    t = re.sub(r"लाख", " lakh", t)
    t = re.sub(r"करोड़|करोड", " crore", t)
    t = re.sub(r"\blacs?\b", "lakh", t, flags=re.I)
    return re.sub(r"(?<=\d,\d\d)O\b|(?<=\d,\d\dO)O\b", "0", t)  # AU's page types "INR 75,00O" with a letter O


def _zero_pct(source: str) -> set[float]:
    """AU writes "Zero Forex Mark-Up" and "0 foreign markup charges"; an answer may say 0%."""
    return {0.0} if re.search(r"\b(?:zero|nil|no|0)\s+(?:[\w-]+\s+){0,2}?(?:mark-?\s?up|surcharge|interest)\b", source, re.I) else set()


def number_values(text: str) -> tuple[set[float], set[float], set[float]]:
    """(percentages, rupee amounts, other numbers) found in text, as floats."""
    t = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.((?:19|20)\d\d)\b", r"\1/\2/\3", _normalize_digits(text))  # AU's notices write 01.04.2026
    pct = {float(m.group(1)) for m in _PCT.finditer(t)}
    # Table cells whose column header carries the unit: "MCLR (%): 11.90" or "Rate (% p.a.): 7.25"
    pct |= {float(m.group(1)) for m in re.finditer(r"\(\s*%[^)]*\)\s*\*?:\s*(\d+(?:\.\d+)?)", t)}
    # ... or whose header names a rate: "Min of ROI: 11.50", "Rate of Interest: 9.99", "Interest Rate: 7.25"
    pct |= {float(m.group(1)) for m in re.finditer(r"\b(?:roi|rate\s+of\s+interest|interest\s+rates?)\b[^:|\n]{0,15}:\s*(\d{1,2}(?:\.\d+)?)(?![\d,])", t, re.I)}
    inr = set()
    for m in _INR.finditer(t):
        try:
            inr.add(parse_inr(m.group(1), m.group(2)))
        except ValueError:
            pass
    # words like "5 lakh" without ₹
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|crores?)\b", t, re.I):
        inr.add(parse_inr(m.group(1), m.group(2)))
    plain = {float(m.group(1).replace(",", "")) * 1000 for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(?:k\b|thousand\b|hazaa?r\b|हज़?ार|हज़ार)", t, re.I)}
    # "Jul’26" / "Sep '26": the year written in full is the same date
    plain |= {2000.0 + int(m.group(1)) for m in re.finditer(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*[’'`]\s?(\d{2})\b", t, re.I)}
    if re.search(r"\b(?:one|a)\s+hundred\b", t, re.I):  # "one hundred times the prevailing annual rent"
        plain.add(100.0)
    for m in _NUM.finditer(t):
        try:
            plain.add(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return pct, inr, plain


def source_numbers(text: str) -> set[float]:
    """Every figure a source states, "zero markup" as 0 too."""
    return set().union(*number_values(text)) | _zero_pct(text)


def _strip_citations(text: str) -> str:
    return CITE_ANY.sub("", text)


def calc_result_numbers(result: Any) -> set[float]:
    """Extract numeric outputs produced by a deterministic `CalcResult` (reusable by fast paths and Wave 2B `[T#]` provenance)."""
    out: set[float] = set()

    def _add(val: Any) -> None:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return
        fv = float(val)
        if not (-1e15 < fv < 1e15):
            return
        out.add(fv)
        out.add(round(fv, 2))
        out.add(float(round(fv)))

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("url", "highlight_url", "quote", "sentence_id", "source"):
                    continue
                if k == "tds_rate" and isinstance(v, (int, float)):
                    _add(v)
                    _add(v * 100.0)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for x in obj:
                _walk(x)
        else:
            _add(obj)

    if result is None:
        return out
    for attr in ("inputs", "rate_used", "summary", "tax_and_safety", "alternatives"):
        val = getattr(result, attr, None) if not isinstance(result, dict) else result.get(attr)
        _walk(val)
    # the calculator's own notes ("insured up to ₹5,00,000 per depositor", "within 60 months") come with its result
    for attr in ("assumptions", "tax_and_safety"):
        val = getattr(result, attr, None) if not isinstance(result, dict) else result.get(attr)
        for note in val.values() if isinstance(val, dict) else val or []:
            if isinstance(note, str):
                out |= set().union(*number_values(note))
    sched = getattr(result, "schedule", None) if not isinstance(result, dict) else result.get("schedule")
    for row in sched or []:
        row_d = row.model_dump() if hasattr(row, "model_dump") else row
        if isinstance(row_d, dict):
            for k in ("opening", "deposit_or_emi", "principal", "interest", "closing", "rate_pct"):
                _add(row_d.get(k))
    return out


def _is_trusted_number(val: float, trusted: set[float] | None) -> bool:
    if not trusted:
        return False
    if val in trusted:
        return True
    if any(abs(val - t) <= 0.011 for t in trusted):
        return True
    # A large amount said the way people say it: 34,47,832 as "₹34.5 lakh", within half a percent.
    return val >= 1e5 and round(val, 2) % 1e3 == 0 and any(abs(val - t) <= 0.005 * t for t in trusted if t >= 1e5)


def _format_indian(val: float) -> str:
    """Format a number with Indian grouping (e.g. 1100000 -> 11,00,000)."""
    neg = val < 0
    v = abs(val)
    rounded = round(v)
    if abs(v - rounded) < 0.005:
        s = str(int(rounded))
        frac = ""
    else:
        s, frac = f"{v:.2f}".rstrip("0").rstrip(".").split(".")
        frac = f".{frac}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{'-' if neg else ''}{s}{frac}"


def _is_derived_from_pair(val: float, kind: str, pool: list[float]) -> bool:
    """True when `val` matches a sum, difference, or percentage ratio/spread of two distinct trusted numbers."""
    n = len(pool)
    tol_amt = 1.0 if abs(val) >= 100 else 0.02
    for i in range(n):
        a = pool[i]
        for j in range(i + 1, n):
            b = pool[j]
            if kind == "pct":
                if abs(val - abs(a - b)) <= 0.02 or abs(val - (a + b)) <= 0.02:
                    return True
                if b > 0 and (abs(val - (a / b * 100.0)) <= 0.05 or abs(val - (abs(a - b) / b * 100.0)) <= 0.05):
                    return True
                if a > 0 and (abs(val - (b / a * 100.0)) <= 0.05 or abs(val - (abs(a - b) / a * 100.0)) <= 0.05):
                    return True
            else:
                if a == 0 or b == 0:
                    continue
                if abs(val - (a + b)) <= tol_amt or abs(val - abs(a - b)) <= tol_amt:
                    return True
    return False


MAX_CITES_PER_SENTENCE = 8
# A sentence with its ids, which stand before its full stop or after it: "... waiver.[S1][S2] The fee ..."
_SENTENCE = re.compile(r"(?<=[.!?।\]])\s+(?=[^\[\s])|\n+")


def verify_answer(
    answer: str,
    *,
    extra_texts: list[str],
    sources: dict[str, str],
    neighbours: dict[str, list[str]],
    question: str,
    trusted_link,
    about: str = "",
    require_citation: bool = True,
    context: dict[str, str] | None = None,
    tenure_rows: list[str] | None = None,
    asked_months: float | None = None,
    category: str | None = None,
    card: dict[str, Any] | None = None,
    lang: str = "en",
    trusted_numbers: set[float] | None = None,
    tool_numbers: dict[str, set[float]] | None = None,
) -> VerifyResult:
    res = VerifyResult(ok=True)
    # Ids cited in the prose, then in cards (each card cell is checked against the sources it cites).
    s_ids = CITE_S.findall(answer) + [i for t in extra_texts for i in CITE_S.findall(t)]
    t_ids = CITE_T.findall(answer) + [i for t in extra_texts for i in CITE_T.findall(t)]
    res.used_ids = list(dict.fromkeys(s_ids))
    used_t_ids = list(dict.fromkeys(t_ids))
    unknown_s = [i for i in res.used_ids if i not in sources]
    unknown_t = [i for i in used_t_ids if not tool_numbers or i not in tool_numbers]
    unknown = unknown_s + unknown_t
    if unknown:
        res.problems.append(f"unknown citation ids {unknown}")
    if require_citation and not (res.used_ids or used_t_ids):
        res.problems.append("no citations: end every sentence of 'answer' with its source ids, e.g. [S1] or [T1]")
    # A sentence that cites a pile of sources is not grounded in any of them ("no details are given [S1]...[S40]"):
    # each sentence cites the few sentences it actually uses.
    for sent in _SENTENCE.split(answer):
        if len(set(CITE_S.findall(sent))) > MAX_CITES_PER_SENTENCE:
            res.problems.append(f"a sentence cites {len(set(CITE_S.findall(sent)))} sources: cite only the few sentences it uses")
            break

    # Number check:
    # - When `tool_numbers` is provided, enforce per-sentence `[T#]` provenance: a tool-computed number is
    #   trusted ONLY in a sentence that actually cites the `[T#]` tool that produced it.
    # - Otherwise preserve legacy global `trusted_numbers` behavior for deterministic fast paths.
    q_pct, q_inr, q_plain = number_values(question)
    cited_text = " ".join(sources[i] for i in res.used_ids if i in sources)
    near_text = " ".join(t for i in res.used_ids for t in neighbours.get(i, []))
    # The heading a cited table row sits under is part of that source ("... for amounts less than ₹3 Crores"); URLs are not.
    head_text = " ".join(_URL.sub(" ", (context or {}).get(i, "")) for i in res.used_ids)
    s_pct, s_inr, s_plain = number_values(cited_text + " " + near_text + " " + head_text)
    s_pct |= _zero_pct(cited_text)

    unsupported_typed: list[tuple[str, str, float]] = []

    def _check_segment_numbers(seg: str, seg_trusted: set[float] | None, seg_s_pct: set[float], seg_s_inr: set[float], seg_s_plain: set[float]) -> None:
        body = _strip_citations(seg)
        a_pct, a_inr, a_plain = number_values(body)
        seg_all_src = seg_s_pct | seg_s_inr | seg_s_plain
        for v in a_pct - seg_s_pct - q_pct:
            if _is_trusted_number(v, seg_trusted):
                continue
            label = f"{v:g}%"
            res.unsupported_numbers.append(label)
            unsupported_typed.append(("pct", label, v))
        for v in a_inr - seg_s_inr - q_inr - seg_s_plain - q_plain:
            if _is_trusted_number(v, seg_trusted):
                continue
            label = f"₹{_format_indian(v)}"
            res.unsupported_numbers.append(label)
            unsupported_typed.append(("inr", label, v))
        for v in a_plain - seg_all_src - q_plain - q_pct - q_inr:
            if (v <= 10 and v == int(v)) or (v == 12 and tool_numbers is not None):  # "12 months"
                continue  # list counters and small counts ("3 steps") are allowed
            if _is_trusted_number(v, seg_trusted):
                continue
            # values already accounted for as % or ₹ in the answer are checked above
            if v in a_pct or any(abs(v * m - x) < 1e-6 for x in a_inr for m in (1, 1e5, 1e7)):
                continue
            label = f"{v:g}"
            res.unsupported_numbers.append(label)
            unsupported_typed.append(("plain", label, v))

    if tool_numbers is not None:
        for text in [answer, *extra_texts]:
            for seg in _split_provenance_segments(text):
                seg_s = [i for i in CITE_S.findall(seg) if i in sources]
                seg_t = [i for i in CITE_T.findall(seg) if i in tool_numbers]
                seg_trusted: set[float] = set(trusted_numbers or ())
                for tid in seg_t:
                    seg_trusted.update(tool_numbers[tid])
                if seg_s:
                    st = " ".join(sources[i] for i in seg_s)
                    nt = " ".join(t for i in seg_s for t in neighbours.get(i, []))
                    ht = " ".join(_URL.sub(" ", (context or {}).get(i, "")) for i in seg_s)
                    sp, si, spl = number_values(st + " " + nt + " " + ht)
                    sp |= _zero_pct(st)
                else:
                    # Sentence cites only [T#] (no [S#]): numbers must come strictly from that [T#] or the question.
                    sp, si, spl = set(), set(), set()
                _check_segment_numbers(seg, seg_trusted, sp, si, spl)
    else:
        for text in [answer, *extra_texts]:
            _check_segment_numbers(text, trusted_numbers, s_pct, s_inr, s_plain)
    if res.unsupported_numbers:
        res.problems.append(f"numbers not in cited sources: {sorted(set(res.unsupported_numbers))}")

    # Agent-mode derived-number check: flag unsupported totals, differences, or percentages that equal
    # a pairwise combination of trusted numbers but were not computed by a tool (e.g. `calculate`).
    if tool_numbers is not None and unsupported_typed:
        all_tool_nums: set[float] = set()
        for nums in tool_numbers.values():
            all_tool_nums.update(nums)
        pool_set = all_tool_nums | s_pct | s_inr | s_plain | q_pct | q_inr | q_plain
        # Keep unique finite positive values, preferring meaningful figures and capping for fast O(N^2) check.
        dedup_pool: list[float] = []
        seen_rounded: set[float] = set()
        for x in sorted(pool_set, key=lambda v: -abs(v)):
            if not (0 < abs(x) < 1e14):
                continue
            rx = round(x, 4)
            if rx in seen_rounded:
                continue
            seen_rounded.add(rx)
            dedup_pool.append(x)
            if len(dedup_pool) >= 80:
                break
        reported_derived: set[str] = set()
        for kind, label, val in unsupported_typed:
            if _is_trusted_number(val, all_tool_nums):
                continue  # It IS a tool output, just missing/wrong [T#] citation on that sentence.
            if _is_derived_from_pair(val, kind, dedup_pool):
                clean_lbl = label.lstrip("₹") if kind == "inr" else label
                if clean_lbl not in reported_derived:
                    reported_derived.add(clean_lbl)
                    res.problems.append(f"derived number {clean_lbl} not computed by a tool (use calculate)")

    # The cited rows must be the ones whose tenure band contains the asked tenure (computed, not left to the model).
    # Also when no retrieved row matches: quoting the nearest band is a wrong rate, so it must fail (then "not found").
    if tenure_rows or asked_months is not None:
        from saarthi.rag.tenure import row_band

        def fits(i: str) -> bool:
            if tenure_rows and i in tenure_rows:
                return True
            band = row_band(sources[i])
            return asked_months is not None and band is not None and band[0] - 1e-6 <= asked_months <= band[1] + 1e-6

        cited_rows = [i for i in res.used_ids if i in sources and row_band(sources[i])]
        wrong = [i for i in cited_rows if not fits(i)]
        if wrong and not any(fits(i) for i in cited_rows):
            hint = f"use {tenure_rows}" if tenure_rows else "no retrieved row covers it: say it was not found"
            res.problems.append(f"cited tenure rows {wrong} do not contain the asked tenure; {hint}")

    ctx = context or {}
    # Regular vs senior-citizen rates sit in separate tables (or columns) with the same tenure bands. A regular
    # customer's rate must come from a non-senior row and the other way round; the number alone can't tell.
    if category:
        from saarthi.rag.tenure import row_band, row_category

        rate_rows = [i for i in res.used_ids if i in sources and row_band(sources[i]) and _PCT.search(sources[i])]
        other = [i for i in rate_rows if row_category(f"{_URL.sub(' ', ctx.get(i, ''))} {sources[i]}", sources[i]) not in (category, None)]
        if other:
            want = "senior citizens" if category == "senior" else "regular (non-senior) customers"
            res.problems.append(
                f"cited rows {other} are not the rate for {want}, which the question asks about: cite the rows for {want} or say it was not found"
            )

    hay = " ".join(sources[i] + " " + ctx.get(i, "") for i in res.used_ids if i in sources)
    # A tool's result names its own product (a car loan's EMI), so an answer built on one is not judged by its pages alone.
    if res.used_ids and not used_t_ids and (missing := product_mismatch(question, hay)):
        res.problems.append(f"the question asks about '{missing}' but the cited sources are about other products: say it is not covered")

    # Words, not only numbers: each claim's product and subject must match the sentence it cites (rag/claims.py).
    res.problems += check_claims(answer, card=card, sources=sources, context=ctx, neighbours=neighbours, question=question, lang=lang, about=about)

    for url in _URL.findall(" ".join([answer, *extra_texts])):
        if not trusted_link(url):
            res.problems.append(f"unapproved link {url}")

    low = " ".join([answer, *extra_texts]).lower()
    for pat, label in _POLICY:
        if re.search(pat, low, re.I):
            res.problems.append(f"policy:{label}")

    res.ok = not res.problems
    return res


def reason_code(problem: str) -> str:
    """Map free-form verifier problem messages to bounded Prometheus label values."""
    low = problem.lower()
    if "unknown citation" in low:
        return "unknown_cite"
    if "no citation" in low or "uncited" in low or "without a citation" in low:
        return "no_cite"
    if "sentence cites" in low:
        return "too_many_cites"
    if "number" in low or "figure" in low or "not in cited" in low:
        return "unsupported_number"
    if "tenure" in low:
        return "wrong_tenure"
    if "senior" in low or "regular" in low or "category" in low:
        return "wrong_category"
    if "product" in low:
        return "product_mismatch"
    if "link" in low or "url" in low or "domain" in low:
        return "bad_link"
    if "hindi" in low or "hinglish" in low or "roman" in low or "script" in low or "devanagari" in low:
        return "wrong_language"
    if "advice" in low or "promise" in low or "urgency" in low or "credential" in low or "action" in low or "policy" in low:
        return "policy_violation"
    if "claim" in low:
        return "claim_mismatch"
    if "json" in low:
        return "bad_json"
    return "other"


def few_citations(text: str, sources: dict[str, str]) -> str:
    """A sentence that cites a pile of sources keeps the ones that carry it: each figure's source first, then the closest
    in words. Which sources those are can be worked out here, so it is no reason to have the answer written again."""
    for sent in _SENTENCE.split(text):
        ids = list(dict.fromkeys(CITE_S.findall(sent)))
        if len(ids) <= MAX_CITES_PER_SENTENCE:
            continue
        plain = CITE_ANY.sub(" ", sent)
        left = {("n", v) for v in set().union(*number_values(plain))} | {("w", w) for w in content_terms(plain)}
        carries = {i: {("n", v) for v in set().union(*number_values(sources.get(i, "")))} | {("w", w) for w in content_terms(sources.get(i, ""))} for i in ids}
        keep: list[str] = []
        while len(keep) < MAX_CITES_PER_SENTENCE:
            gain, best = max((sum(3 if k == "n" else 1 for k, _ in carries[i] & left), -ids.index(i)) for i in ids)
            if gain == 0:
                break
            keep.append(ids[-best])
            left -= carries[ids[-best]]
        slim = re.sub(r"\[(S\d+)\]", lambda m, keep=keep: m.group(0) if m.group(1) in keep else "", sent)
        text = text.replace(sent, slim, 1)
    return text
