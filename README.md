# AU Saarthi

A grounded, multilingual search assistant for AU Small Finance Bank's public website. It answers in English,
Hindi and Hinglish (typed or spoken) **only from AU's own pages**. Every fact links to the page and sentence it
came from, and Saarthi can highlight that sentence or table row on AU's page. It lists every other page on the
topic, then offers one official next step: the product's own start link on AU's site (FD, RD, savings, salary,
credit card, personal loan) or a short guided journey ("save for a goal", "regular income", "buy a car or home"...)
that ends in cited AU options, a calculator at AU's current rate and a checklist. A nightly job keeps it in step
with the website.

Broad rate questions ("What are the FD interest rates?") are answered straight from AU's rate tables: highest and
lowest rate for regular customers and senior citizens, a small table of common tenures and the key terms, every
figure cited. Answers lead with a one-line answer and short bullets, then two buttons (e.g. "Open an FD online" and
"FD calculator") and a one-line Sources strip. The browser keeps the masked chat
only until the last AU tab closes, and for 4 hours at most.

**Live pilot (AWS ap-south-1, behind CloudFront):** demo page https://d2qj2mhcqwtupj.cloudfront.net/static/demo.html ·
admin console https://d2qj2mhcqwtupj.cloudfront.net/static/admin.html (pilot username and password, shared with AU
only) · the Chrome extension (`extension/`) points at this server by default and shows Saarthi on the live au.bank.in.

**Start here: [docs/EXPLAINER.md](docs/EXPLAINER.md)**: what was built, how it works, the AWS deployment
plan, costs, scale and next ideas.

| Folder | What's inside |
| --- | --- |
| `backend/` | Python 3.12 API (FastAPI), crawler/indexer, answer engine, admin API, evals, judge. CLI: `saarthi`. |
| `widget/` | Embeddable widget (Preact, Shadow DOM, ~60 KB gzip), loader (~0.6 KB), admin console, demo page. |
| `extension/` | Local Chrome/Edge extension to demo the real widget on www.au.bank.in (your browser only). |
| `infra/terraform/` | AWS ap-south-1: VPC, ECS Fargate (ARM), ALB + WAF, RDS, Valkey, S3, EFS, CloudFront, Cognito, schedulers, alarms, budget. |
| `evals/` | Benchmark set (327 questions, en / hi / hinglish), conversion set (101 + 32 held out), language parity pilot. |
| `redteam/` | Red-team suites: promptfoo, garak, planted-page and multi-turn tests, manual session template. |
| `scripts/` | `share.ps1` / `share.sh` (push code + publish data), `hooks/pre-push` (data reminder). |
| `docs/` | Explainer, architecture, integration, runbook, compliance mapping. |
| `.github/workflows/` | CI (lint, tests, builds, Terraform validate, image build + smoke test, scans) and manual deploy. |

## Quick start for teammates (with the shared data: no crawling)

Crawling, OCR and embedding the site took many hours. The result is shared as a **data snapshot** on this
repository's [Releases page](../../releases) (tags starting `data-`), so you only download it.

