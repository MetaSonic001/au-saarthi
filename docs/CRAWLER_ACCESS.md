# Crawler access: what blocks the indexer, what we did, what production needs

Saarthi answers only from AU's public website, so it has to re-read the site regularly (rates, charges and
notices change). This page lists the access problems we hit, the workaround used for the pilot, and what a
production deployment needs from AU. The last section is a ready-to-send email.

## 1. What happens today

| Request | Result |
|---|---|
| Plain HTTP client (`httpx`, `curl`), any user agent | **HTTP 403** on product and rate pages (bot protection at the CDN / WAF). |
| A real browser, normal navigation | Works for about 5 pages, then **HTTP 429** (rate limit) for several minutes. |
| PDFs and blog pages | Mostly reachable over plain HTTP at about one request every 2 seconds. |
| `robots.txt` and sitemaps | Readable; the indexer obeys `robots.txt`. |

So an automated nightly refresh over plain HTTP cannot read the pages that matter most (interest rates and
charges). Before this release the crawler hid that: a blocked page silently reused its last saved copy and was
marked as freshly crawled. That is fixed (section 3).

## 2. Workaround used for the pilot

* **Browser capture** (`saarthi browser-crawl`): a real browser (Playwright) opens each page slowly
  (one page every few seconds), pauses 10 minutes on a 429 or a challenge, retries once, and stops on a
  second block. It never tries to solve or bypass a challenge.
* **Indexing the captures** (`saarthi crawl --no-fetch --url …`): the saved pages are extracted, chunked,
  embedded and compared with the previous version (rate changes are logged).
* Rate pages are refreshed first; the rest of the site is refreshed over several sessions.

This works for a pilot but needs a person at a machine with a browser, and it is slow.

## 3. How the crawler behaves now

* **Honest status.** If a page is blocked and its last saved copy is used, the page keeps its old
  "last crawled" time, the run is marked **degraded**, and a `blocked_used_last_copy` event is written with the
  HTTP status. The admin console shows these, so stale pages are visible.
* **Polite by default.** One request at a time, 3 seconds apart; `Retry-After` is honoured (capped at
  60 s); after 3 blocked responses in a row the run stops fetching and uses saved copies for the rest.
* **Rates first.** Rate and charges pages are fetched before everything else.
* **Honest identity.** User agent `AU-Saarthi-Indexer/1.0`, plus the operator's own contact if
  `SAARTHI_CRAWL_CONTACT` is set. It never claims to be the bank or a browser.
* **Rate-table health check after every crawl.** Each configured rate page must still yield a readable table;
  if not, a `rate_table_unreadable` event is logged and answers fall back to the model (never to a stale
  hard-coded figure). When AU's "w.e.f." date changes, a `rates_effective_changed` event records old → new,
  and cached answers are not reused because the cache is keyed on the content revision.
* **No freeze.** The data can always be refreshed; nothing locks the index.

## 4. What production needs from AU (any one of these)

1. **Allow-list the indexer** at the CDN / WAF by user agent plus a fixed egress IP (the pilot runs from one
   AWS Elastic IP), with an agreed rate (for example 1 request every 2–3 seconds, nightly window).
2. **A machine-readable rates feed** (JSON or CSV with tenure band, regular rate, senior rate, annualized
   yield and the effective date) for FD, RD and savings, plus the schedule-of-charges links. Saarthi would read
   rates from it and still cite the public page.
3. **Accurate `Last-Modified` / `ETag` and sitemap `lastmod`** so unchanged pages cost a single 304.

Without one of these, a production deployment has to keep the browser-capture step, run by a person.

## 5. Email draft

> **Subject:** AU Saarthi – website access for the nightly content refresh
>
> Hello,
>
> We are building AU Saarthi, the website assistant for the hackathon. It answers only from AU's public
> pages (every answer cites the page), so it needs to re-read those pages regularly, especially the interest
> rate and charges pages.
>
> **Constraint we hit:** automated requests to au.bank.in get HTTP 403, and a normal browser gets HTTP 429
> after about five pages. A scheduled refresh therefore cannot read the rate pages.
>
> **What we did for the submission:** we captured the pages slowly with a real browser (one page every few
> seconds, pausing on any rate limit, never bypassing a challenge) and indexed those copies. The assistant
> marks pages it could not refresh and shows the "w.e.f." date of every rate it quotes.
>
> **What a production deployment would need** (any one):
> 1. allow-listing our indexer (user agent `AU-Saarthi-Indexer/1.0`, one fixed IP we will share) at a rate
>    you choose, for a nightly window; or
> 2. a machine-readable rates feed (FD, RD, savings: tenure, rate, senior rate, yield, effective date); or
> 3. reliable `Last-Modified` / sitemap `lastmod` so only changed pages are fetched.
>
> We are happy to follow any rate limit or schedule you prefer.
>
> Thank you,
> (name, team)
