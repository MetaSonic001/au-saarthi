To: support@hackerearth.com
Subject: AUreka 2026 | PS-01 AI Discovery | Infrastructure support request (Round 3) | Team <team name>

Hi team,

Here is a short update on where we stand and our request for Round 3 infrastructure support, in the requested
format.

**Where we are**

AU Saarthi is a conversational discovery layer for au.bank.in. Customers ask in English, Hindi or Hinglish, by text
or voice, and get a short answer built only from AU's own pages. Each fact links to its source, and one click opens
the real AU page with the exact sentence or rate row highlighted. Rates and returns come straight from AU's
published tables, with the effective date, and feed an in-chat calculator. Account, card-loss and fraud requests go
to AU's official channels instead of being answered.

Built and tested locally:
- 3,700+ AU pages and PDFs crawled from the sitemaps, indexed, de-duplicated, with change and conflict tracking
- Grounded answers with claim-by-claim checks; the bot says when it cannot verify an answer
- A drop-in widget (script tag, npm, web component) and a Chrome extension that runs on AU's live site
- An admin console: crawl status and on-demand refresh, unanswered questions, quality and latency, kill switch,
  rollback
- A 327-question benchmark across three languages, a red-team suite, an accessibility audit and a load test

**What blocks us without infrastructure**

1. Our evaluations run on a free LLM tier that caps daily tokens: in our latest full run, 36 of 90 questions fell
   back to sources-only because the cap was hit. We need Bedrock / the provided ChatGPT API to measure the
   production configuration end to end.
2. The brief asks for a 24-hour automated refresh. We need to test the crawler and the refresh schedule from a cloud
   address, which behaves differently from a laptop.
3. A shareable environment for reviewers to try the assistant, and for concurrent-user testing that a laptop cannot
   represent.

**Infrastructure Support Request**

1. Email ID of Team Leader: susanfernandes1305@gmail.com
2. Problem Statement: PS-01, AU Bank AI Discovery Challenge: AI-powered conversational search assistant.
3. Justification for Infrastructure Support:
   Our assistant is functionally complete and tested locally, and the remaining evaluation criteria can only be
   evidenced on the target infrastructure: (a) answer quality, citation accuracy and latency with the production
   LLM (Amazon Bedrock on demand or the provided ChatGPT API), since our free-tier provider's daily cap prevents a
   complete benchmark run; (b) the automated 24-hour crawl and refresh, and the admin on-demand refresh, from a
   cloud environment; (c) concurrent-user and load behaviour on a cloud instance; (d) a shareable demonstration
   environment for reviewers.
   Usage will be minimal and controlled: one small EC2 instance (t4g.large) in ap-south-1, started only for test
   sessions and stopped automatically every night and when idle; Bedrock on demand only; no NAT gateway, load
   balancer, EKS or OpenSearch. We estimate under USD 10 of spend before the Finale, keeping the rest of the budget
   for the Finale itself.
4. Support Start Date: Round 3: 18-12-2026
5. Infrastructure Support Period: From: 18-12-2026 To: 30-12-2026
6. Infrastructure Decommission Date: 31-12-2026

Bedrock model needed: openai.gpt-oss-120b (and openai.gpt-oss-20b), on demand, or the provided ChatGPT API if
gpt-oss is not enabled for the account.

Attached: screenshots of AU Saarthi running as a browser extension on au.bank.in: the launcher and a page-aware hint,
the welcome screen, a cited answer, a citation opening AU's FD rates page with the exact row highlighted, a Hinglish
maturity answer with the calculator, a Hindi answer, the "my card isn't working" troubleshooting flow and the
lost-card safety path; and a 55-second walkthrough video (au-saarthi-demo-email.mp4).

Thanks,
Susan Fernandes (Team Leader)
<team name>
