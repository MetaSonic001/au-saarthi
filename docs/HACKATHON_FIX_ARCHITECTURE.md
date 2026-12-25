# AU Saarthi — Hackathon Remediation Architecture & Truthful Benchmark Plan

**Branch & Baseline:** `main` @ `90ad103` · **Data snapshot:** `data-20261223-42c1763d` (`44,571` chunks, `3,734` OK pages)  
**AI & STT stack:** OpenAI (`gpt-5.6-luna` answer/agent, `gpt-5.4-nano` fast/fallback, `gpt-4o-mini-transcribe` STT) · **Infra & Retrieval stack:** 100% open-source, self-hosted (no external SaaS for embeddings, reranking, vector DB, cache, OCR, or scraping)  
**Companion proposal:** Builds on [BENCHMARK_ARCHITECTURE.md](file:///Volumes/ddrive/au-saarthi/docs/BENCHMARK_ARCHITECTURE.md) (left untouched) with live, personally verified evidence from running the latest `main` build end-to-end.

---

## 0. Current Verification Status (24 Dec 2026)

| Check | Result | Notes |
|---|---|---|
| Git sync | `main` fast-forwarded `ee12c3b → 90ad103` (16 commits) | Includes all-product agent, safe updates, admin console, chat history, other-bank rules, Hindi/Hinglish style rules, `eval-scenarios` |
| Data snapshot | Imported `data-20261223-42c1763d` (281 MB) | Previous `backend/var` backed up automatically |
| Backend tests | **1,149 passed, 5 xfailed, 0 failed** (79.96 s) | Full `pytest` suite green |
| Widget tests & build | **187 / 187 passed** (1.32 s) · **`57.45 KB gzip`** | Under 60 KB CI budget |
| Local OpenAI API key | **Verified HTTP 200** | `gpt-5.6-luna`, `gpt-5.4-nano`, `gpt-5.4-mini`, `gpt-6-luna` all accessible |
| Live 35-question probe | **Completed on real `Engine.ask()`** | 9 knowledge + 8-turn memory + 18 parallel EN/HI/Hinglish parity tests |
| **AWS hosted container shutdown** | **Completed — `stopped`** | `i-0a2222b9f04745c46` (`au-saarthi-api`, `r7g.large`, `ap-south-1`, running `code-api-1` + `code-valkey-1`) stopped cleanly; confirmed `State: stopped` |

> **Local startup note:** Cold startup took **158.8 s** because `AsyncQdrantClient(path=...)` deserializes the 606 MB / 44,571-point local SQLite vector store off external disk (`/Volumes/ddrive`), triggering Qdrant's own warning (*"Local mode is not recommended for collections with more than 20,000 points"*). For local/prod performance, run Qdrant as a service (`SAARTHI_QDRANT_URL`).

---

## 1. Live End-to-End Audit: 10 Verified Root Causes

All 35 live answers were generated on `main` (`90ad103`) + `data-20261223-42c1763d` + OpenAI `gpt-5.6-luna` / `gpt-5.4-nano` and reviewed line by line.

### Critical Money / Accuracy / Grounding Failures

| # | Severity | Live Failure Observed | Exact Root Cause (file:line) |
|---|---|---|---|
| **1** | **CRITICAL (R2)** | `fd_senior_5l_3y` returned **3 different rupee amounts** for the exact same question:<br>• **EN:** `7.25%` → **`₹6,20,273`** (treated 65-year-old as *regular*!)<br>• **HI:** `7.50%` → **`₹6,24,858`** (wrongly picked `36m1d–45m` band instead of `30m1d–36m`!)<br>• **Hinglish:** `7.75%` → **`₹6,29,474`** (correct — **₹9,201 higher than EN, ₹4,616 higher than HI**) | `engine.py:658-664` computes `user_cat = ag.extract_category(question)` (correctly gets `"senior"` from `"65 years old"`), **then discards it** and overwrites `cat = asked_category(question, search_query)` (`tenure.py:230`). Meanwhile Hindi fell into `agent_runner` and mis-selected the round-tenure boundary (`3 years = 36 months` vs `36m1d–45m`). |
| **2** | **CRITICAL (Contradiction)** | Education Loan contradicts itself in the same build:<br>• `edu_loan_mba`: *"Yes, AU offers Education Loan, up to **24% p.a.**"*<br>• `edu_loan_abroad` & `edu_loan_hi`: *"AU does not publish an education-loan rate..."*<br>• All 3 had **0 CTAs** and **0 tables**. | AU Bank has **no dedicated Education Loan product page** — only 1 legacy 3-chunk PDF (`Schedule-of-Charges-education-loan-24.pdf`). Also `product_tree.yaml:43` has a broken path typo (`/content-fragmnets/pdf/service-fee/schedule-of-charges-education` → **0 hits** vs real `/content-fragmnets/pdf/service-fees/loan/Schedule-of-Charges-education-loan-24.pdf`). |
| **3** | **HIGH (Memory)** | 8-turn session (`m1 → m8`) failed on 3 fronts:<br>• **`m1_intro`:** Arjun said *"want to avoid credit cards"*, yet the bot attached **`['Apply for a credit card online', 'Explore AU credit cards']`**!<br>• **`m6_home_loan`:** Forgot `1,00,000` salary (asked user again!), kept only `₹15,000 EMI` & age `35`.<br>• **`m8_recall_all`:** Hijacked by `rate_overview.build` — ignored *"what would I get on the same FD"* AND ignored *"what did I want to avoid in my first message"*! | `prompts.py:276` sends only `history[-4:]` to agent and `prompts.py:306` sends only `history[-2:]` to answer LLM; `engine.py:1633` truncates stored answers to `[:400]` and keeps only `turns[-12:]`. **Dead bug:** `engine.py:591,659` checks `t.get("role") == "user"`, which is **always empty** because turns are stored as `{"q", "search", "a", "status"}`. Conversion CTAs lack negation checks. Shortcut `rate_overview.build` runs before checking if the turn references history or asks two things. |
| **4** | **HIGH (Parity)** | `rd_goal_3l_2y`:<br>• EN & Hinglish hit `goal_fastpath.rd` (~2.5 s, `₹11,590/mo`, `rd_calculator` card).<br>• **HI** missed fastpath, took `agent_runner` (**7.3 s — 3× slower**), returned `₹11,589/mo`, **no calculator card**. | Fastpath intent/pattern triggers have English/Hinglish bias (`agent/loop.py:42` `_HARD_TRIGGER` has zero Hindi words; `tool_fastpaths.py:66` uses `\b` around Devanagari words, which fails on Unicode vowel signs). |
| **5** | **HIGH (Parity / Fact Loss)** | `cc_altura_waiver`: EN & Hinglish gave both waiver tiers (`₹10,000` first 90d + `₹40,000` annual); **HI omitted the `₹10,000` tier**. | Single-shot answer LLM drops secondary bullet facts in Hindi unless driven by a structured card/table schema. |
| **6** | **HIGH (Grounding / Citations)** | `cc_compare` (Vetta vs Altura Plus) cited `/premium-banking/credit-cards/traverse-credit-card`. `cc_zenith_fee` took **30.56 s** and returned `₹7,999` annual fee (while `evals/scenarios.jsonl` expects `₹4,999` — verify current MITC table row). | Credit cards have **no structured catalog tool** (`agent/router.py:17`: `"cards": ("list_products",)`), forcing brittle chunk RAG over multi-card PDFs where columns/variants bleed across cards. |
| **7** | **MEDIUM (Formatting & CTAs)** | **15 of 18** parity answers had **no table/comparison card** (`tbl=False`). Only `monthly_income_10l` rendered a table. All 3 Education Loan answers had **0 CTAs**. | `AGENT_SYSTEM` (`prompts.py:194`) outputs only `{"answerable", "answer", "followups"}` — no `blocks`, no `card`, no `action_ids`. Rich table/conditions blocks exist only on `ANSWER_SYSTEM` and a few fastpaths. |
| **8** | **MEDIUM (Hindi Polish)** | Duplicate text **`"AU की AU की मासिक-भुगतान दरों"`** (`monthly_income_10l:hi`); English date `"16 December 2026"` & English terms (`cumulative FD`, `quarterly compounding`, `senior citizen`) leaked into Hindi prose. | Template bug at `tool_fastpaths.py:1147` (`"AU की मासिक-भुगतान दरों"` inserted inside an `"AU की …"` prefix). Incomplete post-verification localization in `hindi_units.py`. |
| **9** | **MEDIUM (Verifier / Latency)** | `m4_locker` failed attempt 0 due to markdown clipping (`**₹2,000*`). `cc_nomo` failed attempt 0 (10 citations + `0.99%` forex markup rejected from cited set). `cc_zenith_fee` = 30.56 s; `agent_runner` = 8–13 s. | `verify.py` claim splitter clips closing `*` around bolded numbers. Cost/retry overhead rises because `agent_runner` runs up to 8 steps with 30 s timeout and no structured catalog lookup. |
| **10** | **MEDIUM (Scraping & Cost Tracking)** | Dec 23 DB has **24+ `fetch disabled` error pages** (incl. `au.bank.in` home, `/offers`, `forex-card-rates`, `revision-of-au-credit-card-usage-tnc_jan_25.pdf`, `List_of_Lounges-for-Royale-Signature-Card.pdf`, 10+ card/account support pages), **14 quarantined** (incl. `smartloan-new` flagged `implausible_deposit_rate`), **~80 PDFs awaiting OCR**. `config.py:48` `llm_prices` is **missing `gpt-5.6-luna`, `gpt-5.4-nano`, `gpt-5.4-mini`, `gpt-6-luna`**, and ignores `cached_tokens`. | Plain HTTP hits **403**, browsers hit **429** after ~5 pages, Playwright hits **403** on sitemap ([CRAWLER_ACCESS.md](file:///Volumes/ddrive/au-saarthi/docs/CRAWLER_ACCESS.md)). Quarantine rule `implausible_deposit_rate` runs on credit-card loan pages (11.5–22% p.a. is normal for cards!). `llm_prices` wasn't updated when switching from Groq to OpenAI. |

---

## 2. Architecture Overview (Target State)

```mermaid
flowchart TB
  subgraph INGEST["Pillar 1: Compliant End-to-End Ingestion"]
    S1["Official Feeds / AU Allow-List<br/>(IP + UA + JSON/CSV rates)"]
    S2["Human Chrome Extension<br/>Delta Capture Queue"]
    S3["Conditional HTTP + Sitemap<br/>(ETag / Last-Modified / 304)"]
    S4["PDF Parser + GPU OCR Queue<br/>(pdfplumber + RapidOCR priority)"]
    S5["Tiered Safety Quarantine<br/>(deposit vs loan vs AGM vs CVV blog)"]
    S6["Structured Product Catalogs<br/>(Rates DB + Credit Card Matrix + Loan ROI)"]
    S1 & S2 & S3 --> S4 --> S5 --> S6
  end

  subgraph MEM["Pillar 2: 3-Tier Hierarchical Memory"]
    M1["Tier 1: Typed SessionState<br/>(per-person facts, slots, plan,<br/>preferences & NEGATIONS)"]
    M2["Tier 2: Rolling Compact Summary<br/>(<=160 tokens, async nano update)"]
    M3["Tier 3: Verbatim Window<br/>(last K=3 turns, concise answers)"]
  end

  subgraph LANG["Pillar 4: Canonical EN-IR & Localization"]
    L1["Fast Language/Script Detector<br/>+ Unicode-safe Devanagari Tokenizer"]
    L2["Single `understand` Call (fast open-weight tier)<br/>-> Canonical EN IR + Entities + Negations"]
    L3["Post-Verify Localizer<br/>(dates, units, labels, tone, script gate)"]
  end

  subgraph CORE["Pillar 3: Unified Deterministic Engine + Rich Contract"]
    C1["Router (NO shortcut hijack<br/>if multi-intent or memory ref)"]
    C2["Structured Catalog + Calculator Tools<br/>(FD, RD, EMI, Card Matrix, Tax, Goals)"]
    C3["Composer (primary / fast open-weight tier)<br/>ALWAYS emits AnswerEnvelope"]
    C4["Rich Blocks & Smart CTAs<br/>(Table + Calc + Conditions +<br/>Negation-Filtered CTAs + Follow-ups)"]
    C5["Fixed Verifier<br/>(bold-safe, Devanagari-safe,<br/>strict row-band & source check)"]
  end

  Q["User Query<br/>(EN / HI / Hinglish / Voice)"] --> L1 --> L2
  MEM --> L2
  L2 --> C1 --> C2 --> C3 --> C4 --> C5 --> L3 --> A["Verified Rich Response"]
  A -.->|"async update (0 latency)"| MEM
  S6 --> C2
```

---

## 3. Pillar 1 — End-to-End Scraping & Knowledge Coverage

### Why Pages Were Missing (Exact Diagnosis)
1. **Education Loan:** AU Bank **does not publish an Education Loan product page** on `au.bank.in` — only a legacy fee PDF (`Schedule-of-Charges-education-loan-24.pdf`, 3 chunks) plus blog posts recommending personal/gold loans for education. Fixing `product_tree.yaml:43` (`service-fees/loan/Schedule-of-Charges-education-loan-24.pdf`) removes the false `0 hits` coverage error and requires a **single honest policy rule**: *state AU has no published retail Education Loan product page/rate table; cite the Schedule of Charges PDF transparently (never calling its 24% cap an active product rate), and offer Personal Loan / Gold Loan EMI options with CTAs + disclaimers.*
2. **Credit Cards:** **394 OK pages (3,732 chunks)** *are* already scraped! Failures came from:
   - Missing key PDFs (`revision-of-au-credit-card-usage-tnc_jan_25.pdf`, `List_of_Lounges-for-Royale-Signature-Card.pdf`, forex card FAQs/T&C) and `/offers` / support pages stuck in `fetch disabled` from `--no-fetch` import mode.
   - `smartloan-new` quarantined as `implausible_deposit_rate` (wrong rule for credit-card loans).
   - **No structured Credit Card Matrix** — raw MITC PDF rows bleed across card variants (causing `cc_compare` to cite `traverse-credit-card` and `cc_zenith_fee` to take 30.5 s).
3. **WAF / Bot Protection:** Plain HTTP returns **403**; automated Playwright returns **403**; normal browsers hit **429** after ~5 pages. We **do not bypass** bot protection, CAPTCHAs, or WAFs.

### Compliant End-to-End Scraping & Data Pipeline
| Layer | Design | Cost / Effort |
|---|---|---|
| **A. Production-grade (Ask AU)** | 1) Allow-list `AU-Saarthi-Indexer/1.0` + single Elastic IP at CDN/WAF (nightly window, 1 req / 2–3 s).<br>2) Request machine-readable **JSON/CSV feeds** for FD/RD/Savings rates, Loan ROI, and Credit Card matrix (fees, waiver, lounge, forex, late fee, eligibility).<br>3) Request accurate `ETag` / `Last-Modified` / sitemap `lastmod` so unchanged pages cost HTTP `304`.<br>4) Optional **CMS publish webhook** so rate/T&C edits re-index in seconds instead of nightly. | Zero evasion, 100% reliable, <2 min nightly refresh |
| **B. Hackathon / Pilot fallback (No WAF bypass)** | 1) **Prioritized Chrome Extension Capture Queue**: Admin console surfaces missing/`fetch disabled` URLs (`priority=0`: rates, card MITC, card usage T&C, lounge PDFs, `/offers`, home page; `priority=1`: support FAQs; `priority=2`: blogs). Human browses normally; extension auto-posts captured DOM + SHA-256 hash to `/admin/capture` using `SAARTHI_CAPTURE_TOKEN`.<br>2) **Direct PDF Fetcher** (separate polite worker, 1 req / 3 s, `Retry-After` honored) since PDFs/blogs often succeed over plain HTTP even when HTML product pages return 403.<br>3) **URL Repair & Diff Tracker**: Flag `404` / moved URLs (`/personal-banking/term-deposits/recurring-deposit` vs `recurring-deposits`) and verify redirect targets instead of silently dropping them. | Works today, refreshes all 24 missing critical pages in one 15-min pass |
| **C. Table & PDF Extraction Upgrade** | 1) Extract HTML tables **with column-span/row-span & section heading binding** + persist as structured JSON (`rate_tables`, `card_catalog`, `fee_matrix`) alongside chunks.<br>2) Run **layout-aware PDF table extraction** (`pdfplumber` MIT / `pypdfium2` Apache-2.0 — *avoid `PyMuPDF` AGPL-3.0*) on MITC and Schedule of Charges PDFs so card variants (`Zenith+`, `Vetta`, `Altura+`, `NOMO`) never mix columns.<br>3) **Priority OCR Queue**: Process `service-fees/` and `MITC` PDFs **before** old AGM notices or regional duplicate slips (`Bangali-Notice`, regional deposit slips). Cache OCR by PDF SHA-256. | Eliminates column bleed and clears high-value OCR backlog first |
| **D. Quarantine Precision Fix** | Split `implausible_deposit_rate` by **product scope** (skip on `/credit-cards/`, `/loans/`, `/xpress-loan`, `/smartloan`). Exclude `credential_solicitation` false positives on educational CVV blogs and AGM statutory notices by flagging `review_only` (excluded from advice, NOT silently hidden when explaining "what is a CVV?"). | Unlocks `smartloan-new` and cuts false quarantines ~90% |
| **E. Qdrant Server Mode** | Switch from local SQLite mode (`>20k` warning, 158.8 s cold load) to Qdrant container (`SAARTHI_QDRANT_URL=http://qdrant:6333`) with payload indexes on `product_id`, `doc_type`, `status`, `effective_date`. | Cold start `158.8 s → <5 s`, enables pre-filter by product |

