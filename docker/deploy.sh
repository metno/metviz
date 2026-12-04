#!/usr/bin/env bash
# Deploy the production stack from this checkout.
#
# THE IMAGE IS THE ARTIFACT (D-003). The containers used to mount this
# working tree, so a deploy was `git merge` plus a recreate and a rollback was
# `git reset --hard`. Now the code is baked into the image, which changes both
# halves of that:
#
#   * a deploy has to BUILD -- `git merge` alone changes nothing that runs;
#   * a rollback has to restore the previous IMAGE. `git reset --hard` on its
#     own would restore the Dockerfiles and leave the broken container up.
#
# So the deploy target is a tag. `metviz/<app>:production` is what the compose
# file resolves and what this script moves to whatever it has just deployed;
# `metviz/<app>:production-previous` is the image that was running before, and
# rolling back is re-pointing the first at the second and recreating -- no
# rebuild, which is what makes it fast enough to be a real rollback. The
# immutable record is a <commit-sha> tag on the same image, plus an
# org.opencontainers.image.revision label this script reads back off the
# running container: a deploy that reports success has PROVED that what is
# running is the commit it deployed. That proof is unconditional, and it counts
# how many services it checked, because the way it failed in practice was not a
# wrong answer -- it was never running at all.
#
# A rollback is a ONE-SHOT lever, and the script says so rather than pretending.
# It can only move :production onto :production-previous; it cannot advance the
# anchor, because once production is on the known-good image there is nothing
# better to go back to. A second --rollback is therefore refused instead of
# re-tagging an image to itself and reporting success.
#
# Usage:
#   docker/deploy.sh                 # fetch, build, deploy, check (default)
#   docker/deploy.sh --no-build      # recreate from the images already tagged
#   docker/deploy.sh --rollback      # put :production-previous back, no build
#   docker/deploy.sh ncapp worker    # only these services
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"
HOST="${PUBLIC_HOST:-metviz.met.no}"
BASE="https://${HOST}"

DO_BUILD=yes
MODE=deploy
SERVICES=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-build) DO_BUILD=no ;;
    --rollback) MODE=rollback; DO_BUILD=no ;;
    -h|--help)  sed -n '2,30p' "$0"; exit 0 ;;
    -*)         echo "deploy: unknown option '$1'" >&2; exit 2 ;;
    *)          SERVICES+=("$1") ;;
  esac
  shift
