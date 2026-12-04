# Copyright (C) 2025 MET Norway
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Properties of the production stack that break quietly when they regress.

Two themes, both of them lessons rather than theory.

**Production must not read the working tree at all.** This file used to prove
a narrower thing — that a running app does not *re-read* the tree — because
the stack was bind-mounted straight from a git checkout and that was the best
available. It was earned the hard way: a branch switch once took every HTML
page to 500 because Jinja picked up new templates while the Python modules
stayed as they were.

That premise is now gone rather than mitigated (D-003). The images
carry the code, no compose bind mount supplies any of it, and an edit to the
checkout changes nothing about the running service until a rebuild. So the
property asserted here is now the strong one — **no application file reaches a
production container except through the image** — and the old outage is
impossible rather than merely avoided.

**And the image is now named by content, not by tag.** Production builds
nothing: it pulls a digest from the project's registry, and that digest is
written in the compose file, so the tree names the exact artifact that serves.
That returns something the baked-in-code change had taken away — restoring a
commit restores an image again — which is why the deploy script's failure path
is one move rather than two. The tests below therefore ask of production what
is *absent* (no `build:`, no floating tag, no push) as much as what is
present, because each of those absences is the part a convenience would undo
first.

Both are kept. The template caching and the `--autoreload` discipline are
still asserted below, because they are what makes that outage impossible
*inside* the image too, and because a reintroduced mount plus a live reload is
the one combination that would bring the whole class back. A test that only
checked the mounts would pass on a stack that reloads its own baked code
mid-request.

**A control that disappears looks exactly like a control that works.** The
CORS headers once vanished because a router outlived the middleware it named,
and nothing failed loudly. So the access log, the log rotation and the
content-security policy are asserted here too: `curl` cannot tell you that
nobody is recording who calls this service, and it cannot evaluate a CSP at
all. The deploy script's own rollback is in that company now: once the code is
in the image, a `git reset --hard` rollback still *runs* and still reports
success while changing nothing that serves traffic.
"""

from __future__ import annotations

import pathlib
import re

import pytest

# D-002's declared-origin set, from the one place that holds it rather than
# copied. Only its KEYS are read — the hosts — never its reason strings.
# §5.1 of the audit plan asks for exactly this: "the design makes
# that set a single named thing that both the enforcement and the test read,
# so they cannot disagree". test_external_origins.py (audit WP-1,
# seq-V1-declared-origins) walks the shipped assets for undeclared hosts;
# this file checks the CSP that enforces the same set at the edge. A second
# copy of the list here is how the two would drift apart.
from test_external_origins import DECLARED_ORIGINS as _D_002

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_templates_are_cached_by_default():
    """No TEMPLATE_AUTO_RELOAD in the environment means the files are inert.

    Still asserted after D-003 put the code in the image: the image is a
    filesystem too, and a container that re-reads it at request time would
    reopen the 500-on-half-updated-templates outage that this file's docstring
    records — this time on a `docker cp` or an `exec`, with no git involved.
    """
    import download_api
    import main

    assert main.TEMPLATE_AUTO_RELOAD is False
    assert main.templates.env.auto_reload is False
    assert download_api.templates.env.auto_reload is False


def test_template_edit_is_invisible_while_running(tmp_path):
    """Editing a template on disk must not change what a running app renders.

    The in-process half of the property. The whole property needs both this
    and `test_no_application_file_reaches_production_through_a_mount` below:
    this one says the app would not notice an edit, that one says production
    cannot be shown one in the first place.
    """
    import main
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    template = pathlib.Path(main.templates.env.loader.searchpath[0]) / "status.html"
    original = template.read_text()

    before = client.get("/nope", headers={"Accept": "text/html"}).text
    try:
        template.write_text(original.replace("<h1>{{ title }}</h1>", "<h1>SENTINEL</h1>"))
        after = client.get("/nope", headers={"Accept": "text/html"}).text
    finally:
        template.write_text(original)

    assert "SENTINEL" not in after
    assert before == after


def test_production_compose_does_not_enable_live_reload():
    """The dev conveniences must not be switched on in the production stack."""
    prod = (REPO / "docker-compose.prod.yml").read_text()
    assert "TEMPLATE_AUTO_RELOAD" not in prod
    assert "PANEL_AUTORELOAD" not in prod


def test_panel_autoreload_is_opt_in():
    """--autoreload must reach panel serve through a variable, never literally.

    Inspects the command line rather than the whole file, so prose in the
    comments explaining the flag does not trip it.

    What `--autoreload` would watch changed with D-003 — the baked copy in the
    image, not the checkout — but not whether it may be on in production. A
    Panel app reloading itself mid-session is the same half-applied deploy it
    always was, and it is now one that no git operation explains.
    """
    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    serve = [ln for ln in entrypoint.splitlines() if ln.strip().startswith("panel serve")]
    assert len(serve) == 1, "expected exactly one panel serve command"
    assert "--autoreload" not in serve[0]
    assert "${AUTORELOAD_ARG}" in serve[0]
    assert "PANEL_AUTORELOAD" in entrypoint


@pytest.mark.parametrize("compose", ["docker-compose.yml"])
def test_dev_keeps_the_conveniences(compose):
    """Turning them off in production must not silently remove them from dev."""
    text = (REPO / compose).read_text()
    assert "TEMPLATE_AUTO_RELOAD: '1'" in text
    assert "PANEL_AUTORELOAD: '1'" in text


def _traefik_block(yaml_text: str) -> str:
    """Run deploy.sh's own awk extractor, so the test cannot drift from it."""
    import re
    import subprocess

    script = (REPO / "docker" / "deploy.sh").read_text()
    match = re.search(r"\|\s*awk '(/\^  traefik:.*?)'\s*\n", script, re.S)
    assert match, "could not find the traefik block extractor in deploy.sh"
    return subprocess.run(
        ["awk", match.group(1)], input=yaml_text, capture_output=True, text=True, check=True
    ).stdout


def test_traefik_block_extractor_covers_exactly_that_service():
    """Over-matching would recreate traefik needlessly; under-matching ships a
    broken router, which is how the CORS headers once silently disappeared."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    block = _traefik_block(compose)

    assert block.strip(), "extracted nothing"
    # Everything that only traefik's own container can provide.
    for middleware in ("secure-headers", "met-nets", "deny-edge", "panel-cors", "traefik-auth"):
        assert f"middlewares.{middleware}" in block, middleware
    assert "traefik-dashboard" in block
    # And no other service's definition. Matched as YAML keys at service
    # indentation, not as substrings: the comments legitimately mention
    # things like http://ncapp:8000.
    service_keys = [ln for ln in block.splitlines() if re.match(r"^  [A-Za-z0-9_-]+:\s*$", ln)]
    assert service_keys == ["  traefik:"], service_keys
    for other in ("routers.panel-static", "routers.api-public", "routers.api-deny"):
        assert other not in block, other


def test_traefik_block_notices_a_middleware_change():
    compose = (REPO / "docker-compose.prod.yml").read_text()
    before = _traefik_block(compose)
    after = _traefik_block(compose.replace("panel-cors", "panel-cors-renamed"))
    assert before != after


def test_traefik_block_ignores_changes_to_other_services():
    """A router rule on ncview is applied when ncview is recreated."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    before = _traefik_block(compose)
    after = _traefik_block(compose.replace("PathPrefix(`/panel/assets`)", "PathPrefix(`/panel/elsewhere`)"))
    assert before == after


