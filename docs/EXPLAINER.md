# AU Saarthi — the complete explainer

A plain-language guide to what was built, how it works, how it gets to AWS, what it costs, how it scales,
and what to build next. Short technical notes are in `ARCHITECTURE.md`, `INTEGRATION.md`, `RUNBOOK.md`
and `COMPLIANCE.md`.

---

## 1. What Saarthi is, in one paragraph

Saarthi is a search assistant that sits on AU Small Finance Bank's public website. A visitor asks a question
in English, Hindi or Hinglish (typed or spoken, typos are fine). Saarthi answers **only** from AU's own web pages.
It shows which page and which sentence each fact came from, and can highlight that exact sentence (or table row)
on AU's page. It lists every other page about the topic, best first, so the user can pick a different one.
It ends with one official next step (e.g. "Open an FD"), clearly labelled and easy to decline. It never
touches an account, never asks for an OTP or PIN, never gives investment advice, and says "I couldn't find
this reliably" instead of guessing. A nightly job re-reads the whole website, so answers follow the site
when rates or pages change.

---

## 2. What happens when someone asks a question

```
"senior citizen FD rate 2 saal ka kitna hai?"
        │
  1. Firewall (in the browser, then again on the server)
     OTP / PIN / CVV / card / Aadhaar / PAN numbers are masked before anything is sent or logged.
        │
  2. Fixed replies (rules, no AI, ~1 ms)
     Lost card, distress, an attack → the right reply and official channels at once.
     Minor detected                 → no offers for the rest of the session.
        │
  3. AU's own tables (no AI)
     Rates, deposit and EMI sums, savings goals, monthly income: answered outright from the published rows.
        │
  4. Search (CPU only, no AI cost)
     Hybrid search: meaning (multilingual e5 vectors) + keywords (BM25), fused, then re-scored.
     Hindi and Hinglish are put into English search words by a built-in banking dictionary.
     Admin-approved "pins" can boost the right page.
        │
  5. Evidence: the best passages, the facts of the products named, every product when one must be chosen.
        │
  6. Answer (one AI call, up to two more if it needs a rate or a sum), **each sentence checked before it is shown**:
     • every number must be in the cited sentence or a calculation (7.50% must really be on that row),
     • the source must be about the product named; links must be AU's own,
     • the reply must be in the user's language.
     A sentence that fails is left out. Nothing left → "couldn't find this reliably" + closest pages.
     A scam or a payment problem → the AI reads what happened, fixed rules give the advice and channels.
        │
  7. Around it: citations with "Show on page" links, a calculator card when useful, ONE official button +
     "Explore other options" + "Not now", a labelled "Suggestion", follow-up questions, "Talk to a person".
        │
  8. Log (masked): question, answer, pages shown, cited quotes, cost, latency. Kept 30 days.
```

The answer appears sentence by sentence as each one passes.
No unverified text is ever shown.

---

## 3. Everything that was built

### 3.1 The website reader (crawler and indexer)
| Feature | What it does |
| --- | --- |
| Sitemap discovery | Reads AU's sitemaps, follows redirects, normalises URLs, applies include/exclude rules (`site.yaml`). |
| Polite fetching | Conditional requests (ETag / Last-Modified), so unchanged pages cost almost nothing; concurrency and delay limits; robots-style exclusions. |
| Clean extraction | Removes menus, footers and cookie banners; keeps headings, paragraphs, FAQs and **tables**, including merged cells and stacked headers, so "18 months 1 day to 24 months → 7.50%" stays together. |
| Duplicates | Exact duplicates (hash) and near-duplicates (MinHash) are detected; only one copy is used. |
| Updates | Each run classifies every page as **new / changed / unchanged / removed**. Changed pages are re-indexed; a page missing from the sitemap twice is retired. |
| Change log | Rate, fee and limit values are compared old → new (e.g. `7.50% → 7.25%`) and shown in the admin "What changed" tab. |
| Freshness | When content changes, cached answers are retired and the conflict list reloads within a minute, on every API server. |
| Conflicts | The same rate shown differently on two pages is flagged; the user sees both values with sources. Conflicts close themselves when the site is fixed. |
| Stale content | Offers whose validity date has passed are never used as evidence and are flagged. |
| Injection scan | Pages containing instructions aimed at AI ("ignore previous instructions…") are quarantined. |
| Versioned index | A full rebuild creates a new index version; switching back is one click (rollback). |