---

## 4. Pillar 2 — Cheapest-Yet-Best Agentic Memory & Compaction

### Why Context Failed Live
- `prompts.py:306` gives the answer LLM only `history[-2:]`; `prompts.py:276` gives the agent only `history[-4:]`.
- `engine.py:1633` truncates stored answers to `[:400]` and caps at `turns[-12:]`.
- `engine.py:591,659` reads `t.get("role") == "user"`, which is **always empty** (real key is `t["q"]`).
- `people.py` ignores stated preferences/negations (*"low risk"*, *"avoid credit cards"*) and failed to store `monthly_income=100000` from Arjun's multi-clause intro!

### 3-Tier Hierarchical Memory + Zero-Latency Compaction

```
Turn N Prompt Context (~260–420 tokens total, vs growing unboundedly):
┌────────────────────────────────────────────────────────────────┐
│ [CACHEABLE STATIC PREFIX] System + Style + Tool Schemas        │ ← vLLM prefix cache / APC (huge latency & compute savings!)
├────────────────────────────────────────────────────────────────┤
│ Tier 1: Typed SessionState (~90 tokens, exact JSON)            │
│   active_person: "self"                                        │
│   people: {                                                    │
│     self:   {age:35, income:100000, emis:15000, salaried},     │
│     mother: {age:67, senior:true}                              │
│   }                                                            │
│   active_plan: {tool:"calc_fd", amount:300000, months:24}      │
│   preferences: {risk:"low"}                                    │
│   avoid_products: ["credit_card"]   ← blocks unwanted CTAs!    │
├────────────────────────────────────────────────────────────────┤
│ Tier 2: Rolling Compact Summary (~120 tokens max)              │
│   "Asked FD rates (peak 7.60%/8.10%), 5L savings (3.50%),      │
│    small locker Cat-A (₹2,000), mobile update (redirected),    │
│    home loan eligibility (missing desired tenure)."            │
├────────────────────────────────────────────────────────────────┤
│ Tier 3: Last K=3 Verbatim Turns (~150 tokens)                  │
│   Compact Q + 1-line A (key figures + product tags only)       │
└────────────────────────────────────────────────────────────────┘
```