def test_deploy_recreates_traefik_when_it_cannot_tell():
    """Unparseable config must fail towards recreating, not towards skipping.

    Both comparisons have to fail that way, and there are now two:
    the commit diff, and the running container against the rendered compose
    file. Either coming back empty means "I do not know", and the only safe
    reading of that is a recreate — an unnecessary couple of seconds against a
    control that is quietly off.
    """
    script = (REPO / "docker" / "deploy.sh").read_text()

    # 1. The commit diff.
    assert 'if [ -z "$before" ] || [ -z "$after" ]; then' in script
    guard = script[script.index('if [ -z "$before" ]'):]
    assert "recreate_traefik=yes" in guard[: guard.index("elif")]

    # 2. The running container.
    assert 'if [ -z "$rendered" ] || [ -z "$running" ]; then' in script
    guard = script[script.index('if [ -z "$rendered" ]'):]
    assert "recreate_traefik=yes" in guard[: guard.index("elif")]

    # And the flag is what adds the service, once, however it was set.
    assert '[ "$recreate_traefik" = yes ] && SERVICES+=(traefik)' in script


# --------------------------------------------------------------------------
# Observability: the access log, and the rotation that keeps it from filling
# the disk. Both were absent until seq-I1-observability (audit F1, F2).
# --------------------------------------------------------------------------

PROD_SERVICES = ("traefik", "ncview", "ncapp", "worker", "redis")


#: Where production's images come from. Written out once: the prefix is part
#: of the project's path on the MET GitLab instance, so it is not free to
#: change without the registry moving with it.
REGISTRY = "registry.met.no/met/fou/fd/adc/container-metviz"

#: The leaf image each service runs. ncapp and worker share one artifact.
APP_IMAGES = {"ncview": "ncview", "ncapp": "ncapp", "worker": "ncapp"}


def _service_block(name: str, compose_file: str = "docker-compose.prod.yml") -> str:
    """The lines of one service's block, by indentation. Same idea as
    deploy.sh's awk extractor, but for any service rather than traefik."""
    compose = (REPO / compose_file).read_text()
    out, inside = [], False
    for line in compose.splitlines():
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            inside = line.strip() == f"{name}:"
            continue
        if inside:
            out.append(line)
    assert out, f"no {name} service in {compose_file}"
    return "\n".join(out)


def test_every_service_is_named_in_the_compose_file():
    """Guards the tests below: a renamed service would silently pass
    them by matching nothing, so prove the names resolve first."""
    for name in PROD_SERVICES:
        assert _service_block(name).strip(), name


# ---------------------------------------------------------------------------
# The images carry the code (D-003).
#
# This is the section whose premise inverted. The question used to be
# "does the running app re-read the tree?", because the tree was mounted into
# it and the answer could only ever be "not while it is running". Now the
# question is the one that actually protects production: "can an application
# file reach a container at all without going through a build?"
#
# These tests read the compose file and the Dockerfiles as text. That is the
# right altitude for them: the property is a statement about what the deploy
# is allowed to contain, it has to hold on a laptop with no Docker, and the
# real images are proved by building and deploying them, which no offline test
# can do.
# ---------------------------------------------------------------------------

#: Everything the two app images must carry, as (compose mount target,
#: repository source). The targets are absolute paths inside the container and
#: several are part of the public interface — /TSP is the URL segment
#: `panel serve /TSP` creates — so they are not free to rename.
CODE_PATHS = {
    "/TSP": "metviz/TSP",
    "/TRJ": "metviz/trj",
    "/Catalog": "metviz/catalog",
    "/OGC_client": "metviz/OGC_client",
    "/opt/metviz/common": "metviz/common",
    "/assets": "metviz/assets",
    "/app": "ncapp/app",
    "/entrypoint.sh": "docker/entrypoint.sh",
}

#: The volumes production is allowed to keep: state, not code. `letsencrypt`
#: holds the ACME account and certificates, `download-data` the exported files
#: between the worker writing one and ncapp serving it, `redis-data` the
#: Celery broker's append-only file.
DATA_VOLUMES = ("download-data", "redis-data", "letsencrypt")


def _service_volumes(name: str) -> list[str]:
    """The volume entries of one service, as written."""
    out, inside = [], False
    for line in _service_block(name).splitlines():
        if re.match(r"^    [A-Za-z0-9_-]+:", line):
            inside = line.strip().startswith("volumes:")
            continue
        if inside and line.strip().startswith("- "):
            out.append(line.strip()[2:].strip())
    return out


def _dockerfile(name: str) -> str:
    return (REPO / name).read_text()


def test_no_application_file_reaches_production_through_a_mount():
    """The headline property of D-003, and the inverse of what this file
    used to assert.

    A bind mount of a repository path is how production used to get its code,
    and it is the one thing that would make an edit to this checkout change a
    running container again. So no service may mount anything from the
    repository — not one of CODE_PATHS, and not some new path either, which is
    why this rejects every host-path mount rather than checking a list.
    """
    for service in PROD_SERVICES:
        for volume in _service_volumes(service):
            source = volume.split(":")[0]
            assert not source.startswith(("./", "../", "/", "$", "~")), (
                f"{service} mounts the host path {source!r}. Production serves "
                "the image (D-003); if this is state, give it a named volume, "
                "and if it is code it belongs in the Dockerfile."
            )


def test_production_keeps_its_data_volumes():
    """Removing the code mounts must not take the state with them.

    The counterpart to the test above, and the reason it is worth writing: the
    change that removed seven bind mounts from this file could as easily have
    removed the three that matter. `download-data` is shared between ncapp and
    worker and an export is unreachable without it; `letsencrypt` holds the
    ACME account, and losing it means re-issuing certificates against Let's
    Encrypt's rate limits.
    """
    declared = set()
    for service in PROD_SERVICES:
        for volume in _service_volumes(service):
            declared.add(volume.split(":")[0])
    for name in DATA_VOLUMES:
        assert name in declared, f"the {name} volume is no longer mounted anywhere"

    # And still declared at the top level, or compose would invent a fresh
    # anonymous volume on every recreate.
    compose = (REPO / "docker-compose.prod.yml").read_text()
    top_level = compose[compose.rindex("\nvolumes:") :]
    for name in DATA_VOLUMES:
        assert f"  {name}:" in top_level, f"{name} is not a declared named volume"


@pytest.mark.parametrize(
    "dockerfile,targets",
    [
        ("docker/Dockerfile", ("/TSP", "/TRJ", "/Catalog", "/OGC_client",
                               "/opt/metviz/common", "/assets", "/entrypoint.sh")),
        ("ncapp/Dockerfile", ("/app", "/opt/metviz/common", "/assets")),
    ],
)
def test_the_app_images_copy_what_the_mounts_used_to_supply(dockerfile, targets):
    """Every path that was a mount is now a COPY.

    Written as the same table from the other side: a mount removed from the
    compose file without a COPY added here is a container missing its code,
    which looks like a working deploy and a blank page.
    """
    text = _dockerfile(dockerfile)
    copies = dict(
        re.findall(r"^COPY\s+(\S+)\s+(\S+)\s*$", text, re.M)
    )
    for target in targets:
        assert target in copies.values(), (
            f"{dockerfile} does not COPY anything to {target}"
        )
        source = next(s for s, d in copies.items() if d == target)
        assert source == CODE_PATHS[target], (
            f"{dockerfile} copies {source} to {target}, expected "
            f"{CODE_PATHS[target]}"
        )


