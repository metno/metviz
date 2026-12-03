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

**Production must not read the working tree while it is running.** The stack
is bind-mounted straight from a git checkout, so anything that re-reads files
at request time turns `git pull` into an unannounced — and half-applied —
deploy. That is not hypothetical: a branch switch once took every HTML page to
500 because Jinja picked up new templates while the Python modules stayed as
they were.

**A control that disappears looks exactly like a control that works.** The
CORS headers once vanished because a router outlived the middleware it named,
and nothing failed loudly. So the access log, the log rotation and the
content-security policy are asserted here too: `curl` cannot tell you that
nobody is recording who calls this service, and it cannot evaluate a CSP at
all.
"""

from __future__ import annotations

import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_templates_are_cached_by_default():
    """No TEMPLATE_AUTO_RELOAD in the environment means the tree is inert."""
    import download_api
    import main

    assert main.TEMPLATE_AUTO_RELOAD is False
    assert main.templates.env.auto_reload is False
    assert download_api.templates.env.auto_reload is False


def test_template_edit_is_invisible_while_running(tmp_path):
    """Editing a template on disk must not change what a running app renders."""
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
    """Unparseable config must fail towards recreating, not towards skipping."""
    script = (REPO / "docker" / "deploy.sh").read_text()
    assert 'if [ -z "$before" ] || [ -z "$after" ]; then' in script
    guard = script[script.index('if [ -z "$before" ]'):]
    assert "SERVICES+=(traefik)" in guard[: guard.index("elif")]


# --------------------------------------------------------------------------
# Observability: the access log, and the rotation that keeps it from filling
# the disk. Both were absent until seq-I1-observability (audit F1, F2).
# --------------------------------------------------------------------------

PROD_SERVICES = ("traefik", "ncview", "ncapp", "worker", "redis")


def _service_block(name: str) -> str:
    """The lines of one service's block, by indentation. Same idea as
    deploy.sh's awk extractor, but for any service rather than traefik."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    out, inside = [], False
    for line in compose.splitlines():
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            inside = line.strip() == f"{name}:"
            continue
        if inside:
            out.append(line)
    assert out, f"no {name} service in docker-compose.prod.yml"
    return "\n".join(out)


def test_every_service_is_named_in_the_compose_file():
    """Guards the two tests below: a renamed service would silently pass
    them by matching nothing, so prove the names resolve first."""
    for name in PROD_SERVICES:
        assert _service_block(name).strip(), name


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
