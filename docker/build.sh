#!/usr/bin/env bash
# Build the MetViz images: a pinned base per service, and a thin app image
# FROM it that carries the code (D-003).
#
# This script is the one place that knows how the images are named and which
# base an app is built on. docker/deploy.sh calls it; `docker compose build`
# can build the app images once a base exists, but it cannot compute the base
# tag, so this is the documented path.
#
#   docker/build.sh                      # build what is missing or out of date
#   docker/build.sh --print              # print the tags, build nothing
#   docker/build.sh --force-base         # rebuild the bases even if present
#   docker/build.sh --no-cache           # rebuild everything from scratch
#   docker/build.sh ncview               # one service (ncview | ncapp)
#
# WHY A BASE IS SKIPPED RATHER THAN REBUILT. The base tag is
# `base-<hash of that service's requirements.txt>`, so "the environment has
# not changed" and "the tag already exists" are the same statement. That makes
# §5.1's whole reason for the split -- the multi-GB pip layer is rebuilt only
# when a requirements file changes -- a property of the tag rather than of a
# layer cache, which is what survives `--no-cache` and the cold GitLab runners
# (see below). A CI pipeline does the same against a registry.
set -euo pipefail

cd "$(dirname "$0")/.."

# The image names, as built HERE. The same Dockerfiles are built by the
# pipeline that watches this repository and pushed to
# registry.met.no/met/fou/fd/adc/container-metviz/, which is where production
# pulls from: docker-compose.prod.yml pins a digest under that prefix and
# builds nothing. So these names serve the dev file and a build by hand, and
# docker/deploy.sh keeps `:production` / `:production-previous` among them as
# the names the deployed generations are kept under on the box.
#
# `epinux/ncmet:latest` is deliberately NOT among them: D-004 says a personal
# account stops being a deploy target, and ":latest" is how the old stack
# ended up unable to say what it was running.
NS="metviz"
BASE_VIZ="${NS}/base-viz"
BASE_API="${NS}/base-api"
APP_NCVIEW="${NS}/ncview"
APP_NCAPP="${NS}/ncapp"

PRINT_ONLY=no
FORCE_BASE=no
NO_CACHE=""
REVISION=""
SERVICES=()

while [ $# -gt 0 ]; do
  case "$1" in
    --print)       PRINT_ONLY=yes ;;
    --force-base)  FORCE_BASE=yes ;;
    --no-cache)    NO_CACHE="--no-cache"; FORCE_BASE=yes ;;
    --revision)    shift; REVISION="${1:?--revision needs a value}" ;;
    ncview|ncapp)  SERVICES+=("$1") ;;
    -h|--help)     sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "build: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done
[ ${#SERVICES[@]} -eq 0 ] && SERVICES=(ncview ncapp)

# A hash of the file's CONTENT, so a comment-only edit does change it. That is
# the conservative direction: a needless base rebuild costs minutes, a skipped
# one that should have happened ships the wrong environment.
req_hash() { sha256sum "$1" | cut -c1-12; }

VIZ_HASH="$(req_hash docker/requirements.txt)"
API_HASH="$(req_hash ncapp/requirements.txt)"
BASE_VIZ_TAG="${BASE_VIZ}:base-${VIZ_HASH}"
BASE_API_TAG="${BASE_API}:base-${API_HASH}"

# The commit the image carries. A dirty tree gets `-dirty`, because an image
# built from uncommitted work must never be mistaken for the commit it is
# nearly. deploy.sh refuses a dirty tree outright; this is for builds by hand.
if [ -z "$REVISION" ]; then
  REVISION="$(git rev-parse HEAD)"
  [ -n "$(git status --porcelain --untracked-files=no)" ] && REVISION="${REVISION}-dirty"
fi

if [ "$PRINT_ONLY" = yes ]; then
  cat <<EOF
base-viz   ${BASE_VIZ_TAG}
base-api   ${BASE_API_TAG}
ncview     ${APP_NCVIEW}:${REVISION}
ncapp      ${APP_NCAPP}:${REVISION}
revision   ${REVISION}
EOF
  exit 0
fi

have_image() { docker image inspect "$1" >/dev/null 2>&1; }

build_base() { # $1 = tag  $2 = context  $3 = dockerfile  $4 = hash  $5 = pointer repo
  if [ "$FORCE_BASE" = no ] && have_image "$1"; then
    echo "build: $1 already exists; the environment has not changed"
  else
    echo "build: $1  (this is the slow one)"
    docker build $NO_CACHE \
      --build-arg "REQUIREMENTS_HASH=$4" \
      -f "$3" -t "$1" "$2"
  fi
  # `:local` is the pointer the app Dockerfiles default to, so that a bare
  # `docker build` or `docker compose build` finds the base this script last
  # made. It is never a deploy target and is never pushed.
  docker tag "$1" "$5:local"
}

build_app() { # $1 = repo  $2 = dockerfile  $3 = base tag  $4 = base hash
  echo "build: $1:${REVISION}"
  docker build $NO_CACHE \
    --build-arg "BASE_IMAGE=$3" \
    --build-arg "BASE_REQUIREMENTS_HASH=$4" \
    --build-arg "GIT_REVISION=${REVISION}" \
    -f "$2" -t "$1:${REVISION}" .
}

for svc in "${SERVICES[@]}"; do
  case "$svc" in
    ncview)
      build_base "$BASE_VIZ_TAG" ./docker docker/Dockerfile.base "$VIZ_HASH" "$BASE_VIZ"
      build_app  "$APP_NCVIEW" docker/Dockerfile "$BASE_VIZ_TAG" "$VIZ_HASH"
      ;;
    ncapp)
      build_base "$BASE_API_TAG" ./ncapp ncapp/Dockerfile.base "$API_HASH" "$BASE_API"
      build_app  "$APP_NCAPP" ncapp/Dockerfile "$BASE_API_TAG" "$API_HASH"
      ;;
  esac
done

echo "build: done at ${REVISION}"
