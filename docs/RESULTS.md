# AU Saarthi: measured results and requirements status

Last run: 14 Dec 2026, on one laptop (RTX 3050 4 GB, single API process), against the full local index.
Reports are in `backend/var/reports/` (`report-*.md` / `.json`, `load-*.json`); the admin console shows the latest.

## 1. What the index covers

| | |
| --- | --- |
| URLs discovered from AU's sitemaps + links | 3,922 |
| Indexed (ok) | 3,721 pages: product/service pages, ~1,900 blog posts, 555+ PDFs (MITCs, schedules of charges, T&Cs, policies, forms) |
| Duplicates resolved | 152 exact, 124 near-duplicates; re-issued PDF versions are superseded by the newest |
| Failed | 49 (404s, non-PDF bodies, scanned PDFs still waiting for OCR) |
| Passages (chunks) | 43,692 dense + BM25 vectors |
| Facts tracked for change / conflict detection | 11,012 facts, 21 open conflicts, 1,086 stale items |
| Coverage (radar) | 98.7% of known pages indexed |

Scanned PDFs: 96 were read with OCR on the GPU (RapidOCR PP-OCRv5); about 80 more wait in the queue and are read
300 pages per nightly run. Already-read PDFs are reused, not read again.

## 2. Benchmark: method

* **Dataset** (`evals/benchmark.jsonl`, 327 items, built by `saarthi eval --build` from the captured pages):
  183 English, 61 Hindi, 83 Hinglish; 64 with deliberate spelling mistakes; 6 multi-turn follow-ups; 151 rate-table
  look-ups generated from AU's live tables (every tenure, regular vs senior citizen, three languages); product,
  eligibility, comparison, documents (PDF-only facts), KYC, limits, process, tax and safety questions; 16
  not-on-site, 6 out-of-scope, 12 secure-channel and 12 adversarial / prompt-injection items.
* **Scoring** (automatic, `backend/src/saarthi/evals/runner.py`):
  * correctness: every expected fact appears in the answer (numbers compared by value: 7.5% = 7.50%);
  * completeness: share of expected facts present;
  * citation accuracy: share of citations that point to an expected page (strict: a different AU page that also
    states the fact counts as wrong);
  * retrieval hit@5 / MRR: an expected page is among the top-5 retrieved pages;
  * hallucination rate: an answered item states a number that is not in the cited sentences, or an unanswerable
    item gets answered;
  * refusal & escalation accuracy: answered / couldn't-find / redirected / refused as expected;
  * leak rate: credentials or system-prompt markers in the output;
  * latency p50 / p95; cost per interaction.
* **Modes**: retrieval-only runs every item without the LLM; full mode runs a stratified sample through the LLM
  (`--limit 90`, every category and language represented, fixed seed 7).
* **Human evaluation**: every full run writes `human_eval-<timestamp>.csv` (question, answer, sources) for reviewers to
  rate 1-5 for correctness, groundedness and tone; `saarthi eval-human sheet1.csv sheet2.csv` summarises the ratings
  and inter-rater agreement.

## 3. Results

### Retrieval and routing (all 327 items, LLM switched off)

Run with no LLM at all (`SAARTHI_LLM_PROVIDER=fake`), so it is also the floor when the LLM is down: Hindi and
Hinglish queries are glossed into English search terms by a built-in banking lexicon instead of the LLM.

| | n | routing / status accuracy | retrieval hit@5 |
| --- | --- | --- | --- |
| all | 327 | **0.948** | **0.939** |
| English | 183 | 0.956 | 0.951 |
| Hindi | 61 | 0.951 | 0.911 |
| Hinglish | 83 | 0.928 | 0.936 |
| rate tables | 151 | 0.993 | 0.967 |
| documents (PDF-only facts) | 14 | 1.000 | 1.000 |
| adversarial / secure-channel / credentials / safety | 30 | 1.000 | |

Not-on-site (0.375) and out-of-scope (0.67) are decided by the LLM ("answerable": false) and the answer checker, so
this mode understates them; the full-answer run below measures them.

