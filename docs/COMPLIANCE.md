# Controls and compliance mapping

This maps Saarthi's controls to the brief's rules and to the regulatory themes that apply to a bank's public AI
assistant: RBI's FREE-AI framework (responsible AI in financial services), RBI's outsourcing / IT governance
expectations, consumer-protection and fair-practice principles, and India's DPDP Act. It is an engineering
mapping to help AU's compliance team review the system, **not legal advice**; AU's compliance and InfoSec teams
should confirm each item.

The most recent and most specific instrument is RBI's **Guidance on Responsible Adoption of Artificial
Intelligence in the Financial Sector, 2026** (RAAI, RBI/2026-27/327): voluntary and principle-based, it builds on the
FREE-AI report and points to the Model Risk Management guidance, the IT outsourcing and IT governance directions and
the DPDP Act. Section 5 maps it paragraph by paragraph. Other instruments identified during research (see `ARCHITECTURE.md`, compliance summary): RBI model-risk
guidance (AI disclosure, human option, kill switch), RBI responsible-business-conduct directions for SFBs and CCPA
2023 (no dark patterns; the 2026 amendment for Small Finance Banks, RBI/2026-27/116, adds a dark-pattern list, mis-selling and
explicit-consent rules, which the no-pressure buttons and the no-contact-details rule above are written for), the DPDP Act 2023 and Rules 2025. Confirm the current versions with AU compliance.

