#!/usr/bin/env bash
# Deploy the production stack from this checkout.
#
# THE DIGEST IN THE COMPOSE FILE IS THE DEPLOY (D-003, D-004). This box no
# longer builds anything. docker-compose.prod.yml pins each service to an
# immutable registry digest, the images are built by the pipeline that watches
# this repository, and this script's whole job is to make the running
# containers agree with those digests and then prove that they do.
#
# WHAT CHANGED, AND WHY IT MADE THE SCRIPT SMALLER. When the code was baked
# into locally built images, the deploy target was a moving tag
# (`metviz/<app>:production`), so `git reset --hard` was not a rollback: it
# restored the Dockerfiles and left the broken container up, and the script had
# to re-point tags by hand to undo a bad deploy. Pinning a DIGEST in git puts
# the artifact's identity back into the tree, so the two halves become one
# again -- restore the commit and you have restored the image, because the
# commit names it. That is why the failure path below is a `git reset` and a
# recreate, with no tag surgery.
#
# WHAT THIS BOX MAY NOT DO. Its registry credential is read-only: asked for
# `pull,push` the registry hands back `pull` alone. So nothing here pushes,
# and the `production` / `production-previous` names are kept as LOCAL tags
# only. They are not deploy targets and never were -- they are the names under
# which the running and the previous generation stay on disk, so that a
# rollback needs neither a network nor a credential. Keeping them is also the
# standing rule against pruning: those two images are the way back.
#
# THE ONE THING A DIGEST CANNOT SAY is which commit built it, so the image
# carries that as org.opencontainers.image.revision and this script reads it
# back off the running container. It cannot be HEAD -- a commit cannot contain
# the digest of an image built from itself -- so the assertion is the honest
# one: the revision the running image claims must be an ANCESTOR of HEAD. That
# catches a digest from an unrelated branch, a hand-edited pin and an image
# built from work that never landed, while admitting the normal case where the
# pin lags its own commit by one.
#
# Usage:
#   docker/deploy.sh                 # fetch, pull the pinned digests, recreate, check
#   docker/deploy.sh --no-pull       # recreate from the images already on disk
#   docker/deploy.sh --rollback      # back to the previously pinned digests
#   docker/deploy.sh ncapp worker    # only these services
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"
PROD_FILE=docker-compose.prod.yml
HOST="${PUBLIC_HOST:-metviz.met.no}"
BASE="https://${HOST}"

DO_PULL=yes
MODE=deploy
SERVICES=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-pull)  DO_PULL=no ;;
    --rollback) MODE=rollback ;;
    -h|--help)  sed -n '2,41p' "$0"; exit 0 ;;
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

# The local names under which each service's generations are kept. ncapp and
# worker share one image -- the same artifact with a different command -- so
# they roll back together, which is also correct: they share the `common`
# package that keeps a download identical to what was plotted.
repo_for() {
  case "$1" in
    ncview)        echo metviz/ncview ;;
    ncapp|worker)  echo metviz/ncapp ;;
    *)             echo "" ;;
  esac
}

# The distinct local names behind the services being deployed.
repos_for_services() {
  local svc repo
  for svc in "${SERVICES[@]}"; do
    repo="$(repo_for "$svc")"
    [ -n "$repo" ] && echo "$repo"
  done | sort -u
}

have_image() { docker image inspect "$1" >/dev/null 2>&1; }

# What the compose file pins this service to, read through compose rather than
# grepped, so that it is the value compose will actually resolve.
pinned_ref() {
  $COMPOSE config --format json 2>/dev/null \
    | python3 -c 'import json,sys; print((json.load(sys.stdin)["services"].get(sys.argv[1]) or {}).get("image") or "")' "$1"
}

# Every digest-pinned reference in one version of the compose file, as a set.
# Read as TEXT on purpose: this is asked of OTHER COMMITS, where there is no
# checkout for compose to read, and the question is only "did the pins move".
pinned_set() { # $1 = git ref, or empty for the working tree
  { if [ -n "$1" ]; then git show "$1:${PROD_FILE}"; else cat "$PROD_FILE"; fi; } 2>/dev/null \
    | sed -n 's/^[[:space:]]*image:[[:space:]]*\(.*@sha256:[0-9a-f]\{64\}\)[[:space:]]*$/\1/p' \
    | sort -u
}

