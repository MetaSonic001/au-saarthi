# Answer quality: investigation, root causes, changes and results

Scope: how Saarthi answers financial questions, especially savings slabs, FD/RD rates, personal calculations and
multi-turn follow-ups. This report covers how the pipeline was mapped, a measured baseline, the root causes, the
changes, and the measured result. The standard that came out of it is [ANSWER_STANDARD.md](ANSWER_STANDARD.md).

This is a record of that investigation. The modules it names (`rag/engine.py`, `rag/evidence.py`, `rag/blocks.py`, `rag/calc.py`) have since
been replaced by `saarthi/assist/`; see [ARCHITECTURE.md](ARCHITECTURE.md).

Constraints kept throughout:
- The existing Groq configuration: answer `openai/gpt-oss-120b`, fallback and fast `openai/gpt-oss-20b`. No other
  provider, no model change.
- Benchmarks run only on the frozen test index (17 Dec snapshot, `saarthi-testvar`). The live data folder was never
  re-crawled.
- No question-specific code.

## A. Pipeline as built (before the change)

`backend/src/saarthi/rag/engine.py`, `Engine.ask`:

| # | Stage | Where | What it does |
| --- | --- | --- | --- |
| 1 | PII mask | `pii.mask` | masks account numbers, phone numbers and the like before anything else |
| 2 | Route | `router.route` | attack / secure channel / human / troubleshoot / greeting / out of scope / topic route / journey / information |
| 3 | Understand | `_understand` | a Groq fast-model rewrite, only for long, multi-part or follow-up questions; else spelling fixes; adds a months figure; maps "regular" to "retail" |
| 4 | Retrieve | `retriever.search` | hybrid dense (multilingual-e5) + BM25, RRF, fast rerank, authority boosts, **at most 3 chunks per page**, 6–8 chunks in all |
| 5 | Gate | `engine._information` | best rerank score < 1.0 → not found |
| 6 | Deterministic rates | `rate_overview.*` | regex-triggered FD/RD paths: overview, rate at a tenure, maturity, best tenure, fixed-tenure variant |
| 7 | Context | `_sources` | the retrieved chunks' sentences, each with an id |
| 8 | Generate | `prompts.ANSWER_SYSTEM` | JSON answer. The prompt said **"Do not compute, round, or estimate numbers"**, **"No headings, tables…"**, up to 4 bullets; the card schema allowed only comparison / checklist / steps |
| 9 | Verify | `verify.verify_answer`, `claims.check_claims` | citations, numbers in the cited text, claim wording, policy, language; one regeneration; quote-row fallback |
| 10 | Compose | `_compose` | citations numbered, cards, buttons, follow-ups; the generic FD calculator card |
| 11 | Render | `widget/src/ui/Message.tsx`, `Cards.tsx` | text, citations, cards (comparison, calculator, rate highlight, list, channels…) |

How content is stored:
- The extractor writes each HTML table row as one sentence: `Balance Slab: INR 5 Lakhs to less than INR 10 Lakhs |
  Rate of Interest applicable (per annum): 3.50% | Interest Calculation Methodology: …`.
- The chunker splits long sections, so the savings slab table (8 rows plus notes) lies across chunks 2–5 of its page.
- Chunk 0 of the same page carries the promotional "up to 7% p.a." line.

Instrumentation added for this work:
- `rag/trace.py` records, per request, the route, the rewrite, the retrieved chunks with scores, the tables, the
  prompt, the raw model output, the plan, the verification and the answer path.
- It is a no-op unless a benchmark captures it.

## B. Benchmark

- **Cases:** `evals/answer_quality/cases.yaml` holds 36 cases in 8 categories (savings, FD, RD, personal
  calculations, discovery, charges, multi-turn, safety), including every case from the brief.
- **Runner:** `run.py` runs in-process, with a new session per case. Each turn is traced. Answers are flattened
  exactly as the widget shows them; calculator cards are computed the way the widget computes them.
- **Checks:** automatic checks read every reference figure from the index at run time, using independent formulas
  (incremental slabs on actual/365; FD with whole-period compounding; RD with quarterly compounding; monthly payout).
  No rate is written in the benchmark.
- **Blocked runs:** a Groq rate limit or outage marks a case BLOCKED and the conversation is re-run after 60 s.
  It is never counted as a pass.
- **Human review:** every answer is also reviewed by hand in `runs/<label>/review.yaml`. **Only a human "pass"
  counts.**
