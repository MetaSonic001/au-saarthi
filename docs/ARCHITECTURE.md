# AU Saarthi — Architecture

Saarthi is an embeddable, grounded, multilingual search assistant for AU Small Finance Bank's public website.
It answers only from approved, crawled AU pages, cites every claim down to the sentence, highlights the
source sentence on the page, and ends with an approved official next step. It never touches an account.

## Design principles

1. **Grounded or silent.** Every answer is built from retrieved sentences. Every number in an answer must
   appear verbatim in a cited sentence (number check). If nothing passes the checks, the user gets
   "I couldn't find this reliably" plus the right official page — never a guess.
2. **Verify before showing.** The answer is streamed sentence by sentence, and each sentence is checked before it is
   shown, so the first words come early and no unverified text reaches a customer.
3. **Ports and adapters.** Every external dependency sits behind a small interface, chosen by config:

| Port | Local (dev) | AWS ap-south-1 (prod) |
| --- | --- | --- |
| LLM | GroqCloud (OpenAI-compatible) | GPT Luna (OpenAI API) or Bedrock (Converse) |
| Speech-to-text | Groq `whisper-large-v3` | OpenAI / Groq / any OpenAI-compatible audio endpoint |
| Embeddings (dense) | fastembed `intfloat/multilingual-e5-large` (ONNX, CPU) | same, in the container (no GPU) |
| Sparse | fastembed `Qdrant/bm25` | same |
| Reranker | fastembed `BAAI/bge-reranker-v2-m3-int8` (CPU) | same |
| Vector store | Qdrant embedded (on disk) | Qdrant server on ECS + EFS, nightly snapshot to S3 |
| Relational | SQLite | RDS PostgreSQL (Multi-AZ in prod) |
| Cache, sessions, rate limits | in-process | ElastiCache Serverless (Valkey) |
| Raw page store | local folder | S3 (versioned) |
| Jobs | CLI / in-process scheduler | EventBridge Scheduler → ECS task (nightly), SQS → worker (on-demand) |

   Tests use a deterministic hashing embedder and a fake LLM, so the whole suite runs offline in seconds.
4. **Cheap by construction.** No GPUs, no SageMaker. CPU ONNX models, small prompts (top-k reranked chunks),
   a router that skips the LLM for secure-channel, attack and out-of-scope requests, a retrieval-confidence
   gate that skips generation when nothing relevant was found, and an answer cache keyed on index + config version.

## Request flow (`saarthi/assist/`)

```
question → guard: size and rate limits, credential mask, kill switch, attacks
  → fixed replies: lost card, distress, a person, other banks, privacy
  → AU's tables, when they answer it outright: rates, deposit and EMI sums, savings goals, monthly income (no model)
  → evidence: search + the named products' facts + a table of every product when one must be chosen
              + the points on which AU's own documents disagree
  → one streamed model call; it may ask for a lookup or a sum (3 calls at most)
  → the gate: each whole sentence or table is checked, then shown
  → next step, follow-up questions, masked log, cost, metrics
```

| Module | What it does |
| --- | --- |
| `assistant.py` | The way in: the question's fields and `build(rt)` |
| `assist/service.py` | The order of the steps above, the chat's memory, the answer cache, fallbacks |
| `assist/gather.py` | Reads the question, the exact table answers, collects the evidence |
| `assist/prompt.py` | The model's instructions |
| `assist/gate.py` | Checks every claim before it is shown |
| `assist/situation.py` | Payment problems and fraud: what the model read, turned into advice by code |
| `assist/identity.py` | Which product a source is about |
| `assist/scope.py` | Words that widen a claim ("for all", "no limit", "waived") need their own backing in the source |
| `assist/lists.py` | "Which credit cards does AU offer?": the whole list, from the product data, without a model |
| `assist/shelf.py` | Product facts kept ready in memory |
| `assist/offers.py`, `record.py` | The next step; the log and the memory |

- **Reading the question** never changes what was meant. Spelling correction leaves every word AU itself writes alone (`data/known_words.txt`),
  and a product name in Hindi letters is matched by its sound to AU's own name.
