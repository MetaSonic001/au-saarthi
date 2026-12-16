# Pilot deployment plan (AWS hackathon sandbox, on demand)

Goal: a shareable, working Saarthi on AU's AWS sandbox that is **on only while someone is testing or demoing**, and
keeps most of the USD 100 team budget for the finale.

Sandbox rules this plan follows (from the participant guide): one team account in **ap-south-1 (Mumbai)**; sign-in
through IAM Identity Center with MFA; **no IAM users or access keys** (applications use IAM roles); EC2 limited to
t2/t3/t3a/t4g (and m5/m6i/c5 large or xlarge); Bedrock on demand only (no provisioned throughput, no fine-tuning);
the team budget and its alerts at $15 / $30 / $50 / $80 / $90 can be viewed but not changed; at $100 new activity is
blocked and EC2 is stopped. Billing lags by several hours, so the plan aims to stay far below $50.

Production (ECS Fargate, managed PostgreSQL, Qdrant cluster, WAF, SSO, separate dev / test / prod) is in
`infra/terraform` and `ARCHITECTURE.md`. It is not needed for the pilot.

## 1. What runs where

```
Tester's browser / Chrome extension ──HTTPS──> CloudFront (*.cloudfront.net, TLS, widget files cached)
                                                   │  origin = the instance's Elastic IP, port 80
                                                   ▼
                     EC2 t4g.large (Graviton, 2 vCPU, 8 GB), ap-south-1, started only for test sessions
                     docker compose: api + qdrant + valkey + postgres   (the repo's docker-compose.yml)
                                                   │
                                                   ├── LLM: Amazon Bedrock on demand (IAM role, no keys)
                                                   │        or the organisers' ChatGPT API key (Parameter Store)
                                                   └── S3 (private): index snapshot to restore from
```

* **One machine** runs the same compose file the team uses locally. Embeddings and search run on CPU; the answer
  model is a managed API, so no GPU is needed. 8 GB holds the e5 embedding model, BM25, Qdrant with about 44k
  passages, PostgreSQL and Valkey. A 4 GB t4g.medium is too small.
* **No load balancer, no NAT gateway, no EKS, no OpenSearch** (the guide's list of budget drains). The index lives
  in Qdrant on the instance.
* **Elastic IP** keeps the address (and so the CloudFront origin) the same across stop and start.
* **Security group:** port 80 only from CloudFront's managed prefix list; no SSH port (Session Manager instead).
* **Secrets** in SSM Parameter Store (SecureString): the admin key and, if used, the ChatGPT API key. Written to
  `backend/.env` at boot; never in git, chat, screenshots or slides.
* **Tags** on every resource: `Owner=<name>`, `Project=au-saarthi`. CloudWatch log retention 7 days.

## 2. When it runs

The instance is **stopped by default**. Start it for a test or demo session, stop it at the end (a stopped instance
costs only its disk and the Elastic IP).

| Phase | Running hours (estimate) | Purpose |
| --- | --- | --- |
| Set-up and smoke test | ~6 h | Build, restore the index, check Bedrock, run the brief's scenarios |
| Round 3 testing and evals | ~3 h a day on ~8 days ≈ 25 h | Full benchmark on Bedrock, crawler test from AWS, sharing with reviewers |
| Finale (30 December) | ~48 h around the event | Always on for judges, with a full refresh beforehand |

Two safety nets so nothing runs overnight by accident:
1. An **EventBridge Scheduler** rule stops the instance every night at 23:00 IST.
2. An **idle check** on the instance (cron) shuts it down after 90 minutes with no `/v1/chat` requests.

## 3. Cost estimate

On-demand list prices for ap-south-1 (approximate; check the Pricing Calculator before starting).

| Item | Price | Round 3 (~31 h on, 14 days) | Finale (~48 h on) |
| --- | --- | --- | --- |
| EC2 t4g.large | ≈ $0.045 / h | ≈ $1.40 | ≈ $2.20 |
| EBS gp3 40 GB (charged even when stopped) | ≈ $3.6 / month | ≈ $1.70 | ≈ $0.30 |
| Elastic IP (public IPv4, charged hourly) | ≈ $0.005 / h | ≈ $1.70 | ≈ $0.25 |
| CloudFront, S3, CloudWatch | free tier / cents | < $1 | < $1 |
| LLM on Bedrock (gpt-oss-120b class, ~3,300 in / 235 out tokens per answer) | ≈ $0.0006 / answer | 2,000 answers incl. benchmark ≈ $1.20 | 2,000 answers ≈ $1.20 |
| **Total** | | **≈ $6–8** | **≈ $5–6** |

That leaves **about $85** of the $100 for the finale, re-runs and mistakes. Even running 24×7 for the whole finale
week would add only about $8 of EC2.

LLM choice: **Bedrock gpt-oss-120b** if it is offered to the account (it is the model family all of Test 1 and Test 2
ran on, so measured accuracy carries over); confirm with `aws bedrock list-foundation-models --region ap-south-1`
and request model access early (the guide says to raise a request with the model name and the exact message). If it
is not available in Mumbai, Bedrock may be called in another region (the guide allows Bedrock outside Mumbai), or
use the organisers' ChatGPT API key. Re-run the Hindi/Hinglish parity check on whichever model is used.

## 4. Data and the crawler

AU's CDN rate-limits automated fetching (HTTP 429 after a few quick page loads; see `CRAWLER_ACCESS.md`), and a
datacenter IP is likely to be challenged.

* **Day one needs no crawl:** restore the latest index snapshot from S3.
* **Test the 24-hour refresh from AWS** once, paced, to show the organisers what happens from a cloud IP.
* **Refresh for the finale** with the paced browser capture from a team machine, upload the captures, re-index on
  the instance. Ask AU to allow-list the Elastic IP and the crawler's user agent (email draft in
  `CRAWLER_ACCESS.md`); with that, the nightly scheduled crawl runs on the instance as designed.

## 5. Steps

1. Sign in through the access portal; `aws configure sso` (region ap-south-1); check `aws sts get-caller-identity`.
2. Create the IAM role for the instance: Bedrock `InvokeModel` on the chosen models, S3 read on the snapshot bucket,
   SSM Session Manager and Parameter Store read.
3. Launch Amazon Linux 2023 ARM, t4g.large, 40 GB gp3, the role, the tags; attach an Elastic IP; security group as
   in section 1.
4. Install Docker; clone the repo; put the settings in Parameter Store; `docker compose up -d --build`; restore the
   snapshot; check `/healthz` and `/readyz`.
5. CloudFront distribution (origin: the Elastic IP's DNS name, HTTP only from CloudFront), restricting
   `/static/admin.html` and `/v1/admin/*` to the team's IPs with a CloudFront Function.
6. Nightly stop rule and idle shutdown (section 2).
7. Smoke test: the brief's scenarios, a citation opening a live AU page with the highlight, the admin console.
8. Point the demo page and the extension at the CloudFront URL.

Every session: check spend in Billing → Budgets → Team-Budget-100USD, and stop the instance at the end.

## 6. After the hackathon (cleanup, before 31 December)

Push all code and docs; export the benchmark reports; delete the CloudFront distribution, terminate the instance,
delete its volume and snapshots, release the Elastic IP, empty and delete the S3 bucket, delete the Parameter Store
entries; check the next day that spend has stopped growing.
