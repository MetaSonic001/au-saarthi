#!/usr/bin/env bash
# Runs ON the server, every few minutes: if GitHub has released a new tested version, start it, check that it answers,
# and go back to the previous one if it does not. Needs no AWS permission, no SSH and no password (docs/CI_CD.md).
#   sudo bash server_update.sh install     set up the timer
#   sudo au-saarthi-update                 check now
#   sudo au-saarthi-update status          what is running, and the last updates
# The data volume, backend/.env and the compose file are never touched.
set -euo pipefail

APP_DIR=${APP_DIR:-/srv/au-saarthi/code}
IMAGE=${IMAGE:-ghcr.io/metasonic001/au-saarthi:live}
URL=${URL:-http://localhost}
STATE=${STATE:-/var/lib/au-saarthi}
BIN=/usr/local/bin/au-saarthi-update
UNITS=/etc/systemd/system

compose() { docker compose -f "$APP_DIR/docker-compose.pilot.yml" "$@"; }
running() { local c; c=$(compose ps -q api); [ -z "$c" ] || docker inspect -f '{{.Image}}' "$c"; }
version() { docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$1" 2>/dev/null || true; }

works() { # ready, and a rate question answered from AU's tables (no AI call, no cost)
  for _ in $(seq 1 60); do
    if curl -sf -m 5 "$URL/readyz" >/dev/null; then
      curl -s -m 60 "$URL/v1/chat" -H 'content-type: application/json' -H 'x-saarthi-test: 1' \
        -d "{\"question\":\"What is the highest FD rate?\",\"session_id\":\"update-$(date +%s)\"}" | grep -q 'p\.a\.' && return 0
    fi
    sleep 4
  done
  return 1
}

start() { # the name docker-compose.pilot.yml starts, also after a reboot
  docker tag "$1" au-saarthi:local
  compose up -d --no-build --no-deps api
}

case "${1:-check}" in
install)
  [ -f "$APP_DIR/docker-compose.pilot.yml" ] && [ -f "$APP_DIR/backend/.env" ] || { echo "$APP_DIR is not the running app's folder."; exit 1; }
  install -m 755 "$0" "$BIN"
  mkdir -p "$STATE"
  printf '[Unit]\nDescription=Start a newly released AU Saarthi version\nAfter=docker.service\n[Service]\nType=oneshot\nEnvironment=APP_DIR=%s\nExecStart=%s\n' "$APP_DIR" "$BIN" >"$UNITS/au-saarthi-update.service"
  printf '[Unit]\nDescription=Look for a new AU Saarthi version\n[Timer]\nOnBootSec=5min\nOnUnitInactiveSec=5min\n[Install]\nWantedBy=timers.target\n' >"$UNITS/au-saarthi-update.timer"
  systemctl daemon-reload
  systemctl enable --now au-saarthi-update.timer
  echo "Installed: looks for a new version every 5 minutes."
  exit 0
  ;;
status)
  id=$(running)
  echo "Running: $(version "$id") ($id)"
  journalctl -u au-saarthi-update.service -n 20 --no-pager
  exit 0
  ;;
check) ;;
*) echo "Use: install, status, or nothing to check now."; exit 2 ;;
esac

mkdir -p "$STATE"
exec 9>"$STATE/lock"
flock -n 9 || exit 0 # another check is running

free=$(df --output=avail -BG /var/lib/docker | tail -1 | tr -dc 0-9)
[ "$free" -ge 7 ] || { echo "Only ${free} GB free: make room before the next update."; exit 1; }
docker pull -q "$IMAGE" >/dev/null 2>"$STATE/pull.txt" || { echo "Nothing released yet, or GitHub cannot be reached: $(tail -1 "$STATE/pull.txt")"; exit 0; }

new=$(docker image inspect -f '{{.Id}}' "$IMAGE")
old=$(running)
[ "$new" != "$old" ] || exit 0
[ "$new" != "$(cat "$STATE/failed" 2>/dev/null)" ] || exit 0 # tried before and it did not answer: wait for the next version

echo "New version $(version "$new")"
[ -z "$old" ] || docker tag "$old" au-saarthi:previous
if start "$new" && works; then
  rm -f "$STATE/failed"
  docker image prune -f >/dev/null
  echo "Now running $(version "$new")"
  exit 0
fi

echo "$new" >"$STATE/failed"
echo "The new version did not answer. Its last lines:"
compose logs --tail 40 api || true
if [ -n "$old" ]; then
  start "$old"
  if works; then echo "Went back to the previous version, which answers."; else echo "Went back, but the previous version does not answer either: look at the server."; fi
fi
exit 1