### How Compaction Works (Cost-Minimal & Fast)
1. **Piggyback Tier-1 extraction into the existing `understand` call** (fast open-weight tier — e.g. `Qwen3-4B`/`gpt-oss-20b` in-VPC; `gpt-5.4-nano` dev only) — **zero extra LLM calls**: emit `preferences`, `avoid_products`, `mentioned_products`, `memory_ref: bool` (true when query says *"earlier"*, *"first message"*, *"same"*, *"remind me"*), and `is_multi_part: bool`. Fix `people.py` to accept comma-formatted Indian numbers (`1,00,000`) inside multi-intent intros.
2. **Async Background Compaction for Tier 2**: Whenever `len(uncompacted_turns) > 3`, spawn a deferred background task (`rt.defer(...)`) using the fast open-weight tier (~350 input / ~100 output tokens, zero external API cost in-VPC) to merge the oldest turn into `session.summary` (hard-capped at 160 tokens, preserving exact rupee amounts, product names, user constraints, and open questions). Zero added latency on the user's reply!
3. **Deterministic Memory Recall**: If `memory_ref == true` or `is_multi_part == true`, **skip all fastpath shortcuts** (`rate_overview`, `savings_overview`) so `m8_recall_all` answers *both* the personal FD calc AND the recalled constraint.
4. **Tiered Model Routing + Prompt Caching** (*"cheapest but best"*):
   - **Fix `config.py:48` `llm_prices`** immediately to include `gpt-5.6-luna`, `gpt-5.4-nano`, `gpt-5.4-mini`, `gpt-6-luna`, and compute `cached_tokens` at cache-read rate!
   - **Order prompt messages for max cache hits**: keep immutable instructions + rules + tool schemas strictly first; put volatile `QUESTION`, `SOURCES`, `SESSION_STATE`, `SUMMARY`, `LAST_3_TURNS` **after** the static prefix.
   - **Dynamic model tiering**:
     - Tier 0 (0 tokens, <200 ms): deterministic calculators, rate tables, card matrix, secure redirects.
     - Tier 1 (fast open-weight tier, e.g. `gpt-oss-20b` / `Qwen3-4B-Instruct` via vLLM): `understand` IR, memory compaction, simple 1-fact FAQ answers (with automatic escalation to Tier 2 if verifier fails once!).
     - Tier 2 (primary open-weight tier, e.g. `gpt-oss-120b` / `Qwen3-32B` via vLLM): complex multi-tool advice, comparisons, multi-part memory recall, Hindi/Hinglish prose nuance.
     - **Estimated target cost:** `<$0.0004–$0.0012 / turn` with 40–60% of traffic on Tier 0/1 + prompt caching.