- **"How do I ...?"** is answered from guides and support pages before legal terms, and from what AU does, never from what "most banks" do.
  A change they ask for (address, mobile number, nominee) gets both: that the chat cannot make it, and AU's own way to.
- **A kind of product with pages of its own** always has one of them in the evidence, even when AU publishes little (education loan: only its charges).
- **What a question is about is the model's to decide.** It has the same 31 tools for every question; when two readings fit equally well, it asks
  one short question. A list that never changes is served from the provider's prompt cache. On 20 questions the right tool was called 19 times
  with all 31, 17 times with a fixed list of 19, and 17 times when words in the question chose about ten.
- **A chat is remembered until it ends.** What a customer said about themselves (income, age, plans) stays usable for the whole
  chat, masked and for at most 4 hours. The check on each sentence lets the assistant repeat the customer's own words back, but
  never a figure they did not say.
- **"AU does not state this" needs a search first.** That sentence is held until AU's pages were searched for it, and a sentence
  whose source was cited one line later is matched to that source instead of being removed.
- **Foreign-currency rates come from AU's own table, column by column**, so one currency's rate is never given for another.
- **Whose rate it is** (`agent/tools.py`, `gate.py`): AU's rate comes from its rate table, chosen by code. A rate the customer named is worked out
  only beside AU's own. A rate from a worked example in a blog article is never given as AU's.
- **What happened to a payment** is only what the customer said: money left, or did not, only if their words speak of it.
- **The gate** shows nothing unchecked. A sentence without a source waits for the one that completes it, so a claim and its condition
  are judged together. It checks figures and their unit, sources, "lowest" and "more than" against the real figures, and contradictions
  with what was already shown. What fails is held back; the opening, a table or a recommendation is written again once, anything else
  is left out and the customer is told when a figure is missing. Recommendations are shown whole.
- **Scams and payment problems.** Words alone no longer decide. The model reads what happened (what was asked for, what was shared,
  whether money left, whether the customer made the payment) and writes it as one line of facts. Code then decides what must be said and
  which channels are shown. The payment's state (failed, pending, sent to the wrong person, not delivered) and the danger (a scam
  attempt, details shared, a payment they did not make) are judged separately, so a failed payment is not called fraud and a fraud is
  never treated as a delay. Reversal times are quoted from AU's compensation policy, never promised. A lost card, distress and attacks
  still get their fixed reply at once. If the words of a fraud are there but the model read none, the safety advice is added anyway.
- **The right product's rule.** A tax or eligibility rule about NRE, NRO or FCNR deposits must come from a sentence about that product.
  A source about another product is refused, and the right one is used when it is in the evidence.
- **Whose money is what.** An income is never used as a loan amount or a deposit. The tools refuse it, whatever the model asks for.
- **Disagreeing documents** (`factsheets/governance.py`): AU's charge disclosures (MITC, Schedule of Charges) govern over a product
  page, and a page over a guide. A newer edition replaces an older one only in the same series. If two documents of the same rank
  differ, both figures are given with their documents. This covers credit cards' yearly fee, waiver spend and forex markup.
- **Without a model** (outage, budget used up, kill switch) the exact table answers and fixed replies still work; other questions get
  the closest pages.

## Ingestion flow (nightly and on demand)

```
robots.txt → sitemap index → sitemaps → URL normalise + exclusion rules + domain allow-list
→ conditional fetch (ETag/Last-Modified, throttled, retries, redirect tracking, challenge detection)
   or browser capture import
→ extract blocks (headings, paragraphs, list items, tables kept whole) → site-wide boilerplate removal
→ dedupe (canonical tag, URL aliases, content hash, MinHash near-duplicates)
→ injection scan (quarantine pages carrying instructions to the model)
→ chunk by heading with context header → sentence ids → facts (rates, fees, limits, dates)
→ conflict radar (same fact, different values across pages) + stale detector
→ embed only changed chunks → upsert into the live index version; full rebuilds create a new version
   (alias switch = instant rollback)
```

## Compliance mapping (summary — see COMPLIANCE.md)

