# Pilot deployment plan, reviewed and updated (AWS hackathon sandbox, on demand)

> **Status, 30 December 2026:** the pilot is live on one server behind CloudFront. It answers with OpenAI's `gpt-6-luna`, not the Bedrock model
> planned below. New versions are released as described in [CI_CD.md](CI_CD.md). The plan is kept as it was written on 17 December.

Review of `DEPLOYMENT_PLAN.md`, checked against the repo (Dockerfile, docker-compose.yml, the snapshot code, the
Bedrock adapter, the extension manifest) and AWS documentation on 17 Dec 2026. The original's shape is right:
on demand, one ARM instance, CloudFront in front, no load balancer / NAT / EKS, IAM roles instead of keys,
nightly stop, idle shutdown, budget checks and a cleanup list. Those parts are kept. What changes is below:
three things that would stop the deployment working as written, and several that make it safer or cheaper.

## 0. What changed and why

| # | Original plan | Problem found | Updated plan |
| --- | --- | --- | --- |
| 1 | `docker compose` with api + qdrant + valkey + **postgres**, then "restore the index snapshot" | **Will not work as written.** A snapshot (`saarthi snapshot export / pull`) is a data folder with a **SQLite** database and an **embedded Qdrant** collection (`ops/snapshot.py`). The compose stack points the API at PostgreSQL and a Qdrant server, so the restored data is never used. | Run the API alone in the mode every benchmark was measured in: SQLite + embedded Qdrant in `/data` (the Dockerfile's default), plus Valkey. No Postgres or Qdrant containers. A small `docker-compose.pilot.yml` is in section 6. |
| 2 | Containers come back after "start the instance" | **They won't.** No service in `docker-compose.yml` has a `restart:` policy, so after a stop/start the containers stay exited. | `restart: unless-stopped` on every service, and Docker enabled at boot. |
| 3 | CloudFront in front of the API (no behaviour details) | By default CloudFront allows only **GET/HEAD**: `POST /v1/chat` and `/v1/chat/stream` would get 403. | Two cache behaviours (section 1): `/static/*` cached; `/v1/*` with all methods, caching disabled, all viewer headers except Host forwarded, no compression, 60 s origin response timeout. |
| 4 | Bedrock gpt-oss-120b, "check whether it's offered in Mumbai" | Now confirmed: the AWS model cards list **ap-south-1 (Mumbai)** for `openai.gpt-oss-120b-1:0` and `openai.gpt-oss-20b-1:0` (in-region, Converse and Chat Completions). No cross-region profile is needed. | Use Bedrock in Mumbai through the **Converse API with the instance role** (what `BedrockLLM` already does). Don't use the OpenAI-compatible Bedrock endpoint: its docs authenticate with Bedrock API keys, and long-term keys sit badly with "no access keys". |
| 5 | Bedrock adapter assumed ready | **4 code fixes needed before deploying** (section 3). Most important: the answer retry sends two user messages in a row, which Converse rejects; and a Bedrock throttle is treated as an outage, so the breaker would show "busy" to everyone for minutes. | Fix and test them before day one. |
| 6 | Port 80 on the instance | The API listens on 8000 (`ports: ["8000:8000"]`). | Publish `80:8000` in the pilot compose file. |
| 7 | "Re-index on the instance" for the finale | Re-embedding about 43,700 passages with multilingual-e5-large on 2 burstable Graviton vCPUs takes hours and runs on CPU credits. | Crawl and re-index on a team laptop (GPU), export a snapshot, upload it to S3 and import it on the instance. The instance only reads. |
| 8 | t4g.large for everything | Fine for testing. But it's burstable (30% baseline per vCPU), every question embeds on CPU, and the 50-user laptop load test already had p95 6.2 s on a stronger machine. | t4g.large for set-up and testing; **t4g.xlarge (4 vCPU, 16 GB) for the finale**. Changing type takes about 2 minutes (stop, change, start; the Elastic IP stays). Keep credit mode **unlimited** so the finale never throttles. |
| 9 | Nightly stop at 23:00 IST | Conflicts with "always on for judges" during the finale. | Disable the stop rule for the 48 hours around the finale; keep the idle check off then too. |
| 10 | Nightly crawl on the instance once AU allow-lists | Until then a crawl from a datacenter IP gets 403/429 (`CRAWLER_ACCESS.md`). | `SAARTHI_SCHEDULER_ENABLED=false` on AWS until AU confirms the allow-list. |
| 11 | Containers reach Bedrock "through the IAM role" | Containers reach the role through the instance metadata service. With an IMDSv2 hop limit of 1 they can't, and boto3 finds no credentials. | Require IMDSv2 with **hop limit 2** (check it; set it at launch). |
| 12 | Extension pointed at the CloudFront URL | The manifest's fixed hosts are au.bank.in and localhost only; other hosts are an optional permission the tester must grant. | Either grant it from the popup when setting the URL, or add the CloudFront domain to `host_permissions` and rebuild before sharing. |
| 13 | Costs | Mostly right. Missing: surplus CPU credits in unlimited mode, reasoning tokens on Bedrock, the finale's larger instance and an EBS snapshot backup. | Re-estimated in section 4: about **$15–20 in total**, so about **$80** of the $100 stays unused. |

## 1. What runs where

```
Tester's browser / Chrome extension ──HTTPS──> CloudFront (*.cloudfront.net, default TLS certificate)
     behaviour /static/*  : GET/HEAD, CachingOptimized, compress on
     behaviour /v1/*      : all methods, CachingDisabled, AllViewerExceptHostHeader, compress off,
                            origin response timeout 60 s, keep-alive 60 s
     admin console: public URL, password sign-in (server-side session, lockout, audit); /metrics admin-only
                                                   │  origin = the Elastic IP's public DNS name, HTTP, port 80
                                                   ▼
            EC2 t4g.large (finale: t4g.xlarge), Amazon Linux 2023 ARM, ap-south-1, IMDSv2 hop limit 2
            docker compose -f docker-compose.pilot.yml: api (SQLite + embedded Qdrant in /data) + valkey
                                                   │
                                                   ├── LLM: Bedrock Converse, ap-south-1, instance role
                                                   │        answer openai.gpt-oss-120b-1:0, fallback/fast openai.gpt-oss-20b-1:0
                                                   ├── SSM Parameter Store: admin key + admin password hash (SecureString)
                                                   └── S3 (private): the data snapshot to import
```

* **One process, one worker.** Embedded Qdrant locks its folder, so the API runs as a single process (as in every
  test so far). 8 GB holds the baked-in e5 and BM25 models, the 43.7k-passage index and its in-memory mirror.
* **Security group:** inbound port 80 only from the managed prefix list
  `com.amazonaws.global.cloudfront.origin-facing` (it counts as about 55 rules, so keep it in its own group). No SSH:
  use Session Manager (the agent is preinstalled on AL2023).
* **Client IP:** CloudFront appends the viewer's address to `X-Forwarded-For`; the API's default
  `trusted_proxies=1` reads that entry, so the per-user rate limit keeps working behind CloudFront. The security
  group stops anyone bypassing CloudFront to fake the header.
* **Settings** (`backend/.env`, written at boot from Parameter Store; never in git, chat, screenshots or slides):

```
SAARTHI_LLM_PROVIDER=bedrock
SAARTHI_BEDROCK_REGION=ap-south-1
SAARTHI_LLM_MODEL_ANSWER=openai.gpt-oss-120b-1:0
SAARTHI_LLM_MODEL_FAST=openai.gpt-oss-20b-1:0
SAARTHI_ADMIN_API_KEY=<from Parameter Store>
SAARTHI_ADMIN_USERNAME=au-admin
SAARTHI_ADMIN_PASSWORD_HASH=<from Parameter Store: /au-saarthi/admin-password-hash>
SAARTHI_SCHEDULER_ENABLED=false
SAARTHI_SNAPSHOT_AUTO_EXPORT=false
SAARTHI_ALLOWED_ORIGINS=["https://<distribution>.cloudfront.net"]
```

* **Tags** on every resource: `Owner=<name>`, `Project=au-saarthi`. CloudWatch log retention 7 days. EBS encrypted.

## 2. When it runs

Unchanged from the original: the instance is **stopped by default**, started for a session, stopped at the end.

| Phase | Instance | Running hours (estimate) | Purpose |
| --- | --- | --- | --- |
| Set-up and smoke test | t4g.large | ~6 h | Build, import the snapshot, check Bedrock, run the brief's scenarios |
| Round 3 testing and evals | t4g.large | ~3 h a day on ~8 days ≈ 25 h | Full benchmark on Bedrock, load test, one paced crawl test from AWS, reviewers |
| Finale (30 December) | **t4g.xlarge** | ~48 h around the event | Always on for judges, fresh snapshot imported beforehand |

Safety nets (off during the finale's 48 hours):
1. **EventBridge Scheduler** stops the instance at 23:00 IST every night.
2. **Idle check** (cron on the instance): no `/v1/chat` line in the API log for 90 minutes → `shutdown -h now`.

## 3. Code to fix before deploying (Bedrock adapter, `providers/llm.py`)

None of these show up on Groq, which is why they're still there. All are small.

| Fix | Why it matters |
| --- | --- |
| Merge consecutive messages with the same role before calling Converse | When an answer fails verification, the retry adds a second `user` message. Converse requires roles to alternate, so every retry fails with a validation error and the customer gets the fallback. |
| Map `ThrottlingException` / `ServiceQuotaExceededException` to `RateLimited` | Otherwise a throttle counts as an outage, the circuit breaker opens, and everyone sees "busy" for minutes. With the mapping, the 20b fallback answers instead. |
| Pass `timeout` and limit retries: `botocore.config.Config(read_timeout=…, retries={"mode": "adaptive", "max_attempts": 2})` | The adapter ignores `timeout`; boto3's defaults (60 s read, several retries) can hold a customer for over a minute. |
| Send `additionalModelRequestFields={"reasoning_effort": "low"}` | The model card says gpt-oss reasons by default. Groq runs it at "low"; matching that keeps latency and token cost the same as in our tests. Check the parameter is accepted in the day-one smoke test. |

Add a unit test for each (mocked boto3 client), and run one live Bedrock call per model in the smoke test.

## 4. Cost estimate

Approximate on-demand prices for ap-south-1. Check the Pricing Calculator and the Bedrock pricing page before
starting.

| Item | Price | Set-up + Round 3 (~31 h, t4g.large) | Finale (~48 h, t4g.xlarge) |
| --- | --- | --- | --- |
| EC2 | t4g.large ≈ $0.045/h, t4g.xlarge ≈ $0.09/h | ≈ $1.40 | ≈ $4.30 |
| Surplus CPU credits (unlimited mode) | $0.04 per vCPU-hour above baseline | ≤ $1.50 (benchmarks) | ≤ $2 |
| EBS gp3 30 GB (charged while stopped) | ≈ $0.09 / GB-month | ≈ $1.30 | ≈ $0.20 |
| Elastic IP (charged every hour, attached or not) | $0.005/h | ≈ $1.70 | ≈ $0.25 |
| EBS snapshot before the finale | ≈ $0.05 / GB-month | — | < $0.50 |
| CloudFront, S3, CloudWatch, Parameter Store | free tier / cents | < $1 | < $1 |
| Bedrock gpt-oss-120b (~3,300 in / ~400 out incl. reasoning per answer) | ≈ $0.0008 / answer at $0.15 / $0.60 per million tokens | 2,500 answers incl. benchmarks ≈ $2 | 2,000 answers ≈ $1.60 |
| **Total** | | **≈ $8–10** | **≈ $8–10** |

**About $16–20 in total, so about $80 of the $100 stays unused**, which covers re-runs and mistakes. The
budget's $15 alert will trip near the end; that's expected.

## 5. Data and the crawler

* **Day one needs no crawl:** import the newest `data-…` release. The commands are in section 5b.
* **Refresh for the finale:** paced browser capture and re-index on a team laptop (GPU), export, upload, import on
  the instance, restart the API. Never re-embed on the instance.
* **Test the refresh from AWS once,** paced, so the organisers can see what a cloud IP gets; then ask AU to
  allow-list the Elastic IP and the crawler's user agent (email draft in `CRAWLER_ACCESS.md`). Only then turn on
  `SAARTHI_SCHEDULER_ENABLED`.

### 5a. Updating while people are chatting

A full re-index on this instance takes all the CPU for hours and is what froze an earlier build. It is now refused by
the API. What to use instead:

| What changed | How to update | Effect on customers |
| --- | --- | --- |
| Rates, or a few pages | Admin → What Saarthi knows → Check AU's site → Start update. Limits and **Stop** are in `RUNBOOK.md`. | Pauses itself while anyone is being answered |
| The index format, the embedding model, or hundreds of pages | Build on a laptop GPU (about 20 minutes), `saarthi snapshot export`, import on the instance, restart `api` | One restart |

**Instance:** no GPU. One question needs one short embedding (about 50 ms on a laptop CPU); the wait is the language
model. T4g instances earn CPU credits: check that **unlimited mode** is on before the finale, or a busy hour drops them
to their baseline speed.

**AU's CDN** refuses automated requests from cloud addresses, so an update started on the instance reports "AU's site is
refusing this server" and stops, keeping the last good pages. Until AU allow-lists the Elastic IP, capture on a laptop
and ship a snapshot.

### 5b. Updating the pilot to new code and data

Same containers, same instance: nothing new to create. On the instance (Session Manager), in the repo folder:

```bash
git pull                                                   # 1. the code
docker compose -f docker-compose.pilot.yml build api       # 2. a new image, while the old one keeps answering
TAG=<newest data-… tag on the Releases page>               # 3. the data: two files, public, no login needed
mkdir -p ~/snap/$TAG && cd ~/snap/$TAG
curl -s https://api.github.com/repos/MetaSonic001/au-saarthi/releases/tags/$TAG | grep -o 'https://[^"]*/download/[^"]*' | xargs -n1 curl -LO
cd - && docker compose -f docker-compose.pilot.yml stop api   # 4. the index can only be replaced while nothing has it open
docker compose -f docker-compose.pilot.yml run --rm -v ~/snap/$TAG:/snap:ro api saarthi snapshot import /snap
docker compose -f docker-compose.pilot.yml up -d           # 5. start; ready in about a minute
curl -s localhost/readyz                                   # {"ready":true,...}
```

* **Take an EBS snapshot first.** The import replaces the database, so the pilot's chat log starts afresh and its console settings become the ones on the laptop that made the snapshot; the old data stays
  in `/data/backup-…` until someone deletes it (about 0.6 GB each time).
* **Settings:** `backend/.env` overrides the defaults in the code. If it names an old fast model, change or remove that line.
* **Then check** Console → What Saarthi knows. It must say "Search index complete: all … passages are in it", the number of product fact sheets,
  and "Name and address finder on". Each product opens to its pages, with how many answers quoted each page in the last 30 days.
* **To go back:** check out the previous commit, build, and import the previous `data-…` release the same way.

## 6. Steps

1. Sign in through the access portal; `aws configure sso` (ap-south-1); check `aws sts get-caller-identity`.
2. Check Bedrock: `aws bedrock list-foundation-models --region ap-south-1 --by-provider openai`, then one
   `aws bedrock-runtime converse` call per model. Check the on-demand tokens-per-minute quotas for both models in
   Service Quotas and ask for more early if they're low. A benchmark run sends about 3,700 tokens per question.
3. Make the code fixes in section 3; run the tests; merge.
4. Create the instance role: `bedrock:InvokeModel` / `bedrock:Converse` on the two model ARNs, S3 read on the
   snapshot bucket, `AmazonSSMManagedInstanceCore`, Parameter Store read on `/au-saarthi/*`.
5. Launch Amazon Linux 2023 ARM, t4g.large (credit mode unlimited), 30 GB gp3 encrypted, IMDSv2 required with hop
   limit 2, the role, the tags; attach an Elastic IP; security group as in section 1.
6. Install Docker and the compose plugin; `systemctl enable --now docker`; clone the repo; add
   `docker-compose.pilot.yml`:

```yaml
# Pilot: the API reads SQLite + embedded Qdrant from /data (the snapshot format); Valkey is the shared cache.
services:
  api:
    build: .
    image: au-saarthi:local
    env_file: backend/.env
    environment:
      SAARTHI_REDIS_URL: redis://valkey:6379/0
      SAARTHI_DATA_DIR: /data
    ports: ["80:8000"]
    volumes: ["saarthi-data:/data"]
    depends_on: [valkey]
    restart: unless-stopped
    read_only: true
    tmpfs: ["/tmp"]
    security_opt: ["no-new-privileges:true"]
    cap_drop: ["ALL"]
  valkey:
    image: valkey/valkey:8-alpine
    command: ["valkey-server", "--save", "", "--maxmemory", "256mb", "--maxmemory-policy", "allkeys-lru"]
    restart: unless-stopped
volumes:
  saarthi-data:
```

7. Write `backend/.env` from Parameter Store; `docker compose -f docker-compose.pilot.yml up -d --build`; import the
   snapshot into the `saarthi-data` volume; restart `api`; check `/healthz` and `/readyz`.
8. CloudFront distribution with the two behaviours from section 1. No admin-path function: the console is reached
   at `/static/admin.html` and signs in with the pilot username and password (shared only with AU).
9. Nightly stop rule and idle shutdown (section 2).
10. Smoke test through the CloudFront URL:
    * the brief's scenarios;
    * a streamed answer arriving word by word (proves CloudFront isn't buffering `/v1/chat/stream`);
    * a citation opening the live AU page with the line highlighted;
    * the admin console: wrong password refused, right one signs in, sign-out ends the session; `/metrics` gives 401;
    * a stop/start cycle with everything coming back by itself.
11. Run the 327-question benchmark and the 90-question full-answer evaluation on Bedrock, the load test at 10 and 50
    users, and the Hindi/Hinglish parity check. These are the numbers for the deck.
12. Point the demo page and the extension at the CloudFront URL (grant the optional host permission, or add the
    domain to the manifest and rebuild).

Every session: check spend in Billing → Budgets → Team-Budget-100USD and stop the instance at the end.

## 6a. Admin console sign-in (pilot)

No SSM port-forward and no IP allow-list: the console is public at `https://<distribution>/static/admin.html` and
asks for a username and password. The server stores only a scrypt hash of the password (Parameter Store), keeps
sessions server-side in Valkey (8 hours, HttpOnly + Secure + SameSite=Strict cookie scoped to `/v1/admin`), slows
guessing to 5 tries a minute per address and locks an address out for 15 minutes after 10 failures, and writes every
sign-in, failure and sign-out to the audit log. Changes need a console-only header as a second CSRF guard.
`/metrics` answers only on the server itself or to an admin. The password is shared only with AU, privately.

**Production:** the same console signs in through AU's SSO (OIDC: Entra ID, Okta, ADFS or Cognito) with MFA and AU's
admin group; set `SAARTHI_ADMIN_OIDC_ISSUER` / `SAARTHI_ADMIN_OIDC_AUDIENCE` and remove the password hash.

## 7. Before the finale

* Import the freshest snapshot; take an EBS snapshot of the volume.
* Change the instance to t4g.xlarge, start it, and re-run the 50-user load test.
* Disable the nightly stop rule and the idle check for the 48 hours; re-enable them afterwards.
* Keep Groq (or the organisers' ChatGPT key) as a written-down fallback: switching is one `.env` change and a
  restart.

## 7a. Spend guards (code) and origin lock

The API protects the model budget on its own:

* **Daily model budget** `SAARTHI_LLM_DAILY_BUDGET_USD` (default 3): the day's estimated LLM cost is tracked from
  token counts; once it reaches the budget, answers switch to search-only (AU's pages and quotes, no model) until
  midnight IST. Rate questions are answered from AU's tables and never use the model.
* **Question limits:** 10 a minute per chat session, 40 a minute and 600 a day per network address (a new session
  id per request does not lift the address limits).
* **Origin lock** `SAARTHI_ORIGIN_SECRET`: CloudFront → distribution → Origins → the EC2 origin → Edit → **Add
  custom header** `x-origin-verify` = a long random value, and the same value in `backend/.env`. Requests that skip
  CloudFront get 403; checks run on the instance itself (`curl localhost/readyz`) still work.
* **Admin → Spend & limits** shows today's spend against the budget, 14 days of questions / model answers / cost,
  the limits in force and, with `SAARTHI_AWS_COST_EXPLORER=true` and `ce:GetCostAndUsage` on the instance role,
  the month's AWS bill by service. One Cost Explorer lookup ($0.01) is shared by every admin through Valkey
  for 6 hours; there is no refresh button, so visits never add paid calls.

**Radar accuracy.** Flags (conflicting values, offers past their end date, content gaps) are re-checked against the
current rules at every start-up and after every crawl, so flags stored under older rules disappear on the server after
a pull and restart. A reviewer then confirms, dismisses ("Not an issue") or closes ("Fixed on the site") each one;
every decision is audit-logged. Conflicts compare only the same tenure row on two official pages (no blogs, reports or
examples); expiry counts only an end date that has passed; content gaps leave out refused secrets, advice, off-topic
and test questions.

Outside the code: a separate OpenAI project and key for the server with a project budget and alert, and an AWS
Budgets alert.

## 7b. Local models on the server: threads and memory

Three things on the server use the processor: turning a question into a vector (e5), finding names and addresses
(a 36-million-parameter model, 146 MB), and an update of the index. Everything else waits on the network.

| Rule | How |
| --- | --- |
| Model work never freezes the web server | One small pool (`providers/compute.py`) runs both models. The web server stays on its own thread |
| No pile-up at a busy moment | Cores ÷ 2 calls run at once with 2 threads each: 2 cores → 1 call, 4 → 2, 8 → 4. The rest wait their turn |
| A flood gets a polite "busy", not a crash | At most `SAARTHI_MAX_ASKING` (48) questions in progress per server; the next gets 503 with Retry-After and the widget says so in the customer's language |
| Updates give way to customers | On the pilot, an update pauses while anyone is being answered. In production it is a separate task that ends when done, so it never shares a processor with customers |
| Personal details are hidden on or off | Console → Settings → "Hide names and addresses". On: rules, number checks and the model. Off: rules and number checks only |

Memory: e5 about 2.2 GB, the name finder about 0.3 GB, plus the index in the pilot. Give a production task **6 GB** (4 GB is
tight) and the pilot 8 GB. Measured on a laptop: the name finder takes 18 ms a question and raised no false alarm on 884
saved questions.

## 7c. Production: ECS, EKS or one server?

**Decision: keep ECS Fargate, which the Terraform already sets up. Keep the single EC2 server for the pilot and finale.**

| | One EC2 server (pilot) | **ECS Fargate (production)** | EKS |
| --- | --- | --- | --- |
| Fixed cost before any customer | none beyond the server | none beyond the tasks | about $73 a month per cluster for the control plane |
| Survives a server failure | no | yes, 2+ copies in two zones | yes |
| Grows at a busy hour | no | yes, 2 to 8 copies at 55% processor | yes |
| Who runs it | us | AWS runs the machines | needs someone who knows Kubernetes |
| Fits us because | cheap, matches how it was tested | one container plus a nightly job | only pays off with many services or an existing AU cluster |

If AU already runs an EKS cluster, the same container goes there unchanged. The two models stay **inside** the API container:
both are small, a network hop would cost more time than the model itself, and a separate model server would be paid for all night.
No GPU: a question is one short sentence.

**Size for 3 lakh visitors a day.** If one in five asks a question, that is 60,000 questions a day: about 2 a second in a busy hour, 6 a
second at the peak. Two copies cover the normal day and scaling covers the peak. Prove it with the load test before launch; the
laptop figures are not a promise for Fargate.

| Monthly, approximate (Mumbai, check the AWS calculator) | |
| --- | --- |
| 2 API tasks, 2 vCPU + 6 GB ARM each, all day | about $130 |
| Database, cache, vector store, load balancer, WAF, logs | about $250–350 |
| Nightly update task, about an hour | about $5 |
| Language model | per question, see `COSTS.md`; by far the largest line at full traffic |

## 7d. Abuse from many addresses

* Per person: 10 questions a minute per chat; 40 a minute and 600 a day per address. AWS WAF adds 300 requests in 5 minutes per address.
* Many addresses, one program: a WAF rule counts by **connection fingerprint (JA4) and network** together, for chat calls only. It starts in
  count mode, because real customers on one phone network share both. During an attack set `waf_fingerprint_block = true`.
* Whatever gets through meets the daily model budget: when it is used up, answers become search-only and the bill stops.
* We do not make browsers solve puzzles: it slows old phones, and a determined bot solves them anyway.

## 8. After the hackathon (cleanup, before 31 December)

Unchanged from the original:
* push all code and docs, and export the benchmark reports;
* delete the CloudFront distribution and the EventBridge rule;
* terminate the instance, delete its volume and EBS snapshots, release the Elastic IP;
* empty and delete the S3 bucket, delete the Parameter Store entries and the instance role;
* check the next day that spend has stopped growing.

## Sources

* AWS model cards: [gpt-oss-120b](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-120b.html) and [gpt-oss-20b](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-20b.html). Regions (ap-south-1 included), APIs, and that reasoning is on by default.
* [CloudFront: custom origin request and response behaviour](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/RequestAndResponseBehaviorCustomOrigin.html). Allowed methods, response and keep-alive timeouts.
* [CloudFront: increasing the origin response timeout](https://aws.amazon.com/premiumsupport/knowledge-center/cloudfront-custom-origin-response/).
* [Amazon EC2 on-demand pricing](https://aws.amazon.com/ec2/pricing/on-demand/). The T4g surplus-credit rate is $0.04 per vCPU-hour.
* [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/). Check the gpt-oss rates for Mumbai before starting.
