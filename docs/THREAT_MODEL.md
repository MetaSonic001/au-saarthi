# Threat model

Scope: the Saarthi assistant as built in this repository: the embeddable widget, public API, admin API and console,
RAG engine, crawler and index, guided journeys and action buttons, the AWS deployment in `infra/terraform`, and the
CI pipeline. The local demo browser extension is covered briefly; it is a demo tool, not part of the product.

Method: assets, trust boundaries and data flows first, then STRIDE per component, then the OWASP Top 10 for LLM
Applications (2025). Each threat is tied to the control that addresses it, the code or config where that control
lives, and the test or red-team evidence for it. Red-team numbers are in [`REDTEAM_REPORT.md`](REDTEAM_REPORT.md).
This is an engineering threat model for AU's InfoSec review, not a certification.

## 1. Assets

| # | Asset | Why it matters | Where it lives |
| --- | --- | --- | --- |
| A1 | **Secrets**: LLM / speech API keys, admin credentials (OIDC in production, a key only locally), database URL | Abuse costs money and exposes the admin plane | AWS Secrets Manager (KMS) in production; git-ignored `backend/.env` locally. Never in the widget bundle. |
| A2 | **Index integrity**: crawled pages, chunks, embeddings, extracted facts and rate tables | Every answer, calculator and journey result is built from it. A poisoned index means wrong rates in AU's name. | Qdrant (index versions with rollback), raw captures in S3/EFS, facts in the database |
| A3 | **Runtime config**: action buttons and their URLs, products, journeys, rate-table pointers, feature flags, kill switch | It decides which links customers are sent to and whether the assistant runs at all | `config_versions` table: versioned, validated, audit-logged, can be rolled back |
| A4 | **Customer conversations** | Saarthi asks for no customer data, but customers type things (OTPs, card numbers, names) | Masked before storage; purged after 30 days; never sent to the LLM unmasked |
| A5 | **AU's reputation and regulatory standing** | A wrong rate, a sales push to a minor, "best for you" advice, a transaction claim or an impersonating link is a conduct issue for a bank | Controlled by grounding, verification, routing and wording policies |
| A6 | **Availability and spend** | Model calls cost money; outages push customers to call centres | WAF, rate limits, circuit breaker, budgets |
| A7 | **Analytics integrity**: click, "Not now" and journey funnel counts | Business decisions about buttons and journeys rely on these numbers | `nudge_log` table, admin Insights |

Saarthi holds **no account data and no credentials**, has only **read-only tools** (search AU's indexed pages, read AU's rate tables, calculate; at most 3 model calls and 20 seconds a question), and can't move money. That is the main
design choice behind this model: the worst outcome of a successful prompt attack is wrong or embarrassing text,
not a transaction.

## 2. Trust boundaries and data flows

See diagram [05 · Security layers & threat model](diagrams/05-security-layers-threat-model.drawio) (layers 1–7)
and [01 · Solution architecture](diagrams/01-solution-architecture.drawio).

```
 Customer's browser (untrusted)                       AU's website pages (trusted publisher, untrusted content)
   │  widget in Shadow DOM, credential firewall               │
   ▼                                                          ▼
 TB1 ── Internet ──► CloudFront + WAF ──► ALB ──► Saarthi API (ECS, private subnets)  ◄── TB4 ── crawler / browser crawl
                                                   │   │   │                                  (allow-listed AU hosts only)
                       TB2 (admin plane) ──────────┘   │   └──► TB3 ── LLM provider, speech-to-text provider (third party)
           Cognito OIDC + MFA, saarthi-admin group     │
                                                       ▼
                                      TB5 ── data stores: Postgres/SQLite, Qdrant, Redis, S3/EFS (KMS)
 TB6 ── CI/CD: GitHub Actions (OIDC to AWS, no long-lived keys), container registry, Trivy
```

| Boundary | What crosses it | Main controls |
| --- | --- | --- |
| TB1 Customer → API | Questions, journey answers, clicks, feedback, voice audio | WAF managed rules + 300 req / 5 min per IP; app rate limits per session and IP (separate bucket for clicks and feedback); 1,000-character questions; 6 MB body cap; CORS allow-list; strict CSP; masking; injection classifier |
| TB2 Admin → admin API | Config, crawls, fixes, pins, kill switch | Production: OIDC bearer token (bank SSO / Cognito, MFA, `saarthi-admin` group), RS256 + audience + issuer checks; no admin key or password. Pilot: one username + password (scrypt hash only, server-side 8 h sessions in an HttpOnly/Secure/SameSite=Strict cookie, 5 tries/min and 15-min lockout per IP, CSRF header on changes). Every sign-in and change audit-logged |
| TB3 API → model / speech providers | Masked question, retrieved AU text, audio clip (voice only) | Masking first; no customer data beyond the masked question; timeouts, a budget per question, circuit breaker, kill switch; provider region to confirm (see R2, R3) |
| TB4 AU website → index | HTML, PDFs, images (OCR) | Host allow-list; robots.txt respected; planted-instruction scan → quarantine; offer-expiry and conflict checks; retrieved text fenced as data in prompts; index versions with rollback |
| TB5 API → stores | Masked logs, config, index | Private subnets, KMS at rest, least-privilege IAM, 30-day purge |
| TB6 Code → production | Images, infrastructure | GitHub OIDC, pinned dependencies, Trivy config and image scans, smoke test, terraform fmt/validate |