| Requirement | Where |
| --- | --- |
| AI disclosure, human option always visible (RBI MRM guidance 2026) | widget header, every session |
| Kill switch (RBI MRM guidance 2026) | admin + env; generation off → search-only fallback; automatic breaker on error spikes |
| Hallucination controls, red-teaming | verifier, benchmark, red-team suite |
| No dark patterns (RBI SFB RBC Directions 2026, CCPA 2023) | nudge rules, equal-weight buttons, labelled suggestion, nudge log |
| DPDP Act 2023 / Rules 2025 | no collection, masking in browser and server, short retention, no tracking cookies |
| No credentials | credential firewall in browser, on voice transcripts and before logs |

## Additions (current version)

- **Re-scoring:** default `reranker=fast`: stored e5 vectors (cosine) + share of query terms covered, with no
  second model on the hot path. The cross-encoder stays available (`SAARTHI_RERANKER=cross_encoder`). The answer
  gate (`min_fast_score=1.0`) was calibrated on live AU pages: answerable questions scored ≥ 1.21, off-site ≤ 0.85.
- **Ranked pages:** retrieval also returns every candidate page above a relevance floor, one entry per page,
  cited pages first (`Answer.pages`). The widget shows them as "Pages about this".
- **Wrong-page loop:** `POST /v1/feedback/page` (only pages that were shown) → `page_feedback` → admin
  "Fix suggestions" → approve → `ranking_pins` (terms → URL, +boost in re-scoring) → audit log. Pins are
  part of the answer-cache key and reload on every API task within 60 s.
- **Offline judge:** `saarthi judge` / `POST /v1/admin/judge` / nightly ECS task. Uses a model family different from
  the answer model and only cited quotes as evidence. Low scores become `page_feedback(source=judge)`.
- **Change tracking and freshness:** each crawl diffs facts per page (`fact_changed old → new`, added, removed) into
  `crawl_events`. Chunk ids stay stable across edits (highlight links keep working), but a changed content hash
  re-embeds the chunk. The engine keys its answer cache on the latest content-changing event, so cached answers
  retire as soon as content changes.
- **Browser capture with indexing:** `POST /v1/admin/capture?index=true` (capture token) stores the page and runs a
  debounced incremental index of just those URLs, with no outbound fetching. Used by the extension's
  "Learn pages as I browse".
- **Admin SSO:** `GET /v1/auth/config` exposes the IdP endpoints; the console signs in with OIDC code + PKCE.
  The API checks the ID token (issuer, audience, `saarthi-admin` group). The console page has a strict CSP.

## Answer standard

What a good answer contains is in [ANSWER_STANDARD.md](ANSWER_STANDARD.md). The first investigation and its benchmark are in
[ANSWER_QUALITY_REPORT.md](ANSWER_QUALITY_REPORT.md).

## The advisor

Search answers "what does AU's page say about X". It cannot answer "which card suits my trip", because no page compares them.

- **Product map and fact sheets** (`factsheets/`, `data/product_tree.yaml`): department → family → product → facts (fee, forex, lounge,
  who can get it). The model reads each product page once, after a crawl, and only when the page changed. Code keeps a fact only
  when its sentence is on the page and holds every figure in it, and checks again before each use.
- **Choosing**: the evidence then holds every product of the kind, one line each, with fees and limits in order. Cards for a closed group
  (chartered accountants, NRIs) come last and are suggested only with that said.
- **Next step** (`assist/offers.py`): the page or start button of the product the answer is about, a guided journey, or nothing. Never for
  minors, and not after "not now".

- **Privacy** (`privacy/`): one module, `mask(text)`. Rules and number checks always run; a small model for names and addresses runs
  when the console switch is on. The browser mirrors the rules in `firewall.ts`; both are tested from one case file.
- **Local models** (`providers/compute.py`): one bounded pool, so embedding and name finding never slow the web server.
- **Languages**: English, Hindi and Hinglish end to end. For other Indian languages the question is understood and answered in that
  language with the same figure checks; buttons and cards stay in Hindi or English.
- **Reader changes**: `saarthi crawl --reread` reads the saved pages again after a change to the page reader, without asking AU's site.