# The image a running container is actually using. This, and not the compose
# file or a git ref, is the truth about what is deployed.
running_image_id() {
  local cid
  cid="$($COMPOSE ps -q "$1" 2>/dev/null | head -1)"
  [ -n "$cid" ] || return 0
  docker inspect "$cid" --format '{{.Image}}' 2>/dev/null || true
}

# A service that runs this local name, for reading the running image off it.
service_for_repo() {
  local svc
  for svc in "${SERVICES[@]}"; do
    [ "$(repo_for "$svc")" = "$1" ] && { echo "$svc"; return; }
  done
}

# Bring the pinned image here, or say why not. The gate is not "the pull
# succeeded" but "the image is present": --no-pull exists precisely for the
# case the registry is unreachable while the generation is already on disk,
# which is the state an incident finds this box in.
ensure_image() { # $1 = reference
  if have_image "$1"; then
    echo "deploy: have $1"
    return 0
  fi
  [ "$DO_PULL" = yes ] || fail "$1 is not on this box and --no-pull was given"
  echo "deploy: pulling $1"
  docker pull --quiet "$1" >/dev/null \
    || fail "could not pull $1 -- check the registry login (docker login registry.met.no) and that the digest exists"
  have_image "$1" || fail "pull reported success but $1 is not here"
}

check() { # name url expected
  local code
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 30 "$2" 2>/dev/null || echo 000)
  printf '  %-34s %s (want %s)\n' "$1" "$code" "$3"
  [ "$code" = "$3" ]
}

# The five checks, unchanged. `curl` cannot evaluate a CSP or open a
# WebSocket, so the last two deploy checks -- a real export and a browser load
# with the console open -- are still a human's and are not optional. Only ONE
# of these five notices a broken ncview: /TSP?url= is ncapp's embed endpoint
# and never touches it.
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