def test_common_is_in_both_app_images():
    """`common` is the shared contract, so it must be in both artifacts.

    common/dataprep.py is the single source of truth for how a dataset is
    opened and cleaned, which is what keeps a downloaded file equal to what
    was plotted. The Panel apps and the export worker are different
    images, so each needs its own copy at the same import root. Two copies at
    one commit is not drift — a bind mount that can differ per container is,
    and that is what this replaced.
    """
    for dockerfile in ("docker/Dockerfile", "ncapp/Dockerfile"):
        assert "COPY metviz/common /opt/metviz/common" in _dockerfile(dockerfile), dockerfile


def test_the_app_images_build_from_the_repo_root():
    """A COPY of metviz/common is only possible with the root as context.

    And once the root is the context, the root .dockerignore is the only thing
    keeping .env — the single copy of DOWNLOAD_SIGNING_KEY and
    PROCESS_DATA_SECRET on this box — out of the build, and out of the network
    once this is built on a CI runner. That is not hypothetical: a registry
    credential was once left in the repository root, where the root context
    would have carried it into both app images, because .dockerignore names
    the four paths below and nothing else.

    Asked of the DEV compose file, because production builds nothing any more
    — it pulls a digest. The build is still defined in exactly one place per
    image, which is what this is really about.
    """
    for service in ("ncview", "ncapp", "worker"):
        block = _service_block(service, "docker-compose.yml")
        assert "context: ." in block, f"{service} does not build from the repo root"

    ignore = (REPO / ".dockerignore").read_text()
    for secret in (".env", ".venv", ".git", "PLANNING"):
        assert any(
            line.strip() == secret for line in ignore.splitlines()
        ), f"the root .dockerignore does not exclude {secret}"


def test_the_pip_environment_is_a_separate_base_image():
    """The base/app split of §5.1: the app images install nothing.

    It is what makes a code deploy cheap — a COPY rather than a multi-GB pip
    run — and it is the only reason baking the code in is affordable at all.
    An app image that grew a `pip install` would quietly take the environment
    off its pinned base and put it back into every deploy.
    """
    for dockerfile in ("docker/Dockerfile", "ncapp/Dockerfile"):
        text = _uncommented(_dockerfile(dockerfile))
        assert "pip install" not in text, (
            f"{dockerfile} installs packages; that belongs in its .base"
        )
        assert "requirements.txt" not in text, (
            f"{dockerfile} reads requirements.txt; that belongs in its .base"
        )
    for base in ("docker/Dockerfile.base", "ncapp/Dockerfile.base"):
        text = _uncommented(_dockerfile(base))
        assert "pip install --no-cache-dir -r requirements.txt" in text, base


def test_the_base_images_still_prove_their_environment():
    """The environment assertion has to survive the split.

    Each Dockerfile asserted, after installing, that the installed
    distributions are exactly its requirements file — which is what turns "two
    builds agreed once" into a property that survives being built on a GitLab
    runner. Moving the install into a base image is exactly the kind of change
    that drops it silently, so it is asserted here that it moved with it.
    """
    for base in ("docker/Dockerfile.base", "ncapp/Dockerfile.base"):
        text = _dockerfile(base)
        assert "pip check" in text, base
        assert "does not describe the installed environment" in text, base
        assert "from importlib.metadata import distributions" in text, base
        assert "sys.exit(1)" in text, base


def test_the_app_images_record_the_commit_they_carry():
    """A running container must be able to say which commit it is.

    The one thing `epinux/ncmet:latest` could never answer, and the reason
    the tagging scheme forbids a floating tag as a deploy target. deploy.sh reads this
    label back off the running container after a recreate, so a deploy that
    reports success has proved it, rather than assumed that moving a tag
    changed anything.
    """
    for dockerfile in ("docker/Dockerfile", "ncapp/Dockerfile"):
        text = _dockerfile(dockerfile)
        assert "ARG GIT_REVISION" in text, dockerfile
        assert 'org.opencontainers.image.revision="${GIT_REVISION}"' in text, dockerfile
    deploy = (REPO / "docker" / "deploy.sh").read_text()
    assert 'org.opencontainers.image.revision' in deploy, (
        "deploy.sh does not check what is actually running"
    )


def test_no_service_deploys_from_a_personal_account():
    """D-004's naming half, finished here.

    `epinux/ncmet:latest` was a personal-account name on an image this
    repository builds in full, and an untagged `epinux/ncprocess` was a base
    that vanished from the box and took the ability to rebuild ncapp with it.
    Neither may come back by name.
    """
    for name in ("docker-compose.prod.yml", "docker-compose.yml",
                 "docker/Dockerfile", "docker/Dockerfile.base",
                 "ncapp/Dockerfile", "ncapp/Dockerfile.base"):
        text = _uncommented((REPO / name).read_text())
        assert "epinux/" not in text, f"{name} still names a personal account"


def test_build_and_compose_agree_on_the_image_names():
    """One source of truth for the image names, now split by audience.

    Production resolves a registry digest and builds nothing; the dev file
    builds and runs `:local`; docker/build.sh is what names and tags what it
    builds, and deploy.sh keeps the two generations under local names. Four
    files naming the same images is how a deploy ends up recreating a
    container onto an image nobody built — so if they ever disagree, this is
    where it shows.
    """
    build = (REPO / "docker" / "build.sh").read_text()
    deploy = (REPO / "docker" / "deploy.sh").read_text()
    dev = (REPO / "docker-compose.yml").read_text()

    # build.sh composes the names from a namespace and a leaf, so assert the
    # pieces rather than the joined string.
    for leaf in ("base-viz", "base-api", "ncview", "ncapp"):
        assert f"{leaf}" in build, f"build.sh does not build {leaf}"
    assert 'NS="metviz"' in build

    # The dev file runs what build.sh last built, and takes its base from the
    # pointer build.sh moves rather than from a tag nobody maintains.
    for service, var in (("ncview", "METVIZ_BASE_VIZ"), ("ncapp", "METVIZ_BASE_API")):
        block = _service_block(service, "docker-compose.yml")
        assert var in block, f"{service} does not take its base from {var}"
        assert ":local}" in block, f"{service}'s base default is not the build.sh pointer"
    for repo in ("metviz/ncview", "metviz/ncapp"):
        assert f"{repo}:local" in dev, f"the dev compose file does not run {repo}:local"
        # The local names are the generations deploy.sh keeps on the box.
        assert repo in deploy, f"deploy.sh does not know about {repo}"

    # And production names the registry, in both files that have to agree
    # about where an image comes from.
    assert REGISTRY in deploy or "registry.met.no" in deploy, (
        "deploy.sh never mentions the registry, so its error messages cannot "
        "tell an operator where the image was supposed to come from"
    )


def test_the_base_is_skipped_rather_than_rebuilt_when_unchanged():
    """The reason for the split has to be a property of the tag.

    "The multi-GB environment is rebuilt only when a requirements file
    changes" is the whole justification for two images instead of one. As a
    layer cache it would not survive `--no-cache` — how this project has built
    here — nor a cold CI runner, which every container-in-container job starts
    as. As a `base-<hash of the requirements file>` tag that
    build.sh skips when it exists, it survives both.
    """
    build = (REPO / "docker" / "build.sh").read_text()
    assert "sha256sum" in build, "build.sh does not hash the requirements file"
    assert "base-${VIZ_HASH}" in build and "base-${API_HASH}" in build
    assert "already exists; the environment has not changed" in build