### 3.2 The answer engine
Plain rate questions, sums and savings goals are answered from AU's tables without the AI model, usually in under a second.

For everything else, Saarthi first collects the evidence: the pages that fit, the facts of the products named, and, when one must be
chosen, every product of that kind. The model then writes the answer in one go. If it needs a rate or a sum, it asks a tool. It has
the same 31 for every question and picks by itself (loan budget, EMI options, purchase plan, gold, SIP, FD, RD, savings, product facts, search). When a question could mean two different things, it asks. At most three model
calls are made for a question.

Each sentence is checked before the customer sees it: its source, its numbers, its product. A sentence that fails is left out.

**Scams and payment problems.** The model reads what happened; fixed rules decide the advice. "He wants my OTP to update KYC" is
treated as a scam, "how do I update my KYC?" as an ordinary question, and a failed UPI payment as a failed payment.

**Memory.** A follow-up ("and for senior citizens?", "and over 15 years?") changes the last question or sum instead of starting again.

Also: voice input (Whisper), "explain simply", read-aloud, a circuit breaker to search-only, an answer cache and a kill
switch.

### 3.3 The widget (what customers see)
- One script tag; Shadow DOM so AU's CSS and Saarthi's never clash; ~58 KB gzipped; loader 0.6 KB.
- Accessible (keyboard, screen reader labels, focus handling), mobile-friendly, AU branding via CSS variables.
- **Show on page**: highlights the exact sentence, or for tables the exact **row** (it matches every cell, so it
  picks the senior-citizen table, not the regular one with the same tenure). Works across pages via `#saarthi=`.
- **Pages about this (N)**: every page on AU's site that's about the question, ranked, with the matching snippet
  and "Show on page". Top 3 shown, "Show all" for the rest.
- **Not the right page?** The user picks the page that fits (or "None of these"). It goes to the admin team,
  **nothing changes until a person approves it**.
- Official action button + "Explore other options" + "Not now"; a clearly labelled "Suggestion"; "Talk to a person".

### 3.4 The admin console
| Section | The question it answers |
| --- | --- |
| Today | Is Saarthi healthy, and what needs a decision from me? |
| Customers | What do people ask, by product and language? Where do they leave without an answer? Which buttons do they use? |
| What Saarthi knows | AU's website as a tree of departments and products: what is read, changed, missing or failing, down to each page. Check, start, pause and **stop** an update here. |
| Website issues | Pages that disagree with each other, expired offers, questions the site does not answer, fixes to approve. |
| Settings | AI answers on or off, buttons and suggestions, versions with rollback, the audit log. |

Sign-in: local key for development; in AWS, the bank's SSO (Cognito, MFA required, or federated to AU's IdP),
and only members of the `saarthi-admin` group can use the admin API.

### 3.5 Quality: tests, benchmark and the judge
- **1,761 backend tests + 508 widget tests** (30 December 2026), offline (fake LLM, hashing embedder), run in CI on every change. Another 20 use
  the real search and privacy models.
- **Benchmark**: 327 questions (183 English, 83 Hinglish, 61 Hindi) covering rates, limits, eligibility,
  products, processes, comparisons, follow-ups, typos, out-of-scope, secure-channel, attacks and credential
  bait. Many are generated from AU's real rate tables, so the right answer is known.
  - Search only, 29 December: the right page was found for **271 of 277** questions (97.8%).
  - Full answers with `gpt-6-luna`, 29 December: **322 of 327** right, 3 partly right, 2 wrong, after a reading of every failure.