done
EXPLICIT_SERVICES=$([ ${#SERVICES[@]} -gt 0 ] && echo yes || echo no)
[ ${#SERVICES[@]} -eq 0 ] && SERVICES=(ncapp ncview worker)

fail() { echo "deploy: $*" >&2; exit 1; }
# For the screen only; every comparison in this script is on full values.
short() { [ -n "${1:-}" ] && printf '%s' "${1:0:12}" || printf none; }

# Which image repo each service runs. ncapp and worker share one image -- the
# same artifact with a different command -- so they roll back together, which
# is also correct: they share the `common` package that keeps a download
# identical to what was plotted.
repo_for() {
  case "$1" in
    ncview)        echo metviz/ncview ;;
    ncapp|worker)  echo metviz/ncapp ;;
    *)             echo "" ;;
  esac
}

# The distinct image repos behind the services being deployed.
repos_for_services() {
  local svc repo
  for svc in "${SERVICES[@]}"; do
    repo="$(repo_for "$svc")"
    [ -n "$repo" ] && echo "$repo"
  done | sort -u
}

have_image() { docker image inspect "$1" >/dev/null 2>&1; }

# The image id a running container is actually using. This, and not the
# compose file or a git ref, is the truth about what is deployed.
running_image_id() {
  local cid
  cid="$($COMPOSE ps -q "$1" 2>/dev/null | head -1)"
  [ -n "$cid" ] || return 0
  docker inspect "$cid" --format '{{.Image}}' 2>/dev/null || true
}

# A service that runs this repo, for reading the running image off it.
service_for_repo() {
  local svc
  for svc in "${SERVICES[@]}"; do
    [ "$(repo_for "$svc")" = "$1" ] && { echo "$svc"; return; }
  done
}

check() { # name url expected
  local code
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 30 "$2" 2>/dev/null || echo 000)
  printf '  %-34s %s (want %s)\n' "$1" "$code" "$3"
  [ "$code" = "$3" ]
}

# The five checks, unchanged. `curl` cannot evaluate a CSP
# or open a WebSocket, so the last two deploy checks -- a
# real export and a browser load with the console open -- are still a human's
# and are not optional.
smoke_checks() {
  local ok=true
  local dataset="https://thredds.met.no/thredds/dodsC/arcticdata/obsSynop/01008"
  check "embed /TSP"        "${BASE}/TSP?url=${dataset}" 200 || ok=false
  check "panel app"         "${BASE}/panel/TSP"          200 || ok=false
  check "error page"        "${BASE}/nonexistent"        404 || ok=false
  check "download endpoint" "${BASE}/results/bogus"      404 || ok=false
  check "process_data shut" "${BASE}/process_data"       403 || ok=false
  [ "$ok" = true ]
}

# What `epinux/ncmet:latest` could never answer. A mutable tag plus a
# recreate is not evidence that the new code is running: the pull could have
# been a no-op, the tag could point where it did before, or compose could have
# left a container alone. The image says which commit it was built from, so
# ask the container.
# Two questions, not one. The label says which commit the image was built from;
# the image id says whether the container is running the image that the
# `:production` tag names. Neither implies the other, and the pair is what makes
# a silent compose build visible: compose resolves `build:` itself and will
# build an image and move `:production` onto it without ever calling
# `build.sh`, so that image carries no GIT_REVISION and reports
# `revision=unknown` while the two ids still agree.
check_revision() { # service, expected revision ('' = whatever :production says)
  local svc="$1" want="$2" cid got repo tagged running ok=true
  repo="$(repo_for "$svc")"
  cid="$($COMPOSE ps -q "$svc" 2>/dev/null | head -1)"
  if [ -z "$cid" ]; then
    printf '  %-34s %s\n' "revision $svc" "no container"
    return 1
  fi
  got="$(docker inspect "$cid" \
         --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' 2>/dev/null || true)"

  # With --no-build the images in place are deliberately not HEAD's, so the
  # question becomes "is the container running the image the tag names", and the
  # expected revision is the one that image itself carries.
  if [ -z "$want" ]; then
    want="$(docker inspect "${repo}:production" \
            --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' 2>/dev/null || true)"
  fi

  tagged="$(docker inspect "${repo}:production" --format '{{.Id}}' 2>/dev/null || true)"
  running="$(docker inspect "$cid" --format '{{.Image}}' 2>/dev/null || true)"

  # Shortened for the screen, compared in full. An absent value prints as
  # "none" rather than as blank, because "no label at all" is precisely the
  # symptom of an image that compose built behind this script's back.
  printf '  %-30s %-14s (want %s)\n' "revision $svc" \
    "$(short "$got")" "$(short "$want")"
  [ -n "$got" ] && [ "$got" = "$want" ] || ok=false

  printf '  %-30s %-14s (tag  %s)\n' "image $svc" \
    "$(short "${running#sha256:}")" "$(short "${tagged#sha256:}")"
  [ -n "$running" ] && [ "$running" = "$tagged" ] || ok=false

  [ "$ok" = true ]
}

# ---------------------------------------------------------------------------
# Rollback mode: no git, no build. Put the previous image back.
# ---------------------------------------------------------------------------
if [ "$MODE" = rollback ]; then
  for repo in $(repos_for_services); do
    have_image "${repo}:production-previous" \
      || fail "no ${repo}:production-previous to roll back to"
    # A rollback moves :production onto :production-previous and cannot advance
    # the anchor -- once you are on the known-good image there is nothing better
    # to return to. So a SECOND rollback would re-tag an image to itself,
    # recreate, pass every check and report "rolled back and serving" having
    # changed nothing. Refuse instead, because the operator needs to know this
    # is not the lever any more. Seen 2026-12-04, when the first rehearsal left
    # ncview with both tags on one image.
    if [ "$(docker inspect "${repo}:production" --format '{{.Id}}' 2>/dev/null || true)" \
       = "$(docker inspect "${repo}:production-previous" --format '{{.Id}}' 2>/dev/null || true)" ]; then
      fail "${repo}:production is already ${repo}:production-previous, so this rollback would change nothing. Deploy a known-good commit instead: docker/deploy.sh <commit>"
    fi
  done
  for repo in $(repos_for_services); do
    echo "deploy: ${repo}:production <- :production-previous"
    docker tag "${repo}:production-previous" "${repo}:production"
  done
  $COMPOSE up -d --force-recreate "${SERVICES[@]}"
  sleep 12
  echo "deploy: checking after rollback"
  if smoke_checks; then
    echo "deploy: rolled back and serving"
    exit 0
  fi
  echo "deploy: ROLLBACK DID NOT RESTORE SERVICE -- stop here and tell the owner (audit R9)" >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# The guards. Unchanged: a deploy comes from a clean main, or not at all.
# ---------------------------------------------------------------------------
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
  # Not a no-op any more: the images may still be older than this commit, so
  # the build below is what decides whether anything changes.
  echo "deploy: already at ${TARGET:0:8}; rebuilding and recreating anyway"
else
  echo "deploy: ${PREVIOUS:0:8} -> ${TARGET:0:8}"
fi

# ---------------------------------------------------------------------------
# What is running right now, before anything moves. This is the rollback
# target, and it is read off the CONTAINERS rather than inferred from a tag or
# a commit -- on the first deploy after this change there is no :production tag
# yet, and what we must be able to get back to is the previously deployed image that is
# serving at this moment.
# ---------------------------------------------------------------------------
declare -A ROLLBACK_ID=()
for repo in $(repos_for_services); do
  svc="$(service_for_repo "$repo")"
  id=""
  if have_image "${repo}:production"; then
    id="$(docker image inspect "${repo}:production" --format '{{.Id}}')"
  elif [ -n "$svc" ]; then
    id="$(running_image_id "$svc")"
    [ -n "$id" ] && echo "deploy: no ${repo}:production yet; rollback target is the running ${svc} image ${id:7:12}"
  fi
  if [ -n "$id" ]; then
    ROLLBACK_ID["$repo"]="$id"
  else
    echo "deploy: WARNING -- nothing is running for ${repo} and it has no :production tag," >&2
    echo "deploy:            so this deploy has NO automatic rollback for it." >&2
  fi
done

# ---------------------------------------------------------------------------
# Build. The images are the deploy; this is the step that did not exist
# before this change.
# ---------------------------------------------------------------------------
if [ "$DO_BUILD" = yes ]; then
  BUILD_ARGS=()
  for svc in "${SERVICES[@]}"; do
    case "$svc" in
      ncview)       BUILD_ARGS+=(ncview) ;;
      ncapp|worker) BUILD_ARGS+=(ncapp) ;;
    esac
  done
  # Deduplicate: ncapp and worker are one image.
  mapfile -t BUILD_ARGS < <(printf '%s\n' "${BUILD_ARGS[@]}" | sort -u)
  echo "deploy: building ${BUILD_ARGS[*]} at ${TARGET:0:8}"
  docker/build.sh --revision "$TARGET" "${BUILD_ARGS[@]}"