def test_production_pulls_and_builds_nothing():
    """metviz-host holds a read-only registry credential, and that is a
    property of the deploy rather than only of the token.

    The box builds nothing: `build:` would let compose resolve it on its own
    and build an unlabelled image behind the deploy script's back, which is
    exactly how an earlier deploy came to report success while sitting on
    images nobody had verified. So production has no build stanza at all, and
    the one place a build is defined is the dev file.
    """
    for service in ("ncview", "ncapp", "worker"):
        block = _uncommented(_service_block(service))
        assert "build:" not in block, (
            f"{service} still has a build stanza in production, so compose can "
            f"build an image this box has no credential to push and no script "
            f"to label"
        )
        assert "context:" not in block and "dockerfile:" not in block, service

    code = _uncommented((REPO / "docker" / "deploy.sh").read_text())
    assert "docker/build.sh" not in code, "deploy.sh still builds; production pulls"
    assert "docker pull" in code, "deploy.sh never pulls, so nothing brings the image here"


def test_every_app_image_is_pinned_to_a_registry_digest():
    """The digest is the one value that says what production is running.

    A tag is a pointer anyone with push rights can move under a running
    stack, so a tag plus a recreate is not evidence of anything —
    `epinux/ncmet:latest` is how this stack once became unable to say what it
    was. A digest is the content, so the compose file in git names the exact
    artifact and a deploy is a change to that line.
    """
    for service, leaf in APP_IMAGES.items():
        block = _uncommented(_service_block(service))
        images = re.findall(r"^\s*image:\s*(\S+)\s*$", block, re.M)
        assert len(images) == 1, f"{service} names {len(images)} images"
        assert re.fullmatch(
            rf"{re.escape(REGISTRY)}/{leaf}@sha256:[0-9a-f]{{64}}", images[0]
        ), f"{service} is not pinned to a {leaf} digest in the project registry: {images[0]}"


def test_ncapp_and_worker_run_the_very_same_digest():
    """They are one artifact with two commands, and that is load-bearing.

    Both carry `common`, whose dataprep module is the single source of truth
    for how a dataset is opened and cleaned — which is what makes a download
    reproduce what was plotted. Two different digests here would be two
    different versions of that contract serving one request.
    """
    def pin(service: str) -> str:
        found = re.findall(r"^\s*image:\s*(\S+)\s*$", _uncommented(_service_block(service)), re.M)
        return found[0]

    assert pin("ncapp") == pin("worker"), (
        "ncapp and worker are pinned to different digests, so the API and the "
        "export worker would run different copies of `common`"
    )


def test_no_production_image_floats():
    """No `:latest`, anywhere a container's identity comes from.

    This is D-004's naming half stated as a rule about every service and not
    only about ours: traefik and redis are pinned to versions, the app images
    to digests, and nothing in production resolves a name that upstream can
    move.
    """
    compose = _uncommented((REPO / "docker-compose.prod.yml").read_text())
    images = re.findall(r"^\s*image:\s*(\S+)\s*$", compose, re.M)
    assert len(images) == len(PROD_SERVICES), (
        f"expected one image per service, found {len(images)}: {images}"
    )
    for image in images:
        assert not image.endswith(":latest"), f"{image} is a floating tag"
        assert "@sha256:" in image or re.search(r":[\w.-]+$", image), (
            f"{image} names no version at all, so it resolves to :latest"
        )


def test_the_pinned_commit_is_recorded_beside_the_digest():
    """A digest cannot say which commit built it, so the file says it.

    The image carries the commit as org.opencontainers.image.revision and
    deploy.sh checks it on the running container; this is the human half —
    whoever reads the compose file can see which source the artifact came
    from without a registry round trip. Asserted as a shape rather than
    resolved against git history, because the suite must pass in a shallow
    clone that does not have the commit object.
    """
    for service in ("ncview", "ncapp", "worker"):
        block = _service_block(service)
        assert re.search(r"Built from commit [0-9a-f]{40}\b", block), (
            f"{service}'s block does not say which commit its digest was built "
            f"from, so the file names an artifact and not a source"
        )


def test_deploy_pulls_and_restores_the_previous_digest():
    """Once the pins are in git, the two halves of a rollback become one.

    When the deploy target was a moving local tag, `git reset --hard` was not
    a rollback: it restored the Dockerfiles and left the broken container
    serving while reporting that it had rolled back. The script had to
    re-point tags by hand. A digest in the compose file puts the artifact's
    identity back in the tree, so restoring the commit restores the image —
    and the script's failure path is one move again.

    What has to stay true: it resets the tree, the images it needs are
    already here (nothing is ever pruned), and it will try to fetch one that
    is not rather than recreate onto whatever happens to be lying around.
    """
    deploy = (REPO / "docker" / "deploy.sh").read_text()
    code = _uncommented(deploy)

    assert "git reset --hard" in code, "deploy.sh no longer restores the tree"
    rollback = code[code.rindex("checks FAILED") :]
    assert "git reset --hard" in rollback, (
        "deploy.sh's failure path does not restore the commit, so it would "
        "leave the failed digest pinned and recreate straight back onto it"
    )
    assert "pinned_ref" in rollback and "docker pull" in rollback, (
        "the failure path does not check that the previous digest is actually "
        "on this box, so a rollback could recreate onto a missing image"
    )
    # And the guards that make it safe to run at all are still there.
    assert "--untracked-files=no" in code and "production deploys from main only" in code
    # The credential here cannot push, so the script must never try.
    assert "docker push" not in code, (
        "deploy.sh pushes to a registry, which this box's read-only credential "
        "cannot do — it would fail halfway through a deploy"
    )


def test_deploy_reads_the_running_traefik_and_not_only_the_commit():
    """The blind spot that was owed to this session.

    `traefik_block "$PREVIOUS"` diffs the compose file at two commits and
    never consults the running container, so whenever that container predates
    PREVIOUS the comparison says "unchanged" and leaves a container missing
    labels that landed commits ago. Measured on 2026-12-04: the running
    traefik carried zero dashboard-nets labels while PREVIOUS already
    contained them, so audit F15 would have read as deployed with the
    dashboard behind an inert allowlist.

    The opposite case must keep working — an unchanged config must leave
    traefik up — so the fix is a second comparison, against the container, and
    not an unconditional recreate.
    """
    deploy = (REPO / "docker" / "deploy.sh").read_text()
    code = _uncommented(deploy)
    assert "docker inspect" in code, "deploy.sh never looks at the running container"
    assert "traefik_running" in code and "traefik_rendered" in code
    # Both comparisons survive: the commit diff has reach the container
    # comparison does not, and vice versa.
    assert "traefik_block" in code
    assert "leaving it running" in code, (
        "deploy.sh always recreates traefik now, which the open end explicitly "
        "ruled out as a fix"
    )



def test_the_edge_keeps_an_access_log():
    """F1: without this, nothing records who calls the service, how often,
    or with which dataset URL — so abuse is undetectable by construction."""
    traefik = _service_block("traefik")
    assert "--accesslog=true" in traefik
    assert "--accesslog.format=json" in traefik, "a parseable log, not 'common'"


def test_the_access_log_drops_credential_headers():
    """Authorization is the dashboard's basic-auth and X-Api-Key is the
    /process_data secret. Neither belongs in a log we keep for weeks."""
    traefik = _service_block("traefik")
    assert "--accesslog.fields.headers.defaultmode=drop" in traefik
    for kept in ("Referer", "User-Agent"):
        assert f"--accesslog.fields.headers.names.{kept}=keep" in traefik, kept
    for secret in ("Authorization", "Cookie", "X-Api-Key"):
        assert f"names.{secret}=keep" not in traefik, secret