- **387 everyday questions on a laptop and on the live site**, 30 December: 322 right, 48 partly and 17 wrong on the laptop; 265, 44 and
  24 of the 333 asked on the live site. The causes are in [RESULTS.md](RESULTS.md).
- **LLM as judge (offline only)**: a different model family from the answer model scores answers for
  groundedness, right page and completeness. It runs nightly on a sample, and on demand from the admin panel.
  Low scores become fix suggestions. It never sits in the live answer path (no extra latency or cost per
  question) and never changes anything by itself.

### 3.6 Safety and compliance (see `COMPLIANCE.md`)
Layered defences: browser + server credential masking, rules router, injection scan of questions **and** of
crawled pages, untrusted-content fencing in prompts, output verification, AU-only links, rate limits, WAF,
kill switch, circuit breaker, masked logs with 30-day retention, audit log, no cookies or tracking in the widget,
information-not-advice wording, no transactions, minors mode, nudge log for dark-pattern audits, human escalation.

### 3.7 Demo on the real website
`extension/` is a Chrome/Edge extension that shows the real widget on www.au.bank.in **in your browser only**,
clearly labelled as a local demo. Optional **Learn pages as I browse**: every AU page you open is added to your
local index within seconds, so the demo can cover the whole site without automated fetching (AU's Cloudflare
blocks unknown bots, and that's respected). In production, AU allow-lists the crawler's fixed IPs instead.

---

## 4. Does it work across the whole website?

**Yes, by design.** The crawler starts from AU's sitemaps and processes every allowed page (default limit 5,000).
The nightly job keeps it current: new pages are added, changed pages re-indexed (including a single changed cell
in a rate table), removed pages retired, and cached answers retired when anything changes.

**The data of 26 December 2026 has 3,734 pages ready to answer from** (47,092 passages), out of 4,088 addresses known. AU's CDN blocks automated fetching from unknown machines, so pages were captured
slowly and politely, stopping on any challenge. Measured results and the requirement-by-requirement status are in
[RESULTS.md](RESULTS.md). To widen coverage or keep it fresh:
1. **Production (the real answer):** AU allow-lists the crawler's fixed egress IPs (Terraform output
   `crawler_egress_ips`) and its user agent in Cloudflare. Then the nightly job covers the full site.
2. **Demo:** turn on "Learn pages as I browse" in the extension and click through the site; each page is indexed
   within seconds.
3. **Any time:** admin → What Saarthi knows → Check AU's site → Start update, or `saarthi crawl --changed`.

### The update worker ("whenever I run it, it checks for updates")
| How to run it | Where |
| --- | --- |
| Automatically every night at 02:00 IST | AWS EventBridge Scheduler → ECS task (`saarthi crawl --changed`). Alarm if it fails or doesn't finish in 24 h. |
| On demand | Admin console → What Saarthi knows, or `uv run saarthi crawl --changed`. See `RUNBOOK.md` for the load limits and Stop. |
| A rebuild into a new index version (safe switch, rollback) | `saarthi crawl --rebuild` or the admin option. |
| Locally, on a timer | `SAARTHI_SCHEDULER_ENABLED=true` runs the same job in-process. |

Each run: discovers → fetches only what changed → extracts → de-duplicates → chunks → re-embeds changed chunks →
recomputes facts, conflicts, stale items → logs what changed (pages and values) → retires cached answers.

---

## 5. Running it locally

```powershell
cd backend; uv sync; uv run saarthi serve --port 8000     # API + demo page at http://127.0.0.1:8000
cd widget; npm ci; npm run build; npm run build:extension  # widget, admin console, extension
uv run saarthi crawl --no-fetch                              # re-process stored pages
uv run saarthi eval --retrieval-only                         # benchmark, no LLM needed
uv run saarthi judge --sample 20                             # judge recent answers (server must be stopped locally)
uv run pytest -q                                             # 1,761 tests, offline
```
Local = one process: SQLite, embedded Qdrant (on disk), in-memory cache, the OpenAI API for the LLM, CPU embeddings.
Docker Compose runs the production-like stack (Postgres, Qdrant server, Valkey) on one machine.

---

