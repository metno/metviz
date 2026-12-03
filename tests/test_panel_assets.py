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

"""The ipywidgets bridge must load its assets from us, not from cdnjs."""

from __future__ import annotations

import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def bridge(monkeypatch):
    """A stand-in for ipywidgets_bokeh.widget.IPyWidget with the CDN defaults."""
    import sys
    import types

    from common import panel_assets

    class IPyWidget:
        __javascript__ = ["https://cdnjs.cloudflare.com/ajax/libs/require.js/2.3.4/require.min.js"]
        __css__ = ["https://cdnjs.cloudflare.com/ajax/libs/font-awesome/4.5.0/css/font-awesome.css"]

    module = types.ModuleType("ipywidgets_bokeh.widget")
    module.IPyWidget = IPyWidget
    pkg = types.ModuleType("ipywidgets_bokeh")
    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh", pkg)
    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh.widget", module)
    return panel_assets, IPyWidget


def _configure(monkeypatch, panel_assets, *, cdn_root, asset_base):
    monkeypatch.setattr(panel_assets, "_PANEL_CDN_ROOT", cdn_root)
    monkeypatch.setattr(panel_assets, "_ASSET_BASE", asset_base)


def test_assets_are_repointed_at_our_own_origin(bridge, monkeypatch):
    panel_assets, widget = bridge
    _configure(
        monkeypatch,
        panel_assets,
        cdn_root="https://metviz.met.no/panel/panel-cdn/",
        asset_base="https://metviz.met.no/panel/assets",
    )
    assert panel_assets.localise_ipywidget_assets() is True

    everything = widget.__javascript__ + widget.__css__
    assert everything, "nothing was set"
    for url in everything:
        assert url.startswith("https://metviz.met.no/"), url
        assert "cdnjs" not in url and "cdn.holoviz.org" not in url
    # Font Awesome 5 needs the v4 shim: the bridge's markup uses v4 class names.
    assert any("v4-shims" in url for url in widget.__css__)
    assert any("require.min.js" in url for url in widget.__javascript__)


def test_urls_are_absolute(bridge, monkeypatch):
    """Embedded pages resolve relative URLs against the embedding site."""
    panel_assets, widget = bridge
    _configure(
        monkeypatch,
        panel_assets,
        cdn_root="https://metviz.met.no/panel/panel-cdn/",
        asset_base="https://metviz.met.no/panel/assets",
    )
    panel_assets.localise_ipywidget_assets()
    for url in widget.__javascript__ + widget.__css__:
        assert "://" in url, f"relative URL would break when embedded: {url}"


def test_unconfigured_leaves_the_cdn_defaults_alone(bridge, monkeypatch):
    """Misconfiguration must fall back to the CDN, not to a broken URL."""
    panel_assets, widget = bridge
    before_js = list(widget.__javascript__)
    before_css = list(widget.__css__)
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base="")

    assert panel_assets.localise_ipywidget_assets() is False
    assert widget.__javascript__ == before_js
    assert widget.__css__ == before_css


def test_a_rootless_url_is_rejected(bridge, monkeypatch):
    """An empty PUBLIC_HOST yields 'https:///...'; that must not be used."""
    panel_assets, widget = bridge
    before = list(widget.__javascript__)
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base="/panel/assets")
    panel_assets.localise_ipywidget_assets()
    assert widget.__javascript__ == before


def test_missing_bridge_is_not_an_error(monkeypatch):
    """ipywidgets_bokeh absent simply means nothing references the CDN."""
    import sys

    from common import panel_assets

    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh.widget", None)
    assert panel_assets.localise_ipywidget_assets() is False


def test_requirejs_is_vendored():
    """It has no local copy in any installed package, so we ship one."""
    vendored = REPO / "metviz" / "assets" / "vendor" / "require.min.js"
    assert vendored.is_file()
    assert vendored.stat().st_size > 10_000
    assert "requirejs" in vendored.read_text(errors="ignore")[:200]


def test_every_app_localises_its_assets():
    """All four served apps must call it, or one of them keeps using the CDN."""
    for app in ("TSP", "trj", "catalog", "OGC_client"):
        source = (REPO / "metviz" / app / "main.py").read_text()
        assert "localise_ipywidget_assets()" in source, app
