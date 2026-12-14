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