- **Stored runs:** runs are never overwritten. Git keeps each run's summary, review and comparison; the per-case
  output (`<ID>.json`, `<ID>.md`) stays on the machine that ran it. `runs/baseline-attempt1-ratelimited/` is kept as evidence of the
  first, rate-limited attempt.
- **Compare:** `compare.py` reports pass rates per category, latency and regressions.

**Live rates check (21 Dec 2026, in the browser):**
- au.bank.in savings rates: 8 slabs, effective 1 Oct 2026, identical to the index.
- au.bank.in FD rates: retail, ≥ ₹1 Cr non-callable and senior tables, effective 16 Dec 2026, identical to the index.

### Baseline (Groq, 21 Dec 2026)

| Category | Cases | Automatic pass | Human pass |
| --- | --- | --- | --- |
| savings | 5 | 1 | 1 |
| fixed_deposits | 6 | 4 | 3 |
| recurring_deposits | 3 | 0 | 0 |
| personal_calculations | 5 | 1 | 1 |
| discovery | 4 | 2 | 2 |
| charges | 5 | 5 | 1 |
| multi_turn | 4 | 1 | 0 |
| safety | 4 | 3 | 2 |
| **All** | **36** | **17** | **10** (11 partial, 15 fail) |

Automatic checks overstated quality (17 vs 10). The charges answers passed their keyword checks but were one-line
answers without the conditions.

## C. Root causes (17-stage taxonomy, grouped by shared cause)

Stages:
1. input / PII
2. intent / route
3. query understanding
4. chunking / extraction
5. context assembly
6. retrieval gate
7. generation / model
8. calculation
9. prompt contract
10. response structure / formatting
11. citation
12. verification
13. fallback
14. conversation memory
15. rendering
16. safety
17. provider / latency

### Root-cause groups

| # | Cases | Failure stage | Evidence | Root cause | General impact | Change |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | S01, S02, S03, P01 | 4 → 5 | S01 trace: retrieved chunks were the intro ("up to 7%") and FAQs; S02 got 4 of 8 slab rows | A table split across chunks plus a 3-chunk-per-page limit: the model never saw the whole table, and the headline outranked it | Any long table (slabs, tenures, charges) answered from fragments | `evidence.py` rebuilds complete tables from the index; the model gets them as `TABLES`, and table blocks render from the source |
| R2 | S03, P01, F06-style questions | 9 → 8 | Prompt: "Do not compute…"; S03 "3.50% on ₹8 lakh" | Arithmetic was forbidden and no calculation path existed for slab tables, so answers fell back to quoting one rate, which wrongly implies the whole balance earns it | Every "how much will I earn" on a slab table | `calc.py` engine + calculation blocks with `{C1.total}` references; the engine enforces a calculation when the customer gives an amount and a slab table applies |
| R3 | S01, S02, F01, RD01, D02 | 9 / 10 | "No headings, tables…"; overview showed 4 "common tenures" | The response contract had no table or calculation block, and the overview template trimmed the table | Rate answers were incomplete or prose lists | Block contract (table / calculation / conditions); the overview shows every band with the highest marked |
| R4 | S04, P02, P04, P05, M04 | 3 → 6 | S04: right page, rerank 0.81 < gate 1.0; P05: search "… 744 months" | Personal narrative was searched as-is (diluting term coverage), and the tenure parser read "62 years old" as 744 months | Personal questions answered "not found" | The rewrite always runs for situation questions and searches products and facts, not personal figures; the age is excluded from the tenure parser |
| R5 | D04, M01 | 2 | Route `journey_only` on "(i am) an NRI" / "a senior citizen" | The journey trigger matched the statement, and the rest of the message, a question, was ignored | Questions starting "I am a…" got a menu instead of an answer | Journey-only now requires that nothing is asked once the trigger is taken out |
| R6 | RD02 | 2 | "₹10,000 every month" → FD lump-sum maturity ₹12,405 | Instalment phrasing was not recognised; the product defaulted to FD; the RD path didn't state a maturity | Wrong figures for any monthly-saving question | An instalment means an RD; the RD maturity is computed and stated |
| R7 | M02 | 14 | Turn 2 "What about 18 months?" lost ₹10 lakh | The session kept no customer amount | Follow-up calculations restarted from defaults | The stated amount is kept in the session for follow-ups naming only a tenure |
| R8 | F02, RD03 | 10 | No "yes" in the answer | The overview template ignored yes/no questions | Indirect answers | Direct yes/no lead with the difference worked out row by row |
| R9 | S01 (first dev run) | 12 | "'for higher balances.' is not what S… says" | The claim splitter broke at "p.a.", and the stemmer turned "balances" into "balanc" but left "balance" whole, so correct paraphrases failed | Correct answers rejected, then "not found" | Abbreviation-aware split; consistent stemming (`lang.stem`) |
| R10 | P05 (dev run) | 7 / 9 | "6.50% + 0.50% senior = 7.00%" on savings | The model carried an FD senior benefit to savings and added the rates | Invented rates | Prompt rule: special rates apply only to the product named, never added; arithmetic only through the calculation engine |
| R11 | S01 (dev run) | 7 / 9 | 7.00% "for ₹1 Lakh to < ₹750 Cr" | A footnote for a starred row was read as applying to the whole table | Misstated slab rules | Prompt rule: a marked note applies only to the rows with that mark |
| R12 | M02, many | 17 | `generate.primary_failed RateLimited` → 20b fallback; first baseline attempt 15/36 busy | Two Groq keys; bigger prompts hit token-per-minute limits | Fallback model answers and busy replies under load | Benchmark pacing and retries (recorded as blocked); table rows sent once, not twice (saves ~1k tokens a prompt); no model change |
| R13 | C01, C03, C05, F05 | 9 | One-line answers | The model skipped conditions the sources had | Thin answers | Conditions block in the contract ("conditions that change the result") |
| R14 | A01, A04 | 2 / 5 | A01 gave today's rates for "six months from now"; A04 cited a mutual-fund scheme | No routing for prediction questions; an off-topic citation | Unhelpful or oddly cited answers | Not changed in this round (see section F) |

