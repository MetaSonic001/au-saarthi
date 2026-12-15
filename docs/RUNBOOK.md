# Saarthi runbook

## Emergency: stop AI answers now (kill switch)
Admin console → **Crawl & kill switch** → turn AI answers **off**. Takes effect on the next question on every
API task (config is versioned and read per request). The widget keeps working as a search box with links to AU
pages. Audit-logged. Belt and braces: set `SAARTHI_KILL_SWITCH=true` on the ECS service and redeploy.

To hide the widget entirely: remove the script tag on AU's side, or block `/loader.js` at CloudFront
(a WAF rule or a 404 object).

## Alarms (SNS email)
| Alarm | First checks |
| --- | --- |
| `api-5xx` > 2% | CloudWatch logs `/au-saarthi/<env>/api` for `error`; LLM provider status; `/readyz`; recent deploy → roll back the image. |
| `api-p95-latency` > 8 s | LLM provider latency (logs `timings_ms`); breaker state on the dashboard; scale `api_max_tasks`. |
| `api-unhealthy` | ECS events for the `api` service (OOM? image pull?); Qdrant task running? |
| `crawl-failed` / `crawl-missed-24h` | Logs `/au-saarthi/<env>/crawl`; Cloudflare blocking (`blocked` count) → AU allow-list; re-run from admin "Crawl now". |
| Budget 80% / 100% forecast | Cost Explorer by service; LLM token usage (admin Quality tab `cost_usd`); runaway autoscaling. |

## Rollback
| What | How |
| --- | --- |
| Code / image | ECS circuit breaker rolls back failed deploys automatically. Manually: re-run `deploy` with a previous commit SHA. |
| Config (prompts, buttons, features) | Admin → Config, index & audit → pick a version → Roll back. |
| Content index | Admin → Config, index & audit → Index versions → Activate the previous one (or `saarthi index --activate saarthi_vN`). |
| A bad ranking pin | Admin → Fix suggestions → Active ranking pins → Switch off. |
| Widget files | Restore previous object versions in the widget S3 bucket; invalidate `/loader.js` `/saarthi.js`. |

**Code and config go back together.** From the guided-journeys release on, button labels in the config are per
language (`{en, hi, hinglish}`). An older image can't read that config, so when rolling the image back past that
release, also roll the config back to a version published by that image. Going forward is safe: on start-up the
new code adds missing config sections as a new "system" version (`upgrade_config`), and keeps admin edits.

## Routine
- **Daily (automatic):** 02:00 crawl, 04:30 judge sample, 05:00 log purge (IST).
- **Daily (human, 10 min):** Content radar (conflicts, stale offers, failing pages); What changed (any rate change
  should match the rate circular); Fix suggestions (approve or reject).
- **Weekly:** Quality & funnel (not-found rate by language, "Not now" rate, safety events), content gaps → content team.
- **Before each release:** CI green; `saarthi eval --api <test-api> --judge` meets the bar; `saarthi eval-conversion`
  false-sell rate 0 and `saarthi eval-journeys` all paths pass; red-team suite (`redteam/`) has no new successes.
- **Before launch (once) and after AU changes an onboarding site:** open every start link in the admin console's
  Conversion table (FD, RD, savings, salary, credit card, personal loan, video banking) and check it lands on AU's
  own start page. AU's bot protection refuses automated checks, so this is a person's job.
- **Quarterly:** kill-switch drill, rollback drill, restore test (Postgres snapshot → new instance; rebuild index
  with `saarthi crawl --no-fetch --rebuild`), access review of the `saarthi-admin` group.

## Common tasks
```powershell
uv run saarthi crawl                         # full incremental update
uv run saarthi crawl --prefix /personal-banking/term-deposits
uv run saarthi crawl --url https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates
uv run saarthi crawl --rebuild               # new index version, switch when complete
uv run saarthi index                          # list versions
uv run saarthi judge --sample 50              # judge yesterday's answers
uv run saarthi purge                          # apply retention now
uv run saarthi config-defaults products,journeys  # reset config keys to the shipped defaults (new version, can roll back)
uv run python scripts/config_hashes.py            # after editing runtime_config.yaml: record its values so old databases upgrade
```
In AWS run the same commands as one-off ECS tasks from the `crawl` task definition (override the command).

### When the CDN blocks the crawler
AU's CDN sometimes answers automated requests with a 403/429 check page. The crawler never tries to get past it:
it records `blocked` events, keeps the last good index and uses saved captures. Options, in order:
1. Wait and re-run (blocks have cleared within minutes so far).
2. Capture the pages in an ordinary browser and import them: `saarthi import-captures <folder>` (JSON files
   `[{"url", "html"}]`), then `saarthi crawl --no-fetch`.
3. Long term: ask AU's web team to allow-list the indexer (its user agent / egress IP). A Playwright-driven browser
   is challenged too (see docs/LATER.md).

### PDFs that need OCR
Crawl events `pdf_needs_ocr` list document pages without a usable text layer when no OCR backend is installed;
`pdf_ocr` lists pages that were OCR'd. Check OCR'd charges against the PDF; ask the content team for a text PDF if a
page is wrong.

## Recovery
- **Qdrant task lost / EFS corrupted:** start the service again; if the index is damaged, run
  `saarthi crawl --no-fetch --rebuild` (rebuilds from stored pages in S3; ~minutes for the whole site).
- **Database:** RDS automated backups (14 days prod); point-in-time restore to a new instance, update the secret/host.
- **LLM provider outage:** the circuit breaker switches to search-only automatically and retries every minute;
  optionally switch `SAARTHI_LLM_PROVIDER=bedrock` (no code change).