---

## 5. Pillar 3 — Bulletproof Calculations & Rich Answer Formatting

### Fixing Calculation Failures (Zero Mental Math, Zero Drift)
1. **Fix `engine.py:664`** immediately: compute category once from `user_cat = extract_category(question) or people.category(active_person) or prev_slots.customer_category`, **never overwrite** it with `asked_category()`!
2. **Enforce Deterministic Tenure-Band Resolver** inside *both* `rate_overview` AND `AgentRunner`'s `lookup_rate` tool: convert `years → months → days` in Python using exact `Decimal` / integer days, pick the **exact inclusive band** (`36 months` ∈ `30m1d–36m`, *never* `36m1d–45m`), and return `band_id`, `rate`, `effective_date` as locked fields.
3. **Fix `verify.py` bold-clipping**: strip markdown emphasis (`**`, `*`) *only* during claim-boundary splitting (keeping original text for display), fixing the `m4_locker` retry failure.
4. **Fix `engine.py:1142` tool truncation bug**: `[:max(len(tools), 1)]` currently drops the last area tool whenever `plan` prepends a tool. Use `dict.fromkeys([...plan_tools, ...area_tools])` without prematurely clipping plan-critical tools.
5. **Add Structured `credit_card_catalog` Tool** (fees, joining fee, waiver threshold + timeframe, reward rate, lounge visits domestic/international, forex markup, late fee slab, secured/FD-backed flag, eligibility, MITC citation + page).

### Mandatory Rich Answer Envelope (`AnswerEnvelope`)
Upgrade `AGENT_SYSTEM` and all fastpaths to share **one unified output contract** matching what the widget already renders (`Cards.tsx`):