# What `epinux/ncmet:latest` could never answer, now asked of a pulled image.
# THREE questions, because no two of them imply each other:
#
#   1. Is the container on the image the compose file pins? A recreate can
#      leave a container alone, and an image can be present under an old id.
#   2. Is that image the one the registry serves under this digest? The id is
#      a local fact; the repo digest is what ties it to the artifact the
#      pipeline pushed, and it is the value written in the compose file.
#   3. Does the commit the image claims exist in this history, as an ancestor
#      of HEAD? That is what makes a hand-edited pin, or a digest from a
#      branch that never landed, fail rather than serve.
check_revision() { # $1 = service
  local svc="$1" cid ref want got digest pinned running ok=true
  ref="$(pinned_ref "$svc")"
  [ -n "$ref" ] || { printf '  %-34s %s\n' "revision $svc" "no image in the compose file"; return 1; }
  pinned="${ref##*@}"

  cid="$($COMPOSE ps -q "$svc" 2>/dev/null | head -1)"
  if [ -z "$cid" ]; then
    printf '  %-34s %s\n' "revision $svc" "no container"
    return 1
  fi

  # 1. the container against the pinned image.
  want="$(docker image inspect "$ref" --format '{{.Id}}' 2>/dev/null || true)"
  running="$(docker inspect "$cid" --format '{{.Image}}' 2>/dev/null || true)"
  printf '  %-30s %-14s (pin  %s)\n' "image $svc" \
    "$(short "${running#sha256:}")" "$(short "${want#sha256:}")"
  [ -n "$running" ] && [ "$running" = "$want" ] || ok=false

  # 2. that image against the digest the compose file names.
  digest="$(docker inspect "$running" --format '{{join .RepoDigests "\n"}}' 2>/dev/null | grep -c -- "$pinned" || true)"
  printf '  %-30s %-14s (want %s)\n' "digest $svc" \
    "$([ "${digest:-0}" -gt 0 ] && echo matches || echo MISSING)" "$(short "${pinned#sha256:}")"
  [ "${digest:-0}" -gt 0 ] || ok=false

  # 3. the commit the image says it was built from.
  got="$(docker inspect "$cid" \
         --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' 2>/dev/null || true)"
  printf '  %-30s %-14s (ancestor of HEAD)\n' "built from $svc" "$(short "$got")"
  { [ -n "$got" ] && git merge-base --is-ancestor "$got" HEAD 2>/dev/null; } || ok=false

  [ "$ok" = true ]
}

# ---------------------------------------------------------------------------
# The guards. Unchanged: a deploy comes from a clean main, or not at all.
# ---------------------------------------------------------------------------
[ -z "$(git status --porcelain --untracked-files=no)" ] \
  || fail "working tree has uncommitted changes; commit or stash first"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[ "$BRANCH" = "main" ] || fail "on '$BRANCH'; production deploys from main only"

PREVIOUS="$(git rev-parse HEAD)"

# ---------------------------------------------------------------------------
# Rollback mode: no fetch. Go back to the digests the compose file pinned
# BEFORE the current ones, which is the previous deployed generation by
# construction -- the pins are in git, so the history of this file is the
# history of the deploys. The images are on disk (they are never pruned), so
# this needs no registry and no credential.
#
# It is still a one-shot lever and still says so: if no earlier commit pins a
# different set, there is nothing to go back to and the script refuses rather
# than recreating onto the same images and reporting a rollback it did not
# perform. That was the failure seen on 2026-12-04, when both anchor tags
# ended up on one image and a second rollback passed every check having
# changed nothing.
#
# AND IT ONLY GOES BACK TO A COMMIT THAT PINS DIGESTS. Before the registry,
# this file named a moving local tag, and the image behind that tag was built
# from a MERGE commit -- which is not an ancestor of the commit that pinned
# the tag. So resetting onto that era would strand the verification below on
# a question it cannot answer, and report a failed rollback over a stack that
# is in fact serving. Going back across that boundary is a deliberate,
# documented revert by hand, not a lever on this script; the message says so.
# ---------------------------------------------------------------------------
if [ "$MODE" = rollback ]; then
  CURRENT_PINS="$(pinned_set "")"
  TARGET=""
  while read -r sha; do
    [ -n "$sha" ] || continue
    candidate="$(pinned_set "$sha")"
    [ -n "$candidate" ] || continue   # pre-registry: not a rollback target
    if [ "$candidate" != "$CURRENT_PINS" ]; then TARGET="$sha"; break; fi
  done < <(git log --format=%H -- "$PROD_FILE")
  if [ -z "$TARGET" ]; then
    echo "deploy: no earlier commit pins a different set of digests, so this rollback" >&2
    echo "deploy: would change nothing. There is only one registry generation in this" >&2
    echo "deploy: history. To go back further than the registry, revert by hand:" >&2
    echo "deploy:   git -C \"\$PWD\" reset --hard <commit before the digests>" >&2
    echo "deploy:   docker compose -f ${PROD_FILE} up -d --force-recreate" >&2
    echo "deploy: the locally built generation is still on this box under" >&2
    echo "deploy:   metviz/ncview:production and metviz/ncapp:production" >&2
    exit 1
  fi
  echo "deploy: rolling back ${PREVIOUS:0:8} -> ${TARGET:0:8} (the previous pinned images)"
  pinned_set "$TARGET" | sed 's/^/deploy:   /'
  git reset --hard --quiet "$TARGET"
else
  echo "deploy: at ${PREVIOUS:0:8}, fetching"
  git fetch --quiet origin
  git merge --ff-only origin/main
  TARGET="$(git rev-parse HEAD)"
  if [ "$PREVIOUS" = "$TARGET" ]; then
    echo "deploy: already at ${TARGET:0:8}; pulling and recreating anyway"
  else
    echo "deploy: ${PREVIOUS:0:8} -> ${TARGET:0:8}"
  fi
fi

# ---------------------------------------------------------------------------
# What is running right now, before anything moves. This is the rollback
# image, and it is read off the CONTAINERS rather than inferred from a tag or
# a commit.
# ---------------------------------------------------------------------------
declare -A ROLLBACK_ID=()
for repo in $(repos_for_services); do
  svc="$(service_for_repo "$repo")"
  id=""
  [ -n "$svc" ] && id="$(running_image_id "$svc")"
  if [ -z "$id" ] && have_image "${repo}:production"; then
    id="$(docker image inspect "${repo}:production" --format '{{.Id}}')"
  fi
  if [ -n "$id" ]; then
    ROLLBACK_ID["$repo"]="$id"
  else
    echo "deploy: WARNING -- nothing is running for ${repo} and it has no :production tag," >&2
    echo "deploy:            so the previous generation is not being kept under a name." >&2
  fi
done

# ---------------------------------------------------------------------------
# Pull. This is the step that used to be a build; it is also the only step
# that touches the network, and the only one a registry outage can stop.
# ---------------------------------------------------------------------------
declare -A PINNED_REF=()
for svc in "${SERVICES[@]}"; do
  [ -n "$(repo_for "$svc")" ] || continue
  ref="$(pinned_ref "$svc")"
  [ -n "$ref" ] || fail "the compose file pins no image for ${svc}"
  case "$ref" in
    *@sha256:*) : ;;
    *) fail "${svc} is pinned to '${ref}', which is not a digest; production deploys a digest" ;;
  esac
  PINNED_REF["$svc"]="$ref"
