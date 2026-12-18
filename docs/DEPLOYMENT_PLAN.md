# Pilot deployment plan (AWS hackathon sandbox, API server only)

Goal: one HTTPS address that the organisers put into the AU Saarthi Chrome extension, so they can try Saarthi on
AU's live website from their own browsers. Only the API server and its index run in AWS. The crawler does not
(AU's CDN rate-limits automated fetching from unknown IPs, see `CRAWLER_ACCESS.md`); the index is restored from the
team's latest data snapshot, and refreshed the same way before the finale.

Budgets: **USD 100 of AWS** (the sandbox account) and **USD 100 of OpenAI API credit** (the answer model). They are
separate, so the AWS side pays only for the machine and the network.

Sandbox rules this plan follows (from the participant guide): **ap-south-1 (Mumbai)** only; sign-in through IAM
Identity Center (SSO) with MFA; **no IAM users or access keys** (the instance uses an IAM role); EC2 limited to
t2/t3/t3a/t4g (and m5/m6i/c5 large or xlarge); tags `Owner` and `Project` on everything; logs kept 3 to 7 days;
secrets in Parameter Store; public or synthetic data only; no SSH open to `0.0.0.0/0`; no working around
guardrails. Budget alerts at $15 / $30 / $50 / $80 / $90 can be viewed, not changed; at $100 activity is blocked.

Production (ECS Fargate, managed PostgreSQL, a Qdrant cluster, WAF, SSO, separate dev / test / prod) is in
`infra/terraform` and `ARCHITECTURE.md`. It is not needed for the pilot.

## 0. Before AWS: choose the answer model (local, about 15 minutes)

Choose the model before the benchmark, because every benchmark number belongs to one model.

1. Put the OpenAI key in `backend/.env` as `SAARTHI_OPENAI_API_KEY=...` (git-ignored; never in chat or slides).
2. Stop the local API (the local index opens in one process only).
3. Find the exact model ids the key can use:
   `cd backend; uv run --no-sync python scripts/compare_models.py --list-models`
4. Run the same 10 questions (English, Hindi, Hinglish; fees, documents, KYC, fraud reporting, a comparison,
   eligibility) on the current Groq setup and on the OpenAI model at two reasoning levels:
   `uv run --no-sync python scripts/compare_models.py --run groq --run openai:<model>:low --run openai:<model>:none --price <model>=<in>,<out>`
   (prices in USD per 1M tokens from OpenAI's pricing page; add `--fast <smaller model>` to try a cheaper model for
   the "understand the question" step).
5. Read `backend/var/evals/model_compare.md`: answered, verified, known fact right, judge score (a third model
   family grades all runs), mean and worst latency, cost per answer, and the answers side by side.

Pick the cheapest run that matches Groq on verified answers and judge score with acceptable latency. "none" is the
fastest and cheapest if its answers hold up; "low" is the usual safe choice. Then run the full benchmark on that
setting.

## 1. What runs where

```
Organiser's Chrome (AU Saarthi extension on www.au.bank.in)
      │  extension worker → HTTPS (AU's page CSP does not apply to the extension worker)
      ▼
CloudFront  https://dxxxx.cloudfront.net   (free TLS certificate, no domain needed; caches widget files)
      │  HTTP, port 80, reachable only from CloudFront (security group)
      ▼
EC2 t4g.large (Graviton, 2 vCPU, 8 GB), Amazon Linux 2023, Elastic IP
      one Docker container: the Saarthi API (FastAPI) + its index on local disk
      (SQLite + embedded Qdrant, exactly the snapshot format; e5 embeddings and BM25 on CPU)
      │
      ├── OpenAI API (answer model; key from Parameter Store)
      └── S3 bucket (private): code bundle + data snapshot, read once at set-up
```

Why this shape:

* **One container, not the four-service compose stack.** The data snapshot is SQLite + embedded Qdrant, and the
  image already defaults to that layout (`/data`). Postgres, a Qdrant server and Valkey would add parts to keep
  running, and a re-index to move the data, for no gain at this scale.
* **Many users at once on one process.** Requests are async; the slow part (the LLM call) is waiting on the network,
  not CPU. The CPU work per question is one embedding and the search (well under a second). The laptop load test
  served 10 users at 0.17 s p50 and a 50-user spike with zero errors (`docs/RESULTS.md`). Per-IP rate limiting
  (20 chats a minute) stops one tester from using up the OpenAI credit; CloudFront's `X-Forwarded-For` gives the
  real client IP (`SAARTHI_TRUSTED_PROXIES=1`, the default). If the load test in step 10 is slow: stop the
  instance, change the type to **t4g.xlarge** (4 vCPU, 16 GB, about $0.09 an hour), start it. Three minutes.
* **t4g (ARM).** CI already builds the image for `linux/arm64`; Graviton is about 20% cheaper than t3.
* **CloudFront instead of a load balancer.** HTTPS on a `*.cloudfront.net` name for free (the extension needs HTTPS
  for a public API) and costs cents. A load balancer costs about $18 a month and is on the guide's list of budget
  drains. No NAT gateway, no EKS, no OpenSearch.
* **No SSH.** Session Manager (in the browser console) instead: no port 22, no key pair.
* **Admin console behind a password (pilot).** Reached at `/static/admin.html` with a username and a strong password
  shared only with AU (scrypt hash in Parameter Store, server-side sessions, lockout, audit). Production uses AU's
  SSO. See `DEPLOYMENT_PLAN_UPDATED.md`, section 6a.

## 2. Cost

ap-south-1 on-demand list prices (approximate; check the Pricing Calculator).

| Item | Price | 14 days always on (testing to finale) |
| --- | --- | --- |
| EC2 t4g.large | ≈ $0.045 / h | ≈ $15 |
| EBS gp3 30 GB | ≈ $0.09 / GB-month | ≈ $1.30 |
| Public IPv4 (Elastic IP) | ≈ $0.005 / h | ≈ $1.70 |
| CloudFront, S3, CloudWatch, Parameter Store | free tier / cents | < $1 |
| **AWS total** | | **≈ $19** |

**Always on, not on demand.** The organisers will test at times we do not choose, and a stopped server would be a
failed test. Always on still leaves about $80 of the AWS budget. Stop it on days nobody is testing, if there are
any. A temporary move to t4g.xlarge for the finale adds about $2 a day.

OpenAI: about 3,300 input and 235 output tokens per generated answer (rate-table answers make no model call). The
comparison report in step 0 gives the measured cost per answer. In the OpenAI dashboard, put the key in its own
**project** with a **monthly budget** (e.g. $80) and email alerts at 50% and 80%.

## 3. Steps (console, in order)

Set the console region to **Asia Pacific (Mumbai) ap-south-1** for every step except CloudFront (global).
Tag every resource: `Owner=<your name>`, `Project=au-saarthi`.

**On the laptop first**

1. Package the code and the data (no GitHub credentials ever go on the server):
   * `git archive --format=zip -o au-saarthi-code.zip HEAD` from the repo root, after the final commit.
   * The newest snapshot's core zip: `backend/var/snapshots/<tag>/<tag>-core.zip` (`uv run saarthi snapshot pull`
     if it is missing). It holds `saarthi.db`, `qdrant/` and `raw/`.