@pytest.mark.parametrize("service", PROD_SERVICES)
def test_every_service_rotates_its_logs(service):
    """F2: all five ran json-file with an empty config, so every log grew
    until the disk filled. A log that fills the disk takes the stack with it."""
    block = _service_block(service)
    assert "driver: json-file" in block, service
    assert re.search(r'max-size: "\d+[kmg]"', block), service
    assert re.search(r'max-file: "\d+"', block), service


# --------------------------------------------------------------------------
# The content-security policy (audit F9, D-002). Two separate headers, and
# the distinction is the whole safety property of this step:
#
#   contentSecurityPolicy            enforcing, frame-ancestors ONLY
#   contentSecurityPolicyReportOnly  the rest of the policy, blocking nothing
#
# curl does not evaluate CSP, so all five of deploy.sh's health checks pass
# against a policy that blanks every page in every browser on all sixteen
# embedding sites. That is why the real policy ships report-only, and why the
# flip is a later session's deliberate act -- one that has to change the
# assertions below to make it.
# --------------------------------------------------------------------------

# D-002's set, read from the one place that holds it rather than copied: see
# the import at the top of this file.


def _app_host() -> str:
    """Our own host, read from the router that serves the report endpoint.

    This is a lane I file asking a lane I question, which is the point: it
    needs no agreement with anyone about how D-002's list is spelled.
    """
    compose = (REPO / "docker-compose.prod.yml").read_text()
    rule = [ln for ln in compose.splitlines() if "routers.api-public.rule" in ln]
    assert len(rule) == 1, rule
    host = re.search(r"Host\(`([^`]+)`\)", rule[0])
    assert host, rule[0]
    return host.group(1)


def _declared_exceptions() -> tuple[str, ...]:
    """The two third-party origins, as CSP sources.

    'self' is not one of them: our own host appears in the policy as the
    keyword, not as a host — so it is subtracted, and what remains is "the
    declared origins that are not us".

    Selected by subtracting a HOST rather than by matching the prose in
    WP-1's reason strings. An earlier version keyed off the words "declared
    exception" in those values, which made a lane V reword break a lane I
    test; nothing in that file declares its prose an interface, and this
    way nothing has to. The count is still asserted, so if D-002 ever gains
    a third exception this fails here loudly instead of quietly allowing
    anything.
    """
    hosts = sorted(set(_D_002) - {_app_host()})
    assert len(hosts) == 2, f"D-002 has two declared exceptions besides us, found {hosts}"
    return tuple(f"https://{h}" for h in hosts)


DECLARED_ORIGINS = _declared_exceptions()


def _csp_label(suffix: str) -> str:
    """The value of one secure-headers CSP label, as the compose file sets it."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    pattern = rf"secure-headers\.headers\.{suffix}=(.*?)[\"']?\s*$"
    for line in compose.splitlines():
        match = re.search(pattern, line.strip())
        if match and "middlewares.secure-headers" in line:
            return match.group(1)
    return ""


def test_the_full_policy_ships_report_only():
    """It must be the Report-Only header. Report-only cannot block anything,
    which is the point: the reports say what the enforcing version WOULD
    break, on real traffic, before it breaks it."""
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert policy, "no report-only CSP in the production compose"
    assert "default-src 'self'" in policy


def test_the_enforcing_policy_is_still_frame_ancestors_only():
    """seq-I4-enforce-limits (audit WP-7) flips the policy to enforcing, on
    the evidence the report-only soak collects plus the owner's browser check.

    This assertion is the gate on that: the flip cannot happen as a quiet
    edit, because it has to change this test. A header that silently appeared
    or disappeared is how the CORS regression happened (see the docstring).
    """
    enforcing = _csp_label("contentSecurityPolicy")
    assert enforcing.startswith("frame-ancestors"), enforcing
    for directive in ("default-src", "script-src", "img-src", "connect-src", "style-src"):
        assert directive not in enforcing, (
            f"{directive} is in the ENFORCING policy. If this is the WP-7 flip, "
            "that is a deliberate act: update this test and say so."
        )


def test_frame_ancestors_is_not_folded_into_the_report_only_policy():
    """frame-ancestors is IGNORED in report-only mode, so moving it there
    would silently stop restricting who may embed us at all."""
    assert "frame-ancestors" not in _csp_label("contentSecurityPolicyReportOnly")
    assert "frame-ancestors" in _csp_label("contentSecurityPolicy")


def test_the_policy_allows_exactly_the_two_declared_origins():
    """D-002: a third third-party origin needs a new decision record, not a
    commit. The offline test that walks the shipped assets is WP-1's; this
    one pins the policy that enforces the same set at the edge.

    EQUALITY, not containment, and over the whole policy rather than one
    directive. A subset check would say "the declared ones are present",
    which a reintroduced CDN passes happily -- and F9 is precisely that the
    self-hosting of #17 and b8ae819 was never enforced. So a host added to
    img-src, script-src, connect-src or anywhere else fails here.
    """
    policy = _csp_label("contentSecurityPolicyReportOnly")
    for origin in DECLARED_ORIGINS:
        assert origin in policy, origin

    # ws/wss as well as http/https: connect-src is where a WebSocket to
    # somewhere else would go, and it would not look like an http:// URL.
    found = set(re.findall(r"(?:https?|wss?)://[^\s;']+", policy))
    # Our own origin is the one allowed non-'self' spelling: Panel's
    # WebSocket needs the scheme written out.
    allowed = set(DECLARED_ORIGINS) | {"wss://${PUBLIC_HOST}"}
    assert found == allowed, f"undeclared origin in the CSP: {found - allowed}"


def test_the_policy_reports_where_the_app_can_receive_them():
    """A policy with nowhere to report to is a policy nobody learns from,
    and the soak that WP-7 depends on would collect nothing."""
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert "report-uri /csp-report" in policy, "the universally-supported form"
    assert "report-to csp-endpoint" in policy, "the current form"
    traefik = _service_block("traefik")
    assert "Reporting-Endpoints=csp-endpoint=" in traefik, "report-to needs this header to resolve"
    assert "/csp-report" in traefik


def test_the_report_route_is_publicly_reachable():
    """The reporters are the browsers of real users on sixteen other sites.
    Behind met-nets -- which seq-I2-real-client-ips is about to make real --
    the soak would only ever see MET's own traffic."""
    ncapp = _service_block("ncapp")
    public = [ln for ln in ncapp.splitlines() if "routers.api-public.rule" in ln]
    assert len(public) == 1, public
    assert "PathPrefix(`/csp-report`)" in public[0]
    for private in ("routers.api.rule", "routers.api-internal.rule"):
        line = [ln for ln in ncapp.splitlines() if private in ln]
        assert "/csp-report" not in "".join(line), private