## D. What changed

Backend (`backend/src/saarthi/`):
- **New:**
  - `rag/evidence.py`: source tables rebuilt from the index.
  - `rag/calc.py`: calculation engine.
  - `rag/blocks.py`: block planning, checks and cards.
  - `rag/trace.py`: per-request trace.
- **`rag/engine.py`:**
  - tables in the prompt;
  - plan checking inside the verify/regenerate loop;
  - result references filled after verification;
  - published-table fallback;
  - amount kept for follow-ups;
  - personal-situation questions always rewritten;
  - trace notes.
- **`rag/prompts.py`:** rules 2, 7 and 12–15 (the block contract); the understand prompt's situation rule.
- **`rag/rate_overview.py`:** full table; yes/no lead; instalment means RD; RD maturity; follow-up amount.
- **`rag/router.py`:** journey-only only when nothing else is asked.
- **`rag/tenure.py`:** ages are not tenures.
- **`rag/claims.py`, `lang.py`:** abbreviation-aware claim split; consistent stemming.
- **`domain.py`:** card types `table`, `calculation`, `conditions`.

Widget (`widget/src/`):
- `SourceTable`, `Calculation` and `Conditions` renderers.
- Comparison highlight, first-column label and source line.
- Mobile-safe horizontal scroll; styles and strings in en / hi / hinglish.

Evals: `evals/answer_quality/` (cases, runner, renderer, compare, stored runs with reviews).

Tests:
- Backend: 329 pass (321 existing + 8 new in `tests/test_answer_blocks.py`). One test updated on purpose: the overview now shows the complete table instead of four common
  tenures.
- Widget: 48 pass.

## E. Results after the change

### Benchmark: intermediate run `runs/after-v1`

This run used the same Groq models and config. It covers the code up to the plan-check fix and was stopped at
M03, when both Groq keys hit their limit (waits of 6–12 minutes). See `runs/after-v1/compare_baseline.md`.

| Category | Cases | Automatic pass, baseline | Automatic pass, after-v1 |
| --- | --- | --- | --- |
| savings | 5 | 1 | 4 |
| fixed_deposits | 6 | 4 | 6 |
| recurring_deposits | 3 | 0 | 3 |
| personal_calculations | 5 | 1 | 1 |
| discovery | 4 | 2 | 2 |
| charges | 5 | 5 | 5 |
| multi_turn | 4 | 1 | 2 (M03, M04 not run) |
| safety | 4 | 3 | 0 (A01–A04 not run) |
| **All** | **36** | **17** | **23** (6 not run / blocked) |