done
for ref in $(printf '%s\n' "${PINNED_REF[@]}" | sort -u); do
  ensure_image "$ref"
done

# Keep the two generations under local names, previous first so that a failure
# between the two leaves the way back named rather than nothing. These are
# retention and rollback anchors on THIS BOX; nothing is pushed, because the
# registry credential here cannot push.
for repo in $(repos_for_services); do
  if [ -n "${ROLLBACK_ID[$repo]:-}" ]; then
    docker tag "${ROLLBACK_ID[$repo]}" "${repo}:production-previous"
  fi
done
# One line per IMAGE, not per service: ncapp and worker share an artifact, and
# tagging it twice printed the same move twice and read like a bug.
for repo in $(repos_for_services); do
  for svc in "${!PINNED_REF[@]}"; do
    if [ "$(repo_for "$svc")" = "$repo" ]; then
      echo "deploy: ${repo}:production <- ${PINNED_REF[$svc]##*@}"
      docker tag "${PINNED_REF[$svc]}" "${repo}:production"
      break
    fi
  done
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
#  1. The commit diff, which is all this script used to do: the traefik block
#     at the commit we came from against the block in the tree. It sees any
#     change to the block, including fields 2. does not read.
#
#  2. The RUNNING container against what compose would now apply. The commit
#     diff is blind whenever the running container predates that commit --
#     then `before == after`, this printed "unchanged; leaving it running",
#     and the live container was missing labels that landed commits ago. Shown
#     on 2026-12-04: the running traefik carried ZERO dashboard-allowlist
#     labels while the commit diff said nothing had changed, so the control
#     read as deployed while sitting behind an inert allowlist. Caught by a
#     human inspecting the container, which is not a control.
#
# Either one saying "changed" recreates. Both must say "unchanged" to leave it
# up -- so the no-op case still works, which matters.
# ---------------------------------------------------------------------------
traefik_block() {  # $1 = git ref, or empty for the working tree
  { if [ -n "$1" ]; then git show "$1:${PROD_FILE}"; else cat "$PROD_FILE"; fi; } 2>/dev/null \
    | awk '/^  traefik:/ {inblock=1; print; next} inblock && /^  [A-Za-z0-9_-]+:/ {inblock=0} inblock {print}'
}

