# syntax=docker/dockerfile:1

# ncview: the four directory-served Panel apps (TSP, TRJ, Catalog,
# OGC_client). This image is an environment only -- the apps themselves still
# arrive as compose bind mounts. Baking them in is seq-I6's work
# (PLANNING/TODO_gitlab_container_build.md gl WP-2, D-003); nothing about the
# shape of this image changes here.
#
# Pinned by digest, not by tag: `python:3.13.7` is the version the running
# ncview container reports (3.13.7, GCC 14.2.0), and the digest is that tag's
# content on 2026-12-04. A tag moves when its OS layers are rebuilt; a digest
# does not. Audit F8, D-004.
FROM python:3.13.7@sha256:fe841081ec55481496a4ab25e538833741295d57d2abdec8d38d74d65fb4715b

WORKDIR /app

COPY requirements.txt requirements.txt

# Installing and then PROVING the result, because a pinned file that pip
# quietly adds to is not a pinned environment. The assertion compares the
# installed distributions against requirements.txt exactly: an unpinned
# transitive dependency, a version pip had to move, or a name the closure
# missed all fail the build here rather than three weeks later in a rebuild
# that behaves differently. `pip check` catches an inconsistent set that
# happens to match the file.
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

EXPOSE 7000

COPY entrypoint.sh entrypoint.sh
RUN chmod +x entrypoint.sh

ENTRYPOINT ["./entrypoint.sh"]
