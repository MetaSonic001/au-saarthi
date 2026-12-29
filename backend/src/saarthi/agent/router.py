"""The tools the model is given: the same ones, in the same order, for every question.

What a question is about is the model's to decide. A choice made here from its words took the FD calculator away from "first-year
interest on ₹12 lakh for 2 years, and TDS", which never says "FD". A list that never changes is also served from the provider's
prompt cache, together with the instructions.
"""

from __future__ import annotations

TOOLS: tuple[str, ...] = (
    *("search_au", "product_facts", "list_products", "compare_accounts", "lookup_rate", "loan_rate", "calculate"),
    *("calc_fd", "calc_fd_payout", "calc_premature_withdrawal", "calc_rd", "rd_monthly_for_goal", "plan_goal", "calc_savings_interest"),
    *("plan_loan_budget", "plan_purchase", "loan_emi_options", "calc_emi", "calc_loan_prepayment", "gold_loan_value", "study_loan_plan"),
    *("compare_fd_vs_rd", "compare_savings_vs_fd", "calc_fd_ladder", "sip_projection"),
    *("calc_tds", "calc_post_tax_return", "calc_real_return", "calc_effective_yield", "calc_simple_compound", "calc_maturity_date"),
)
