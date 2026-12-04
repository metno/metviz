# syntax=docker/dockerfile:1

# metviz/ncapp: the FastAPI METAPI and the Celery export worker -- one image,
# run with two different commands -- with their code and the shared `common`
# package IN THE IMAGE. D-003.
#
# Until this change the image was an environment only: `./ncapp/app:/app` and
# `./metviz/common:/opt/metviz/common` arrived as compose bind mounts from the
# checkout on metviz-host, which *is* production. docker/Dockerfile says what
# that cost and why it ended.
#
# THE CONTEXT IS THE REPO ROOT (it has to be: `common` lives outside ncapp/),
# so the root .dockerignore is what keeps .env, .venv and .git out of the
# build. ncapp/.dockerignore still applies to the BASE build, whose context is
# ./ncapp -- and the celerybeat glob in it is load-bearing here: the worker
# writes its beat schedule into the app directory, so without it a stale
# schedule would be baked in as if it were code.
#
# The pip environment is metviz/base-api, built from ./Dockerfile.base and
# passed in below; that file says why the split is two images and not two
# stages, and why there are two bases rather than one.

ARG BASE_IMAGE=metviz/base-api:local
FROM ${BASE_IMAGE}

# Re-declared after FROM: an ARG before FROM is not in scope afterwards.
ARG BASE_IMAGE=metviz/base-api:local
ARG BASE_REQUIREMENTS_HASH=
ARG GIT_REVISION=unknown

# This source must not end up on the wrong environment. See
# docker/Dockerfile for the full reasoning; it matters most for the export
# path, where the installed set decides the BYTES: four of the packages in
# requirements.txt change xarray's arithmetic by their presence alone.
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

# The API and the worker. Both compose files set WORKDIR/working_dir to /app
# and PYTHONPATH to /app:/opt/metviz, and the commands are `uvicorn main:app`
# and `celery -A worker.celery`, so both modules must sit at the top of /app.
COPY ncapp/app /app

# The same shared contract ncview carries, at the same import root. See
# docker/Dockerfile: two copies at one commit is not drift.
COPY metviz/common /opt/metviz/common

# Brand assets. ncapp genuinely reads this directory -- main.py does
# `_ICONS = _load_icons()` at module level, so favicon.ico and
# apple-touch-icon.png are read AT IMPORT, and branding.py's logos are read on
# first use through an lru_cache. Both are inlined into the pages shown when
# something else is broken, which is why they do not depend on a disk read at
# request time.
#
# The whole directory and not the handful of files in use today: a brand is a
# JSON file naming its own logo, so cherry-picking would turn adding a brand
# into a silently missing image. The worker shares this image and needs none
# of it; it costs ~6 MB.
COPY metviz/assets /assets

# A mis-COPY must fail the build, not the deploy.
RUN <<'SH'
set -eu
for mod in /app/main.py /app/worker.py /app/download_api.py /app/branding.py; do
  [ -f "$mod" ] || { echo "missing $mod in the image" >&2; exit 1; }
done
[ -f /opt/metviz/common/dataprep.py ] || { echo "missing common/dataprep.py" >&2; exit 1; }
[ -f /assets/favicon.ico ] || { echo "missing /assets/favicon.ico" >&2; exit 1; }
# The beat schedule is a runtime artefact. If one is in the image, the
# .dockerignore that excludes it has stopped working.
! ls /app/celerybeat-schedule* >/dev/null 2>&1 \
  || { echo "a celerybeat schedule was baked into the image" >&2; exit 1; }
echo "image carries the api, the worker, common and the assets"
SH

# The port uvicorn is told to bind in both compose files. It replaces the
# EXPOSE 80 inherited from the vanished `epinux/ncprocess`, which is why
# `docker ps` used to report 80/tcp for a service listening on 8000.
# Documentation only: nothing publishes a port in production, and Traefik is
# told the port explicitly by
# `traefik.http.services.api.loadbalancer.server.port=8000`.
EXPOSE 8000

# So that a running container can say which commit it is .
# docker/deploy.sh reads this back after a recreate.
LABEL org.opencontainers.image.title="metviz ncapp" \
      org.opencontainers.image.description="MetViz METAPI and Celery export worker" \
      org.opencontainers.image.source="https://github.com/metno/metviz" \
      org.opencontainers.image.revision="${GIT_REVISION}" \
      no.met.metviz.base-image="${BASE_IMAGE}"
ENV METVIZ_GIT_REVISION=${GIT_REVISION}

# No CMD and no ENTRYPOINT on purpose: ncapp runs uvicorn and the worker runs
# celery, both given by `command:` in each compose file, and a third spelling
# here is one nothing would run. See ./Dockerfile.base on the CMD this image's
# ancestor carried.