Prerequisites: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22, Git, and the
[GitHub CLI](https://cli.github.com) signed in once with `gh auth login` (needed to fetch the data snapshots).

```powershell
git clone https://github.com/MetaSonic001/au-saarthi.git
cd au-saarthi\backend
uv sync
copy .env.example .env               # then add one LLM key and an admin password hash (see below)
uv run saarthi snapshot pull         # downloads the newest data snapshot (~0.6 GB) and installs it in backend\var
uv run saarthi serve --port 8000
```
Open http://127.0.0.1:8000 (demo page) and http://127.0.0.1:8000/static/admin.html (admin).

**Admin console.** It is a separate page served by the same API: `http://127.0.0.1:8000/static/admin.html` (use the
port you started `saarthi serve` on). It signs in with a username and password: set `SAARTHI_ADMIN_USERNAME`
(default `au-admin`) and `SAARTHI_ADMIN_PASSWORD_HASH` in `backend/.env`; `uv run saarthi admin-password` asks for a
password and prints its hash (the server never stores the password). Sign-in gives an 8-hour session (HttpOnly,
Secure, SameSite=Strict cookie, held server-side so sign-out ends it); 5 tries a minute and a 15-minute lockout after
10 failures per address; every sign-in, failure and sign-out is in the audit log. Scripts can still call the admin API
with the `x-admin-key` header (`SAARTHI_ADMIN_API_KEY`). With neither set, the admin API refuses every request. In
production the console signs in through the bank's single sign-on instead (OIDC with MFA:
`SAARTHI_ADMIN_OIDC_ISSUER` / `SAARTHI_ADMIN_OIDC_AUDIENCE`; the console shows a "Sign in with bank SSO" button). Tabs: overview and crawl status, content radar (conflicts, stale pages), changes,
fixes queue, quality and funnel (claim-check pass rate, judge score, latency, top and unanswered questions, product
interest, hand-offs, calculators, button clicks), config versions and audit log.
The first start downloads the embedding model once (~2 GB), then a typical answer takes about 3 seconds.
Build the front end with `cd widget; npm ci; npm run build; npm run build:extension`.

**LLM provider.** Add one key to `backend\.env` and the provider, its URL, models and settings follow from it:
`SAARTHI_OPENAI_API_KEY` (what we run and measure with: `gpt-6-luna`), `SAARTHI_GROQ_API_KEY`, AWS credentials for Bedrock, or any
OpenAI-compatible endpoint (`SAARTHI_LLM_BASE_URL` + `SAARTHI_LLM_API_KEY`). Settings you set yourself still win.
Every provider has a limit per minute, shared by everyone on the account. Six chats at once were enough to reach ours on 30 December: pace
test runs (`saarthi eval --gap`) and ask for a higher limit before real traffic.

No `gh`? Download the `*.manifest.json` and `*-core.zip*` files of the newest `data-…` release from the
Releases page into one folder, then run `uv run saarthi snapshot import <that folder>`.

### What is in a data snapshot

| Archive | Size | Contents | Needed for |
| --- | --- | --- | --- |
| `…-core.zip` | ~0.6 GB | Database (pages, facts, conflicts, config), the active vector index, cached PDF text and OCR output | Running the API, answering, evals, nightly updates |
| `…-raw.zip` (only with `--full`) | ~1.7 GB | Every captured page and PDF, as fetched | Rebuilding the index from scratch (`saarthi crawl --rebuild --no-fetch`) without re-capturing |
| `….manifest.json` | small | Counts, the code commit and embedding model that made it, a SHA-256 for every file | Import checks |

* `saarthi snapshot pull --full` also fetches the raw archive. `pull --tag data-YYYYMMDD-xxxxxxxx` gets an older one.
* Visitor questions, feedback, admin activity and the browser profile are **never** included.
* Import moves your existing `backend\var` data to `backend\var\backup-<time>` first (`--no-backup` deletes it
  instead), checks every checksum, and refuses a snapshot made with a different embedding model. Stop the API before
  importing.
* Keys stay out of git and out of snapshots: each person keeps their own `backend\.env`.
* The data is AU's website content. **The repository was public when checked on 30 December 2026**, so its releases can be downloaded by anyone:
  decide with AU whether that is acceptable, or make it private.

## Keeping code and data up to date (maintainer)

Code goes through git as usual. Data goes through snapshots, which are created automatically:

1. **Index changes:** after every successful `saarthi crawl` (nightly refresh, re-index, captures) that changed the
   indexed content, a core snapshot is exported to `backend\var\snapshots` automatically. The last 2 are kept.
2. **Share both in one go:** from the repository root run
   ```powershell
   .\scripts\share.ps1          # git push, then publish the data snapshot as a release if it changed
   .\scripts\share.ps1 -Full    # same, including the raw captures
   ```
   Publishing is skipped when that exact data is already on GitHub, so it is safe to run every time.
3. **Reminder on push:** enable once per clone with `git config core.hooksPath scripts/hooks`. `git push` then
   prints a note when the data has changed since the last published snapshot. It never blocks the push.
