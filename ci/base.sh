#!/usr/bin/env bash
# Build and push one base image -- but only when its pinned requirements file
# has changed. Because the tag IS a hash of that file (plan 5.4, H9), "the
# environment changed" and "this tag is not in the registry" are one statement,
# so the multi-GB pip layer is skipped without depending on a layer cache that
# these runners do not have.
set -euo pipefail
cd "$(dirname "$0")/.."
. ci/lib.sh

case "${1:-}" in
  base-viz) context=./docker; dockerfile=docker/Dockerfile.base ;;
  base-api) context=./ncapp;  dockerfile=ncapp/Dockerfile.base  ;;
  *) echo "base: expected base-viz or base-api, got '${1:-}'" >&2; exit 2 ;;
esac
key=$1

remote=$(remote_of "$(tag_for "$key")")
req_hash=$(hash_for "$key")

registry_login
if have_remote "$remote"; then
  echo "base: $remote is already in the registry; the environment has not changed"
  exit 0
fi

echo "base: building $remote (this is the slow one)"
docker build --pull \
  --build-arg "REQUIREMENTS_HASH=$req_hash" \
  -f "$dockerfile" -t "$remote" "$context"
docker push --quiet "$remote"
docker image inspect --format "digest {{index .RepoDigests 0}}" "$remote"