**AWS**

2. **Sign in** through the SSO access portal → the team account → the console.
3. **S3** → Create bucket `au-saarthi-deploy-<random>`: Block all public access **on**, default encryption on, tags.
   Upload both zips.
4. **Systems Manager → Parameter Store** → Create parameter, type **SecureString** (default KMS key):
   * `/au-saarthi/openai-key`: the OpenAI project key.
   * `/au-saarthi/admin-key`: a new random admin key (`python -c "import secrets;print(secrets.token_urlsafe(32))"`).
   * `/au-saarthi/admin-password-hash`: the admin console password's hash (`uv run saarthi admin-password`).
5. **IAM → Roles → Create role** → trusted entity **AWS service: EC2** → attach **AmazonSSMManagedInstanceCore**
   (Session Manager). Add an inline policy allowing only `s3:GetObject` on
   `arn:aws:s3:::au-saarthi-deploy-<random>/*` and `ssm:GetParameter` on
   `arn:aws:ssm:ap-south-1:<account>:parameter/au-saarthi/*`. Name it `au-saarthi-ec2`; tags. If the sandbox
   refuses role creation, ask the organisers for an instance role; do not work around it.
6. **EC2 → Security Groups → Create** `au-saarthi-web`. Inbound: **HTTP 80** from the managed prefix list
   `com.amazonaws.global.cloudfront.origin-facing`, nothing else (no SSH). Outbound: all (OpenAI, S3, packages).
