"""Which tools the agent is given for a question.

There are about 30 tools; a model shown all of them picks worse and pays for every schema on every step. The product
area (from the model's reading, else from the products named) selects at most MAX_TOOLS of them.
"""

from __future__ import annotations

from saarthi.agent import catalog

MAX_TOOLS = 10
_COMMON = ("search_au", "product_facts", "calculate")
_BY_AREA: dict[str, tuple[str, ...]] = {
    "deposits": ("lookup_rate", "calc_fd", "calc_fd_payout", "calc_premature_withdrawal", "calc_rd", "list_products", "rd_monthly_for_goal", "plan_goal"),
    "accounts": ("compare_accounts", "list_products", "lookup_rate", "calc_savings_interest"),
    "loans": ("loan_rate", "plan_loan_budget", "plan_purchase", "loan_emi_options", "list_products"),
    "cards": ("list_products",),
    "investments": ("list_products", "lookup_rate", "calc_fd", "calc_rd", "calc_fd_payout", "sip_projection"),
    "nri": ("list_products", "lookup_rate"),
    "business": ("loan_rate", "loan_emi_options", "plan_loan_budget", "list_products", "compare_accounts"),
    "services": ("list_products",),
}
# Asked for by words in the (English) search query; they come first, so a specific need is never cut by the limit.
_BY_WORD: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\bgold\b", ("gold_loan_value",)),
    (r"\b(education|study|studies|college|course|tuition)\b", ("study_loan_plan",)),
    (r"\b(prepay\w*|part[- ]?pay\w*|foreclos\w*|pre-?clos\w*)\b", ("calc_loan_prepayment",)),
    (r"\b(premature\w*|break\w*|broke|early|withdraw\w*)\b", ("calc_premature_withdrawal",)),
    (r"\b(tds|15g|15h)\b", ("calc_tds",)),
    (r"\b(after|post)[- ]?tax\b|\btax slab\b", ("calc_post_tax_return",)),
    (r"\binflation|real return\b", ("calc_real_return",)),
    (r"\bladder\w*\b", ("calc_fd_ladder",)),
    (r"\b(effective|annuali[sz]ed) (annual )?(yield|rate)\b", ("calc_effective_yield",)),
    (r"\bsimple (interest|vs|versus|and)\b", ("calc_simple_compound",)),
    (r"\bmaturity date\b", ("calc_maturity_date",)),
    (r"\b(compare|vs|versus|better|difference)\b.*\b(rd|recurring)\b|\b(rd|recurring)\b.*\b(compare|vs|versus|better)\b", ("compare_fd_vs_rd",)),
    (r"\bsavings?\b.*\b(fd|fixed)\b|\b(fd|fixed)\b.*\bsavings?\b", ("compare_savings_vs_fd",)),
    (r"\b(flat|house|apartment|property|plot|ghar|makaa?n|car|gaa?di|bike|scooter|tractor)\b", ("plan_purchase", "loan_emi_options", "plan_loan_budget")),
    (r"\bloans?\b", ("loan_emi_options", "loan_rate")),
    # a sum put aside every month is an RD, whether or not they use the word
    (
        r"\b(?:sav(?:e|ing)|put|keep|deposit|invest|jama|bacha\w*)\b[^.?]{0,40}\b(?:every|each|per|a|har)\s+(?:month|mahin[ae])|\b(?:every|each|har)\s+(?:month|mahin[ae])\b[^.?]{0,40}\b(?:sav|jama|bacha|invest|deposit)"
        r"|हर\s*(?:महीने|माह)[^.?।]{0,40}(?:बचा|जमा|निवेश|जोड़)|(?:बचा|जमा|निवेश)[^.?।]{0,40}हर\s*(?:महीने|माह)",
        ("calc_rd",),
    ),
    (r"\bemi\b", ("calc_emi",)),
    (r"\b(sav(e|ing) .*(month|year)|goal|target|reach)\b", ("rd_monthly_for_goal", "plan_goal")),
    (r"\b(sip|invest\w*|mutual)\b", ("sip_projection",)),
)
AREAS = frozenset(_BY_AREA)


def areas_of(text: str) -> tuple[str, ...]:
    """The area of every product the English query names. "Services" (TDS, charges, branches) comes last: it has no sums of
    its own, so a word like "TDS" beside "FD" adds to what the question needs and never takes the deposit tools away."""
    named = dict.fromkeys(p.area for p in catalog.find(text) if p.area in AREAS)
    return tuple(sorted(named, key=lambda a: a == "services"))


def tools_for(text: str, *areas_named: str) -> list[str]:
    import re

    low = (text or "").lower()
    picked: list[str] = [*_COMMON]
    for pat, names in _BY_WORD:
        if re.search(pat, low):
            picked += names
    areas = [a for a in dict.fromkeys(areas_named) if a in _BY_AREA]
    if not areas:  # unclear what it is about: the tools that open the most doors
        picked += ("list_products", "lookup_rate", "calc_fd", "plan_goal", "loan_rate", "loan_emi_options")
    for i in range(max((len(_BY_AREA[a]) for a in areas), default=0)):  # areas take turns, so each gets its main tools
        picked += [_BY_AREA[a][i] for a in areas if i < len(_BY_AREA[a])]
    return list(dict.fromkeys(picked))[:MAX_TOOLS]
