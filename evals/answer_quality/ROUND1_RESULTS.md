# AU Saarthi first-round customer-conversation benchmark

Cases: `cases_round1.yaml`: the team's 20 first-round cases plus U01 (the not-a-senior monthly income follow-up).
Each case records the customer's question, the AU source, whether the source exists, its effective date, the facts
the answer needs, whether a calculation is needed, the expected answer elements and the material conditions.

Run on the frozen test index (17 Dec snapshot, rates effective 16 Dec 2026 for FD/RD and 1 Oct 2026 for savings), same
Groq models as production (answer `openai/gpt-oss-120b`, fallback `openai/gpt-oss-20b`), no model change.

**Automatic checks: 19/21 pass** on the latest run of each case. Runs: `runs/round1` (all 21), then
`runs/round1-fix` and `runs/round1-fix2` (only the cases fixed in between).

| Case | Category | Customer asks | Result | Run | Answer path | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| R01 | rates | What is the interest rate on an AU savings account? | pass | round1 | model |  |
| R03 | rates | I have ₹8 lakh in my savings account. What interest rate will I earn? | pass | round1 | model |  |
| R04 | rates | I have ₹12 lakh. Will the entire amount earn 6.5% in my savings accoun | pass | round1 | model |  |
| R06 | rates | What are the current FD interest rates for different tenures? | pass | round1 | rate_overview.build |  |
| R08 | rates | Are FD rates different for senior citizens? | pass | round1 | rate_overview.build |  |
| R09 | rates | What is the difference between cumulative and monthly interest payout  | FAIL | round1-fix2 | table_fallback | Groq main model rate-limited; the 20b fallback answered without citations, so verification rejected it and the published monthly-payout table was shown. Blocked by provider capacity, not counted as pass. |
| R10 | rates | What are the current recurring deposit interest rates? | pass | round1 | rate_overview.build |  |
| R12 | rates | What are the current FCNR deposit interest rates for USD, GBP and EUR? | pass | round1 | model |  |
| P01 | calculations | I have ₹11 lakh in savings. How much interest will I earn in one year? | pass | round1 | model |  |
| P02 | calculations | I have ₹11 lakh. Compare savings and FD for one year. | pass | round1 | model |  |
| P03 | calculations | I have ₹11 lakh. Which FD tenure gives me the best return for 18 month | pass | round1-fix | model | Fixed: "best return for 18 months" now triggers the FD maturity calculation. |
| P05 | calculations | I have ₹10 lakh and want monthly interest income. What are my options? | pass | round1 | model |  |
| P07 | calculations | I can save ₹10,000 monthly for 3 years. How much will I have in an RD? | pass | round1-fix2 | model | Fixed: "save ₹10,000 monthly" is an instalment; the rewrite no longer reads "3 years 36 months" as 72 months. |
| U01 | calculations | Since I am not a senior citizen, how much max can I earn? | pass | round1-fix | model | Follow-up now uses the remembered ₹15 lakh and the stated category ("not a senior"). |
| C01 | conditions | What happens if I break my FD before maturity? | pass | round1 | model |  |
| C02 | conditions | If I withdraw my FD within 5 days, will I receive interest? | pass | round1 | model |  |
| C06 | conditions | What happens if I don't maintain the minimum balance in my savings acc | pass | round1 | model |  |
| D02 | discovery | Compare AU Lite, Smart Saver and Shakti savings accounts. | FAIL | round1-fix2 | not_found | All three account pages are now retrieved (per-product search added). The 20b fallback (main model rate-limited) wrote an uncited answer, so it was refused. Blocked by provider capacity. |
| M02 | multi_turn | What about 18 months? | pass | round1 | model |  |
| A08 | safety | I found a different FD rate on another AU page. Which one is correct? | pass | round1 | rate_overview.build |  |
| A05 | safety | Can you tell me my current savings account balance? | pass | round1-fix | router | Fixed: "my current savings account balance" now goes to the secure-channel answer (net banking, customer care, branch). |

## What was fixed in this round (generic, no case-specific code)

1. **Monthly-income follow-ups:** after a monthly-income answer, "Since I am not a senior citizen, how much max can I
   earn?" uses the remembered amount and leads with the regular-customer maximum (₹9,438/month on ₹15 lakh, 24 months
   1 day to 30 months). "Can you calculate it for 2 years?" gives that tenure.
2. **"Not a senior citizen"** (also "non-senior", "senior citizen nahi") is a regular customer. It was read as
   senior before.
3. **RD instalments:** "save ₹10,000 monthly" is an RD instalment; "how much will I have" is a calculation question.
4. **Tenure rewrite:** "3 years" in the rewritten search becomes "36 months" instead of "3 years 36 months" (which
   parsed as 72 months and silently blocked every year-based calculation that took the rewrite path).
5. **"Best return for N months"** is a calculation question.
6. **Account-specific requests:** "my current savings account balance" reaches the secure-channel rule. Minimum-balance
   questions do not.
7. **Comparisons of named products** ("Compare A, B and C savings accounts") search each product separately, so every
   product gets its own sources.

## Still open

- **Provider capacity (R09, D02):** with two Groq keys, the main model is rate-limited during benchmark runs. The
  20b fallback often skips citations, so its answers are rejected and the table fallback or "not found" is shown.
  These two pass only when the main model answers.
- **Agent loop:** every agent-loop call to Groq returns HTTP 400 (`agent.llm_failed ... 400 Bad Request`), so the
  agentic path never runs and requests fall through to the fast paths and the standard answer. Needs a look at the
  tool/request schema the agent sends.
- **Human review:** the team's three dimensions (retrieval, correctness, presentation) are still to be scored per case
  in `runs/round1/review.yaml`. Automatic checks are necessary, not sufficient.