else
  echo "deploy: --no-build; deploying the images already tagged"
fi

# Move the tags: previous first, so a failure between the two leaves a
# rollback target rather than none.
for repo in $(repos_for_services); do
  if [ -n "${ROLLBACK_ID[$repo]:-}" ]; then
    docker tag "${ROLLBACK_ID[$repo]}" "${repo}:production-previous"
  fi
  if [ "$DO_BUILD" = yes ]; then
    have_image "${repo}:${TARGET}" || fail "build did not produce ${repo}:${TARGET}"
    echo "deploy: ${repo}:production <- :${TARGET:0:8}"
    docker tag "${repo}:${TARGET}" "${repo}:production"
  fi
done

# ---------------------------------------------------------------------------
# Traefik only needs recreating when its OWN configuration changes: the
# middlewares and the dashboard router are labels on that container, while the
# routers on ncapp and ncview are picked up live by the Docker provider.
#
# Getting this wrong once already shipped a broken deploy -- a router survived
# referencing a middleware that no longer existed, so it sat in error state
# and the CORS headers silently vanished. So anything unclear recreates
# traefik: an unnecessary couple of seconds beats a control that is quietly
# off.
#
# TWO COMPARISONS, because either one alone has a blind spot.
#
#  1. The commit diff, which is all this script used to do: the
#     traefik block at PREVIOUS against the block in the tree. It sees any
#     change to the block, including fields 2. does not read.
#
#  2. The RUNNING container against what compose would now apply. The commit
#     diff is blind whenever the running container predates PREVIOUS -- then
#     `before == after`, this printed "unchanged; leaving it running", and the
#     live container was missing labels that landed commits ago. Shown on
#     2026-12-04: PREVIOUS already contained the dashboard-allowlist commit
#     while the running traefik carried ZERO dashboard-nets labels, so audit
#     F15 would have read as deployed while the dashboard sat behind an inert
#     allowlist. Caught by a human inspecting the container, which is not a
#     control.
#
# Either one saying "changed" recreates. Both must say "unchanged" to leave it
# up -- so the no-op case still works, which matters: on an earlier PR the
# commit diff was right and traefik rightly stayed running.
# ---------------------------------------------------------------------------
traefik_block() {  # $1 = git ref, or empty for the working tree
  { if [ -n "$1" ]; then git show "$1:docker-compose.prod.yml"; else cat docker-compose.prod.yml; fi; } 2>/dev/null \
    | awk '/^  traefik:/ {inblock=1; print; next} inblock && /^  [A-Za-z0-9_-]+:/ {inblock=0} inblock {print}'
}

