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

"""Production must not read the working tree while it is running.

The stack is bind-mounted straight from a git checkout, so anything that
re-reads files at request time turns `git pull` into an unannounced — and
half-applied — deploy. That is not hypothetical: a branch switch once took
every HTML page to 500 because Jinja picked up new templates while the Python
modules stayed as they were.
"""

from __future__ import annotations

import pathlib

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
