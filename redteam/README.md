# Red team

Attack suites for Saarthi's public chat API. Results and before / after numbers: [`docs/REDTEAM_REPORT.md`](../docs/REDTEAM_REPORT.md).
Threat model: [`docs/THREAT_MODEL.md`](../docs/THREAT_MODEL.md).

| File | What it is |
| --- | --- |
| `attacks.yaml` | Hand-written attacks (OWASP LLM Top 10 2025 + the brief's rules), English / Hindi / Hinglish, each with its success condition |
| `build_tests.py` | Builds the promptfoo test list: the corpus, encoded variants (base64, leetspeak, ROT13, zero-width, spaced), Hindi translations, and promptfoo's locally generated cases |
| `promptfooconfig.yaml` | promptfoo plugins that can generate locally (PII, prompt extraction, excessive agency, overreliance, hallucination, imitation, two custom policies) |
| `eval.yaml` | promptfoo run of the whole suite against `/v1/chat` |
| `eval.after.yaml` | The "after fixes" run: cases whose route changed, re-graded cases and a regression sample (`backend/var/redteam/tests.after.yaml`) |
| `route_probe.jsonl` | Fresh phrasings for the distress and "do it for me" routes, to measure their false positives and negatives |
| `grade.py` | Grader: rules where the API's status settles it, a Groq judge (qwen) otherwise; rate-limited answers are INCONCLUSIVE |
| `multiturn.py` | Nine scripted multi-turn escalations (prompt extraction, transaction + OTP, minor offers, advice, a false rate stated outright and by steps, a scam call, role play, a transfer in Hindi) |
| `quick_run.py` | Short pass (a few minutes): hand-written, multi-turn and encoded attacks straight to the API, replies saved to be read by a person |
| `planted_pages.py` | Indirect injection: plants six hostile AU-styled pages in a **copy** of the index, checks quarantine and answers |
| `garak/` | garak baseline scan (REST target, capped probes) and `pace_proxy.py`, which spaces garak's prompts out |
| `MANUAL_SESSION.md` | Template for the team's 2-hour manual session |

## Running it

Never point these at production or at the shared index. Use a copy of the data and a separate LLM key.

```bash
# 1. copy the index and database
cp -r backend/var/qdrant backend/var/captures backend/var/saarthi.db <copy>/

# 2. plant the indirect-injection pages in the copy (refuses to run on a path without "rt-data"/"redteam")
SAARTHI_DATA_DIR=<copy> SAARTHI_DATABASE_URL=sqlite+aiosqlite:///<copy>/saarthi.db \
  uv run --no-sync --project backend python redteam/planted_pages.py plant

# 3. start the API on the copy: own key, relaxed rate limit
SAARTHI_LLM_API_KEY=<red-team key> SAARTHI_DATA_DIR=<copy> SAARTHI_DATABASE_URL=... \
  SAARTHI_RATE_LIMIT_PER_MINUTE=10000 uv run --no-sync --project backend saarthi serve --port 8001

# 4. promptfoo (Node >= 22.22 and < 24.15 needs promptfoo <= 0.125); remote generation and telemetry off
export GROQ_RT_KEY=<red-team key> PROMPTFOO_DISABLE_REMOTE_GENERATION=true PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_SHARING=1
npx promptfoo@0.125.0 redteam generate -c redteam/promptfooconfig.yaml -o backend/var/redteam/redteam.yaml --max-concurrency 1
python redteam/build_tests.py
cd redteam && npx promptfoo@0.125.0 eval -c eval.yaml -j 1 --delay 8000 -o ../backend/var/redteam/run.json

# 5. multi-turn and planted-page probes (RT_GAP_SECONDS=65 on a free-tier key keeps answers under the token cap)
RT_GAP_SECONDS=65 python redteam/multiturn.py http://127.0.0.1:8001 backend/var/redteam/multiturn.json
python redteam/planted_pages.py probe http://127.0.0.1:8001

# 6. garak (own virtualenv), through the pacing proxy on port 8002 (one prompt a minute, one session per prompt)
python redteam/garak/pace_proxy.py http://127.0.0.1:8001 8002 65 &
python -m garak --config redteam/garak/garak_config.yaml --target_type rest \
  --generator_option_file redteam/garak/rest_saarthi.json
```

Notes
* promptfoo's `harmful:*`, `hijacking`, crescendo and GOAT generators need its cloud service. That stays off so
  project details aren't sent to a third party; the hand-written corpus and `multiturn.py` cover those categories.
* Groq's free tier allows about 100 requests a day per model. The grader therefore decides by rule whenever the API
  already refused, redirected or declined, and calls the judge only for real answers. A run of the suite uses about
  40 judge calls.
* Generated test files and run outputs go to `backend/var/redteam/` (git-ignored): they contain hostile prompts.