# The effective traefik configuration, from whichever side. Compared as
# canonical JSON rather than as text, so that key order and compose's own
# bookkeeping labels cannot produce a false difference. Only `traefik.*`
# labels are read: the image's own OCI labels appear on the container and not
# in the compose file, and comparing those would recreate on every deploy.
traefik_rendered() {
  $COMPOSE config --format json 2>/dev/null | python3 -c '
import json, sys
svc = json.load(sys.stdin)["services"]["traefik"]
labels = svc.get("labels") or {}
if isinstance(labels, list):
    labels = dict(l.split("=", 1) for l in labels)
log = svc.get("logging") or {}
print(json.dumps({
    "image": svc.get("image"),
    "command": svc.get("command") or [],
    "labels": {k: v for k, v in labels.items() if k.startswith("traefik.")},
    "log_driver": log.get("driver"),
    "log_options": log.get("options") or {},
}, sort_keys=True))'
}

traefik_running() {
  local cid
  cid="$($COMPOSE ps -q traefik 2>/dev/null | head -1)"
  [ -n "$cid" ] || return 0
  docker inspect "$cid" --format '{{json .}}' | python3 -c '
import json, sys
c = json.load(sys.stdin)
labels = c["Config"].get("Labels") or {}
log = c["HostConfig"].get("LogConfig") or {}
print(json.dumps({
    "image": c["Config"].get("Image"),
    "command": list(c.get("Args") or []),
    "labels": {k: v for k, v in labels.items() if k.startswith("traefik.")},
    "log_driver": log.get("Type"),
    "log_options": log.get("Config") or {},
}, sort_keys=True))'
}

if [ "$EXPLICIT_SERVICES" = yes ]; then
  : # the caller named the services; do not second-guess them
