#!/usr/bin/env bash
# Build one app image FROM the exact base tag that this commit's requirements
# file hashes to, and tag it with the commit SHA -- and, on a git tag, with the
# version as well. Never `latest`: plan 5.4, and D-004's reason for it.
set -euo pipefail
cd "$(dirname "$0")/.."
. ci/lib.sh

case "${1:-}" in
  ncview) base_key=base-viz; dockerfile=docker/Dockerfile ;;
  ncapp)  base_key=base-api; dockerfile=ncapp/Dockerfile  ;;
  *) echo "app: expected ncview or ncapp, got '${1:-}'" >&2; exit 2 ;;
esac
key=$1

base_remote=$(remote_of "$(tag_for "$base_key")")
base_hash=$(hash_for "$base_key")
app_remote=$(remote_of "$(tag_for "$key")")

registry_login
if ! have_remote "$base_remote"; then
  echo "app: $base_remote is not in the registry, so this image would be built" >&2
  echo "app: on something other than its pinned base. Run the base job first." >&2
  exit 1
fi

echo "app: building $app_remote on $base_remote"
docker build \
  --build-arg "BASE_IMAGE=$base_remote" \
  --build-arg "BASE_REQUIREMENTS_HASH=$base_hash" \
  --build-arg "GIT_REVISION=$CI_COMMIT_SHA" \
  -f "$dockerfile" -t "$app_remote" .
docker push --quiet "$app_remote"

# A release also gets its version, on the same image. Still no `latest`.
if [ -n "${CI_COMMIT_TAG:-}" ]; then
  versioned="$CI_REGISTRY_IMAGE/$key:$CI_COMMIT_TAG"
  docker tag "$app_remote" "$versioned"
  docker push --quiet "$versioned"
  echo "app: also pushed $versioned"
fi
docker image inspect --format "digest {{index .RepoDigests 0}}" "$app_remote"