4. **Fully automatic (optional):** set `SAARTHI_SNAPSHOT_AUTO_PUBLISH=true` in `backend\.env` and every crawl that
   changes the index also publishes the release. Add `SAARTHI_SNAPSHOT_AUTO_FULL=true` to include raw captures.

Teammates then run `git pull` for code and `uv run saarthi snapshot pull` for data.
Settings (safety routes, buttons, journeys) live in the database, so a snapshot carries the settings of the day it
was made. On start-up the API brings any section no admin has edited up to the current shipped default (it shows in
the admin console's config history as "release upgrade: refreshed …"); sections an admin changed are kept.
`uv run saarthi snapshot status --remote` shows whether the published data is current.

| Command (in `backend`) | What it does |
| --- | --- |
| `uv run saarthi snapshot export [--full]` | Write a snapshot to `var\snapshots` |
| `uv run saarthi snapshot publish [--full]` | Export if needed, then upload as a GitHub release `data-<date>-<fingerprint>` |
| `uv run saarthi snapshot pull [--full] [--tag …]` | Download a release and import it |
| `uv run saarthi snapshot import <folder>` | Import a downloaded snapshot |
| `uv run saarthi snapshot status [--remote]` | Current data fingerprint, local snapshots, whether GitHub is up to date |

A release asset must be under 2 GB, so bigger archives are split into `.001`, `.002` parts and rejoined on import.

## Tests and benchmark

Tests: `cd backend; uv run pytest -q` (offline) · `cd widget; npm test`.
Latest run (30 December 2026, `gpt-6-luna`): the same 387 questions on a laptop (322 right, 48 partly, 17 wrong) and on the live
site (265, 44, 24 of 333 asked). Every answer: `susan/11_LAPTOP_AND_LIVE_RESULTS.html`.
What was fixed after that run, and the newest scores: `docs/RESULTS.md`.
Test 1 results (older build): 327-question benchmark routing 0.945, hit@5 0.957, answer-decision F1 0.966;
broad rate questions 10/10. Details: [docs/RESULTS.md](docs/RESULTS.md).
Accessibility: `uv run python ../scripts/a11y_audit.py` with the API running (axe-core WCAG 2.2 AA + keyboard checks).
**Every test in one place:** the console's Tests page (`/admin`, then Tests) lists each set, what it checks, its files and every
result with the question, the expected answer and what came back. To run them from the page, start the server on a test machine
with `SAARTHI_TEST_RUNS=true`; a server for customers only shows saved results. From a terminal, with that server stopped:
`uv run saarthi tests list`, `uv run saarthi tests run unit security`, and `uv run saarthi tests keep` to ship the newest results
with the code.

Language parity: `uv run saarthi eval --api http://127.0.0.1:8000 --dataset ../evals/parity.jsonl --gap 30`.
Benchmark: `uv run saarthi eval --retrieval-only` or `uv run saarthi eval --api http://127.0.0.1:8000 --judge --gap 20`.
Buttons and journeys: `uv run saarthi eval-conversion` (add `--api URL` for end to end) · `uv run saarthi eval-journeys`.
Red team: see [redteam/README.md](redteam/README.md).

## Docs

- [docs/RESULTS.md](docs/RESULTS.md): measured results (benchmark, buttons and journeys, load, guardrails) and requirements status
- [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md): assets, trust boundaries, STRIDE, OWASP LLM Top 10 · [docs/REDTEAM_REPORT.md](docs/REDTEAM_REPORT.md): red-team results before / after fixes
- [docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md): WCAG 2.2 AA audit and fixes · demo video: `demo/AU-Saarthi-demo.mp4` (not in git; shared with the data release)
- [docs/TECH_STACK.md](docs/TECH_STACK.md): technology stack, storage decision, licences · [docs/COSTS.md](docs/COSTS.md): cost per interaction by model · [docs/diagrams/](docs/diagrams/): draw.io diagrams
- [Explainer](docs/EXPLAINER.md) · [Architecture](docs/ARCHITECTURE.md) · [Integration](docs/INTEGRATION.md) ·
  [Runbook](docs/RUNBOOK.md) · [Compliance](docs/COMPLIANCE.md) · [Extension demo](extension/README.md)