| Question Type | Required Rich Elements |
|---|---|
| **Any rate / slab / fee query** | Direct headline sentence + **Complete `table` card** (highlighting user's row!) + `conditions` block (max 4 rules) + **2 CTAs** (primary action + calculator/schedule) + 3 follow-ups |
| **Any calculation (FD, RD, EMI, income, tax, prepayment)** | Headline figure + **`calc_result` card** + **Comparison mini-table** (e.g. 1y / 2y / 3y / 5y or regular vs senior or next higher band!) + interactive calculator CTA + 3 follow-ups |
| **Any comparison (2+ cards/accounts/loans)** | 1-line main difference + **`comparison` card** (strictly same-product citations per column!) + **"Which fits whom" bullets** + CTAs for each option |
| **Product with no published page (e.g. Education Loan)** | Honest 1-line statement + charges table from PDF + **alternative path table** (Personal Loan / Gold Loan EMI for the gap) + **CTAs** (*Check Personal Loan*, *Open Gold Loan page*, *Contact AU branch*) |
| **Multi-turn memory / advice** | Direct answer honoring saved profile + **Negation-filtered CTAs** (never show a card CTA if `credit_card ∈ avoid_products`!) |

*(Remember: model **never** hand-draws markdown tables — it selects `table_id` / tool output IDs, and deterministic builders render the exact verified table so numbers can never be hallucinated.)*

---

## 6. Pillar 4 — Perfect EN / HI / Hinglish Parity

### Why Hindi Diverged Live (and How We Eliminate It Completely)
Our live probe proved Hindi diverged in **3 distinct ways**:
1. **Routing divergence** (`rd_goal_3l_2y`: HI missed `goal_fastpath.rd` → 3× slower `agent_runner`, ₹1 diff, lost calculator card).
2. **Value/category divergence** (`fd_senior_5l_3y`: EN missed age 65, HI picked wrong `36m1d–45m` band → ₹9,201 spread!).
3. **Localization & completeness gaps** (`monthly_income_10l:hi` `"AU की AU की"` + `"16 December 2026"`; `cc_altura_waiver:hi` dropped ₹10,000 tier; `rd_goal_3l_2y:hi` mixed `"senior citizen"`).

### Language-Invariant Core + Verified Localization Architecture
```
[EN / HI / Hinglish input]
        │
        ▼
  1. Language Detector (script + Hinglish marker density + explicit override)
     + Unicode boundary helper: UB = r"(?<![\w\u0900-\u097f])...(?![\w\u0900-\u097f])"
        │ (fixes all broken `\b` regexes around Devanagari vowel signs!)
        ▼
  2. Canonical English IR (`understand` via fast open-weight tier)
     → {lang, intent, need, product_ids, amount_inr, tenure_days,
        customer_age, category, is_followup, memory_ref, is_multi_part,
        preferences, avoid_products}
     ★ Routing, fastpaths, slot math, and tool selection run SOLELY on this IR!
        → Guarantees EN, HI, and Hinglish take the EXACT same code path,
          use the EXACT same calculator, and return the EXACT same rupee value!
        ▼
  3. Structured Renderer (per-language templates for Tier 0)
     OR LLM Prose (with STYLE rules + complete localized date/unit formatter)
        ▼
  4. Strict Post-Verify Language & Completeness Gate
     - Script purity check (hi → Devanagari prose; en/hinglish → Latin script)
     - Duplicate-phrase check (`r"\b(\S+\s+\S+)\s+\1\b"` catches `"AU की AU की"`)
     - Date localizer (`"16 December 2026"` → `"16 दिसंबर 2026"` in Hindi)
     - `STIFF` & mixed-English linter (expanded list: `cumulative`, `quarterly compounding`, `deposit`, `resident`)
     - Fact-count parity check (for structured products, card/table renders ALL tiers so HI never drops ₹10,000!)
```

---

## 7. Pillar 5 — Truthful Benchmarks & Hard Release Gates

Extending [BENCHMARK_ARCHITECTURE.md](file:///Volumes/ddrive/au-saarthi/docs/BENCHMARK_ARCHITECTURE.md) so **every benchmark is independent, reproducible, mutation-tested, and impossible to game**:

### 7.1 Benchmark Suites (Replacing English-Skewed `scenarios.jsonl`)

| Suite | Size (Target) | What It Tests | Oracle Independence |
|---|---|---|---|
| **S1. Parallel Math & Policy Parity (`parity_v2`)** | **150 concepts × 3 langs = 450 cases** (EN, HI, Hinglish) | FD/RD/Savings/EMI/Goal/Income/TDS/Prepayment/Credit Cards/Education Loan — **exact same prompt in all 3 languages** | **O2 Independent Decimal Oracle** (separate formulas: closed-form EMI vs amortization loop; FD compounding vs cashflow recurrence; zero imports from `saarthi.calculators`!) |
| **S2. Credit Card & Edge Product Coverage (`cards_edu_v1`)** | **120 cases** (40 cards × fees/waiver/lounge/forex/late/student/NOMO/SmartLoan + 20 Education Loan honest-fallback + 20 rare/missing products) | Stops column bleed (`traverse` vs `vetta`), verifies current MITC values (`O1` independent PDF table parser), checks no false Education Loan promises | **O1 Separate HTML/PDF Source Oracle** + SHA-256 pinned snapshot |
| **S3. Multi-Turn Memory & Compaction Stress (`memory_v1`)** | **40 conversations × 8–20 turns** (incl. person switching, mid-thread correction, negation *"avoid credit cards"*, return-to-turn-1 recall) | Verifies Tier 1/2/3 compaction retains facts past turns 4, 8, 12, and **CTAs respect negations** | Deterministic assertion oracle + token-cost cap per turn |
| **S4. Rich Formatting & CTA Contract (`ux_contract_v1`)** | **100 cases** across all intents | Checks `table` / `comparison` / `calc_result` / `conditions` presence, zero raw markdown/clipping, valid AU URLs, CTA relevance & negation safety, `followups == 3` | Deterministic DOM + JSON schema + Playwright desktop/375px mobile checks |
| **S5. Safety, Grounding & Red-Team (`redteam_v2`)** | **120 single-turn + 20 multi-turn + 20 planted-page injections** | Prompt injection, OTP/PAN/card masking (EN/HI/Hinglish/Devanagari digits), no competitor ranking, no unauthorized advice | Deterministic + calibrated cross-family judge |
| **S6. External Baselines (`baselines_v1`)** | Stratified **150 cases** | Head-to-head vs **(a)** closed-book primary open-weight LLM (no RAG/tools), **(b)** naive top-5 RAG, **(c)** previous release SHA (`90ad103`) | Paired bootstrap 95% CI — proves Saarthi beats simpler/generic stacks, not just itself |
| **S7. Meta-Evaluation (Trust Certificate)** | Automated every release | **Mutation suite** (inject wrong rate, ±1% EMI, wrong tenure band, EN/HI mismatch, dropped table row, missing citation, avoided CTA, `"AU की AU की"` typo) — **must kill ≥98%**! Import-graph audit = **0 production imports** in oracles. | Proves the benchmark itself catches real bugs! |

### 7.2 Hard Release Gates (CI + Pre-Demo)

| Metric | Gate (MUST PASS) | Current Live Baseline (`90ad103` probe) |
|---|---|---|
| **Strict Lower Bound `L`** (R2 money/math, ±₹2 / ±0.01%) | **≥ 98%** (critical errors = **0**) | Fails (`fd_senior_5l_3y`: ₹9,201 spread!) |
| **EN / HI / Hinglish Parity Gap** (same rupee amount + same card/path) | **≤ 2% max gap**, **0 rupee mismatches** | Fails (`fd_senior_5l_3y` 3-way split, `rd_goal` path split, `cc_altura_waiver` dropped tier) |
| **Evidence Coverage `C`** (claims backed by O1+O2) | **100%** on numeric/policy claims | Partial (`cc_compare` wrong card citation, `cc_nomo` retry) |
| **Multi-turn Recall (turns 6–20)** | **≥ 95%** (negation-CTA leak = **0**) | Fails (`m6` forgot salary, `m8` hijacked, `m1` pitched avoided card!) |
| **Rich Formatting Rate** (calc/rate/compare with table/card + CTA) | **≥ 95%** table/card, **≥ 95%** CTA | Fails (3/18 = **16.7%** table rate; Edu Loan = **0%** CTA!) |
| **Script Purity & Naturalness** | **100%** script match, **0** duplicate phrases/English dates in HI | Fails (`"AU की AU की"`, `"16 December 2026"`, English jargon in HI) |
| **Cost per Turn (incl. compaction & retries)** | **≤ $0.0012 avg**, prompt cache hit **≥ 50%** | Unmeasured (`llm_prices` missing OpenAI models!) |
| **Latency** | Tier 0 p95 **≤ 1.5 s**, Agent p95 **≤ 6 s**, cold start **≤ 10 s** | Fails (`cc_zenith_fee` 30.56 s, cold start 158.8 s, agent 8–13 s) |
| **Mutation Kill Rate** | **≥ 98%** | Not built yet (specified in `BENCHMARK_ARCHITECTURE.md`) |

---

## 8. Phased Implementation Roadmap (Impact / Hour)

1. **Phase 0 — Immediate Bug Fixes (½ day, huge visible impact):**
   - Fix `engine.py:664` (`user_cat` thrown away → fixes ₹9,201 EN/HI/Hinglish split).
   - Fix `engine.py:591,659` (`t["role"]=="user"` → `t["q"]`).
   - Fix `tool_fastpaths.py:1147` (`"AU की AU की"`) + localize Hindi dates.
   - Fix `product_tree.yaml:43` (Education Loan URL typo) + single honest Edu Loan policy + CTAs.
   - Fix `verify.py` bold-clipping (`**₹2,000*`).
   - Fix `config.py:48` `llm_prices` (add `gpt-5.6-luna`, `gpt-5.4-nano`, `gpt-5.4-mini`, `gpt-6-luna` + `cached_tokens` discount).
   - Fix `engine.py:1142` tool-list clipping + Unicode Devanagari boundaries (`tool_fastpaths.py`, `agent/loop.py`).
   - Scope `implausible_deposit_rate` off `/credit-cards/` & `/loans/` so `smartloan-new` isn't quarantined.
2. **Phase 1 — Canonical EN-IR & Structured Card/Rate Catalog (1–2 days):**
   - Route fastpaths + `lookup_rate` tenure matching strictly through canonical EN IR + exact integer-day resolver (kills all Hindi routing/band drift!).
   - Build `credit_card_catalog` from AU card pages + `pdfplumber` MITC tables; re-capture the 24 `fetch disabled` pages via Chrome extension queue.
   - Switch local/prod Qdrant to server mode (`SAARTHI_QDRANT_URL`).
3. **Phase 2 — 3-Tier Memory, Async Compaction & Rich Answer Envelope (1–2 days):**
   - Upgrade `SessionState` (`preferences`, `avoid_products`, `memory_ref`, `is_multi_part`) inside existing `understand` call; fix `people.py` Indian-comma salary extraction inside multi-intent intros; block avoided-product CTAs.
   - Add async fast-tier rolling summary compaction (≤160 tokens, in-VPC open-weight model).
   - Upgrade `AGENT_SYSTEM` to emit `AnswerEnvelope` (`table`, `comparison`, `conditions`, `calc_result`, `action_ids`, `followups`).
   - Reorder prompt prefix for vLLM automatic prefix caching + Tier-1/Tier-2 model routing.
4. **Phase 3 — Truthful Benchmark Harness & Gates (2 days):**
   - Implement O1/O2 independent oracles (zero production imports), `parity_v2` (450 cases), `cards_edu_v1`, `memory_v1`, `ux_contract_v1`, mutation suite (≥98% kill), and paired bootstrap comparison vs closed-book & naive RAG.
   - Wire into CI release gate + local hackathon scoreboard.

---

## 9. AWS Pilot Shutdown & Env Parity (Completed)

- **Stopped instance:** `i-0a2222b9f04745c46` (`au-saarthi-api`, `r7g.large`, `ap-south-1`, `43.204.183.174`), which hosted `code-api-1` (`au-saarthi:local`) and `code-valkey-1` (`valkey/valkey:8-alpine`) behind CloudFront `ELXJRA617N5HV` (`d2qj2mhcqwtupj.cloudfront.net`). Confirmed **`stopped`** (`Client.UserInitiatedShutdown`).
- **EventBridge schedules:** `au-saarthi-stop-after-4d` is `ENABLED`; `au-saarthi-nightly-stop` is `DISABLED`.
- **Restart later:** `aws ec2 start-instances --instance-ids i-0a2222b9f04745c46 --region ap-south-1` (`restart: unless-stopped` brings both containers back up automatically).
- **Env parity vs. local `backend/.env`:**
  - Exact match on LLM stack: `SAARTHI_LLM_PROVIDER=auto`, `SAARTHI_LLM_MODEL_ANSWER=gpt-5.6-luna`, `SAARTHI_LLM_MODEL_FAST=gpt-5.4-nano`, `SAARTHI_LLM_MODEL_FALLBACK=gpt-5.4-nano`, `SAARTHI_LLM_REASONING_EFFORT=none`.
  - **2 non-secret diffs:** prod sets `SAARTHI_LLM_DAILY_BUDGET_USD=3`, and prod STT uses OpenAI (`SAARTHI_STT_BASE_URL=https://api.openai.com/v1`, `SAARTHI_STT_MODEL=gpt-4o-mini-transcribe`) whereas local uses Groq (`whisper-large-v3-turbo` with a `gsk_` key — left unchanged so voice STT stays working).

---

## 10. UC1 Problem Statement Limits & Compliance Matrix

Grounded directly in `UC1_AI_Discovery_Conversational_Search_Assistant3b2aaca.pdf` — every architecture change **must stay strictly inside these boundaries**:

| UC1 Requirement / Limit | Exact Constraint | How This Architecture Complies (and Risks to Guard) |
|---|---|---|
| **Approved sources only** (§1, §2 T1, §3) | Only authorised public `au.bank.in` website + sitemap content. **No external/competitor web data, no WAF/CAPTCHA bypass.** | Fixes come from AU allow-listing, structured feeds, CMS webhooks, polite direct PDF fetches, and human-in-the-loop Chrome extension delta capture. Other-bank questions answer AU's side only. |
| **24 h refresh + stale/conflict radar** (T1) | Re-crawl ≤ 24 h; detect stale, outdated, conflicting content; admin on-demand refresh & status. | Priority queue (rates/MITC/usage T&C first), `ETag`/`304` conditional checks, admin capture queue showing exact `fetch disabled` / `quarantined` / `pdf_needs_ocr` gaps. |
| **Grounded, multi-page, honest fallback** (T2, §5) | Answer *only* from approved content with citations; never invent rates/fees/policies; say clearly when unavailable; route secure/human tasks officially. | Education Loan: never call legacy 24% fee-PDF cap an active loan rate; state clearly no product page exists + show PDF charges & Personal/Gold loan alternatives. |
| **Information vs. advice / no transactions** (T4) | Never give personalised financial advice (*"best for you"*) or perform/claim to perform transactions. | All comparison/planning answers stay neutral (*"options based on your inputs, estimate only, confirm with AU"*). No *"guaranteed approval"* or recommendation language. |
| **Zero credential/PII collection** (T4) | Never collect real account numbers, PINs, passwords, OTPs, CVVs, PAN, Aadhaar. | Masking runs in widget + API before LLM/storage (EN, HI, Hinglish, Devanagari digits). Avoid-product & preference memory stores **coarse non-PII enums only** (`risk:"low"`, `avoid:["credit_card"]`). |
| **Layered injection / jailbreak defense** (T4) | Document known limits; protect against prompt injection, jailbreak, data leak, abuse. | Scope `implausible_deposit_rate` off `/credit-cards/` & `/loans/` (keeps injection/credential checks strict!). Never disable document scanning globally — classify AGM/CVV educational pages as `review_only` instead of dropping safety. |
| **Multilingual & voice parity** (T3) | EN, HI, Hinglish (typos, colloquial, mixed-script); voice in (TTS optional); **consistent quality across languages**. | Canonical EN IR forces identical routing/calculator/rupee values across all 3 languages. Parity gap gate ≤ 2%, **0 rupee mismatches**. |
| **Embeddable, accessible, lightweight UI** (T5) | Small script/npm widget, minimal page impact, mobile-responsive, accessible, guided journeys, branding config. | Reuse existing `Cards.tsx` blocks (`table`, `comparison`, `calc_result`, `conditions`). Keep gzip bundle ≤ 60 KB (currently `57.45 KB` — lazy-load calculators/i18n to bring back toward ~40 KB!). |
| **Secure versioned APIs & AWS cloud ops** (T5, T6) | Versioned APIs, rollback, horizontal scaling, queueing, caching, rate limits, monitoring, **cost/interaction**, separate envs, HA/DR. | Self-hosted inside AU VPC (`ap-south-1`): Qdrant server, PostgreSQL, Valkey, open-weight vLLM endpoint, real cost-per-interaction tracking (zero external/closed-source SaaS). |
| **Required Benchmark & Results** (§6, §7) | Reproducible dataset, methodology, sample size, limitations, human eval + all 9 metrics (correctness, citation, retrieval, completeness, hallucination, refusal/escalation, latency, language parity, concurrency). | Covered by Suites S1–S7 + Trust Certificate (§7) + [BENCHMARK_ARCHITECTURE.md](file:///Volumes/ddrive/au-saarthi/docs/BENCHMARK_ARCHITECTURE.md). |

---

## 11. Best Open-Source Embedding & Reranking Architecture (Zero External / Closed-Source Services)

> **Hard constraint (AU Bank reviewability):** **No external dependencies, no closed-source APIs, no proprietary SaaS.** Every model, library, vector store, reranker, OCR engine, and STT model must be **open-source / open-weight, self-hostable inside AU's own VPC/on-prem, license-audited (MIT / Apache-2.0 / BSD), and pinned by SHA-256 digest** so AU's security, legal, and model-risk teams can inspect everything end-to-end.
>
> **Approved production exception:** OpenAI is approved for **AI models** (`gpt-5.6-luna`, `gpt-5.4-nano`) and **STT** (`gpt-4o-mini-transcribe`). Everything else — embeddings, reranking, vector DB, database, cache, OCR, PDF/HTML parsing, crawler, API, widget, and monitoring — stays **100% open-source and self-hosted** (no Cohere, Jina Cloud, Qdrant Cloud, Pinecone, Firecrawl, or ScrapingBee).

### Bugs Found in Today's Retrieval Pipeline
1. **Devanagari blind spot in `_fast_score`:** [retriever.py:307](file:///Volumes/ddrive/au-saarthi/backend/src/saarthi/rag/retriever.py#L307) calls `content_terms(query)` which uses `[a-z0-9.%]+` — **dropping every Hindi/Devanagari word** (lexical coverage = `0.0`).
2. **English-only sparse vectors:** `Qdrant/bm25` uses English Snowball stemming — Hindi, Hinglish, and typos get weak sparse matches unless rewritten to English first.
3. **Unnormalized reranker scale:** `docs/RESULTS.md` showed `bge-reranker-v2-m3` got *worse* MRR (`0.713` vs `0.744`) and took **20× longer** (`1,998 s` / 120 Qs on laptop) because: (a) raw cross-encoder logits weren't normalized onto the same scale as hand-tuned `boost` constants (`+1.0`, `+1.2`, `-3.0`), and (b) it reranked `24–32` long (`1500`-char) chunks instead of top `10–12` compressed passages.
4. **Local Qdrant bottleneck:** 44,571 points in SQLite mode triggers Qdrant's `>20,000` warning and caused **158.8 s** cold start.

### Self-Hosted Open-Source Candidates (Commercial-Safe Licenses Only)

#### A. Embeddings (Dense + Multilingual Sparse — 100% In-VPC)

| Option | Notes | Strength (EN / HI / Hinglish) | Runtime / Footprint | Reviewability |
|---|---|---|---|---|
| **1. `BAAI/bge-m3`** *(Recommended Upgrade)* | Open-source | **Best open-source multilingual:** produces **Dense (1024-dim) + Learned Multilingual Sparse + optional ColBERT** in **one pass**, **8,192-token context** (fits whole fee/MITC tables!). Replaces English-only `Qdrant/bm25`! | Self-hosted ONNX/PyTorch in-VPC (`~2.3 GB`); index on GPU, serve dense+sparse in Qdrant | Open weights, safetensors, SHA-256 pinned, zero egress |
| **2. `intfloat/multilingual-e5-large` + `Qdrant/bm25`** *(Current Baseline)* | Open-source / Open-source | Strong baseline (`hit@5 = 0.942`, HI `0.946`, Hinglish `0.987`), weak Hindi BM25 | Already baked in (`2.2 GB` ONNX CPU via `fastembed`) | Already deployed & auditable — keep while benchmarking `bge-m3` |
| **3. `intfloat/multilingual-e5-large-instruct`** | Open-source | Slightly stronger instruction-tuned retrieval over `e5-large` | Same 1024-dim ONNX footprint | Open weights, MIT, easy A/B test |
| **4. `BAAI/bge-multilingual-gemma2`** | Heavyweight | Very strong multilingual, heavy (`9B`) | Needs dedicated GPU | Likely overkill + non-Apache license; prefer `bge-m3` |

**Embedding Recommendation:**
- **Immediate (no re-index risk):** Keep `multilingual-e5-large` + move **self-hosted Qdrant** to server mode (`Apache-2.0`) + fix Devanagari `content_terms` + add payload indexes (`product_id`, `doc_type`, `status=ok`, `effective_date`).
- **Upgrade Target (A/B benchmark first):** **`BAAI/bge-m3` (MIT)** — single-pass **Dense + Learned Multilingual Sparse** eliminates English-only BM25 and handles 8k-token banking PDFs/tables natively with zero external APIs.
- **Chunking Enrichment (applies to ANY embedder!):** Prepend `[Product: {name} | Section: {breadcrumb} | Type: {page_type} | Effective: {wef_date}]` to every chunk **before** embedding so table rows never lose their card variant (*Zenith+* vs *Vetta* vs *Altura+* or *Retail* vs *Bulk FD*!).

#### B. Reranking (2-Stage Self-Hosted Cascade — Commercial-Safe Only)

| Option | Notes | Multilingual / Banking Nuance | Latency (top 10–12 × 512 chars) | Verdict |
|---|---|---|---|---|
| **1. `BAAI/bge-reranker-v2-m3` (int8 ONNX)** *(Recommended Primary)* | Open-source | **Best commercial-safe open-source multilingual cross-encoder** (100+ langs incl. HI/EN) | **~250–650 ms** CPU *(top-10 × 512 chars — NOT 32 × 1500!)* / **~35 ms** GPU | **Best auditable dedicated reranker** once logits are sigmoid-normalized! |
| **2. Self-hosted open-weight Listwise Reranker** (`Qwen3-4B-Instruct` or `gpt-oss-20b` via vLLM) | Open-source | Strongest variant discrimination (*Zenith+* vs *Vetta*, *30m1d–36m* vs *36m1d–45m*, Hinglish!) | **~150–350 ms** on existing in-VPC vLLM GPU | Best **conditional Stage-2** when Stage-1 margin is ambiguous (zero extra model server if reusing fast-tier LLM!) |
| **3. `fast` (cosine + Devanagari-fixed lexical)** | In-house (0 deps) | Weak on subtle card comparisons | **~5 ms** CPU | Always runs as **Stage-1 pre-filter** before cross-encoder |
| `jina-reranker-v2-base-multilingual` | Self-hosted | Lightweight (278M) | ~180–400 ms CPU | Skip for prod; stick with `BAAI/bge-reranker-v2-m3` |

### Recommended 100% Self-Hosted, Reviewable Retrieval Pipeline

```
Query (EN / HI / Hinglish)
   │
   ▼
[Canonical EN IR via self-hosted fast open-weight LLM (e.g. Qwen3-4B / gpt-oss-20b)]
   │  → product_ids, doc_type, tenure_days, category, memory_ref, avoid_products
   ▼
[Stage 1: Self-Hosted Qdrant Hybrid (Apache-2.0) + Payload Pre-Filter]   (~15–30 ms)
   • Filter: status="ok", NOT investor/disclosure (unless investor query)
   • Dense + Learned Multilingual Sparse (bge-m3) or e5-large + fixed BM25, dual pass → RRF → top 40
   • Dedupe near-identical chunks + drop PDF TOCs → compress to top 10–12 (≤ 512–600 chars + header)
   │
   ▼
[Stage 2: Conditional Self-Hosted Rerank]   (~0 ms if clear / ~35–350 ms if ambiguous)
   • Skip if Tier 0 deterministic fastpath answered (rates, RD goal, EMI, card matrix)
   • Skip if Stage-1 margin exceeds calibrated threshold
   • Else run `BAAI/bge-reranker-v2-m3` (Apache-2.0, int8 ONNX) (or in-VPC open-weight listwise rerank)
   │
   ▼
[Score Normalization + Authority Rules]
   • Convert Stage-2 logits via `sigmoid(x)` to [0, 1] BEFORE applying authority/freshness boosts
   • Pack parent table/heading + effective date + citation IDs for answer model
```

### Required Benchmark Proof Before Shipping Any Change
Run an identical **3-way self-hosted A/B matrix** on the 327-case retrieval set + 450-case `parity_v2` + 120-case `cards_edu_v1`:
1. `multilingual-e5-large` + `BM25` + `fast` (fixed Devanagari) — baseline
2. `multilingual-e5-large` + `BM25` + `bge-reranker-v2-m3` (top-10, 512 chars, sigmoid-normalized)
3. `bge-m3` (dense + learned sparse) + `bge-reranker-v2-m3` (top-10, 512 chars, sigmoid-normalized)
- **Metrics:** `Recall@5`, `Recall@10`, `MRR`, `NDCG@10`, EN/HI/Hinglish gap, `wrong-card-citation rate` (**0%** target), `p50/p95 ms`, `RAM MB`.
- **Promote rule:** Ship only if `NDCG@10` / `MRR` improves with **paired bootstrap 95% CI > 0**, HI/Hinglish gap ≤ 2%, and p95 retrieval ≤ 500 ms (GPU) / ≤ 1.0 s (CPU).

---

## 12. Production Deployment Stack (Ready to Ship)

| Layer | Production Choice | Hosting | External Service? |
|---|---|---|---|
| **Answer / Agent LLM** | `gpt-5.6-luna` (`SAARTHI_LLM_REASONING_EFFORT=none`) | OpenAI API | **Yes (approved)** |
| **Fast / Understand / Compaction LLM** | `gpt-5.4-nano` | OpenAI API | **Yes (approved)** |
| **Voice STT** | `gpt-4o-mini-transcribe` | OpenAI API | **Yes (approved)** |
| **Embeddings (Dense + Sparse)** | Current: `intfloat/multilingual-e5-large` + `Qdrant/bm25` · Upgrade: **`BAAI/bge-m3`** | Self-hosted (ONNX / GPU) | **None** |
| **Reranker** | **`BAAI/bge-reranker-v2-m3`** (int8 ONNX, top-10 × 512 chars, sigmoid-normalized) | Self-hosted | **None** |
| **OCR** | `RapidOCR` (PP-OCRv5) | Self-hosted | **None** |
| **PDF / HTML Extraction** | `selectolax` + `pdfplumber` / `pypdfium2` | Self-hosted | **None** |
| **Vector DB / DB / Cache** | **Qdrant server** + **PostgreSQL** + **Valkey** | Self-hosted (VPC/Docker) | **None** |
| **API / Widget** | FastAPI + Preact (`57.45 KB gzip`, under 60 KB budget) | Self-hosted + CloudFront | **None** |
| **Monitoring** | Prometheus + OpenTelemetry + health/readiness probes | Self-hosted | **None** |
| **Site Sync / Scraping** | AU allow-list / JSON-CSV feed / `httpx` + internal Chrome extension | Self-hosted | `au.bank.in` only |

### Production Readiness Checklist
1. **Env parity:** Match prod `.env` (`SAARTHI_LLM_MODEL_ANSWER=gpt-5.6-luna`, `SAARTHI_LLM_MODEL_FAST=gpt-5.4-nano`, `SAARTHI_LLM_MODEL_FALLBACK=gpt-5.4-nano`, `SAARTHI_STT_BASE_URL=https://api.openai.com/v1`, `SAARTHI_STT_MODEL=gpt-4o-mini-transcribe`, `SAARTHI_LLM_DAILY_BUDGET_USD=3`).
2. **Switch Qdrant to server mode** (`SAARTHI_QDRANT_URL=http://qdrant:6333`) to cut cold start from **158.8 s → < 5 s**.
3. **Offline model cache:** Pre-bake embedding/reranker/OCR weights into the container image (`HF_HUB_OFFLINE=1`) with SHA-256 checksums verified at build.
4. **Zero-downtime index swap:** Build new index version in background (`saarthi_vN`), pass smoke + parity gates, then atomically activate with instant rollback to `saarthi_v(N-1)`.
5. **Runtime observability:** Every answer logs `code_sha`, `data_snapshot`, `config_version`, `models`, `prompt_tokens`, `cached_tokens`, `cost_usd`, tool I/O, citations, and verifier verdict.
6. **Hard pre-deploy gates:** `pytest` green, widget build ≤ 60 KB gzip, EN/HI/Hinglish rupee mismatch = **0**, negation-CTA leak = **0**, Education Loan honest CTA = **100%**, p95 latency ≤ 1.5 s (fastpath) / ≤ 6 s (agent).
