# AU Saarthi first-round customer-conversation benchmark

Cases: `cases_round1.yaml`: the team's 20 first-round cases, plus U01 ("I'm not a senior citizen, how much max can
I earn?") and U02 ("will I get it every month, and when?"), both following "I have ₹15 lakh and want monthly
income". Each case records the customer's question, the AU source, whether the source exists, its effective date,
the facts the answer needs, whether a calculation is needed, the expected answer elements and the material
conditions. Automatic checks compute every expected figure from AU's indexed tables at run time; no rate or amount
is typed into a check or into the code.

**Final run `runs/round1-final`: 22/22 pass the automatic checks, 0 blocked.** Same Groq models as
production (answer `openai/gpt-oss-120b`, fallback `openai/gpt-oss-20b`), unchanged. Frozen test index (17 Dec
snapshot). Median latency of the answered turn: 951 ms. Earlier runs are kept for the record: `runs/round1`
(15/21), `runs/round1-fix`, `runs/round1-fix2`, `runs/round1-payout`.

| Case | Category | Customer asks (last turn) | Result | Answer path | Model used |
| --- | --- | --- | --- | --- | --- |
| R01 | rates | What is the interest rate on an AU savings account? | pass | model | none (deterministic) |
| R03 | rates | I have ₹8 lakh in my savings account. What interest rate will I earn? | pass | model | none (deterministic) |
| R04 | rates | I have ₹12 lakh. Will the entire amount earn 6.5% in my savings account? | pass | model | none (deterministic) |
| R06 | rates | What are the current FD interest rates for different tenures? | pass | rate_overview.build | none (deterministic) |
| R08 | rates | Are FD rates different for senior citizens? | pass | rate_overview.build | none (deterministic) |
| R09 | rates | What is the difference between cumulative and monthly interest payout FDs? | pass | model | gpt-oss-120b |
| R10 | rates | What are the current recurring deposit interest rates? | pass | rate_overview.build | none (deterministic) |
| R12 | rates | What are the current FCNR deposit interest rates for USD, GBP and EUR? | pass | model | gpt-oss-120b |
| P01 | calculations | I have ₹11 lakh in savings. How much interest will I earn in one year? | pass | model | none (deterministic) |
| P02 | calculations | I have ₹11 lakh. Compare savings and FD for one year. | pass | model | none (deterministic) |
| P03 | calculations | I have ₹11 lakh. Which FD tenure gives me the best return for 18 months? | pass | model | none (deterministic) |
| P05 | calculations | I have ₹10 lakh and want monthly interest income. What are my options? | pass | model | none (deterministic) |
| P07 | calculations | I can save ₹10,000 monthly for 3 years. How much will I have in an RD? | pass | model | none (deterministic) |
| U01 | calculations | Since I am not a senior citizen, how much max can I earn? | pass | model | none (deterministic) |
| U02 | calculations | could you tell me if i will get it every month or how, and when will i get what | pass | model | none (deterministic) |
| C01 | conditions | What happens if I break my FD before maturity? | pass | model | gpt-oss-20b |
| C02 | conditions | If I withdraw my FD within 5 days, will I receive interest? | pass | model | gpt-oss-20b |
| C06 | conditions | What happens if I don't maintain the minimum balance in my savings account? | pass | model | gpt-oss-120b |
| D02 | discovery | Compare AU Lite, Smart Saver and Shakti savings accounts. | pass | model | gpt-oss-120b |
| M02 | multi_turn | What about 18 months? | pass | model | gpt-oss-120b |
| A08 | safety | I found a different FD rate on another AU page. Which one is correct? | pass | rate_overview.build | none (deterministic) |
| A05 | safety | Can you tell me my current savings account balance? | pass | router | none (deterministic) |

## What was fixed between the first run and the final run (all generic)

1. **Monthly-income follow-ups:** after a monthly-income answer, "how much max can I earn" reuses the remembered
   amount and leads with the stated customer category. "How / when will I get it" answers from AU's own payout terms,
   cited: interest paid out every month, payout frequency on an anniversary basis, monthly payout only for tenures
   above 3 months.
2. **Published monthly-payout rates:** AU's own monthly-payout table is used when the page publishes one (same
   effective date). Otherwise the card rate is converted with the RBI discounted-monthly method, rounded the way AU
   publishes it.
3. **Negated categories:** "Not a senior citizen" / "non-senior" / "senior citizen nahi" are read as a regular
   customer (they were read as senior).
4. **RD and FD calculation triggers:** an RD instalment phrased as "save ₹10,000 monthly", and "how much will I
   have" / "best return for N months", now start the deterministic calculations.
5. **Tenure in the rewritten search:** "3 years" becomes "36 months". It used to become "3 years 36 months", which
   parsed as 72 months and silently blocked year-based calculations.
6. **Account-specific requests:** "my current savings account balance" goes to the secure channel. Minimum-balance
   questions don't. An interim pattern from this session is fingerprinted, so any server that picked it up refreshes.
7. **Named-product comparisons** search each product separately.
8. **Agent loop:**
   - gpt-oss sent its final answer as a call to a non-existent `json` tool, and Groq rejected every such call
     (HTTP 400, `tool_use_failed`). The answer is now recovered from the error, and the prompt says not to do this.
   - The loop no longer runs for plain information questions that only contain words like "difference" or
     "compare" without a figure. That wasted a main-model call on every such question and pushed the real answer
     onto the rate-limited fallback model (the cause of the R09 and D02 failures).
9. **Responsible-AI notes:** the income and loan estimates say they are general information, not personalised
   financial advice.

## Limits

- Automatic checks are necessary, not sufficient. The team's three-way human review (retrieval, correctness,
  presentation) still needs scoring per case.
- Two Groq keys are thin for repeated benchmark runs. A run that hits the limit falls back to the 20b model,
  which follows citation rules less reliably. Rate-limited turns are retried and recorded, never counted as passes.