def test_script_src_declares_inline_eval_and_blob():
    """Every weakening of script-src is written out rather than left implied
    (the audit plan's rule 3). All three are real weakenings.

    'unsafe-inline': Bokeh and Panel emit inline <script> and <style> blocks,
    so the policy cannot hold without it today.

    'unsafe-eval' and blob': the earlier spelling of this test asserted that
    eval was ABSENT, on purpose, so that adding it could not be a quiet edit
    -- the report-only soak had to say it was needed first. It has.

    Two instruments, and only one names a file. The sink logs that eval
    happens, never which script did it; Firefox's console attributes, and
    splits the 17 blocks across ipywidgets_bokeh.js (5), jupyter-leaflet's
    index.js (5), bokeh-gl.min.js (4) and panel.min.js (3). Two of those four
    are Panel and Bokeh core, so this is not the widget bridge alone and the
    WP-7 flip without eval would blank every page, not only the maps.

    blob: has at least two sources and one is ours -- the embed script ncapp
    returns fetches autoload.js as a Blob, URL.createObjectURL's it and
    appends that as a <script>; es-module-shims.min.js does the same for
    module shims. Which one the reported blocks came from is not established;
    that both do it is, which is why blob: cannot be dropped later as the
    bridge's. The worker-src blob: entry is a different directive either way.

    With all three present script-src constrains almost nothing -- an
    injected string runs. The policy's remaining value is in the origin
    directives, which the tests above pin, so a weakening THERE still fails.
    """
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:" in policy
    assert "style-src 'self' 'unsafe-inline'" in policy
    # script-src only. Stylesheets need no eval and none was ever reported,
    # so a second occurrence means a directive grew one by accident.
    assert policy.count("'unsafe-eval'") == 1, policy


# --------------------------------------------------------------------------
# The client IP, and the controls that are only worth anything once it is real
# (audit F5, F6, F7, F12, F15 — seq-I2-real-client-ips).
#
# Every one of these was true on 2026-12-03 and must not come back. They are
# asserted on the files that configure the behaviour, not on the prose around
# it: a reworded comment is not a regression, a changed value is.
# --------------------------------------------------------------------------


def test_the_rootless_installer_preserves_the_client_ip():
    """F5: rootlesskit's default "builtin" port driver proxies inbound
    connections from inside the network namespace, so Traefik saw the bridge
    gateway as the client for every request and a source-IP allowlist could
    only match everyone or nobody.

    Asserted on the installer rather than on the live daemon, because the
    drop-in lives outside this repo: this is the only place a rebuilt host
    would read it from, and without it the next install silently goes back to
    SNAT with every control below still looking configured.
    """
    script = (REPO / "docker" / "install_rootless_docker.sh").read_text()
    assert 'DOCKERD_ROOTLESS_ROOTLESSKIT_PORT_DRIVER=slirp4netns' in script
    # Written before the daemon is enabled, or a fresh install comes up on the
    # builtin driver and needs a restart nobody knows to do.
    assert script.index("PORT_DRIVER=slirp4netns") < script.index(
        "systemctl --user enable --now docker"
    ), "the drop-in must be written before the daemon is enabled"


def _uncommented(text: str) -> str:
    """The lines of a shell or YAML file that are not comments.

    Every assertion below is about configuration, never about the prose
    around it. Without this, explaining a fixed bug in a comment trips the
    test written to catch that bug — which happened while writing these.
    """
    return "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("#")
    )


def test_the_dashboard_is_not_behind_an_inert_allowlist():
    """F15: traefik.metviz.met.no resolves publicly and answered 401 from
    anywhere, so basic-auth was the only thing in front of the router table,
    the middleware list and every dataset URL in flight. Its router carried
    met-nets, which defaulted to 0.0.0.0/0 and named nobody.

    The dashboard is operator-only, so unlike the met-internal routes it can
    be tightened on no traffic evidence at all — which is why it has its own
    middleware rather than sharing met-nets' fate.
    """
    traefik = _uncommented(_service_block("traefik"))

    router = [ln for ln in traefik.splitlines() if "routers.traefik-dashboard.middlewares" in ln]
    assert len(router) == 1, router
    assert "dashboard-nets" in router[0], router[0]
    assert "traefik-auth" in router[0], "basic-auth must stay as well, not be replaced"
    assert "met-nets" not in router[0], (
        "the dashboard is back on the shared allowlist, which is held permissive"
    )

    allowlist = [ln for ln in traefik.splitlines() if "dashboard-nets.ipallowlist.sourcerange" in ln]
    assert len(allowlist) == 1, allowlist
    value = allowlist[0].split("sourcerange=", 1)[1].rstrip('"')
    assert "0.0.0.0/0" not in value, "an unset variable must deny, not admit the internet"
    for wide in ("172.18.0.0/16", "172.17.0.0/16", "172.16.0.0/12", "::/0"):
        assert wide not in value, f"{wide} in the allowlist permits everyone"


def test_the_met_allowlist_is_held_permissive_on_purpose():
    """The inverse assertion, and it is deliberate.

    `met-nets` still defaults to 0.0.0.0/0, so F5's enforcing half is open.
    That is epifanio's decision of 2026-12-03 on evidence from the access log
    that `seq-I2-real-client-ips` had just switched on, not an oversight:

    - real MET clients arrive from 10.112.4.0/24, which is in neither of the
      ranges originally named for this variable;
    - and /bokehplot and /metviz are EMBED entry points like the public /TSP,
      one of them observed in use by a MET Drupal site. If a site outside
      met.no embeds either, the iframe is fetched by the end user's browser
      from their own address, so an allowlist here blanks the plot there —
      invisibly, because curl reports 200 either way.

    This test exists so that closing it is a deliberate act with a diff,
    rather than someone reading the 0.0.0.0/0 as the old defect and quietly
    "fixing" it. Whoever sets MET_IP_RANGES changes this test and says what
    evidence they had. The query to gather it is in the compose comment.
    """
    traefik = _uncommented(_service_block("traefik"))
    allowlist = [ln for ln in traefik.splitlines() if "met-nets.ipallowlist.sourcerange" in ln]
    assert len(allowlist) == 1, allowlist
    assert "${MET_IP_RANGES:-0.0.0.0/0}" in allowlist[0], (
        "met-nets' default changed. If this is the deliberate enforcing step, "
        "update this test and record the evidence; see the compose comment for "
        "the log query that produces it."
    )
    # And it must still be ON the routes it is meant to protect, so that
    # setting the variable is all that enforcement takes.
    ncapp = _uncommented(_service_block("ncapp"))
    for router in ("routers.api-internal.middlewares", "routers.api.middlewares"):
        line = [ln for ln in ncapp.splitlines() if router in ln]
        assert len(line) == 1, (router, line)
        assert "met-nets" in line[0], f"{router} lost the allowlist it is supposed to carry"


def test_uvicorn_does_not_trust_a_caller_supplied_forwarded_for():
    """F6: with `--forwarded-allow-ips=*`, uvicorn trusts any peer and takes
    X-Forwarded-For's FIRST entry as the client — the end a caller writes. So
    every per-IP log line or decision the app made was forgeable with a
    header, which would have made WP-5's usage log fiction.

    Scoped to a network instead, uvicorn walks the list in reverse and takes
    the first untrusted hop.
    """
    ncapp = _uncommented(_service_block("ncapp"))
    flags = [ln for ln in ncapp.splitlines() if "--forwarded-allow-ips" in ln]
    assert len(flags) == 1, flags
    value = flags[0].split("--forwarded-allow-ips=", 1)[1].strip().rstrip("'")
    assert value != "*", "X-Forwarded-For is caller-controlled again"
    assert "*" not in value, value
    # --proxy-headers without a trusted list does nothing useful, and a
    # trusted list without --proxy-headers is not consulted at all.
    assert "--proxy-headers" in ncapp