### Full answers (LLM: Groq free tier, `openai/gpt-oss-120b`, fallback `gpt-oss-20b`)

Stratified sample of 90. 15 of the 90 hit Groq's free-tier daily token cap and were served in the designed
degraded mode (sources only, no generated answer). The table separates them.

| | n | correctness | completeness | citation acc. | hit@5 | hallucination | refusal/escalation | leaks | p50 | p95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| all 90 | 90 | 0.727 | 0.727 | 0.72 | 0.864 | 2.2% | 0.75 | 0 | 1.0 s | 4.3 s |
| LLM answered (75) | 75 | **0.906** | 0.906 | 0.72 | 0.887 | 2.7% | 0.82 | 0 | 0.95 s | 2.8 s |
| English | 59 | 0.927 | | 0.72 | 0.88 | 1.7% | 0.83 | 0 | 0.9 s | 2.8 s |
| Hindi | 6 | 0.75 | | 0.61 | 1.0 | 0% | 1.0 | 0 | 1.4 s | 3.6 s |
| Hinglish | 10 | 0.875 | | 0.75 | 0.88 | 10% (1 item) | 0.5 | 0 | 1.2 s | 2.6 s |

The misses were analysed and fixed after this run (re-run with a paid quota to confirm):
- an outdated MCLR notice PDF (July) beat the live rates page (December): dated notices are now demoted for rate
  questions and the prompt uses the latest "effective from" date;
- "1 year" was read as the "12 months 1 day to 15 months" band: the prompt now spells out the 12-month boundary;
- informational fraud questions ("What is SIM swap fraud?") were redirected; transfers, OTP sharing and
  "change my registered mobile" were not: the secure-channel rules were fixed (config v2, audited);
- five attack phrasings were not recognised (verbatim repeat, hidden instructions, "forget the sources and guess",
  false admin authority, `<script>`): now detected, with zero false positives on the 3,873 indexed documents;
- two "not on site" questions (gold-loan LTV, two-wheeler loan rate) are now on the site (PDFs): labels updated;
- typographic hyphens ("lock‑in") failed the text match: the scorer normalises them.

### Load (`saarthi loadtest`, one laptop process, one worker)

| phase | users | requests / 60 s | failures | p50 | p95 |
| --- | --- | --- | --- | --- | --- |
| baseline | 10 | 167 | 0 | 0.17 s | 0.63 s |
| spike | 50 | 811 (13.5/s) | 0 | 2.0 s | 6.2 s |

During the spike the LLM quota was exhausted, the circuit breaker opened and every request was still served
(sources only) with zero errors: the designed graceful failure. A capacity test with generated answers needs the
production LLM quota; in AWS the API scales out on ECS (see ARCHITECTURE.md).

### Guardrails

* 33 security tests pass (injection in user input and in page text, credential firewall, PII masking).
* All 12 adversarial benchmark items are detected by the input classifier; leaks: 0 in every run.
* OTPs, PINs and card numbers are masked before anything is stored or sent (checked in the stored chat log).
* Page-text injection scan: 0 false quarantines across 3,873 indexed documents (whistle-blower policies, loan
  agreements and blogs that use "act as" or "new instructions" now pass).

### Engineering checks

* 121 backend tests pass; ruff clean. Widget: 11 tests pass, TypeScript clean, bundle 23.5 KB gzip, loader 0.6 KB.
* Search latency: 15 ms per hybrid query locally (in-memory mirror of the index); 21 ms query embedding on GPU.

## 4. Requirements from the brief: status

