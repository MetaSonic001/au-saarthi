# CI/CD: from a push to the running server

```
push to main
  ├─ backend    lint, types, all unit and integration tests, calculator checks (no network)
  ├─ models     real embedding model + AU's published data: product answers, search on 100 questions, name and address masking
  ├─ widget     types, tests, build, size limits
  ├─ terraform  format, validate, scan          (reported, does not hold up a release)
  ├─ audit      known flaws in our packages     (reported, does not hold up a release)
  └─ image      after backend + models + widget: build, start, scan, then push to ghcr.io/metasonic001/au-saarthi:<commit>
       └─ release   only when DEPLOY_ENABLED is true: gives that image the name "live"

on the server, every 5 minutes: is "live" a new version? → fetch, restart, check, or go back
```

No language-model key is used in any of it. A pull request runs the same checks, and neither publishes nor releases.

**Why the server fetches, and GitHub does not push:** no SSH port to open, no key to store, and no AWS permission needed. A check
with nothing new is one small request to GitHub; the app is not touched.

## What happens on the server
`scripts/server_update.sh`, started by a systemd timer:
1. Asks GitHub for the image named "live". Nothing new, or GitHub unreachable: it stops there.
2. Fetches the new image while the old version keeps answering, then restarts the `api` container (about a minute).
3. Waits for `/readyz` and asks one rate question, answered from AU's tables without the model.
4. If that fails within about four minutes, starts the previous version again, and does not retry until a newer one is released.

It never touches `backend/.env`, the data volume or `docker-compose.pilot.yml`. A change to the compose file is copied to the server by
hand. **Data is separate:** a new crawl is still loaded as a snapshot (`DEPLOYMENT_PLAN_UPDATED.md`, 5b). A database change made by the new
version stays after going back.

## One-time set-up
1. Push, and wait for the first green `image` job.
2. GitHub → your profile → Packages → `au-saarthi` → Package settings → Change visibility → **Public**, so the server needs no password. It
   holds only this repository's code and public models; `.env` files are never copied in.
3. On the server (EC2 → Connect → Session Manager):

```bash
curl -fsSL https://raw.githubusercontent.com/MetaSonic001/au-saarthi/main/scripts/server_update.sh -o /tmp/server_update.sh
sudo bash /tmp/server_update.sh install
```

4. When releases should start: GitHub → repository Settings → Secrets and variables → Actions → **Variables** → `DEPLOY_ENABLED` = `true`.

To approve each release by hand: Settings → Environments → `pilot` → Required reviewers.

## Everyday use
| To | Do |
| --- | --- |
| Freeze releases (a demo, a judging day) | set `DEPLOY_ENABLED` to `false`; the checks still run |
| See what is running and the last updates | `sudo au-saarthi-update status` |
| Update now instead of within 5 minutes | `sudo au-saarthi-update` |
| Go back to an older version | Actions → that commit's run → re-run the `release` job |
| Update the server by hand | first `sudo systemctl disable --now au-saarthi-update.timer`, or the timer returns to the "live" version |
| Use a new data release in the checks | change `DATA_TAG` in `ci.yml` and the figures in `backend/tests/test_with_models.py` together |

**Run the model checks on a laptop:** point `SAARTHI_DATA_DIR` and `SAARTHI_DATABASE_URL` at an empty folder, `saarthi snapshot import
<snapshot>`, `saarthi models`, then `pytest tests/test_with_models.py` with `SAARTHI_MODEL_TESTS=1`.

**Allowed flaw:** `CVE-2026-137940` in Pillow (a crash in `ImageMath`, which nothing here calls) until a fixed release exists.

`deploy.yml` is separate: the manual release of the larger ECS set-up in `infra/terraform`.