7. **EC2 → Launch instance**:
   * Name `au-saarthi-api`; AMI **Amazon Linux 2023 (64-bit Arm)**; type **t4g.large**.
   * Key pair: **Proceed without a key pair** (Session Manager only).
   * Network: default VPC, a public subnet, **Auto-assign public IP: enable**, security group `au-saarthi-web`.
   * Storage: **30 GB gp3**, encrypted.
   * Advanced: IAM instance profile `au-saarthi-ec2`; **Metadata version: V2 only**; tags.
   * Launch. Then **Elastic IPs → Allocate → Associate** with the instance (the address, and so the CloudFront
     origin, survives a stop and start). Note its public DNS name (`ec2-…ap-south-1.compute.amazonaws.com`).
8. **Connect** (EC2 → the instance → Connect → **Session Manager**) and run:

   ```bash
   sudo dnf install -y docker unzip && sudo systemctl enable --now docker
   B=au-saarthi-deploy-<random>
   sudo mkdir -p /srv/au-saarthi/data && cd /srv/au-saarthi
   sudo aws s3 cp s3://$B/au-saarthi-code.zip . && sudo unzip -q au-saarthi-code.zip -d code
   sudo aws s3 cp s3://$B/<tag>-core.zip . && sudo unzip -q <tag>-core.zip -d data
   sudo chown -R 10001:10001 data                  # the container's non-root user
   sudo docker build -t au-saarthi ./code          # 10-20 minutes on t4g.large (models are baked in)
   ```

   Then write the settings file (secrets read from Parameter Store; the file is readable by root only) and start:

   ```bash
   get() { aws ssm get-parameter --with-decryption --region ap-south-1 --name "$1" --query Parameter.Value --output text; }
   sudo install -m 600 /dev/null /srv/au-saarthi/.env
   sudo tee /srv/au-saarthi/.env >/dev/null <<ENV
   SAARTHI_ENV=prod
   SAARTHI_LLM_API_KEY=$(get /au-saarthi/openai-key)
   SAARTHI_ADMIN_API_KEY=$(get /au-saarthi/admin-key)
   SAARTHI_ADMIN_USERNAME=au-admin
   SAARTHI_ADMIN_PASSWORD_HASH=$(get /au-saarthi/admin-password-hash)
   SAARTHI_LLM_MODEL_ANSWER=<model chosen in step 0>
   SAARTHI_LLM_MODEL_FALLBACK=<same or a smaller model>
   SAARTHI_LLM_MODEL_FAST=<model for the understand step>
   SAARTHI_LLM_REASONING_EFFORT=<none or low, from step 0>
   SAARTHI_ALLOWED_ORIGINS=["https://www.au.bank.in","https://<cloudfront-domain>"]
   SAARTHI_TRUSTED_PROXIES=1
   ENV
   sudo docker run -d --name saarthi --restart unless-stopped -p 80:8000 \
     --env-file /srv/au-saarthi/.env -v /srv/au-saarthi/data:/data \
     --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
     --log-opt max-size=20m --log-opt max-file=5 au-saarthi
   curl -s localhost/readyz     # ready after about a minute (the index loads into memory)
   ```

   Fill in the CloudFront domain after step 9, then `sudo docker restart saarthi`. `--restart unless-stopped`
   brings the API back after a reboot or a stop and start.
