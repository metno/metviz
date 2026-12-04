# syntax=docker/dockerfile:1

# metviz/ncview: the four directory-served Panel apps (TSP, TRJ, Catalog,
# OGC_client), their shared `common` package, the static assets and the
# entrypoint -- all IN THE IMAGE. D-003.
#
# Until this change the image was an environment only and every one of those
# arrived as a compose bind mount from the checkout on metviz-host, which *is*
# production. So production served the git working tree: a `git pull` was a
# half-applied deploy, a stray `git checkout` was an outage, and a rollback
# was "reset the tree and hope the rebuild matches". Now the image is the
# artifact and a rollback is the previous image.
#
# THE CONTEXT IS THE REPO ROOT, which is why the root .dockerignore matters:
# unignored it would send .venv, .env (every live secret MetViz has) and the
# whole of .git to the daemon, and over the network once this is built on
# a CI runner. that file was written ahead of this change for exactly
# this moment.
#
# The pip environment is NOT here: it is metviz/base-viz, built from
# ./Dockerfile.base and passed in below. That file says why the split is two
# images rather than two stages. Everything in this one is a COPY, so an app
# rebuild costs seconds while the ~3 GB environment is rebuilt only when
# docker/requirements.txt changes.

# The base to build on. docker/build.sh passes the `base-<hash>` tag it just
# built or found; a CI pipeline passes a registry tag of the same shape. The
# default names the pointer build.sh moves to the base it last built, so a
# bare `docker build -f docker/Dockerfile .` works on a machine that has one.
ARG BASE_IMAGE=metviz/base-viz:local
FROM ${BASE_IMAGE}

# Re-declared after FROM: an ARG before FROM is not in scope afterwards.
ARG BASE_IMAGE=metviz/base-viz:local
ARG BASE_REQUIREMENTS_HASH=
ARG GIT_REVISION=unknown

# The app layers must not be able to sit on the wrong environment. The base
# records the hash of the requirements file it installed; build.sh passes the
# hash it expects. A mismatch means this source is being baked onto a base
# built from a different requirements file -- which is precisely the failure
# a registry tag makes easy, and CI builds against a registry.
#
# Empty means "not checked", so a hand `docker build` without the arg still
# works; build.sh always passes it, and a test keeps that true.
RUN <<'SH'
set -eu
if [ -n "${BASE_REQUIREMENTS_HASH}" ]; then
  if [ "${BASE_REQUIREMENTS_HASH}" != "${METVIZ_REQUIREMENTS_HASH:-}" ]; then
    echo "base image mismatch: this app expects requirements hash" >&2
    echo "  ${BASE_REQUIREMENTS_HASH}" >&2
    echo "but ${BASE_IMAGE} was built from" >&2
    echo "  ${METVIZ_REQUIREMENTS_HASH:-<none>}" >&2
    exit 1
  fi
  echo "base image matches requirements hash ${BASE_REQUIREMENTS_HASH}"
fi
SH

# The four Panel apps, at the absolute paths entrypoint.sh hands to
# `panel serve`. The names are the URL path segments, so they are part of the
# public interface and not free to tidy: /TRJ comes from metviz/trj.
COPY metviz/TSP        /TSP
COPY metviz/trj        /TRJ
COPY metviz/catalog    /Catalog
COPY metviz/OGC_client /OGC_client

# The shared contract between the Panel apps and the export worker. It is
# COPYed into BOTH app images, deliberately: common/dataprep.py is the single
# source of truth for how a dataset is opened and cleaned, which is what makes
# a downloaded file reproduce what was plotted. Two copies at one commit is not
# drift -- a bind mount that can differ per container is.
#
# /opt/metviz is the import root: each app's main.py bootstraps sys.path from
# METVIZ_COMMON_ROOT, which defaults to /opt/metviz, and both compose files
# also put it on PYTHONPATH.
COPY metviz/common /opt/metviz/common

# Served by `panel serve --static-dirs assets=/assets`, and the source of
# --index /assets/custom_index.html. Also the vendored RequireJS and
# jupyter-leaflet bundles that keep pages off unpkg.com (audit F18, D-002):
# these are executable JavaScript we serve ourselves, so they belong in the
# artifact and not on a mount somebody can edit under a running container.
COPY metviz/assets /assets

# Absolute, so that an `entrypoint:` override left behind in a compose file
# still resolves. The image declares its own ENTRYPOINT below and neither
# compose file needs to.
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# A mis-COPY must fail the build, not the deploy. These are directory-served
# Panel apps: `panel serve /TSP` with no /TSP/main.py starts and then serves
# nothing, which looks like a working container and a blank page.
RUN <<'SH'
set -eu
for app in /TSP /TRJ /Catalog /OGC_client; do
  [ -f "$app/main.py" ] || { echo "missing $app/main.py in the image" >&2; exit 1; }
done
[ -f /opt/metviz/common/dataprep.py ] || { echo "missing common/dataprep.py" >&2; exit 1; }
[ -f /assets/custom_index.html ] || { echo "missing /assets/custom_index.html" >&2; exit 1; }
echo "image carries the four apps, common and the assets"
SH

EXPOSE 7000

# So that a running container can say which commit it is, which is the one
# thing `epinux/ncmet:latest` could never do . docker/deploy.sh
# reads this back off the running container after a recreate and fails the
# deploy if it is not the commit it just deployed.
LABEL org.opencontainers.image.title="metviz ncview" \
      org.opencontainers.image.description="MetViz Panel apps: TSP, TRJ, Catalog, OGC_client" \
      org.opencontainers.image.source="https://github.com/metno/metviz" \
      org.opencontainers.image.revision="${GIT_REVISION}" \
      no.met.metviz.base-image="${BASE_IMAGE}"
ENV METVIZ_GIT_REVISION=${GIT_REVISION}

ENTRYPOINT ["/entrypoint.sh"]
