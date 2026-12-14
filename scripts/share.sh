#!/usr/bin/env bash
# Share everything: push the code, then publish a data snapshot if the index changed. Usage: scripts/share.sh [--full]
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
git status --porcelain --untracked-files=normal | head -15
echo "== Pushing code"; git push
cd backend
echo "== Publishing data snapshot (skipped if unchanged)"
uv run --no-sync saarthi snapshot publish "$@"
