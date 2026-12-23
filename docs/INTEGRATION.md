# Integrating Saarthi into AU's website

## 1. Add one tag (every page, before `</body>`)

```html
<script src="https://saarthi-cdn.au.bank.in/loader.js"
        data-api="https://saarthi-api.au.bank.in"
        data-primary-color="#5b2a86" data-accent-color="#f26f21"
        data-launcher-label="Ask AU Saarthi" defer></script>
```
Terraform prints the exact tag as `embed_snippet`.

| Attribute | Meaning | Default |
| --- | --- | --- |
| `data-api` | Saarthi API base URL | page origin |
| `data-mode` | `panel` (floating launcher), `search` (inline search box), `inline` | `panel` |
| `data-lang` | Start language: `en`, `hi`, `hinglish` (auto-detected per question anyway) | auto |
| `data-primary-color`, `data-accent-color` | Branding | AU purple / orange |
| `data-launcher-label` | Launcher text | "Ask AU Saarthi" |

The loader is ~0.6 KB gzipped. It shows the launcher at once and loads the ~58 KB widget when the browser is idle
or on first interaction, so page speed (Core Web Vitals) isn't affected. From AU's own code:
`AUSaarthi.ask("What are FD rates for senior citizens?")` opens the panel with a question, e.g. from a
"Have a question?" link on a product page.

Frameworks: the npm package exports `mount(shadowRoot, options)` and the `<au-saarthi>` custom element, which work in
React, Angular or AEM components.

## 2. Content-Security-Policy additions (AU's site)

AU's current CSP blocks unknown hosts. Add:
```
script-src  … https://saarthi-cdn.au.bank.in
connect-src … https://saarthi-api.au.bank.in
```
Nothing else: the widget's styles live in its Shadow DOM; it sets no cookies and loads no third-party resources.
Terraform prints these as `csp_additions`.

## 3. CORS (Saarthi's side)

`SAARTHI_ALLOWED_ORIGINS` (Terraform `allowed_origins`) lists the sites allowed to call the API, e.g.
`["https://www.au.bank.in"]`. The CDN applies the same list to the widget files.

## 4. Let the crawler in (Cloudflare)

AU's Cloudflare blocks unknown bots. Allow-list:
- the crawler's fixed egress IPs (Terraform output `crawler_egress_ips`, the NAT gateway addresses), and
- user agent `AU-Saarthi-Indexer/1.0 (+https://www.au.bank.in; contact: …)` (`SAARTHI_CRAWL_USER_AGENT`).

The crawler is polite: conditional requests (ETag / Last-Modified), limited concurrency and delay, include/exclude
rules in `backend/src/saarthi/data/site.yaml`, and no logged-in or form pages.

## 5. Highlight links

Citations link to `https://www.au.bank.in/<page>#saarthi=<sentence-id>:~:text=<text>`. When the widget is on that
page, it scrolls to and highlights the exact sentence or table row. Browsers without the widget still get the
standard text-fragment highlight. Nothing needs to change on AU's pages.

## 6. Versioning and rollback

- API: `/v1/…` is versioned; breaking changes go to `/v2` with both served during migration.
- Widget: immutable files per release in a versioned S3 bucket; `loader.js` has a 60-second cache, so a rollback
  (restore the previous object versions) reaches visitors within a minute.
- Config (prompts, buttons, suggestions, features): versioned in the admin console with one-click rollback.
- Index: versioned collections; activate the previous one to roll back content.
- Kill switch: admin console → AI answers off. The widget keeps working as search with links to AU pages.

## 7. Analytics and privacy

The widget sets no cookies and writes nothing to `localStorage`. Chats of the current visit are held in
`sessionStorage`, already masked: a refresh keeps them, open AU tabs share them (BroadcastChannel) and the visitor can
switch between them after "New chat". They are gone when the last tab closes, or four hours after the last message
(shared family phones and cyber cafés are common). The server keeps its own context for follow-up questions for the
same four hours and never accepts history sent from the browser, so forged "assistant" turns cannot be injected. An
earlier build saved encrypted chats on the device; the widget deletes that data on load. Questions are
masked (OTP, PIN, card, Aadhaar, PAN, account numbers) in the browser **and** on the server, then kept 30 days.
Events (citation opened, button clicked, "Not now") are tied to the interaction, never to a person.
