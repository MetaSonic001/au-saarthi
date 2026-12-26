"""Every sentence a planning calculator can send has a Hindi version in the widget (widget/src/calcText.ts).

This file writes nothing: it checks that widget/test/data/calc_lines.json still lists what the calculators say.
Run `python tests/test_calc_lines.py` to refresh the list after changing a sentence.
"""

from __future__ import annotations

import json
from pathlib import Path

from saarthi.calculators import planning as pl

DATA = Path(__file__).resolve().parents[2] / "widget" / "test" / "data" / "calc_lines.json"
AVERAGE = "Uses 12.83% p.a., AU's average for this loan from April to June 2026 (range 7.55% to 22.00%). Your own rate is set when the loan is approved."


def lines() -> list[str]:
    rates = [7.55, 22.0]
    results = [
        pl.plan_loan_budget("home", 80_000, 12.83, other_rates_pct=rates, rate_note=AVERAGE),
        pl.plan_loan_budget("home", 80_000, 12.83, own_savings=500_000, age=50, other_rates_pct=rates),
        pl.plan_loan_budget("personal", 200_000, 15.0, max_loan=1_000_000),
        pl.plan_loan_budget("personal", 50_000, 15.0, existing_emis=30_000),
        pl.plan_loan_budget("home", monthly_emi=25_000, rate_pct=12.83, other_rates_pct=rates, rate_note=AVERAGE),
        pl.plan_purchase("car", 1_000_000, 15.39, monthly_income=80_000, other_rates_pct=rates),
        pl.loan_emi_options("personal", 500_000, 19.59, other_rates_pct=rates),
        pl.loan_emi_options("personal", 500_000, 19.59, years=7),
        pl.gold_loan_value(50, 9_000, 75),
        pl.sip_projection(5_000, 10, 12),
        pl.study_loan_plan(1_500_000, 11, course_years=2),
    ]
    out: list[str] = []
    for r in results:
        alts = [x for a in r.alternatives for x in (a["label"], a.get("detail") or "")]
        out += [r.title, *alts, *r.assumptions, r.disclaimer]
    return sorted({x for x in out if x})


def test_widget_list_matches_the_calculators() -> None:
    assert json.loads(DATA.read_text(encoding="utf-8")) == lines()


if __name__ == "__main__":
    DATA.write_text(json.dumps(lines(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
