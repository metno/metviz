# syntax=docker/dockerfile:1

# ncapp and worker: the FastAPI METAPI and the Celery export worker, which run
# the same image with different commands. An environment only -- `ncapp/app`
# and `metviz/common` still arrive as compose bind mounts; baking them in is
# seq-I6's work (PLANNING/TODO_gitlab_container_build.md gl WP-2, D-003).
#
# THIS FILE USED TO BE `FROM epinux/ncprocess`, four lines long: an untagged
# image in a personal account, not in this repo, no longer on the box, and
# with its own unknown requirements.txt. ncapp and worker could not be rebuilt
# anywhere. D-004 ends that; the requirements beside this file are the
# dependency closure of a `pip freeze` taken inside the running container on
# 2026-12-04, before anything changed, and they are the only record of what
# `ncprocess` provided.
#
# WHAT THAT BASE CARRIED, and what happens to each (its layers are still
# readable in `docker image history metviz-ncapp`):
#   a venv at /home/user/venv     -- gone. It was owned by a user the
#                                    containers do not run as (`user: "0:0"`),
#                                    which was incoherent and unintentional.
#                                    Packages now install into the image's own
#                                    site-packages. Dropping in-container root
#                                    is audit F14, seq-I3-supply-chain's.
#   ENV PYTHONPATH=/app           -- deliberately NOT reinstated. Both compose
#                                    files already set PYTHONPATH to
#                                    `/app:/opt/metviz` for ncapp and worker,
#                                    so the inherited value was overridden and
#                                    never in effect. A second source of truth
#                                    for an import path is the kind of
#                                    inherited noise this file is shedding.
#   EXPOSE 80                     -- replaced by the port the app actually
#                                    listens on. It is why `docker ps` reported
#                                    80/tcp for a service bound to 8000.
#                                    Documentation only: nothing publishes a
#                                    port, and Traefik is told the port
#                                    explicitly by
#                                    `traefik.http.services.api.loadbalancer.server.port=8000`.
#   CMD ["/start.sh"]             -- gone, and nothing replaces it. Both
#                                    compose files give each service its own
#                                    `command:`, and the two differ (uvicorn
#                                    vs. celery), so any CMD here would be a
#                                    third spelling that nothing runs.
#
# Pinned by digest, not by tag. python:3.13-slim rather than the 3.12.3 that
# `ncprocess` ran: epifanio's call, 2026-12-04. Two of the 59 pins move as a
# consequence and the requirements file names both -- numpy 2.0.2 has no cp313
# wheel, and numba had no 3.13 support before 0.61.0. Everything else is
# production's version exactly, and the export is byte-identical to what
# production writes today.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

WORKDIR /app

COPY requirements.txt requirements.txt

# Installing and then PROVING the result, because a pinned file that pip
# quietly adds to is not a pinned environment. The assertion compares the
# installed distributions against requirements.txt exactly: an unpinned
# transitive dependency, a version pip had to move, or a name the closure
# missed all fail the build here rather than later, in a rebuild that behaves
# differently from the one before it. `pip check` catches an inconsistent set
# that happens to match the file.
RUN <<'SH'
set -eu
pip install --no-cache-dir -r requirements.txt
pip check
python - <<'PY'
import re, sys
from importlib.metadata import distributions
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
# pip and wheel ship with the base image and are deliberately not pinned here.
ignore = {"pip", "wheel"}
want = {}
for line in open("requirements.txt"):
    line = line.split("#")[0].strip()
    if line:
        name, version = line.split("==")
        want[norm(name)] = version
have = {norm(d.metadata["Name"]): d.version
        for d in distributions() if d.metadata["Name"]}
have = {k: v for k, v in have.items() if k not in ignore}
extra = {k: have[k] for k in have.keys() - want.keys()}
missing = sorted(want.keys() - have.keys())
moved = {k: (want[k], have[k]) for k in want.keys() & have.keys() if want[k] != have[k]}
if extra or missing or moved:
    print("requirements.txt does not describe the installed environment:", file=sys.stderr)
    print("  unpinned extras:   ", extra, file=sys.stderr)
    print("  pinned but absent: ", missing, file=sys.stderr)
    print("  version moved:     ", moved, file=sys.stderr)
    sys.exit(1)
print(f"environment pinned exactly: {len(want)} packages")
PY
SH

# The port uvicorn is told to bind in both compose files. See EXPOSE above.
EXPOSE 8000