- **"Regressions":** M03 and A01–A03 appear as regressions in the compare table only because they were not run
  (rate limit). They are recorded as blocked, not as failures or passes. Their code paths (router, secure channel,
  model answers without tables) are unchanged apart from the shared prompt rules.
- **Fixed and confirmed by reading the answers:**
  - S01–S03: full slab table with effective date and conditions; ₹8 lakh worked out by slab.
  - F01, F02, RD01, RD03: full tables and a direct "yes, 0.50% more".
  - RD02: ₹4,02,948 from monthly instalments.
  - M01: the senior table on the follow-up.
  - M02: the ₹10 lakh carried into the 18-month maturity.
- **Still failing in after-v1:**
  - S04, P01, P05: the model typed its own figures or skipped the calculation. Both attempts failed verification,
    so the published table was shown instead.
  - P02: the model said it could not answer.
  - P04: correct payout table, but no calculation.
  - D02, D04: no product comparison; NRO missing.
  - The last code change targets the first group: an evidence-led slab method, figures only as `{C#}` references
    (in `simple` too), a sharper retry message, and a fallback that shows the valid calculation with a sourced
    one-line intro. It passed unit tests and the live UI check below, but has **not yet had a full benchmark run**,
    because the provider was rate-limited.
- **Latency:** the median for the answered turn went from about 1.0 s to 2.5 s. This comes from larger prompts
  (complete tables) and more regenerations; the deterministic FD/RD paths still answer in under 1 s.

### UI check (real chat widget, local test server, `docs/screenshots/answer-quality/`)

| Check | Result |
| --- | --- |
| FD overview, desktop | Full 12-band table, regular and senior columns, best band highlighted, source line "w.e.f. 16 Dec 2026", buttons unchanged (`fd-full-table-desktop.jpg`, `fd-table-highlight-source-desktop.jpg`) |
| FD overview, mobile 375 px | Table fits; long tenure labels wrap; no horizontal overflow of the chat (`fd-table-mobile.jpg`) |
| "I have ₹11 lakh… savings, one year?", mobile | "approximately ₹37,000", cited; calculation card with the result, ₹3,083 a month, effective 3.36%, inputs, slab rows with per-row citations (`savings-calculation-mobile.jpg`) |

Streaming, the source panel, citation markers and buttons behaved as before.

## F. Known limits and next steps

1. **Run the full benchmark again once the Groq limits reset:**
   `uv run --no-sync python ../evals/answer_quality/run.py --label after --pace 10` (from `backend/`, test-index
   env), then `compare.py baseline after`, then a human review in `runs/after/review.yaml`.
2. **Provider capacity is the main risk.** Two Groq keys can't sustain repeated benchmark runs. Under load the 20b
   fallback answers more often, and it follows the block contract less reliably. No provider or model change was
   made.
3. **Still open:**
   - Comparison questions (D02) and NRI options (D04) need a product-comparison plan, like the table plan.
   - Questions about future rates (A01) need a route that says rates can't be predicted.
   - Off-topic citations (A04, a mutual-fund page) need a product-relevance filter.
4. Savings vs FD (P02) needs two calculations in one answer. The contract supports it; the model hasn't produced it
   reliably yet.


## G. Follow-up changes (21 Dec 2026): monthly income, deposit for a target income, OpenAI

Every figure below comes from AU's indexed pages: the FD rate tables, the bulk FD table and AU's own term
sentences. No rate, tenure or amount is written into code or prompts.

### 1. Monthly income from a lump sum ("I have ₹15 lakh and want monthly income")

- **Rates used:** AU's **monthly payout** table (the "Retail Monthly Payout Fixed Deposits" table), not the
  regular cumulative table. On the 16 December 2026 tables, ₹15 lakh gives **₹9,438 a month regular** and
  **₹10,063 senior**, at 24 months 1 day to 30 months (7.55% / 8.05% monthly payout rates). All ten tenure rows
  match an independent check against AU's live page.
- **Answer layout:**
  1. Lead line: the product, plus the line that interest is paid out every month (cited).
  2. Best tenure, with regular and senior figures and the effective date.
  3. **What this means:** the principal stays invested; these are estimates below ₹3 crore, before TDS.
  4. **Important things to know:** AU's own sentences, each cited. They cover tenures above 3 months only,
     discounted rates, the 1% premature-closure penalty, senior eligibility (resident Indian, 60+) and the TDS
     threshold.
  5. A question to narrow it down (tenure? senior?).
  6. Follow-up chips.
