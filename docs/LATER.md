# To explore later

## Playwright crawler (`saarthi browser-crawl`)
- Code: `backend/src/saarthi/ingest/browser_crawl.py`, CLI `saarthi browser-crawl` (works end to end: robots,
  sitemaps, pacing, progress/resume, PDF selection, conditional PDF re-checks, block → 10 min pause → stop).
- Status: AU's CDN challenges the Playwright-driven Chrome (403 on the sitemap, both with `page.request` and with
  in-page `fetch`), even though the home page loads. We do not evade bot protection (no stealth plugins, no
  disguising automation), so this stays parked.
- Options to explore: ask AU to allow-list the indexer (user agent / IP / a signed header) — the right fix for
  production; run it from AU's own network; or have AU publish an export (sitemap + content feed) for the indexer.
- Meanwhile: pages/blogs are captured with a real browser (`saarthi browser-crawl` or the extension), PDFs with the normal fetcher when
  the CDN allows it.

## OCR speed on GPU
- RapidOCR (PP-OCRv5) runs on CUDA (both detector and recogniser sessions) but takes ~8-11 s per A4 page on the
  RTX 3050 laptop; a bigger recognition batch did not help, the mobile detector saves ~20%. Profile det vs rec,
  try a lower render scale / `Det.limit_side_len`, or TensorRT EP. Only scanned PDFs (~80 documents) need OCR, and
  each nightly run OCRs at most `SAARTHI_OCR_MAX_PAGES_PER_RUN` pages; already-read PDFs are reused, not re-OCR'd.

## Round-tenure rate answers ("FD rate for 1 year")
- The right rate table is retrieved (years are now also searched as months), but the model sometimes replies "not in
  the sources" for a tenure at a band edge (12 months sits in "6 Months 1 Day to 12 Months"). Seen on both the
  2aa4aa6 code and today's code. Option: when `matching_rows` finds exactly one row for the asked tenure, answer
  from that row deterministically (quote + citation) and skip the model.

## Prompt Guard model
- `llm_model_guard` (llama-prompt-guard-2) is configured but not called; injection detection is rules only. The red
  team found no attack that got past the rules plus the answer checks (see `REDTEAM_REPORT.md`), so it stays off to
  save a call per question. Revisit if the manual session finds a phrasing the rules miss.

## Native-speaker review
- Hindi / Hinglish wording of journeys, the distress reply and the "can't do it from chat" reply needs a native
  speaker's review before launch.

## Type checking outside `rag/` and `api/`

`mypy src` reports 68 older errors, all outside the answer path (`rag/` and `api/` are clean): mostly
`vectors.py` (Qdrant client types), `evals/conversion.py`, `ingest/pipeline.py` and `ingest/pdf.py`. None are new;
they are loose `dict`/`Any` types around third-party clients. Fix them file by file when those files next change.

## Widget size budget

The widget bundle is ~58 KB gzip against a 60 KB budget checked in CI (it was 40 KB before the calculators, comparison
cards and chat history). It loads after AU's page, on demand, so it does not slow the page itself. To get back under
40 KB: load the calculator cards only when an answer has one, and load Hindi and Hinglish text only when used.

## Benchmark expectations after a rate change

AU changes its rate tables every few months. The 80 table items in `evals/benchmark.jsonl` hold the expected rate
as text, so a refresh makes them stale (Test 2 found 80 stale after the December refresh). Generate those
items from the indexed rate tables instead of writing them by hand.

## Conditions the answer model leaves out

"What is the penalty for breaking an FD early?" now has the "no interest if withdrawn within 7 days" rule in its
context (`companion_searches`), but `gpt-oss-120b` still often answers with the 1% penalty alone. Options: a
deterministic "Good to know" card for configured conditions (as the rate overview does), or a verifier check that
asks for a regeneration when a configured condition is in the context and missing from the answer.

## Rate data freshness

Rate data up to a week old is acceptable; re-crawl the rate pages at least weekly (admin console → crawl, scope
"urls", or `saarthi crawl --url ...`). AU revises tables without notice: the bulk FD page (₹3 crore and above) changed
its tenure bands and the ₹3–5 crore 12-month rate between two crawls a day apart. A scheduled weekly re-crawl of
the interest-rate pages would keep this inside the window without anyone remembering to run it.

## Left as they are after the live-site check

- "₹10 lakh monthly income" with no other word can be a salary or a deposit's payout: the assistant asks which.
- A customer who names no age gets the regular rate; the answer says what changes at 60 only when AU's figure for it is in the evidence.
- Hindi product names are read by sound for Devanagari only. Other Indian scripts rely on the answer model.
- AU has no product page for its education loan, only a schedule of charges. The answer gives those and says that study abroad, amount and eligibility are not stated.

## AU's fee page loses the account names

`au.bank.in/service-fee` shows one fee table per account, chosen from a menu ("Select your Account Type"). Our stored text of
the page keeps the tables but not which account each belongs to. For now the model is told that such a table names no account,
so it must not say whose it is. The full repair: keep the menu choice as each table's heading when the page is read
(`extract`), read the page again and rebuild its passages. Then "what is the charge for a low balance?" can list the
charge for each account.

## Pillow advisory (CVE-2026-137940)

The CI dependency audit reports it and stays red until Pillow publishes a fixed version (13.0.0 is the newest and is affected).
The flaw is a crash in Pillow's `ImageMath` division. Neither our code nor any installed dependency calls `ImageMath`. When a fix
is out: `uv lock --upgrade-package pillow`.