## 6. Deployment on AWS (ap-south-1, Mumbai)

### 6.1 The shape
```
 AU page ──script──► CloudFront (widget files, S3 private)            Admin ──SSO──► Cognito (MFA)
    │
    └──API calls──► WAF ─► ALB (HTTPS, TLS 1.2+) ─► ECS Fargate "api" (2–8 tasks, ARM, autoscale)
                                                    │      │        │        │
                                   Qdrant (ECS + EFS) RDS Postgres  Valkey   S3 raw pages
                                                    │
                      LLM: gpt-6-luna (OpenAI API) or Bedrock, key in Secrets Manager
 EventBridge Scheduler ─► ECS tasks: nightly crawl 02:00, judge 04:30, log purge 05:00 (IST)
 CloudWatch: logs, dashboard, alarms (5xx, latency, no healthy task, crawl failed/missed) → SNS email; Budget alerts
```
Everything stays in ap-south-1 (India), except CloudFront's global edge cache for the public widget files.

### 6.2 Step-by-step plan
1. **Prerequisites (once):** AWS account and region ap-south-1; an S3 bucket for Terraform state; domain names
   (`saarthi-api.au.bank.in`, `saarthi-cdn.au.bank.in`) with ACM certificates (API in ap-south-1, CDN in
   us-east-1); a GitHub OIDC deploy role; the OpenAI API key.
2. **Dev environment:** run the `deploy` workflow with `env=dev`. It builds the ARM image, pushes it to ECR with
   the commit SHA as tag, runs `terraform apply`, and publishes the widget to S3/CloudFront.
3. **Secrets:** `aws secretsmanager put-secret-value --secret-id <llm_secret_arn> --secret-string <key>`
   (the database password is created and rotated by RDS itself).
4. **Allow-list:** AU's web team allow-lists `crawler_egress_ips` + the crawler user agent in Cloudflare.
5. **First index:** admin console → Crawl now (rebuild), or start the crawl task once. Check the Content radar.
6. **Quality gate:** `saarthi eval --api https://<dev-api> --judge`. Go only if correctness, citation accuracy and
   refusal/escalation accuracy meet the agreed bar, with 0 leaks.