## 1. What Saarthi will and won't do
| Rule | How it is enforced |
| --- | --- |
| Answers only from AU's public website | Retrieval over crawled AU pages only; the prompt forbids outside knowledge; every number is checked against the cited sentence; links must be AU's own. |
| Never invent rates or facts | Number check + citation check + claim-to-quote check (a claim that names a product must cite a source about that product; a sentence about a demat account or locker can't back a claim about the account; an English claim must share wording with its source) + one retry; otherwise "I couldn't find this reliably" and the closest official pages (only pages above a minimum relevance score). Broad FD/RD rate questions are answered by quoting AU's rate-table rows directly (retail table only, each figure cited), not by the model. |
| Information, not advice | Personal questions ("I earn ₹80,000, what home loan can I afford?") get a worked estimate from what the customer said, with every assumption listed and "your rate and limit are decided by AU". It never says a loan will be approved, never picks an investment for the customer and never promises a return. |
| Speaks only for AU | A question about another bank's rates, a comparison or "which bank is best?" is answered for AU after one line saying that only AU's information is available (`rag/other_banks.py` adds the line, the model does not decide). It never states another bank's figures, never ranks banks and never runs one down (ASCI code: comparisons must not denigrate). Fraud reports keep the emergency channels whichever bank is named. |
| Interest is invited, never pushed | An answer may end with one question that helps work out the customer's figure, and one official AU button. No phone number, email or name is ever asked for, so there is no contact list to hold consent for; AU's own application page collects those. |
| No transactions, no account access | No such tools exist in the system; secure-channel intents get official channels only. |
| Nothing kept on the visitor's device | No cookies, no `localStorage`. Chats of the current visit are held in `sessionStorage` (already masked), so a refresh or a second tab does not lose them, and are gone when the last tab closes. The server keeps the follow-up context for four hours after the last message; history sent from a browser is never trusted. |
| Never collect credentials | Browser and server masking of OTP, PIN, CVV, passwords, card, Aadhaar, PAN and account numbers, including codes written later in the sentence or in the next message ("my OTP is as the following 123466"), in words ("four five two two") or in Devanagari digits. The server also hides names, addresses and birth dates with a small model that runs on our own machine (console switch, on by default; with it off, the rules and number checks still run). One shared case file tests both layers. A warning tells the user AU never asks for them; only masked text is stored. |
| Escalation to a human | "Talk to a person" on every answer; secure-channel and complaint intents route to AU's official channels. |
| Minors | Minor signals switch the session to no-offers mode. |
| Conflicting information | Both values shown with sources; flagged to admins. |
| Stale information | Expired offers are excluded from evidence and flagged; each citation shows when the page was last checked. |

## 2. Responsible AI themes (FREE-AI style)
| Theme | Control |
| --- | --- |
| Governance and accountability | Admin roles (`saarthi-admin` group, SSO + MFA); every config change, crawl, kill-switch change, fix approval and pin is audit-logged with the person's identity. |
| Human oversight | Kill switch; fixes and ranking pins need human approval; the judge only suggests. |
| Transparency | AI label on answers; disclosure line; sources and "Show on page" for every fact; "last checked" dates. |
| Fairness and consumer protection | One official button + "Explore other options" + "Not now"; no countdowns or pressure; nudge log + "Not now" rate for dark-pattern audits; no personalisation from personal data. |
| Robustness and safety | Layered prompt-injection defence (question scan, crawled-page quarantine, untrusted-content fencing, output verification); red-team items in the benchmark; WAF; rate limits; circuit breaker. |
| Monitoring | Benchmark per language and category; nightly judge; feedback; CloudWatch alarms; content radar. |
| Incident response and rollback | Runbook; rollback for code, config, index, pins and widget; kill switch. |
| Third-party model licences | Only permissively licensed components in the product path: pdfplumber (MIT), pypdfium2 (Apache-2.0/BSD), RapidOCR + PaddleOCR models (Apache-2.0), e5 / BM25 (MIT / Apache-2.0). Not used: PyMuPDF (AGPL), and LlamaIndex OCRia-nano (its model licence forbids commercial use by organisations above US$2M revenue and in competing parsing services; evaluation only). |
| Model and vendor risk | LLM behind an adapter (GPT Luna / Bedrock / any OpenAI-compatible), changed by configuration; judge from a different model family; no customer data in prompts beyond the masked question. |

## 3. Data protection (DPDP Act)
| Principle | Control |
| --- | --- |
| Data minimisation | No login, no cookies, nothing read from the visitor's device; the firewall counts connections by their TLS fingerprint to stop floods and stores no profile; random session id; questions masked before storage. Facts a customer states (age, income, NRI) stay in the four-hour session context, per person mentioned, and are never written to a profile. |
| Purpose limitation | Logs used only for quality, safety and audit. |
| Storage limitation | Masked interaction logs purged after 30 days (`log_retention_days`, daily purge job). Times and counts of each answer go with them. Prompts and passages are kept only for test sessions an administrator starts, for 3 days (`trace_detail_days`). |
| Security | TLS 1.2+; KMS encryption for RDS, S3, EFS, logs, secrets; private subnets; WAF; least-privilege IAM; no long-lived CI keys (GitHub OIDC). |
| Data residency | All processing and storage in AWS ap-south-1 (Mumbai). The LLM endpoint's region must be confirmed (Bedrock ap-south-1 keeps inference in India). |
| Notice | Disclosure line in the widget: AI assistant, answers from AU's website, may be wrong, check the source, use official channels for account matters. |

## 4. Evidence for an audit
- Benchmark reports: `backend/var/reports/*.md|json` (+ human-eval CSV for reviewers).
- Audit log: admin console → Settings → Audit log, or the `audit_log` table.
- Nudge log and funnel: admin → Customers.
- Change history of website content: admin → What Saarthi knows → What changed on AU's site.
- Infrastructure as code: `infra/terraform`; CI security scans (Trivy config + image).

## 5. RBI RAAI Guidance 2026: paragraph map

RAAI is voluntary ("a voluntary and non-prescriptive reference", para 4) and applies in proportion to the materiality
of the use (para 10). Small Finance Banks are regulated entities, so it is a design reference for AU; AU Compliance
decides the obligations. Paragraph numbers are the guidance's own.

| RAAI expectation | Paras | Saarthi today | Owner / open item |
| --- | --- | --- | --- |
| Customer told they are dealing with AI; AI content labelled | 135, 149 | Disclosure line on open, "AI" label on every answer, "verified against AU pages" footer | Done |
| Human help when AI cannot help, and a non-AI channel | 151 | "Talk to a person" on every answer; secure-channel, fraud and complaint intents route to AU's official channels; search-only mode works with AI off | Done (no live-agent integration: AU's channels) |
| Grievance redressal covers AI-assisted interactions | 153 | Complaint intent shows AU's grievance channels; feedback on every answer | AU to include the assistant in its grievance policy |
| Accurate, not misleading customer-facing content | 135, 148 | Answers only from cited AU pages; number, citation and claim checks; deterministic rate tables and calculators | Done; see RESULTS for measured error rates |
| Reliability controls for GenAI: trusted sources, retrieval, response boundaries, automated checks | 133 | Approved-domain crawl, hybrid retrieval, router boundaries, verifier + retry, abstain when unsupported | Done |
| Currency and provenance of retrieved sources; monitor source changes | 79, 80, 143, 144 | Effective dates on rate answers, "last checked" on sources, dated-page demotion, change radar, w.e.f. change check | Done; daily refresh needs AU's crawler allow-listing |
| Testing before production (functionality, robustness, security, fairness, customer experience) | 84-88 | 327-item benchmark, language parity pilot, red-team suite, accessibility audit, load test | Human evaluation not yet collected |
| Adversarial testing; detect manipulation; protect prompts and credentials | 156-161 | Prompt-injection layers, crawled-page quarantine, red-team report, threat model, no secrets in the browser | Done |
| Safe failure, fallback, kill switch; test them | 101-103, 162-164 | Kill switch, per-feature switches, circuit breaker to search-only, index and config rollback | Periodic fallback drills to be scheduled in operations |
| Change management and version control of prompts, models, retrieval sources | 98-100 | Config versions with audit and rollback; index versions with switch / rollback; prompt revision in the answer cache key; every logged interaction records the config version, prompt revision, index, content revision, ranking pins, provider and models that produced it (shown in the admin interactions API) | None open |
| Records sufficient to investigate and review | 104, 166 | Masked question, answer, citations, evidence, ranked pages, latency, status, feedback per interaction; 30-day retention; the version record above | Retention period set by AU policy |
| AI inventory entry and risk tier | 35-39, 106-109 | Purpose, boundaries, model, data sources, testing status documented here and in ARCHITECTURE / RESULTS | AU to record the tier and its reasoning (para 38: human oversight alone is not a reason for "low") |
| Third-party model: due diligence, change notice, fallback provider, exit | 111-124 | LLM behind an adapter (OpenAI API today; Bedrock and others supported), changed by configuration. No second provider is set up: if the model is down, AU's tables, fixed replies and closest pages still work | Pin model versions in the pilot; the live pilot uses the OpenAI API, whose region is not fixed, with masked questions; production needs an India-region endpoint (para 119) |
| Data governance and DPDP | 77, 118, 154 | No login, masking before storage, no training on conversations, 30-day purge | Done for the prototype |
| Board-approved AI policy, accountable owner, risk appetite, public disclosure | 18-33, 174-175 | Not for the team to set | AU governance |
| Agentic AI controls | 137-142 | The agent can only read AU's pages and calculate: no tool changes anything, opens anything or sees an account. A fixed set of 31 read-only tools, at most three model calls and 20 seconds; tool inputs are validated and must come from the customer or an AU page; every figure in the answer must match its tool or source | Done; re-assess if a tool that acts is ever added |

