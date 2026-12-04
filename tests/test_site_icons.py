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

"""The tab icon, on each of the three kinds of page that can carry one.

They are three different mechanisms, which is the point of testing them
separately:

* the Panel app pages take theirs from ``app_favicon`` in the document's
  template variables, because Panel's own fallback is a relative URL that
  404s under the ``/panel`` prefix;
* ncapp's own pages declare a data URI from the BRAND, so a page embedded by
  another site does not show ADC's icon above that site's name;
* everything else falls back to ``/favicon.ico`` at the origin, which ncapp
  serves and which the public router must carry.
"""

from __future__ import annotations

import pathlib

import pytest
from common.panel_assets import asset_url, set_app_icons

REPO = pathlib.Path(__file__).resolve().parent.parent
ASSETS = REPO / "metviz" / "assets"


# --------------------------------------------------------------------------
# the files


@pytest.mark.parametrize("name", ["favicon.ico", "apple-touch-icon.png"])
def test_the_icon_files_are_shipped(name):
    assert (ASSETS / name).is_file(), f"{name} missing from metviz/assets"


def test_the_ico_carries_the_sizes_browsers_choose_from():
    """A single-size .ico gets rescaled by the browser and looks soft in the
    tab. Three sizes is what the format is for."""
    Image = pytest.importorskip("PIL.Image", reason="Pillow not installed")
    with Image.open(ASSETS / "favicon.ico") as im:
        assert {(16, 16), (32, 32), (48, 48)} <= set(im.info["sizes"])


def test_the_icons_are_square():
    """The source logo is 125x118. Browsers do not letterbox a favicon, they
    stretch it, so the padding to square has to happen here."""
    Image = pytest.importorskip("PIL.Image", reason="Pillow not installed")
    with Image.open(ASSETS / "apple-touch-icon.png") as im:
        assert im.size == (180, 180)


# --------------------------------------------------------------------------
# the Panel apps


class _Doc:
    def __init__(self):
        self.template_variables: dict[str, str] = {}


def test_set_app_icons_fills_both_template_variables():
    doc = _Doc()
    assert set_app_icons(doc) is True
    assert doc.template_variables["app_favicon"] == asset_url("favicon.ico")
    assert doc.template_variables["apple_icon"] == asset_url("apple-touch-icon.png")


def test_the_favicon_url_is_absolute_in_production(monkeypatch):
    """Root-relative is wrong twice over for these apps -- it misses the
    /panel prefix AND, because the apps are embedded, resolves against the
    embedding site. Same hazard asset_url exists for."""
    import common.panel_assets as pa

    monkeypatch.setattr(pa, "_ASSET_BASE", "https://metviz.met.no/panel/assets")
    doc = _Doc()
    pa.set_app_icons(doc)
    assert doc.template_variables["app_favicon"] == "https://metviz.met.no/panel/assets/favicon.ico"
    assert not doc.template_variables["app_favicon"].startswith("/")


def test_set_app_icons_never_raises_without_a_document():
    """Imported outside a session -- tests, tooling -- it must be a no-op
    rather than an import-time crash in a directory app."""
    assert set_app_icons(None) is False


def test_every_panel_app_sets_its_icons():
    """All four apps, or the one that forgot has a blank tab. They are
    separate entry points with no shared bootstrap beyond these calls."""
    for app in ("TSP", "trj", "catalog", "OGC_client"):
        source = (REPO / "metviz" / app / "main.py").read_text()
        assert "set_app_icons()" in source, app


def test_app_url_points_at_our_own_host(monkeypatch):
    import common.panel_assets as pa

    monkeypatch.setattr(pa, "_ASSET_BASE", "https://metviz.met.no/panel/assets")
    assert pa.app_url("Catalog") == "https://metviz.met.no/panel/Catalog"
    assert pa.app_url("/Catalog") == "https://metviz.met.no/panel/Catalog"


# --------------------------------------------------------------------------
# ncapp: the routes and the brand-aware link


def test_ncapp_serves_both_icons():
    import main as ncapp_main
    from fastapi.testclient import TestClient

    client = TestClient(ncapp_main.app)
    for path, media in (("/favicon.ico", "image/x-icon"), ("/apple-touch-icon.png", "image/png")):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["content-type"] == media
        assert r.headers["cache-control"] == "public, max-age=86400"
        assert len(r.content) > 0


def test_the_ncapp_pages_declare_the_brand_icon_not_adc():
    """These pages already carry the embedding site's name and colours, so
    the tab must not say ADC above another organisation's header."""
    for name in ("download.html", "processing.html", "status.html", "index.html"):
        source = (REPO / "ncapp" / "app" / "templates" / name).read_text()
        assert "{{ brand.icons(b) }}" in source, name


def test_the_icon_paths_are_on_the_public_router():
    """Behind the met-nets catch-all these 404 for most visitors the moment
    MET_IP_RANGES is ever set -- and the browser asking is the visitor's, on
    every page of every embedding site."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    rule = [ln for ln in compose.splitlines() if "api-public.rule" in ln]
    assert len(rule) == 1
    assert "Path(`/favicon.ico`)" in rule[0]
    assert "Path(`/apple-touch-icon.png`)" in rule[0]
    # Exact Path, not PathPrefix: these are two files.
    assert "PathPrefix(`/favicon.ico`)" not in rule[0]