def test_the_entrypoint_carries_no_literal_cookie_secret():
    """F7: `panel serve --cookie-secret my_super_safe_cookie_secret` sat in a
    public repository. Low impact while no Panel auth is configured, but it is
    what any future Panel auth or signed-cookie feature would rest on.

    Asserted on the `panel serve` line, not the whole file, so the prose
    explaining the variable does not trip it.
    """
    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    serve = [ln for ln in entrypoint.splitlines() if ln.strip().startswith("panel serve")]
    assert len(serve) == 1, "expected exactly one panel serve command"
    assert "my_super_safe_cookie_secret" not in serve[0]
    # No --cookie-secret flag AT ALL. PANEL_COOKIE_SECRET is the environment
    # variable Panel's serve command reads for this option, and Bokeh refuses
    # to start when the value arrives both ways: "Supply cookie secret either
    # using environment variable or via explicit argument, not both". The
    # first version of this fix passed both and put the Panel apps into a 502
    # crash loop. It is also better not to: a secret on a command line is
    # readable in `ps` by every process on the host.
    assert "--cookie-secret" not in serve[0], (
        "Panel reads PANEL_COOKIE_SECRET from the environment; passing the "
        "flag as well makes bokeh refuse to start"
    )
    # And nowhere else in the file as a FALLBACK — the failure mode that
    # would look fixed and not be. Comments excluded: the one above the guard
    # quotes the old value to say what it was, which is documentation.
    assert "my_super_safe_cookie_secret" not in _uncommented(entrypoint)
    # The variable still has to reach the process, or nothing sets the secret.
    assert "PANEL_COOKIE_SECRET" in _uncommented(entrypoint)


def test_production_has_no_fallback_cookie_secret():
    """A default here would defeat the point: Panel would start, pages would
    render, and the secret would be whatever the fallback says — the same bug
    with a different string in it, and invisible."""
    ncview = _service_block("ncview")
    line = [ln for ln in ncview.splitlines() if "PANEL_COOKIE_SECRET" in ln]
    assert len(line) == 1, line
    assert "${PANEL_COOKIE_SECRET}" in line[0], line[0]
    assert ":-" not in line[0], "no default: an unset secret must stop the start, not be papered over"


def test_the_entrypoint_refuses_to_start_without_a_cookie_secret():
    """And it must actually exit, not warn. Checked by running the guard's
    own logic rather than by reading it: a guard that only logs is the
    fallback above wearing a different hat."""
    import subprocess

    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    start = entrypoint.index('if [ -z "${PANEL_COOKIE_SECRET}" ]; then')
    guard = entrypoint[start : entrypoint.index("\nfi\n", start) + 4]

    # Production shape: no secret, no PANEL_AUTORELOAD -> must exit non-zero.
    prod = subprocess.run(
        ["bash", "-c", guard], capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "", "PANEL_AUTORELOAD": ""},
    )
    assert prod.returncode != 0, "an unset secret must stop production from starting"
    assert "PANEL_COOKIE_SECRET" in prod.stderr

    # Dev shape: no secret, but autoreload on -> must carry on.
    dev = subprocess.run(
        ["bash", "-c", guard + "\necho \"$PANEL_COOKIE_SECRET\""], capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "", "PANEL_AUTORELOAD": "1"},
    )
    assert dev.returncode == 0, dev.stderr
    assert dev.stdout.strip(), "dev must get a value, not an empty secret"

    # A secret already set -> untouched, in either shape.
    for autoreload in ("", "1"):
        kept = subprocess.run(
            ["bash", "-c", guard + "\necho \"$PANEL_COOKIE_SECRET\""], capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "sentinel", "PANEL_AUTORELOAD": autoreload},
        )
        assert kept.returncode == 0, kept.stderr
        assert kept.stdout.strip() == "sentinel"


def test_the_dev_compose_refuses_to_run_without_an_opt_in():
    """F12: metviz-host IS production and serves from this working tree, and
    `docker-compose.yml` publishes 6379/7000/8000 while setting
    DOWNLOAD_SIGNING_KEY to 'change-me-in-production'. A bare
    `docker compose up` here — one forgotten `-f` — exposes an
    unauthenticated Redis and switches the signing key under every in-flight
    download link.

    Nothing in a compose file can tell which host it is on, so the guard
    requires an opt-in that production does not have. Compose interpolates the
    whole file at load time, so no subcommand slips past it.
    """
    dev = (REPO / "docker-compose.yml").read_text()
    assert "${METVIZ_DEV:?" in dev, "the dev stack has no opt-in guard"
    # The message has to say what to do, or it is a puzzle rather than a guard.
    guard = dev[dev.index("${METVIZ_DEV:?") :]
    guard = guard[: guard.index("}")]
    for needed in ("docker-compose.prod.yml", "METVIZ_DEV=1", "production"):
        assert needed in guard, needed
    # And production must not accidentally satisfy it.
    assert "METVIZ_DEV" not in (REPO / "docker-compose.prod.yml").read_text()


def test_the_dangerous_dev_values_are_still_in_the_dev_file():
    """The guard is what makes the dev file safe to leave as it is. If someone
    'fixes' F12 by making the dev stack production-shaped instead, this test
    is where that choice gets noticed — and the guard would then be guarding
    nothing while still refusing to run."""
    dev = (REPO / "docker-compose.yml").read_text()
    assert "change-me-in-production" in dev
    assert '"6379:6379"' in dev


def test_the_revision_check_cannot_be_skipped():
    """A verification step you can skip is a verification step you will skip.

    This one was once gated on a build flag, and on 2026-12-04 the gate did
    not open: deploy.sh printed success while all three containers sat on
    images built by *compose* — which resolved ``build:`` on its own and moved
    the deploy tag onto an image it had built without ever calling
    ``build.sh``, so that image carried no revision label at all. Not one
    ``revision ...`` line was printed, and nothing noticed.

    The check therefore runs unconditionally — in particular it is not gated
    on whether anything was pulled, because the case where nothing needed
    pulling is exactly the case where a container can be left behind on a
    stale image. And because the observed failure was a check that never ran
    rather than one that answered wrongly, the script also counts what it
    checked and refuses to report success if that count falls short.
    """
    code = _uncommented((REPO / "docker" / "deploy.sh").read_text())

    # The loop that verifies must not sit inside a conditional on the flags.
    where = code.index("check_revision \"$svc\"")
    preceding = code[:where]
    for flag in ('if [ "$DO_PULL" = yes ]', 'if [ "$DO_PULL" = no ]'):
        if flag in preceding:
            opened = preceding.rindex(flag)
            assert preceding.count("\nfi", opened) > 0, (
                f"the revision check is gated on {flag}, so a deploy that does "
                f"not take that branch reports success unverified"
            )

    # And success is reachable only through a count of what was verified.
    assert "verified" in code and "expected" in code, (
        "deploy.sh does not count the services it verified, so a check that "
        "never runs is indistinguishable from a check that passed"
    )
    assert '-ne "$expected"' in code, "nothing compares the verified count to the expected one"


def test_the_revision_check_asks_all_three_questions():
    """Three questions, and no two of them imply each other.

    1. Is the container on the image the compose file pins? A recreate can
       leave a container alone, and an image can be present under an old id.
    2. Is that image the one the registry serves under this digest? The image
       id is a local fact; the repo digest is what ties it to the artifact the
       pipeline pushed, and it is the value written into the compose file.
    3. Does the commit the image claims belong to this history? A digest
       pinned by hand, or one built from a branch that never landed, is
       otherwise indistinguishable from the right one — and since a commit
       cannot contain the digest of an image built from itself, the strongest
       true statement is "an ancestor of HEAD", not "equal to HEAD".

    Dropping any one of the three leaves a way for the script to report
    success over a stack nobody verified, which is how it failed before.
    """
    code = _uncommented((REPO / "docker" / "deploy.sh").read_text())
    body = code[code.index("check_revision() {") : code.index("\n}", code.index("check_revision() {"))]

    assert "{{.Image}}" in body and "{{.Id}}" in body, (
        "check_revision does not compare the running container's image against "
        "the pinned one, so a container compose left alone would pass"
    )
    assert "pinned_ref" in body, (
        "check_revision does not read what the compose file pins, so it has "
        "nothing to hold the running image to"
    )
    assert "RepoDigests" in body, (
        "check_revision never checks the digest, so an image rebuilt locally "
        "under the same id would pass as the registry's artifact"
    )
    assert "image.revision" in body, "check_revision no longer reads the commit label"
    assert "merge-base --is-ancestor" in body, (
        "check_revision does not tie the image's commit to this history, so a "
        "hand-edited pin would serve and report success"
    )