# The effective traefik configuration, from whichever side. Compared as
# canonical JSON rather than as text, so that key order and compose's own
# bookkeeping labels cannot produce a false difference. Only `traefik.*`
# labels are read: the image's own OCI labels appear on the container and not
# in the compose file, and comparing those would recreate on every deploy.
#
# `$$` IS UNESCAPED HERE, and without that the comparison is worthless.
# `compose config` prints a value as it is written in the file, escaping and
# all, while the container carries the value compose actually applied -- and
# compose turns `$$` into a literal `$`. The dashboard's basicauth label holds
# a bcrypt hash, which is nothing but `$` separators, so the two sides differed
# for ever on that one label: `$$2y$$05$$...` against `$2y$05$...`. The
# comparison therefore said "the running traefik does not match" on every
# single deploy, which is the loud failure mode of a control that has quietly
# stopped answering -- it cannot report a difference that matters when it
# always reports one. Found on 2026-12-04 by reading the output of a deploy
# that had no reason to recreate traefik and did.
traefik_rendered() {
  $COMPOSE config --format json 2>/dev/null | python3 -c '
import json, sys

def unescape(value):
    """`$$` as compose applies it: a literal `$`. Applied to every string,
    not only to labels, because any value in the file may be escaped."""
    if isinstance(value, str):
        return value.replace("$$", "$")
    if isinstance(value, list):
        return [unescape(v) for v in value]
    if isinstance(value, dict):
        return {k: unescape(v) for k, v in value.items()}
    return value

svc = json.load(sys.stdin)["services"]["traefik"]
labels = svc.get("labels") or {}
if isinstance(labels, list):
    labels = dict(l.split("=", 1) for l in labels)
log = svc.get("logging") or {}
print(json.dumps(unescape({
    "image": svc.get("image"),
    "command": svc.get("command") or [],
    "labels": {k: v for k, v in labels.items() if k.startswith("traefik.")},
    "log_driver": log.get("driver"),
    "log_options": log.get("options") or {},
}), sort_keys=True))'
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

# And that what is running is what the compose file pins. NEVER skipped: a
# check you can skip is a check you will skip. On 2026-12-04 the equivalent
# check was gated on a build flag, the gate did not open, and the script
# printed success while the containers sat on images nobody had verified. It
# also counts what it checked, because the way it failed in practice was not a
# wrong answer -- it was never running at all.
verified=0
expected=0
for svc in "${SERVICES[@]}"; do
  [ -n "$(repo_for "$svc")" ] || continue
  expected=$((expected + 1))
  if check_revision "$svc"; then
    verified=$((verified + 1))
  else
    OK=false
  fi
done
if [ "$verified" -ne "$expected" ]; then
  echo "deploy: verified $verified of $expected services -- not calling this ok" >&2
  OK=false
fi

if [ "$OK" = true ]; then
  if [ "$MODE" = rollback ]; then
    echo "deploy: rolled back to ${TARGET:0:8} and serving"
    echo "deploy: THE CHECKOUT IS NOW BEHIND origin/main. Until the digest change is"
    echo "deploy: reverted on the default branch, the next plain deploy will fast-forward"
    echo "deploy: and roll straight back onto the images you just left."
  else
    echo "deploy: ok at ${TARGET:0:8}"
  fi
  exit 0
fi

# ---------------------------------------------------------------------------
# It failed. In rollback mode that is the end of the line: one revert attempt,
# then stop and tell the owner, because the second theory does not belong on
# production.
# ---------------------------------------------------------------------------
if [ "$MODE" = rollback ]; then
  echo "deploy: THE ROLLBACK DID NOT RESTORE SERVICE." >&2
  echo "deploy: stop here and tell the owner -- one revert attempt, then stop." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# Rollback after a failed deploy. ONE move, because the pins are in git: the
# commit we came from names the images that were serving, and they are still
# on disk. This is the half of the old script that pinning a digest deleted --
# there is no tag to put back.
# ---------------------------------------------------------------------------
echo "deploy: checks FAILED, rolling back to ${PREVIOUS:0:8}" >&2
git reset --hard --quiet "$PREVIOUS"
for svc in "${SERVICES[@]}"; do
  [ -n "$(repo_for "$svc")" ] || continue
  ref="$(pinned_ref "$svc")"
  if [ -n "$ref" ] && ! have_image "$ref"; then
    echo "deploy: WARNING -- ${ref} is not on this box; trying to pull it" >&2
    docker pull --quiet "$ref" >/dev/null || echo "deploy: and the pull failed" >&2
  fi
done
$COMPOSE up -d --force-recreate "${SERVICES[@]}"
sleep 12
echo "deploy: checking after rollback" >&2
if smoke_checks; then
  echo "deploy: rolled back to ${PREVIOUS:0:8} and serving" >&2
else
  echo "deploy: ROLLBACK DID NOT RESTORE SERVICE." >&2
  echo "deploy: stop here and tell the owner -- one revert attempt, then stop." >&2
fi
exit 1
