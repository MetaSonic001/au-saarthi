# Accessibility: audit and statement

Target: **WCAG 2.2 level AA** for the assistant widget (launcher, panel, search bar, cards, source preview), in
English and Hindi, on desktop and phone.

## 1. Automated audit

`scripts/a11y_audit.py` opens the demo page from a local API, opens the panel, asks a question so a full answer
with sources is on screen, and runs **axe-core 4.14** with the `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa` and
`wcag22aa` rules. axe scans inside the widget's open Shadow DOM; only results inside the widget are kept (the host
page is not part of the product). It then runs scripted keyboard checks. Results go to `evals/results/a11y.json`.

```powershell
cd backend
uv run --no-sync python ../scripts/a11y_audit.py
```

Result (Test 1):

| Check | Desktop 1280×800 | Phone 375×812 |
| --- | --- | --- |
| axe violations | **0** | **0** |
| axe rules passed inside the widget | 20 | 20 |
| Needs manual review | colour contrast (6 elements axe could not measure because they were scrolled under the sticky input bar) | same |
| Tab reaches the launcher | pass | |
| Enter opens the panel and moves focus inside | pass | |
| Escape closes the panel | pass | |
| Focus returns to the launcher after closing | pass (fixed in this audit) | |

Result (Test 2, after the answer-layout, citation, calculator and mobile changes): **0 axe violations** at both
widths, **21 rules passed**, 1 item for manual review (colour contrast under the sticky input bar, as before), and all
four keyboard checks pass. One violation was found and fixed: the language button's accessible name ("Language") did
not contain its visible text ("English"), which breaks voice control (WCAG 2.5.3 Label in Name); it is now
"English: Language". Also added in Test 2: every source chip has a spoken name ("Source 1: <page title>. Opens the
page with this line highlighted"), the busy state is announced (`aria-busy` while the answer is revealed), tap
targets are 44 px on phones, and the highlight on AU's page moves focus to the highlighted line.

Fixed during the Test 1 audit:

* **Focus return (WCAG 2.4.3 Focus Order):** closing the panel left focus nowhere, so keyboard and screen-reader users
  were sent back to the top of the page. Focus now returns to the launcher.
* **Focus ring contrast (WCAG 1.4.11 Non-text Contrast):** the orange ring was 2.97:1 on white; it is now `#e0601a`,
  3.59:1 on white and 3.28:1 on the light surface. Host pages can override it with `--sa-focus`.
* **Font on host pages:** AU's stylesheet forced a serif font onto the widget's host element; the widget now sets
  its own font on every element (also helps Devanagari rendering with Noto Sans Devanagari).

Colour contrast of the palette, computed (WCAG 1.4.3 needs 4.5:1 for text):

| Text | Ratio |
| --- | --- |
| Body text `#1d1a22` on white | 17.2 |
| Muted text `#5f5a68` on white / on surface | 6.7 / 6.1 |
| Links and primary buttons `#5b2a86` / white on it | 9.9 |
| "AI · verified" label `#1f7a4d` | 5.3 |
| Warning text `#8a5a00` on `#fff6e0` | 5.5 |

## 2. Built-in accessibility features

* Panel is a labelled `dialog`; focus is trapped while open, Escape closes, focus returns to the launcher.
* Streaming status ("Searching AU pages…", "Checking the answer…") is announced through a `role="status"` live region.
* Every icon button has an `aria-label`; citation buttons are labelled "Source 1", "Source 2"…
* Language buttons set `lang` on the answer, so screen readers switch to a Hindi voice for Devanagari text.
* Voice input (speech to text) and "Read aloud" replies, for customers who find typing or reading hard.
* "Explain simply" gives a plain-language version of any answer (cognitive accessibility, low banking literacy).
* Icon and action buttons are at least 44×44 px, suggestion chips and form fields 40 px (WCAG 2.2 asks for 24 px);
  the panel becomes a full-screen sheet on phones.
* Honours `prefers-reduced-motion`; no information is carried by colour alone (badges also have text).

## 3. Manual checks that complete the audit

Automated rules cover roughly a third of WCAG 2.2 AA. Before go-live, a tester completes these, ideally with a
screen-reader user, and records the results here:

| # | Check | Tool | Status |
| --- | --- | --- | --- |
| 1 | Full keyboard-only journey: ask, open a source, "Show on page", feedback, close | keyboard | to do |
| 2 | Screen reader on desktop: answers, citations and cards are read in a sensible order; streaming is not too chatty | NVDA + Chrome | to do |
| 3 | Screen reader on phone | TalkBack (Android), VoiceOver (iOS) | to do |
| 4 | Hindi answers are read with a Hindi voice | NVDA / TalkBack | to do |
| 5 | Zoom to 200% and 400% (reflow, WCAG 1.4.10): nothing cut off, no horizontal scrolling in the panel | browser zoom | to do |
| 6 | Text spacing override (WCAG 1.4.12) | bookmarklet | to do |
| 7 | Windows high-contrast / forced colours: focus ring and buttons still visible | Windows contrast themes | to do |
| 8 | Focus not obscured by the sticky input bar (WCAG 2.4.11) | keyboard | to do |
| 9 | Error messages (busy, offline, voice failures) are announced | screen reader | to do |

## 4. Draft accessibility statement

> AU Saarthi aims to meet WCAG 2.2 level AA. It works with a keyboard, screen readers, browser zoom and voice input,
> and offers plain-language answers in English, Hindi and Hinglish. Known limitations: answers that link to PDF
> documents depend on the accessibility of those PDFs. If you have difficulty using the assistant, call AU's
> helpline on 1800 1200 1200 or use the "Talk to a person" option. Last reviewed at the Test 2 audit.
