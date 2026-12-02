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

"""Per-site branding: registry loading and request-to-brand resolution."""

from __future__ import annotations

import json

import pytest


class FakeRequest:
    """Enough of a Starlette request for brand resolution."""

    def __init__(self, headers=None, query=None):
        self.headers = headers or {}
        self.query_params = query or {}


@pytest.fixture
def two_brands(tmp_path, monkeypatch):
    """A registry with the real ADC default plus a second site to select between."""
    import branding

    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / "adc.json").write_text(
        json.dumps(
            {
                "key": "adc",
                "default": True,
                "product": "Arctic Data Centre",
                "org": "MET Norway",
                "org_url": "https://www.met.no",
                "origins": ["met.no", "*.met.no"],
                "colors": {"header_background": "#003366"},
            }
        )
    )
    (brands_dir / "demo.json").write_text(
        json.dumps(
            {
                "key": "demo",
                "product": "Demo Data Portal",
                "org": "Demo Institute",
                "org_url": "https://demo.example.org",
                "origins": ["demo.example.org", "*.demo.example.org"],
                "colors": {"header_background": "#7a1f3d"},
            }
        )
    )
    monkeypatch.setattr(branding, "_BRANDS_DIR", brands_dir)
    brands, default = branding._load()
    monkeypatch.setattr(branding, "BRANDS", brands)
    monkeypatch.setattr(branding, "DEFAULT_BRAND", default)
    exact, suffix = branding._build_origin_index(brands)
    monkeypatch.setattr(branding, "_EXACT", exact)
    monkeypatch.setattr(branding, "_SUFFIX", suffix)
    return branding


def test_registry_loads_both_brands(two_brands):
    assert sorted(two_brands.BRANDS) == ["adc", "demo"]
    assert two_brands.DEFAULT_BRAND.key == "adc"


@pytest.mark.parametrize(
    "headers,query,expected",
    [
        ({}, {}, "adc"),  # nothing to go on
        ({"origin": "https://www.met.no"}, {}, "adc"),
        ({"origin": "https://demo.example.org"}, {}, "demo"),
        ({"referer": "https://sub.demo.example.org/page"}, {}, "demo"),  # wildcard
        ({"host": "demo.example.org"}, {}, "demo"),
        ({"origin": "https://nowhere.invalid"}, {}, "adc"),  # unknown -> default
        ({"origin": "https://www.met.no"}, {"brand": "demo"}, "demo"),  # query wins
        ({"origin": "https://met.no", "referer": "https://demo.example.org/x"}, {}, "adc"),  # origin beats referer
        ({}, {"brand": "nope"}, "adc"),  # unknown key falls through
    ],
)
def test_resolution_precedence(two_brands, headers, query, expected):
    assert two_brands.resolve_brand(FakeRequest(headers, query)).key == expected


def test_brands_carry_their_own_colours(two_brands):
    assert two_brands.BRANDS["adc"].color("header_background") == "#003366"
    assert two_brands.BRANDS["demo"].color("header_background") == "#7a1f3d"
    # A colour the brand does not set falls back rather than raising.
    assert two_brands.BRANDS["demo"].color("link") == "#005499"


def test_resolution_never_raises(two_brands):
    """These pages are often already reporting an error; branding must not add one."""

    class Broken:
        @property
        def query_params(self):
            raise RuntimeError("boom")

    assert two_brands.resolve_brand(Broken()).key == "adc"


def test_malformed_brand_file_is_skipped(tmp_path, monkeypatch):
    import branding

    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / "broken.json").write_text("{not json")
    (brands_dir / "nokey.json").write_text(json.dumps({"product": "No key"}))
    (brands_dir / "ok.json").write_text(
        json.dumps({"key": "ok", "default": True, "product": "P", "org": "O", "org_url": "https://o.test"})
    )
    monkeypatch.setattr(branding, "_BRANDS_DIR", brands_dir)
    brands, default = branding._load()
    assert sorted(brands) == ["ok"]
    assert default.key == "ok"


def test_empty_registry_falls_back_to_builtin(tmp_path, monkeypatch):
    """A deployment with no brand files still renders rather than crashing."""
    import branding

    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(branding, "_BRANDS_DIR", empty)
    brands, default = branding._load()
    assert default.key == "adc"
    assert default.product == "Arctic Data Centre"


def test_missing_logo_gives_text_only_header(tmp_path, monkeypatch):
    import branding

    monkeypatch.setattr(branding, "_ASSETS_DIR", tmp_path / "absent")
    branding._logo_data_uri.cache_clear()
    brand = branding.Brand(key="x", product="P", org="O", org_url="https://o.test", logo="nope.png")
    assert brand.logo_data_uri is None
    branding._logo_data_uri.cache_clear()


def test_licence_details_are_not_per_brand():
    """They describe the software, so they appear whichever site is embedding."""
    import branding

    g = branding.template_globals()
    assert g["brand_license"] == "GNU GPL v3.0"
    assert g["brand_source_url"] == "https://github.com/metno/metviz"
    assert "MET Norway" in g["brand_copyright"]