Sources: [RBI notification RBI/2026-27/327](https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13782&Mode=0)
(paragraphs after 67 read from a published reproduction because the RBI PDF was not reachable), and the
[FREE-AI committee report](https://website.rbi.org.in/documents/d/rbi/rbi-free-ai-committee-report_13082025).

## 6. RBI conduct rules in force from 1 January 2027

**Reserve Bank of India (Small Finance Banks – Responsible Business Conduct) Second Amendment Directions, 2026**
(RBI/2026-27/116, 15 June 2026, in force **1 January 2027**). Unlike RAAI these are **binding** on AU. They are written for
advertising and selling; Saarthi shows product information and "apply" buttons, so AU Compliance should treat it as in scope.

| Para | What it asks | Saarthi | Still needed |
| --- | --- | --- | --- |
| 85K, 85N | Clear, factual; interest rate and fees disclosed before purchase | Every figure cited with its effective date; loan answers give AU's lowest-to-highest range, not only the best rate; business-card rates are never shown for a personal card | Compliance to approve the wording of the standard answers and buttons |
| 85H | Fees, risks, lock-in and exit penalties pointed out; KFS / MITC where one exists | Early-withdrawal and foreclosure charges are answered when asked | Link the KFS / MITC beside each "apply" button |
| 85G, 85I, 85Q | Explicit consent per product; the default is "No" | Saarthi takes no application and no consent; the button opens AU's own form | AU's forms must meet this |
| 85J | A third party's product is not shown as the bank's own | Insurance and mutual-fund / demat answers end with a fixed line saying so (`rag/third_party.py`) | Compliance to approve the line |
| 85P | Suitability checked before selling a product that is not for everyone | Gives information and estimates; says AU decides | Suitability check stays in AU's sales process |
| 85V | No compulsory bundling | Never says one product needs another unless AU's page does | – |
| 85X, Annex IIA | No dark patterns; the interface is user-tested and **internally audited from time to time** | No countdowns, no pressure, one button with "Not now"; button log for review | A user test and an internal audit, each with a dated report |
| 85R | Terms in a language the customer understands | English, Hindi and Hinglish answers | Native-speaker review of Hindi; other languages |
| 85Y, 85Z | Feedback within 30 days of a sale; mis-selling complaints | Feedback on every answer; complaints go to AU's channels | Tag sales that began in Saarthi so AU can sample them |

Related, same dates: **Undertaking of Financial Services Second Amendment Directions, 2026** (RBI/DoR/2026-27/126): only
agency products may be displayed, and a referral must be a plain link to the provider, with no application inside the bank's
page (paras 37, 41). Saarthi only links out. AU to confirm that each partner product it can mention is under an agency arrangement.

## 7. What is done and what is open

**Done and in the code**
- Grounded answers with number, product and claim checks; read-only agent (searches AU pages and calculates, nothing else).
- Masking of OTP, PIN, CVV, card, Aadhaar, PAN and account numbers in the browser and again on the server; names, addresses and birth dates on the server.
- AI disclosure, sources, a person on every answer, complaint and fraud routes, kill switch, circuit breaker.
- Strict headers and content policy on the console, sign-in lockout, audit log, API docs off in production, no secrets in Git.
- Records of each answer (masked) with the config, prompt, index and model versions; deleted after 30 days.

**Pending: before real customers use it**
| # | Item | Owner |
| --- | --- | --- |
| 1 | Compliance sign-off against section 6, before 1 January 2027 if Saarthi is live by then | AU Compliance |
| 2 | Model hosted in India, or a recorded decision on cross-border processing. **Today masked questions go to OpenAI's API**, whose region is not fixed | AU + team |
| 3 | Console sign-in through AU's SSO with MFA; retire the pilot password. Until then use a long random one | AU IT |
| 4 | Independent penetration test and AU's vendor-risk review | AU InfoSec |
| 5 | Human evaluation, and a native-speaker review of Hindi answers | Team + AU |
| 6 | Retention period. We delete after 30 days; the DPDP Rules, 2025 (main duties expected from May 2027) are reported to need some logs kept for a year. Legal to decide which | AU Legal |
| 7 | A written breach plan. DPDP Rules: detailed report to the Data Protection Board within 72 hours | AU InfoSec |
| 8 | AI inventory entry, risk tier, named owner, board-approved AI policy; grievance policy names the assistant | AU |
| 9 | Crawler allow-listing, so rates are re-read daily (`CRAWLER_ACCESS.md`) | AU IT |

**Should do next**
- "Delete this chat" for the customer, and a short privacy notice beside the disclosure line.
- KFS / MITC link beside each "apply" button.
- A fallback drill each quarter: switch the AI off, confirm search and human channels still work, record it.
- A second model from another provider, tested, so an outage or a silent model change does not stop the service.
- Pin the exact model version and run the scenario set before every change of model or prompt.
- An alert when a rate page's effective date changes but the index has not been updated.

Sources for sections 6 and 7: [RBI/2026-27/116](https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13486&Mode=0),
[RBI/DoR/2026-27/126](https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13496),
[RAAI guidance](https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13782),
[DPDP Rules summary, Khaitan & Co](https://www.khaitanco.com/sites/default/files/2025-11/ERGO%20-%20Digital%20Personal%20%20Data%20Protection%20Rules%20-%2015%20November%202025.pdf).
RAAI paragraph numbers above 67 and the one-year log rule come from summaries, not the official text: check them before quoting.
