#!/usr/bin/env bash
# Deploy the production stack from this checkout.
#
# Safe because the running containers do not read the working tree: ncapp
# caches its templates at import and Panel runs without --autoreload, so the
# pull below changes nothing until the recreate. Without those two settings a
# pull is itself a deploy, and a half-applied one.
#
# Health-checks afterwards and rolls back to the previous commit if the check
# fails. Usage:  docker/deploy.sh [service ...]      (default: ncapp ncview worker)
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"
SERVICES=("$@")
[ ${#SERVICES[@]} -eq 0 ] && SERVICES=(ncapp ncview worker)
HOST="${PUBLIC_HOST:-metviz.met.no}"
BASE="https://${HOST}"

fail() { echo "deploy: $*" >&2; exit 1; }

[ -z "$(git status --porcelain --untracked-files=no)" ] \
  || fail "working tree has uncommitted changes; commit or stash first"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[ "$BRANCH" = "main" ] || fail "on '$BRANCH'; production deploys from main only"

PREVIOUS="$(git rev-parse HEAD)"
echo "deploy: at ${PREVIOUS:0:8}, fetching"
git fetch --quiet origin
git merge --ff-only origin/main
TARGET="$(git rev-parse HEAD)"
if [ "$PREVIOUS" = "$TARGET" ]; then
  echo "deploy: already up to date; recreating anyway"
else
  echo "deploy: ${PREVIOUS:0:8} -> ${TARGET:0:8}"
fi

echo "deploy: stopping ${SERVICES[*]}"
$COMPOSE stop "${SERVICES[@]}"
echo "deploy: starting"
$COMPOSE up -d --force-recreate "${SERVICES[@]}"

# Give the Panel apps time to bind before judging them.
sleep 12

check() { # name url expected
  local code
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 30 "$2" 2>/dev/null || echo 000)
  printf '  %-34s %s (want %s)\n' "$1" "$code" "$3"
  [ "$code" = "$3" ]
}

echo "deploy: checking"
OK=true
DATASET="https://thredds.met.no/thredds/dodsC/arcticdata/obsSynop/01008"
check "embed /TSP"        "${BASE}/TSP?url=${DATASET}" 200    || OK=false
check "panel app"         "${BASE}/panel/TSP"          200    || OK=false
check "error page"        "${BASE}/nonexistent"        404    || OK=false
check "download endpoint" "${BASE}/results/bogus"      404    || OK=false
check "process_data shut" "${BASE}/process_data"       403    || OK=false

if [ "$OK" = true ]; then
  echo "deploy: ok at ${TARGET:0:8}"
  exit 0
fi

echo "deploy: checks FAILED, rolling back to ${PREVIOUS:0:8}" >&2
git reset --hard --quiet "$PREVIOUS"
$COMPOSE up -d --force-recreate "${SERVICES[@]}"
sleep 12
check "after rollback" "${BASE}/panel/TSP" 200 || echo "deploy: rollback did not restore service" >&2
exit 1