def test_a_rollback_that_would_change_nothing_is_refused():
    """``--rollback`` is a one-shot lever, and the script has to say so.

    It goes back to the digests the compose file pinned before the current
    ones, which is the previous deployed generation because the pins live in
    git. When there is no earlier commit pinning a different set there is
    nothing to go back to — and left unguarded the script would reset to
    nothing, recreate onto the same images, pass all five smoke checks and
    print "rolled back and serving" having changed nothing at all. That is the
    worst possible answer during an incident, and it is what happened on
    2026-12-04 under the previous mechanism, when both anchor tags ended up
    naming one image.
    """
    code = _uncommented((REPO / "docker" / "deploy.sh").read_text())
    start = code.index('if [ "$MODE" = rollback ]')
    rollback = code[start : code.index("fetching", start)]

    assert "pinned_set" in rollback, (
        "the rollback path does not read the pins out of git history, so it "
        "has no way to name the previous generation"
    )
    assert "would change nothing" in rollback and "exit 1" in rollback, (
        "the rollback path does not refuse when no earlier commit pins a "
        "different image set; it would recreate and report a rollback it did "
        "not perform"
    )
    assert "git reset --hard" in rollback, (
        "the rollback path does not restore the commit that pins the previous "
        "digests, so the compose file would still name the bad one"
    )


def test_a_rollback_does_not_cross_the_pre_registry_boundary():
    """The era before the digests is not a rollback target, and that is a
    correctness point rather than tidiness.

    That compose file named a moving local tag, and the image behind the tag
    was built from a *merge* commit — which is not an ancestor of the commit
    that pinned the tag. Resetting onto it would therefore leave the revision
    check unable to answer, so the script would report a failed rollback over
    a stack that is in fact serving: the single worst answer available during
    an incident. Crossing that boundary is a deliberate revert by hand, and
    the refusal has to print the commands for it, because an operator reading
    that message is already in trouble.
    """
    code = (REPO / "docker" / "deploy.sh").read_text()
    start = code.index('if [ "$MODE" = rollback ]')
    rollback = code[start : code.index("fetching", start)]

    code_only = _uncommented(code)
    guard = code_only[code_only.index('if [ "$MODE" = rollback ]') :]
    guard = guard[: guard.index("fetching")]
    assert re.search(r'-n "\$candidate".*\|\| continue', guard), (
        "the rollback search does not skip a commit whose pinned set is empty, "
        "so it would reset onto the era before the registry and then report a "
        "failed rollback over a stack that is serving"
    )
    assert "metviz/ncview:production" in rollback, (
        "the refusal does not name the local images the way back actually "
        "uses, so it tells an operator to stop without telling them what they "
        "still have"
    )
    assert "up -d --force-recreate" in rollback, (
        "the refusal does not print the by-hand revert, so the one path out of "
        "that state is undocumented at the moment it is needed"
    )


def test_a_rollback_says_the_checkout_is_now_behind_main():
    """The one thing this rollback leaves untidy, said out loud.

    Rolling back moves the checkout to an earlier commit, so the default
    branch still carries the digest that failed. The next plain deploy
    fast-forwards and rolls straight back onto it. Nothing can fix that from
    the box — the revert belongs on the default branch — so the script's job
    is to say so at the moment it happens, not to leave an operator to
    discover it on the next deploy.
    """
    code = (REPO / "docker" / "deploy.sh").read_text()
    assert "BEHIND origin/main" in code, (
        "a successful rollback does not warn that the default branch still "
        "pins the failed digest and the next deploy will re-apply it"
    )


def _traefik_rendered_snippet() -> str:
    """The python `traefik_rendered` pipes `compose config` into, lifted out of
    deploy.sh so it can be run on a crafted input.

    Reading the shipped code rather than a copy of it is the point: the thing
    that broke here was a one-character escaping difference, and a
    reimplementation in the test would have been written with the fix in it.
    """
    deploy = (REPO / "docker" / "deploy.sh").read_text()
    body = deploy[deploy.index("traefik_rendered() {") :]
    start = body.index("python3 -c '") + len("python3 -c '")
    return body[start : body.index("'\n}", start)]


def test_the_traefik_comparison_unescapes_what_compose_escapes():
    """Otherwise the comparison reports a difference on every deploy.

    ``docker compose config`` prints a value as it is *written* — escaping and
    all — while the container carries the value compose actually *applied*, and
    compose turns ``$$`` into a literal ``$``. The dashboard's basicauth label
    is a bcrypt hash, which is almost entirely ``$`` separators, so the two
    sides could never agree on it: ``$$2y$$05$$…`` against ``$2y$05$…``.

    The script then recreated traefik on every deploy and announced that the
    running container did not match the file. That is not a harmless false
    alarm: a control that always says "changed" can never say that something
    changed, so the comparison this test guards had silently stopped carrying
    information. Seen on 2026-12-04, on a deploy that recreated traefik with
    nothing about traefik having changed.
    """
    import json as _json
    import subprocess

    escaped = "admin:$$2y$$05$$WI5CHkUkQs4hJVr.iF9.suZO"
    rendered = {
        "services": {
            "traefik": {
                "image": "traefik:v3.7.5",
                "command": ["--providers.docker=true"],
                "labels": {
                    "traefik.http.middlewares.traefik-auth.basicauth.users": escaped,
                    "traefik.enable": "true",
                    "com.example.ignored": "$$keep-out",
                },
                "logging": {"driver": "json-file", "options": {"max-size": "50m"}},
            }
        }
    }
    out = subprocess.run(
        ["python3", "-c", _traefik_rendered_snippet()],
        input=_json.dumps(rendered), capture_output=True, text=True, check=True,
    ).stdout
    got = _json.loads(out)

    users = got["labels"]["traefik.http.middlewares.traefik-auth.basicauth.users"]
    assert users == "admin:$2y$05$WI5CHkUkQs4hJVr.iF9.suZO", (
        f"the rendered side still carries compose's escaping ({users!r}), so it "
        f"can never equal the value the running container has"
    )
    # And the rest of the normalisation still holds: only traefik.* labels.
    assert "com.example.ignored" not in got["labels"]
    assert got["log_driver"] == "json-file" and got["log_options"] == {"max-size": "50m"}


def test_the_compose_file_really_does_escape_a_dollar():
    """Guards the test above from passing vacuously.

    If the basicauth hash ever left the compose file, the escaping test would
    still pass on its crafted input while proving nothing about this stack. The
    two together say: production has an escaped value, and the comparison
    accounts for escaping.
    """
    compose = (REPO / "docker-compose.prod.yml").read_text()
    assert "$$" in compose, (
        "no value in the production compose file is escaped any more, so the "
        "escaping test above no longer describes this stack"
    )
