# Controls and compliance mapping

This maps Saarthi's controls to the brief's rules and to the regulatory themes that apply to a bank's public AI
assistant: RBI's FREE-AI framework (responsible AI in financial services), RBI's outsourcing / IT governance
expectations, consumer-protection and fair-practice principles, and India's DPDP Act. It is an engineering
mapping to help AU's compliance team review the system, **not legal advice**; AU's compliance and InfoSec teams
should confirm each item.

Specific instruments identified during research (see `ARCHITECTURE.md`, compliance summary): RBI model-risk
guidance (AI disclosure, human option, kill switch), RBI responsible-business-conduct directions for SFBs and CCPA
2023 (no dark patterns), the DPDP Act 2023 and Rules 2025. Confirm the current versions with AU compliance.

## 1. What Saarthi will and won't do
| Rule | How it is enforced |
| --- | --- |
| Answers only from AU's public website | Retrieval over crawled AU pages only; the prompt forbids outside knowledge; every number is checked against the cited sentence; links must be AU's own. |
| Never invent rates or facts | Number check + citation check + claim-to-quote check (a claim that names a product must cite a source about that product; a sentence about a demat account or locker can't back a claim about the account; an English claim must share wording with its source) + one retry; otherwise "I couldn't find this reliably" and the closest official pages (only pages above a minimum relevance score). Broad FD/RD rate questions are answered by quoting AU's rate-table rows directly (retail table only, each figure cited), not by the model. |
| Information, not advice | Router sends advice requests to a polite decline; prompt rules; "Suggestion" is a labelled, optional pointer, never a recommendation to buy. |
| No transactions, no account access | No such tools exist in the system; secure-channel intents get official channels only. |
| Nothing stored on the visitor's device | No cookies, no saved chats: only a random per-tab session id in `sessionStorage`. Follow-up context stays on the server for 30 minutes; history sent from a browser is never trusted. |
| Never collect credentials | Browser and server masking of OTP, PIN, CVV, passwords, card, Aadhaar, PAN, account numbers; a warning tells the user AU never asks for them; masked text is all that's stored. |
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
| Model and vendor risk | LLM behind an adapter (GPT Luna / Bedrock / any OpenAI-compatible); fallback model; judge from a different model family; no customer data in prompts beyond the masked question. |

## 3. Data protection (DPDP Act)
| Principle | Control |
| --- | --- |
| Data minimisation | No login, no cookies, no device fingerprinting; random per-tab session id; questions masked before storage. |
| Purpose limitation | Logs used only for quality, safety and audit. |
| Storage limitation | Masked interaction logs purged after 30 days (`log_retention_days`, daily purge job). |
| Security | TLS 1.2+; KMS encryption for RDS, S3, EFS, logs, secrets; private subnets; WAF; least-privilege IAM; no long-lived CI keys (GitHub OIDC). |
| Data residency | All processing and storage in AWS ap-south-1 (Mumbai). The LLM endpoint's region must be confirmed (Bedrock ap-south-1 keeps inference in India). |
| Notice | Disclosure line in the widget: AI assistant, answers from AU's website, may be wrong, check the source, use official channels for account matters. |

## 4. Evidence for an audit
- Benchmark reports: `backend/var/reports/*.md|json` (+ human-eval CSV for reviewers).
- Audit log: admin console → Config, index & audit, or the `audit_log` table.
- Nudge log and funnel: admin → Quality & funnel.
- Change history of website content: admin → What changed.
- Infrastructure as code: `infra/terraform`; CI security scans (Trivy config + image).