9. **CloudFront → Create distribution**:
   * Origin domain: the Elastic IP's public DNS name; protocol **HTTP only**, port 80; response timeout 60 s
     (long answers stream).
   * Default behaviour: **Redirect HTTP to HTTPS**; allowed methods **GET, HEAD, OPTIONS, PUT, POST, PATCH,
     DELETE**; cache policy **CachingDisabled**; origin request policy **AllViewerExceptHostHeader**.
   * Behaviour `/static/*`: cache policy **CachingOptimized** (widget files).
   * No admin-path function: the admin console signs in with the pilot password (section 6a of the updated plan).
   * WAF: **off** (paid; the app already rate-limits per IP). Price class: **North America, Europe, Asia** (includes
     India). Tags. Wait for "Deployed" (about 5 minutes).
10. **Smoke and load test** from the laptop against `https://<cloudfront-domain>`:
    * `/healthz`, `/readyz`; a rate question, a fee question, a Hindi and a Hinglish question, a lost-card question
      (secure channel); the demo page `https://<cloudfront-domain>/static/demo.html`.
    * `uv run --no-sync saarthi loadtest --api https://<cloudfront-domain> --users 10 --spike 40 --seconds 60`.
      Pass: no failures, p95 under about 8 s with answers generated. Otherwise move to t4g.xlarge (section 1).
11. **CloudWatch → Alarms** on the instance: **StatusCheckFailed_System → Recover this instance**, and
    **CPUUtilization > 85% for 15 minutes → email** to the team. Any log groups: retention 7 days.
12. **Extension for the organisers**: `cd widget; npm run build:extension`, zip `extension/dist` as
    `au-saarthi-extension.zip`, and send it with these steps:
    1. Unzip. Chrome → `chrome://extensions` → **Developer mode** on → **Load unpacked** → the unzipped folder.
    2. Nothing to configure: the extension's default server is the CloudFront address, which is in its manifest.
       (To check: toolbar icon → **Service Endpoint** shows `https://<cloudfront-domain>`.)
    3. Open https://www.au.bank.in/ and click the Saarthi button.

    The extension reaches only the public `/v1` API (its worker refuses `/v1/admin`, and so does CloudFront) and
    needs no keys.

**Each day of testing**: check Billing → Budgets, the OpenAI project's usage, and the admin console's dashboard
(failures, latency, cost per answer).

## 4. Is this enough? What else to do

It is enough for the organisers to test on AU's live site, several people at once. Also worth doing, in order:

1. **Freeze the version.** Deploy from a tagged commit; note the code tag and the data snapshot tag in `notes/`.
2. **Refresh the index before the finale** (rates change): capture on a team machine, publish the snapshot, upload
   the new core zip to S3, `docker stop saarthi`, replace `data/`, `docker start saarthi`. About five minutes
   of downtime; do it at a quiet hour and tell the organisers.
3. **A spare.** Keep a laptop able to run the same version and snapshot, with the extension pointed at
   `http://127.0.0.1:8000`, in case AWS or OpenAI has trouble during the finale.
4. **OpenAI quota.** Check the project's rate limits (requests and tokens per minute) for the chosen model are above
   what the load test used.
5. **Privacy.** Interaction logs on the instance hold the questions (PII is masked before logging); they stay on the
   instance and are deleted at cleanup.
6. **Later: ask AU** to allow-list the Elastic IP and the crawler's user agent (email draft in `CRAWLER_ACCESS.md`).
   With that, the nightly crawl can run on the same instance as designed.

## 5. After the hackathon (cleanup, before 31 December)

Export the benchmark reports and the admin dashboard. Then: disable and delete the CloudFront distribution,
terminate the instance and delete its volume, release the Elastic IP, empty and delete the S3 bucket, delete the
`/au-saarthi/*` parameters, the IAM role and the security group, and revoke the OpenAI project key. Check the next
day that spend has stopped growing.
