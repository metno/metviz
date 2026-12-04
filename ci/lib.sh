# Shared by the CI jobs. Sourced, never run.
#
# WHAT THIS DELIBERATELY DOES NOT DO: decide the image names or the base tags.
# `docker/build.sh` says of itself that it is "the one place that knows how the
# images are named and which base an app is built on", and a second
# implementation of the base-tag hash in here is exactly how a pipeline build
# and a local build would quietly stop being the same thing. So this asks
# build.sh (`--print`) and rewrites its local names into registry ones. If the
# hash scheme changes, it changes in one file and this follows.
#
# `--revision "$CI_COMMIT_SHA"` matters for a second reason: it is what keeps
# build.sh off `git`, which a depth-20 CI clone cannot always answer.

: "${CI_REGISTRY_IMAGE:?CI_REGISTRY_IMAGE is unset: this is not a GitLab job}"
: "${CI_COMMIT_SHA:?CI_COMMIT_SHA is unset: this is not a GitLab job}"

# "<key> <local tag>" lines, plus a "revision <rev>" line.
_print() { docker/build.sh --print --revision "$CI_COMMIT_SHA"; }

# metviz/base-viz:base-9b6b116bf63b -> <registry>/base-viz:base-9b6b116bf63b
remote_of() { printf '%s/%s\n' "$CI_REGISTRY_IMAGE" "${1#metviz/}"; }

# base-viz | base-api | ncview | ncapp -> the local tag build.sh would use
tag_for() {
  _print | awk -v k="$1" '$1 == k { print $2; found = 1 } END { exit !found }'
}

# base-viz | base-api -> the hash half of its tag, for REQUIREMENTS_HASH
hash_for() { t=$(tag_for "$1"); printf '%s\n' "${t##*:base-}"; }

registry_login() {
  echo "$CI_REGISTRY_PASSWORD" |
    docker login --username "$CI_REGISTRY_USER" --password-stdin "$CI_REGISTRY"
}

# Is this exact tag already in the registry? Every job on these runners starts
# cold and shares no layer cache (H9), so "has this been built" is a question
# about the REGISTRY. build.sh asks the local daemon the same question with
# `docker image inspect`, which is right for a host that keeps its images and
# wrong here; the tag means the same thing in both places, which is what lets
# the two agree.
have_remote() { docker manifest inspect "$1" >/dev/null 2>&1; }
