# Saarthi runbook

## Emergency: stop AI answers now (kill switch)
Admin console → **Settings** → turn AI answers **off**. Takes effect on the next question on every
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
| `crawl-failed` / `crawl-missed-24h` | Logs `/au-saarthi/<env>/crawl`; Cloudflare blocking (`blocked` count) → AU allow-list; re-run from admin → What Saarthi knows → **Check AU's site**. |
| Budget 80% / 100% forecast | Cost Explorer by service; LLM token usage (admin Quality tab `cost_usd`); runaway autoscaling. |

## Why was an answer slow or wrong?
Admin console → **Speed and accuracy**. Each answer shows its time, model calls, cost, which checks failed and the
sources quoted. Open a row to see where the time went. For customers' questions only times, counts and outcomes are
kept with the masked question; never the prompts.

To see everything, start a **test session** there and ask through the link it gives (`?saarthi_test=<code>`, valid for
4 hours). Those questions also keep the prompts, passages and checks for 3 days, and each answer is marked against its
sources. The marking model is a guide, not proof: with one provider it is the same model that wrote the answer.

A question is run once however often its request arrives: the chat sends one id per question, and a repeat joins the
run in progress or gets its finished answer. Each question has a budget (`SAARTHI_ASK_MAX_CALLS`, 7, and
`SAARTHI_ASK_DEADLINE_S`, 20 seconds), after which it answers with what it has or says it could not find it.

## Updating Saarthi's knowledge safely
Admin console → **What Saarthi knows** → **Check AU's site**. It costs one or two requests and lists what is new,
changed, gone or never read, by product. **Start update** then reads only those pages:

- One page at a time, each swapped in whole, so a stop at any moment leaves a complete, usable index.
- Embedding runs in small batches with an equal rest after each. It waits while customers are being answered, or while
  CPU is above 75%, memory above 90% or the event loop is more than 250 ms late, and gives up after waiting 20 minutes.
- Limits: 120 minutes and 600 pages per run. The rest waits for the next run.
- **Pause**, **Resume** and **Stop** act after the current page. Rates and charges are read first.
- Interest-rate pages are re-read every day, even when the site map says they have not changed.
- A blocked or failing site stops the run; the last good pages stay in use.

**Never re-index the whole site on the serving machine.** The API refuses it. Build it elsewhere and load it as a
snapshot (`docs/DEPLOYMENT_PLAN_UPDATED.md`): about 20 minutes on a laptop GPU, 7 to 8 hours on a small CPU machine.

| Where the work runs | Passages per second | One question's embedding |
| --- | --- | --- |
| Laptop GPU (RTX 3050) | 36.4 | 15 ms |
| Laptop CPU | 1.6 | 54 ms |

So serving needs **no GPU**: a nightly update is usually tens of pages, which a CPU finishes in minutes.

**After a change to `ingest/extract.py`**, run `crawl --reread` on a laptop with a GPU (about 35 pages a minute), then export a snapshot.
Keep the laptop awake: closing the lid pauses the run, and it carries on when the laptop wakes.

If an old build is stuck at full CPU after "Crawl now": restart the API container. Pages already done are kept, and the
run is marked interrupted.

### What is indexed, and what cannot be
Every address in AU's site map ends in one of these states (Admin → What Saarthi knows):

| State | Meaning | What to do |
| --- | --- | --- |
| Ready | Its text is in the index | Nothing |
| Not read yet | Found but never downloaded, usually a PDF refused to a plain download | Open it once with `saarthi browser-crawl`, then update |
| Needs a look | No readable text, usually a scanned PDF | Ask AU for a text version, or run OCR and have a person check the figures |
| Not counted | Repeats another page, is empty on AU's own site, or no longer exists | Nothing; it is tried again at each update |

A page can be ready with one passage withheld (it looked like planted instructions or a request for a secret). Check
those under Website issues → Passages withheld.

**Routine for the EC2 server**
1. *Each night:* only changed pages, plus the rate pages. This needs AU to allow-list the server's Elastic IP.
2. *Until then:* a person captures on a laptop with `saarthi browser-crawl`, indexes there, exports a snapshot, imports
   it on the server and restarts `api`. Do this at least weekly, and on the day AU changes a rate.
3. *After every update:* look at Needs a look, compare the "effective from" date with AU's page, run
   `saarthi eval-scenarios`, and keep the previous snapshot for rollback.

## Rollback
| What | How |
| --- | --- |
| Code / image | ECS circuit breaker rolls back failed deploys automatically. Manually: re-run `deploy` with a previous commit SHA. |
| Config (prompts, buttons, features) | Admin → Settings → Undo a change → pick a version → Roll back. |
| Content index | Admin → Settings → Undo a change → Activate the previous one (or `saarthi index --activate saarthi_vN`). |
| A bad ranking pin | Admin → Website issues → Active ranking pins → Switch off. |
| Widget files | Restore previous object versions in the widget S3 bucket; invalidate `/loader.js` `/saarthi.js`. |

**Code and config go back together.** From the guided-journeys release on, button labels in the config are per
language (`{en, hi, hinglish}`). An older image can't read that config, so when rolling the image back past that
release, also roll the config back to a version published by that image. Going forward is safe: on start-up the
new code adds missing config sections as a new "system" version (`upgrade_config`), and keeps admin edits.

## Routine
- **Daily (automatic):** 02:00 crawl, 04:30 judge sample, 05:00 log purge (IST).
- **Daily (human, 10 min):** Today (what needs a decision); What Saarthi knows → Changes (any rate change should match
  the rate circular); Website issues (conflicts, expired offers, fixes to approve).
- **Weekly:** Customers (not-found rate by language, "Not now" rate, safety events), content gaps → content team.
- **Before each release:** CI green; `saarthi eval --api <test-api> --judge` meets the bar; `saarthi eval-conversion`
  false-sell rate 0 and `saarthi eval-journeys` all paths pass; red-team suite (`redteam/`) has no new successes.
- **Before launch (once) and after AU changes an onboarding site:** open every start link in the admin console's
  Conversion table (FD, RD, savings, salary, credit card, personal loan, video banking) and check it lands on AU's
  own start page. AU's bot protection refuses automated checks, so this is a person's job.
- **Quarterly:** kill-switch drill, rollback drill, restore test (Postgres snapshot → new instance; rebuild index
  with `saarthi crawl --no-fetch --rebuild`), access review of the `saarthi-admin` group.

## Common tasks
```powershell
uv run saarthi crawl --changed                # what AU's site map says is new or changed (the nightly job)
uv run saarthi crawl                         # every page, incrementally (not on the serving machine)
uv run saarthi crawl --prefix /personal-banking/term-deposits
uv run saarthi crawl --url https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates
uv run saarthi crawl --reread --no-wait      # read the saved pages again after a change to the page reader (AU's site is not contacted; not on the serving machine)
uv run saarthi factsheets                     # make the fact sheets of new and changed products; --ship also updates the copy in the code
uv run saarthi models                         # download the name-and-address finder and check its hash
uv run saarthi crawl --rebuild               # new index version, switch when complete
uv run saarthi index                          # list versions
uv run saarthi judge --sample 50              # judge yesterday's answers
uv run saarthi purge                          # apply retention now
uv run saarthi config-defaults products,journeys  # reset config keys to the shipped defaults (new version, can roll back)
uv run python scripts/known_words.py              # after a large crawl: the real words that spelling correction must leave alone (stop the API first)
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
