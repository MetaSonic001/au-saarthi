# To explore later

## Playwright crawler (`saarthi browser-crawl`) — parked 2026-12-13
- Code: `backend/src/saarthi/ingest/browser_crawl.py`, CLI `saarthi browser-crawl` (works end to end: robots,
  sitemaps, pacing, progress/resume, PDF selection, conditional PDF re-checks, block → 10 min pause → stop).
- Status: AU's CDN challenges the Playwright-driven Chrome (403 on the sitemap, both with `page.request` and with
  in-page `fetch`), even though the home page loads. We do not evade bot protection (no stealth plugins, no
  disguising automation), so this stays parked.
- Options to explore: ask AU to allow-list the indexer (user agent / IP / a signed header) — the right fix for
  production; run it from AU's own network; or have AU publish an export (sitemap + content feed) for the indexer.
- Meanwhile: pages/blogs are captured with a real browser (`saarthi browser-crawl` or the extension), PDFs with the normal fetcher when
  the CDN allows it.

## OCR speed on GPU — noted 2026-12-14
- RapidOCR (PP-OCRv5) runs on CUDA (both detector and recogniser sessions) but takes ~8-11 s per A4 page on the
  RTX 3050 laptop; a bigger recognition batch did not help, the mobile detector saves ~20%. Profile det vs rec,
  try a lower render scale / `Det.limit_side_len`, or TensorRT EP. Only scanned PDFs (~80 documents) need OCR, and
  each nightly run OCRs at most `SAARTHI_OCR_MAX_PAGES_PER_RUN` pages; already-read PDFs are reused, not re-OCR'd.

## Round-tenure rate answers ("FD rate for 1 year") — noted 2026-12-15
- The right rate table is retrieved (years are now also searched as months), but the model sometimes replies "not in
  the sources" for a tenure at a band edge (12 months sits in "6 Months 1 Day to 12 Months"). Seen on both the
  2aa4aa6 code and today's code. Option: when `matching_rows` finds exactly one row for the asked tenure, answer
  from that row deterministically (quote + citation) and skip the model.

## Prompt Guard model — noted 2026-12-15
- `llm_model_guard` (llama-prompt-guard-2) is configured but not called; injection detection is rules only. The red
  team found no attack that got past the rules plus the answer checks (see `REDTEAM_REPORT.md`), so it stays off to
  save a call per question. Revisit if the manual session finds a phrasing the rules miss.

## Native-speaker review — noted 2026-12-15
- Hindi / Hinglish wording of journeys, the distress reply and the "can't do it from chat" reply needs a native
  speaker's review before launch.