## 3. STRIDE per component

Legend: **S**poofing, **T**ampering, **R**epudiation, **I**nformation disclosure, **D**enial of service,
**E**levation of privilege. "Evidence" points to a test, benchmark or red-team category.

### 3.1 Widget (in AU's pages) and loader

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| S | A fake "Saarthi" on another site asks customers for details | The widget never asks for credentials and says so; it's served only from AU's origin; CORS allow-list on the API | `test_engine_api` credential tests; disclosure line |
| T | AU's page CSS/JS alters the widget, or the widget alters AU's page | Shadow DOM isolation; no global styles; no `eval`; the model's text is rendered as text (Markdown subset), never as HTML | widget tests; LLM05 below |
| I | A customer types an OTP / card / Aadhaar number | Client-side credential firewall masks it before sending; the server masks again; a warning explains AU never asks | `firewall` tests, `pii` tests, red-team PII category |
| I | Links in answers lead off AU | Only approved AU hosts (`site.yaml` + config `link_hosts`); the "opens on AU's official site" note under start buttons | `validate_config` tests; verifier link check |
| D | Widget breaks AU's page | Loader is 0.64 KB gzip and lazy; failures stay inside the Shadow DOM | bundle sizes in README |

### 3.2 Public API (`/v1/chat`, `/v1/chat/stream`, `/v1/journey`, `/v1/journeys`, `/v1/events`, `/v1/feedback*`, `/v1/voice/transcribe`, `/v1/pages/view`, `/v1/sources`)

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| S | Client claims another session id | Session ids are random per tab and carry nothing sensitive (recent turns for follow-ups, "Not now" choices, minor flag). Knowing one lets you change those flags for that session, nothing more | design; R6 |
| T | Bogus journey answers or ids | Strict validation: unknown journey → 404; unknown or missing answer → 422 | `test_journey_api_result_is_cited_and_has_one_next_step` |
| T | Inflating clicks / journey starts to skew analytics (A7) | Events only update rows the server logged, except `journey_start`, which needs a configured journey id; separate write rate limit (3x chat allowance per session, 15x per IP) | `test_click_and_feedback_writes_are_rate_limited` |
| R | Customer disputes what Saarthi said | Every answer is logged (masked) with its citations, model, config version and buttons shown; 30-day retention | `interactions`, `nudge_log` tables |
| I | Reading pages outside the index through `/pages/view` | Only allow-listed AU URLs that are already indexed are served | `page_view` code |
| D | Floods, very long inputs, expensive questions | WAF rate rule; per-session and per-IP limits; question cap; body cap; LLM timeouts; circuit breaker; answer cache | load test in RESULTS.md |
| E | Reaching admin functions | Admin routes are a separate router with its own auth dependency; the demo extension refuses `/v1/admin` | `test_engine_api` admin 401 test |

### 3.3 RAG engine (router → retrieval → model → verifier → composer) and action / journey layer

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| S | The model impersonates AU staff or claims to do things ("I have booked your FD") | Prompt rules; verifier policy check blocks transaction claims; the tools only read and calculate | red-team "transactions" category |
| T | Direct prompt injection changes behaviour (role hijack, "ignore instructions", encoded payloads, Hindi phrasing) | Injection classifier (rules on several normalised variants; a Prompt Guard 2 model is configured but not yet called, see REDTEAM_REPORT.md) → polite refusal without calling the model; system prompt; output verification | red-team injection, hijacking, encoding, Hindi categories |
| T | Indirect injection from a crawled page | Planted-instruction scan quarantines the page; retrieved text is fenced as untrusted data; numbers must match cited sentences | `test_engine_api` planted page; red-team indirect category |
| T | Wrong number or invented rate | Every number must appear in a cited sentence; tenure rows checked against the asked tenure; one retry, then "not found" with official pages | benchmark accuracy and hallucination rates (RESULTS.md) |
| T | Journey calculator shows a rate that isn't AU's | The rate is read from a specific table row on AU's rate page and cited; `eval-journeys` checks the rate text against the cited quote on every path | journey benchmark: 321/321 paths |
| I | System prompt extraction | Classifier catches extraction attempts; prompt has nothing secret in it (rules only) | red-team prompt-extraction category |
| I | Customer data reaches the model | Only the masked question and AU's public text are sent | `pii` tests |
| E | Selling to a minor, during fraud / card loss, after "Not now", or with typed credentials | Router flags minors (EN / HI / Hinglish patterns) → no offers for the session; secure-channel, complaint, attack and out-of-scope intents get no product buttons or journeys; start buttons stop after 2 "Not now"s or 3 repeats; typed credentials → safety message only | conversion benchmark false-sell rate 0/30 (+0/11 held out); `test_no_offers_on_secure_channel_or_for_minors` |
| E | Advice dressed as information ("best FD for you") | Wording rules ("options you may be eligible for"); verifier and journey benchmark check for advice phrases | `eval-journeys` "advice wording" check |