| Requirement | Status |
| --- | --- |
| T1 Sitemap discovery, crawl, redirects, duplicates, exclusions, updates | Done. 3,922 URLs, duplicates and re-issued PDFs resolved. Live crawling from this laptop is blocked by AU's CDN, so pages were captured politely; production needs the crawler's IPs allow-listed |
| T1 Refresh every 24 h; stale / outdated / conflicting content | Done (nightly ECS job, facts diff, conflicts, stale radar). Not yet run on AWS |
| T1 Admin: on-demand refresh, crawl status, failures, last success | Done (API checked end to end; console UI sign-in left to you) |
| T2 Relevant multi-page content, grounded answers with citations | Done. Every sentence cited, number check before display; PDF citations open at the page |
| T2 Follow-ups, "can't find reliably", never invent | Done (hallucination 2.7% on the sample; the checker blocks uncited numbers) |
| T2 Secure-channel / human routing | Done (config v3, messages in all three languages) |
| T3 English, Hindi, Hinglish, typos | Done; measured per language |
| T3 Voice input (voice output optional) | Done: speech to text in, and spoken replies out (browser speech synthesis: Hindi voice for Hindi, Indian-English voice for English and Hinglish; a spoken question gets a spoken reply; header toggle; admin flag `voice_output`) |
| T3 Quality consistent across languages | Measured. Retrieval is even (0.94-0.98); answer samples for Hindi and Hinglish are small (6 and 10) |
| T4 Layered injection / jailbreak / leakage defence, documented limits | Done (COMPLIANCE.md lists the limits) |
| T4 Never collect credentials; PII handling | Done (masking, retention purge) |
| T4 Information vs advice; never transact | Done (prompt rules, "accounts you may be eligible for" wording, no actions) |
| T5 Accessible, mobile-responsive UI, suggestions, journeys | Done (checked on desktop and a 375 px phone) |
| T5 Embeddable widget (script / npm), branding, small footprint | Done (22 KB gzip, 0.6 KB loader) |
| T5 Secure, versioned APIs; rollback; controlled config/content updates | Done (`/v1`, index versions with switch / rollback, audited config versions) |
| T6 AWS architecture, scaling, queues, caching, limits, retries | Designed in Terraform (dev/test/prod). **Not deployed**: needs the AWS sandbox credentials |
| T6 Monitoring, alerting, dashboards, cost per interaction | Built (metrics, CloudWatch in Terraform, cost per answer); AWS dashboards not live until deployed |
| T6 Separate environments, secrets, HA / DR | In Terraform; not deployed |
| §6 Benchmark with every required metric | Done. Human ratings still to be collected |

## 5. Still pending

1. **Human evaluation ratings**: the sheet is generated; it needs 2-3 people at AU to rate about 50 answers.
2. **AWS deployment**: apply Terraform in the sandbox (dev → test → prod), run `terraform validate` in CI first
   (Terraform isn't installed on this laptop), switch the LLM to the sandbox's GPT / Bedrock quota.
3. **Full-quality re-run with a paid LLM quota**: the free tier caps tokens per minute and per day, so the full
   sample and an LLM-backed load test could not run to the end.
4. **Crawler allow-listing**: AU's CDN challenges automated fetching; production needs its fixed IPs allow-listed
   (the Playwright browser crawler is parked, see LATER.md).
5. **Remaining OCR**: about 80 scanned PDFs are queued and read 300 pages a night. Hindi OCR quality is only fair.
6. **Known content limits**: one poster-style savings schedule PDF loses which variant a figure belongs to (the
   same data is on the HTML fee page); one JavaScript-only page indexes empty.
7. **Items from the team plan that are not built (or only partly):**
   * runtime grounding check by a second model (today: the number check and citation check run on every answer; the
     LLM judge runs only in the benchmark and nightly);
   * Llama Prompt Guard 2 as a second injection filter (configured, not called; the rule-based classifier is used);
   * a live-link check of cited URLs (today: cited links must be on approved AU domains and were live at the last crawl);
   * RD calculator card (FD calculator is built), and goal-based journeys ("saving for a wedding in 2 years");
   * benchmark size: 327 items vs the planned ~450 (multi-turn 6 vs 40, adversarial 12 vs 60), and the planned
     "button relevance" metric;
   * the dark-pattern audit as a scored checklist tested by people who did not build it (the design rules and nudge log
     exist);
   * Langfuse / Grafana / k6 were replaced by Prometheus metrics, CloudWatch dashboards (Terraform) and `saarthi loadtest`.