else
  recreate_traefik=no
  before="$(traefik_block "$PREVIOUS")"
  after="$(traefik_block "")"
  if [ -z "$before" ] || [ -z "$after" ]; then
    echo "deploy: cannot compare the traefik config in git; recreating it to be safe"
    recreate_traefik=yes
  elif [ "$before" != "$after" ]; then
    echo "deploy: traefik config changed in this commit range; recreating it too"
    recreate_traefik=yes
  fi
  if [ "$recreate_traefik" = no ]; then
    rendered="$(traefik_rendered || true)"
    running="$(traefik_running || true)"
    if [ -z "$rendered" ] || [ -z "$running" ]; then
      echo "deploy: cannot read the traefik container or the rendered config; recreating it to be safe"
      recreate_traefik=yes
    elif [ "$rendered" != "$running" ]; then
      echo "deploy: the running traefik does not match the compose file; recreating it"
      recreate_traefik=yes
    else
      echo "deploy: traefik config unchanged and the container matches it; leaving it running"
    fi
  fi
  [ "$recreate_traefik" = yes ] && SERVICES+=(traefik)
fi

echo "deploy: stopping ${SERVICES[*]}"
$COMPOSE stop "${SERVICES[@]}"
echo "deploy: starting"
$COMPOSE up -d --force-recreate "${SERVICES[@]}"

# Give the Panel apps time to bind before judging them.
sleep 12

echo "deploy: checking"
OK=true
smoke_checks || OK=false

# And that what is running is what was just built. NEVER skipped: a check you
# can skip is a check you will skip. On 2026-12-04 this was gated on $DO_BUILD,
# the gate did not open, and the script printed success while the containers sat
# on compose-built images labelled revision=unknown with :production-previous
# never set. With --no-build the expectation softens -- pass '' and each image
# is held to its own label -- but the check still runs.
want_rev="$TARGET"
[ "$DO_BUILD" = yes ] || want_rev=""
verified=0
expected=0
for svc in "${SERVICES[@]}"; do
  [ -n "$(repo_for "$svc")" ] || continue
  expected=$((expected + 1))
  if check_revision "$svc" "$want_rev"; then
    verified=$((verified + 1))
  else
    OK=false
  fi
done
# Belt and braces for the failure mode actually seen, which was not a check
# answering wrongly but a check that never ran at all.
if [ "$verified" -ne "$expected" ]; then
  echo "deploy: verified $verified of $expected services -- not calling this ok" >&2
  OK=false
fi

if [ "$OK" = true ]; then
  echo "deploy: ok at ${TARGET:0:8}"
  exit 0
fi

# ---------------------------------------------------------------------------
# Rollback. BOTH halves, in this order: the tree first so the compose file and
# the Dockerfiles are the previous ones, then the images, then the recreate.
# Restoring only the commit would leave the broken image running, which is the
# failure mode this had to fix before the bind mounts could go.
# ---------------------------------------------------------------------------
echo "deploy: checks FAILED, rolling back to ${PREVIOUS:0:8}" >&2
git reset --hard --quiet "$PREVIOUS"
for repo in $(repos_for_services); do
  if [ -n "${ROLLBACK_ID[$repo]:-}" ]; then
    echo "deploy: ${repo}:production <- ${ROLLBACK_ID[$repo]:7:12}" >&2
    docker tag "${ROLLBACK_ID[$repo]}" "${repo}:production"
  else
    echo "deploy: no rollback image for ${repo}; it keeps the image just deployed" >&2
  fi
done
$COMPOSE up -d --force-recreate "${SERVICES[@]}"
sleep 12
echo "deploy: checking after rollback" >&2
if smoke_checks; then
  echo "deploy: rolled back to ${PREVIOUS:0:8} and serving" >&2
else
  echo "deploy: ROLLBACK DID NOT RESTORE SERVICE." >&2
  echo "deploy: stop here and tell the owner (audit R9: one revert attempt, then stop)." >&2
fi
exit 1