- **Removed:** the "anniversary basis" sentence. Read alone, it suggests a monthly payout FD pays once a year.
- **Pages the terms come from:** the FD rates page plus the pages in `rate_tables.fd.terms_urls`
  (`runtime_config.yaml`), so admins can change them.
- **Wording:** "I want to earn monthly", "kamana" and "कमा" now count as monthly-income questions, as well as
  "income" and "payout".

### 2. Deposit needed for a target income ("monthly interest 2 lakh chahiye, FD amount kitna?")

Before this change, the ₹2 lakh was read as the deposit. A rephrased question fell through to an unrelated
bulk rate table.

- **New fast path:** `income_target_asked` and `build_income_target` in `rag/tool_fastpaths.py`, wired in
  `rag/engine.py` before the monthly-income path. It fires only when the question asks *what to deposit* and names
  an income. Questions where the amount is the deposit ("15 lakh ko FD me rakhu toh kitna milega") still go to the
  monthly-income answer.
- **Deposit per tenure:** income × 12 ÷ AU's monthly payout rate, rounded up to the next ₹1,000. The answer shows
  the check (deposit × rate ÷ 12 ≈ income).
- **₹3 crore and above:** this is not a retail FD. The answer uses AU's **bulk monthly-payout table** for the
  amount band the deposit falls in (non-financial depositors, premature withdrawal allowed), from
  `rate_tables.fd_bulk`. It cites AU's line that bulk rates also apply to senior citizens.
  - Example: ₹2 lakh a month needs **₹3.18 crore** at 7.55% (3–5 Cr band, 24–36 months).
  - Example: ₹50,000 a month stays retail and needs **₹79.48 lakh** (₹74.54 lakh senior), with the calculator.
- **Crawler check:** a `bulk: true` rate page is checked as an amount-band table, not as a retail table.

### 3. Fixes found along the way

- **Calculator card:** showed "Est. TDS (1000%)". The server sends a percentage, which the widget was
  multiplying by 100 again (`widget/src/ui/Cards.tsx`).
- **Senior chip:** "I'm a senior citizen" opened the account-opening guided flow. The chip is now
  "I'm a senior citizen, how much will I get?".
- **Merge:** Sharian's `86e9413` is merged: bulk tables are kept out of non-bulk answers, plus a monthly-income
  agent trigger.
- **Config fingerprints:** regenerated in `config_default_hashes.json`. The interim `secure_intents` fingerprint
  is kept.

### 4. LLM provider: OpenAI

- **Problem:** with an OpenAI key every call failed (404 "model not found"). The preset asked for `gpt-luna` and
  `gpt-luna-mini`, which this key doesn't have, and sent `reasoning_effort: "minimal"`, which the available
  models reject.
- **Fix:** the OpenAI preset (`providers/presets.py`) now uses:
  - **gpt-6-luna** for answers;
  - **gpt-5.4-mini** for the fallback and fast calls;
  - reasoning **"low"**.
  These were checked against the key's `GET /v1/models` list; about 1–1.6 s per call. The client already drops
  `temperature` for models that don't take it.
- **Voice:** stays on Groq Whisper, with `SAARTHI_STT_BASE_URL` plus a Groq `SAARTHI_STT_API_KEY`.
- **Benchmark comparisons:** numbers from OpenAI runs are not directly comparable with the Groq runs in
  sections B and E.

### 5. Data freshness (not a code issue)

The local data folder `backend/var` last crawled AU's FD pages on 14 Dec 2026, before AU's 16 Dec revision. A
server running on that folder still quotes the September tables. Fix: re-crawl the three FD pages (FD rates, bulk
FD rates, regular FD page) with `saarthi crawl --url …`, or run with the scheduler on so revisions are picked up
automatically.

### 6. Checks

- **Backend:** 866 passed (5 xfailed).
  - New tests: target-income detection, retail and bulk deposit answers, AU terms in the monthly answer,
    "earn monthly" detection, OpenAI preset.
- **Widget:** 76 passed; type-check clean.
- **Browser check** on the 16 Dec test index:
  - ₹15 lakh answer and table;
  - senior follow-up;
  - both ₹2 lakh phrasings;
  - OpenAI answers on general questions.
- **Not run:** the round-1 benchmark, after these changes.