7. **Admin users:** create users in Cognito (or federate AU's IdP) and add them to `saarthi-admin`.
8. **Staging embed:** AU adds the `embed_snippet` and the `csp_additions` to a staging copy of the site; UAT
   (accessibility, Hindi/Hinglish, mobile, kill-switch drill, rollback drill).
9. **Prod:** same workflow with `env=prod` (GitHub Environment approval). Multi-AZ database, NAT per AZ, private
   VPC endpoints, 2+ API tasks. Subscribe the alarm email.
10. **Rollback at every layer:** image (ECS circuit breaker auto-rolls back; or redeploy a previous SHA),
    config (one-click version rollback), index (activate the previous version), widget (S3 versioning),
    and the kill switch for AI answers.

### 6.3 Why these services (cost vs. performance)
- **No GPU, no SageMaker.** Embeddings and re-scoring run as ONNX on CPU inside the API container. Only the LLM is
  external, billed per token.
- **Fargate on ARM (Graviton):** about 20% cheaper than x86 per vCPU; no servers to patch.
- **Qdrant on one Fargate task + EFS** instead of OpenSearch: OpenSearch Serverless has a high minimum
  monthly bill; a self-managed Qdrant task costs a fraction. The index can always be rebuilt from S3 + Postgres,
  so one task with a fast restart is enough.
- **ElastiCache Serverless (Valkey):** pay for what you use; Valkey is cheaper than Redis OSS on ElastiCache.
- **RDS Postgres t4g:** small Graviton instances; Multi-AZ only in prod.
- **EventBridge Scheduler + ECS tasks** for nightly jobs: pay only for the minutes they run.

---

## 7. What it costs (estimates)

These are **planning estimates at public on-demand list prices** for ap-south-1, rounded. Confirm them with the
AWS Pricing Calculator before budgeting. The LLM line uses the `gpt-6-luna` price in `config.py`;
replace it with AU's contracted rate.

### 7.1 Infrastructure per month
| Item | Dev / test | Prod |
| --- | --- | --- |
| API on Fargate ARM (2 vCPU / 4 GB per task) | ~$60 (1 task) | ~$120–240 (2–4 tasks avg) |
| Qdrant task (1 vCPU / 2 GB) + EFS | ~$30 | ~$30 |
| Nightly crawl (4 vCPU / 8 GB, ~1 h), judge, purge | ~$6 | ~$6 |
| Application Load Balancer | ~$20–25 | ~$25–35 |
| NAT gateway(s) | ~$40 (1) | ~$80 (2) + data |
| Private VPC endpoints (ECR, logs, secrets, Bedrock) | off | ~$70 |
| RDS PostgreSQL | ~$15–20 (t4g.micro) | ~$60–80 (t4g.small Multi-AZ) |
| ElastiCache Serverless Valkey | ~$8–12 | ~$15–25 |
| WAF (web ACL + rules + requests) | ~$10–12 | ~$15–25 |
| CloudWatch logs/metrics/alarms | ~$5–10 | ~$20–40 |
| CloudFront, S3, ECR, KMS, Secrets Manager, Cognito (free tier for ~10k MAU) | ~$5 | ~$10–20 |
| **Total (before LLM)** | **≈ $200–230 / month** | **≈ $480–700 / month** |

A leaner dev setup (no NAT by using public subnets for dev only, Fargate Spot for jobs, a 1 vCPU API task)
can go well under $150 a month.

### 7.2 Per question (variable)
| Part | Cost |
| --- | --- |
| Answer written by `gpt-6-luna` | plan with ~$0.001 (measured 30 December: $0.0005 on average, with test questions close together) |
| Plain rates and simple sums from AU's tables | **no LLM call** |
| Embeddings, search, re-scoring, verification | $0 extra (CPU already paid for) |
| Router-handled questions (lost card, attacks, out-of-scope), "not found" gate, cache hits | **no LLM call** |
| Voice question (Whisper, ~15 s of audio) | ~$0.0002 |
| **Typical answered question** | **≈ $0.001 (about 8–9 paise)** |

So 100,000 questions a month is about **$100 of LLM**; 1 million is about **$1,000**. Cache hits and router
short-cuts usually remove 20–40% of LLM calls. The nightly judge on 100 answers costs a few cents.

---

## 8. Scale

| Dimension | How it scales |
| --- | --- |
| Traffic | API tasks are stateless (sessions, cache and rate limits live in Valkey). Autoscaling adds tasks on CPU; ALB spreads load. Most of a request's time is spent waiting on the LLM, which is async, so one task holds many conversations at once. Raise `api_max_tasks` for peaks (salary day, rate changes). |
| LLM rate limits | Concurrency cap per task, waits as long as the provider asks, one retry for a lost request, a limit of 3 calls and 20 seconds per question, circuit breaker → search-only mode instead of errors. Ask the provider for a quota that matches peak QPS. **Known fault (30 December):** when the quota runs out, the customer is told the answer could not be found. |
| Content size | AU's site (~thousands of pages) is ~50–100k passages: a few hundred MB of vectors, so one small Qdrant task is enough. At millions of passages, enable Qdrant scalar/binary quantisation or move to a Qdrant cluster; the code doesn't change. |
| Crawl time | Incremental: unchanged pages cost one conditional request; only changed passages are re-embedded. A full rebuild of thousands of pages fits in the nightly window on one 4 vCPU task. |
| Database | Small tables; Postgres handles it easily. Interaction logs are purged after 30 days. |
| Regions / DR | Single region (India). Recovery: Postgres automated backups (+ snapshots), S3 versioning, EFS backup; the vector index is rebuildable from S3 + Postgres. Target RTO ~1 h, RPO ~24 h for the index (it is derived data). |

### Speed: what's already done and what's next
Already done: CPU ONNX models loaded once; hybrid search in one round trip; answer cache; router and gate skip
the LLM where possible; small prompts (top passages only); "low reasoning" mode; each sentence shown as soon as it is checked.
Next, in order of payoff:
1. **Semantic cache**: reuse a verified answer for a paraphrase ("FD rate for seniors 2 yrs" ≈ "senior citizen
   2-year FD interest"), keyed on the index revision so it can never serve an old rate. Saves 20–40% of LLM calls.
2. **Skip the understand call** for clean, single-language questions with no history (rules decide). Saves one LLM
   round trip (~0.3–0.8 s).
3. **Run understand and a first search in parallel** on the raw question.
4. **Provider prompt caching** for the fixed system prompt (cheaper and faster input tokens).
5. **Pre-compute answers** for the top 200 questions after each crawl (verified offline), so they're instant.

---

## 9. Ideas that fit the brief (brainstorm)

Built in this round: ranked page list, "wrong page" feedback → admin fix queue → approved pins, offline judge,
change log with old → new values, cache freshness, coverage/gap/thin/duplicate-title checks, learn-as-you-browse.

Built since: **PDF documents and blogs.** Schedules of charges, MITC, key fact statements, policies and notices are
indexed like pages (about 700 customer PDFs chosen out of ~4,000 links; filings, superseded copies and translations
left out), with page-number citations that open the PDF at the right page. Tables become labelled rows; broken text
layers go to OCR (PaddleOCR on GPU or CPU). Blog posts are indexed as explanations; product pages and documents win
for numbers, and blog figures that disagree are flagged to the content team. Embeddings use the GPU when present.

Worth doing next, ranked for value to the bank:
1. **Allow-listed crawling.** Ask AU's web team to allow-list the indexer so nightly crawls never meet the CDN's
   bot check (today: polite retries, then browser captures). See docs/LATER.md.
2. **Rate-sheet reconciliation.** Upload the official rate circular (CSV); flag any rate on the website that
   differs from it. A compliance win: the website and the circular can't silently drift apart.
3. **Change alerts.** Email/Teams the product and compliance teams when a rate changes on the site, or when a
   conflict or stale offer appears (the data is already in "What changed").
4. **"Answer from this page".** When the user picks another page, answer again from that page only.
5. **More Indian languages** (Marathi, Gujarati, Punjabi, Tamil…): the embedding model is already multilingual;
   add prompts, a language switcher and eval sets per language.
6. **Page-aware starter questions**: on each product page, show the 3 questions people most ask about it (from logs).
7. **WhatsApp / app channel**: the same API behind AU's WhatsApp number or the AU 0101 app's help section.
8. **Grievance path**: when a user is unhappy, show the bank's grievance levels and the RBI Integrated Ombudsman
   route, as published on AU's site.
9. **Shadow testing of models**: run a new model (or prompt) on a copy of traffic, compare judge scores, switch only
   when it is better.
10. **Content team digest**: a weekly email of top content gaps, wrong-page picks and stale items.

Not recommended: personalised offers based on behaviour (privacy and fairness risk), auto-applying fixes without a
human (bank change control), or any account access (out of scope by design).

---

## 10. Known limits (honest list)

See [RESULTS.md](RESULTS.md) §5 for the current list. In short:
- Human evaluation ratings still need reviewers (the rating sheet is generated by every benchmark run).
- The pilot is live on one server on AWS behind CloudFront. The larger design (separate test and production copies, spare
  servers) is written in Terraform and validated in CI, but has not been applied.
- The OpenAI account's limit is reached with about six chats at once: real traffic and an LLM-backed load test need a higher one.
- Crawling needs AU's CDN to allow-list the crawler; about 80 scanned PDFs still wait for OCR (Hindi OCR is fair).
- One JavaScript-only page indexes empty; one poster-style PDF loses which variant a figure belongs to.
- The Terraform defaults still name old models (`gpt-luna`, `gpt-luna-mini` in `infra/terraform/variables.tf`): set `gpt-6-luna` before applying.
- The extension demo needs Chrome/Edge with Developer mode; it is not for customers.