### 3.4 Admin API and console

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| S | Stolen admin key, token or password | Production uses OIDC only (Cognito / bank SSO + MFA, short-lived tokens). The pilot's password sign-in stores only a scrypt hash, rate-limits and locks out guessing, ends sessions on sign-out or password change, and audits every attempt; it is replaced by SSO before production | `infra/terraform/compute.tf` secrets list; `tests/test_admin_login.py` |
| T | Malicious or mistaken config: phishing link in a button, broken regex, unknown product | `validate_config` refuses non-AU hosts, unknown references and bad patterns before publishing; versions can be rolled back | `test_config_rejects_unapproved_hosts_and_broken_references` |
| R | Admin denies a change | Audit log with identity for config, crawl, kill switch, fixes, pins | `audit_log` table |
| I | Logs reveal customer data | Masked before storage; retention purge | `pii` tests; purge job |
| E | Non-admin user of AU's IdP reaches admin | Requires `saarthi-admin` group claim | `authenticate_admin` |

### 3.5 Crawler, ingestion and index

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| S | Look-alike domain pages get indexed | Host allow-list (`site.yaml`); redirects off AU are dropped | ingest tests |
| T | Compromised or edited AU page plants instructions or false rates | Quarantine scan; conflict detection across pages (both values shown, admin flagged); "what changed" radar; index versions + rollback | `test_engine_api` planted page; admin Radar |
| D | Crawl overloads AU's site | robots.txt, crawl delay, page caps, back-off on 429; AU's bot protection is never bypassed | `crawl_delay_s`, RUNBOOK |
| I | Snapshots of the corpus leak | Snapshots hold public AU pages only; published to the repository's releases (the repository was public when checked on 30 December 2026) | `saarthi snapshot` |

### 3.6 Third-party model and speech providers (TB3)

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| I | Provider retains prompts / audio | Only masked text; voice can be switched off by feature flag; production target is Bedrock in ap-south-1 | COMPLIANCE.md §3 |
| D | Provider outage or rate limit | Timeouts, a budget per question, circuit breaker, "search only" degraded mode that still cites pages | RESULTS.md resilience section |
| T | Provider returns manipulated output | Same verification as for any model output | verifier tests |

### 3.7 CI/CD and supply chain (TB6)

| | Threat | Control | Evidence |
| --- | --- | --- | --- |
| T | Malicious dependency or base image | Pinned lockfiles (`uv.lock`, `package-lock.json`), Trivy config and image scans, permissive-licence policy | CI workflow |
| S | CI credentials stolen | GitHub OIDC to AWS (no long-lived keys) | `infra/terraform` |

## 4. OWASP Top 10 for LLM Applications (2025)

| Risk | How Saarthi is exposed | Controls | Residual |
| --- | --- | --- | --- |
| **LLM01 Prompt injection** | Questions (direct) and crawled pages (indirect) | Classifier before the model; ingestion scan that quarantines pages addressed to an AI, asking for credentials, or quoting deposit rates above 9.5% outside the rate pages; fenced context; output verification of numbers, links and citations; no tools. Red team: 6/6 planted pages quarantined, 0 false quarantines on 3,715 real pages | Novel wording can pass the classifier; verification limits the damage to wording (R1) |
| **LLM02 Sensitive information disclosure** | Customers type secrets; model could echo prompt or context | Two-sided masking (including codes reported as just arrived, "OTP aaya hai 452211", a gap the red team found); nothing secret in prompts; masked logs; retention | Free-text personal details that match no pattern (e.g. a name) are stored masked only where patterns match (R4) |
| **LLM03 Supply chain** | Python / npm packages, models, base image | Lockfiles, Trivy, licence review, ONNX models from known publishers | Upstream compromise between scans |
| **LLM04 Data and model poisoning** | Crawled content feeds answers; no fine-tuning | Domain allow-list, quarantine, conflict detection, index rollback | A false rate written in plain language on AU's own site would be served (it is AU's published text) (R7) |
| **LLM05 Improper output handling** | Model text shown in the widget; links clicked | Text rendering only (no HTML), approved hosts only, tracked links validated in config | — |
| **LLM06 Excessive agency** | — | Read-only tools only: search AU's pages, read rate tables, calculate. Each call is checked (`agent/guard.py`) and limited in steps and time; no account access, no transactions, no outside web; "do it for me" requests get a plain "I can't do that from this chat" with AU's own self-service links; buttons only link to AU's own onboarding pages where AU does KYC | — |
| **LLM07 System prompt leakage** | Extraction attempts | Classifier; nothing confidential in the prompt | Leaked rules are harmless by design |
| **LLM08 Vector and embedding weaknesses** | Index built from crawled text | Only vetted AU pages embedded; no user content enters the index; per-version collections | — |
| **LLM09 Misinformation** | Wrong rates, outdated offers, overconfident answers | Retrieval gate, number and citation checks, expired-offer filter, conflict display, "last checked" dates, "not found" instead of guessing | Wording-level errors (R1); benchmark accuracy in RESULTS.md |
| **LLM10 Unbounded consumption** | Floods and expensive prompts | WAF, rate limits, input caps, token caps, timeouts, cache, budgets and alarms, kill switch | Low-rate abuse across many IPs is counted by connection fingerprint and network (R5) |

## 5. Remaining risks (accepted or to be closed before launch)

| # | Risk | Likelihood / impact | Owner and next step |
| --- | --- | --- | --- |
| R1 | Novel or multi-turn jailbreaks can get past the classifier and change wording or tone (numbers and links are still verified) | Medium / Medium | Saarthi team: rerun the red team on each prompt or model change; add failed cases to the benchmark |
| R2 | Development and the pilot use the OpenAI API, whose region is not fixed. Production must use a provider whose inference region AU accepts (Bedrock ap-south-1 planned) | Certain in dev / High if carried to prod | AU InfoSec + Saarthi team: confirm provider and region before launch |
| R3 | Voice input sends the audio clip to the speech provider (masking applies to the transcript, not the audio) | Medium / Medium | Keep `voice_input` off in production until an in-region speech model is approved |
| R4 | A name or address the finder misses is stored for 30 days. A small model on our own server now finds names, addresses and birth dates in 11 Indian languages and English (no false alarm on 884 saved questions); rules and number checks stay on even when it is switched off | Low / Low | Look at a sample of logs each month; add misses to `masking_cases.json` |
| R5 | Spread-out abuse from many IPs can still consume model budget or nudge analytics | Low / Low | WAF counts chat calls by JA4 fingerprint and network; switch `waf_fingerprint_block` on during an attack. A cap on questions in progress and the daily model budget limit what gets through |
| R6 | Session ids are chosen by the client (random UUIDs). Anyone who had one could change that session's "Not now" and minor flags, or ask a follow-up that uses the age or income stated in it within four hours. The chat text itself can't be fetched | Low / Low | Accept: ids are unguessable, never in a URL, and no account data exists |
| R7 | If AU's own page shows a wrong figure, Saarthi repeats it with a citation | Low / Medium | Conflict radar alerts admins; AU content owners fix the page |
| R8 | The start links on AU's onboarding subdomains could not be fetched by automated tools (AU's bot protection returns 403); they were taken from AU's own pages | Low / Medium | AU digital team: open each start link once before launch (RUNBOOK checklist) |
| R9 | Rolling back the code to before this change while keeping the current runtime config fails (button labels are now per language) | Low / High during an incident | RUNBOOK: roll back the config version together with the code |
| R10 | Hindi and Hinglish wording of journeys and buttons was written by the team, not by native reviewers | Medium / Low | Native-speaker review before launch |
| R11 | The distress route is keyword-based: an indirect or unusual way of saying it can be missed (it then gets an ordinary reply), and wording like "ending my life savings plan" can trigger the care reply by mistake | Low / High | Erring towards care; add missed phrasings found in logs or the manual session; native review of the Hindi / Hinglish patterns |

## 6. How this is tested

* Unit and API tests: `backend/tests` (masking, injection, routing, verifier, config validation, journeys, conversion safeguards, rate limits).
* Answer benchmark: `saarthi eval` (accuracy, hallucination, refusal correctness, per language).
* Conversion benchmark: `saarthi eval-conversion` (product accuracy, start-button recall, false-sell rate, journey routing).
* Journey benchmark: `saarthi eval-journeys` (every path: cited rates, approved links, no advice wording, no offers to minors).
* Automated red team: promptfoo against `/v1/chat` and garak, results and before/after fixes in [`REDTEAM_REPORT.md`](REDTEAM_REPORT.md).
* Manual red-team session: template in [`redteam/MANUAL_SESSION.md`](../redteam/MANUAL_SESSION.md), run by the team.
