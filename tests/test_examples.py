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

"""The Search Catalog's example datasets, and the link that reaches it.

The offline tests pin the shape of the list. The ``network`` one is the test
that actually matters and the reason this data moved out of the app: it
fetches every entry and asserts the ``featureType`` the file declares is the
one its label claims. A dead entry had sat in this list pointing at a
collection that no longer exists, and nothing anywhere said so.
"""

from __future__ import annotations

import re

import pytest
from common.examples import EXAMPLE_RESOURCES

#: Label prefix -> the CF featureType the dataset must declare.
GROUPS = {
    "Time series profile — ": "timeSeriesProfile",
    "Time series — ": "timeSeries",
    "Profile — ": "profile",
    "Trajectory — ": "trajectory",
}


def _group_of(label: str) -> str:
    # Longest prefix first: "Time series profile" also starts with "Time series".
    for prefix in sorted(GROUPS, key=len, reverse=True):
        if label.startswith(prefix):
            return GROUPS[prefix]
    raise AssertionError(f"label names no featureType group: {label!r}")


def test_every_label_names_a_feature_type_group():
    for label in EXAMPLE_RESOURCES:
        _group_of(label)


def test_every_group_has_at_least_two_live_examples():
    """One example per type is a demo that breaks the moment that dataset
    moves; these are what anyone showing MetViz reaches for."""
    counts: dict[str, int] = {}
    for label in EXAMPLE_RESOURCES:
        counts[_group_of(label)] = counts.get(_group_of(label), 0) + 1
    for feature_type in set(GROUPS.values()):
        assert counts.get(feature_type, 0) >= 2, f"{feature_type}: {counts.get(feature_type, 0)}"


def test_the_urls_are_https_and_distinct():
    urls = list(EXAMPLE_RESOURCES.values())
    assert len(set(urls)) == len(urls), "the same dataset is offered twice"
    for url in urls:
        assert url.startswith("https://"), url
        # validate_dataset_url refuses anything else, so an http:// entry here
        # would be offered and then rejected on click.
        assert " " not in url


def test_the_dead_obs_temp_collection_is_gone():
    """arcticdata/met.no/obs-temp 404s -- the catalog, not just the file. It
    was offered as "Time Series Profile 2" until 2026-12-04."""
    for url in EXAMPLE_RESOURCES.values():
        assert "obs-temp" not in url


def test_labels_are_specific_enough_to_tell_apart():
    """"Time Series 1" and "Time Series 2" told a user nothing about which
    dataset they were about to open."""
    for label in EXAMPLE_RESOURCES:
        tail = re.sub(r"^.*— ", "", label)
        assert len(tail) > 3, label
        assert not re.fullmatch(r"\d+", tail), label


@pytest.mark.network
@pytest.mark.parametrize("label,url", sorted(EXAMPLE_RESOURCES.items()))
def test_each_example_is_live_and_is_the_type_its_label_claims(label, url):
    """Fetches the DAS. Marked network: deselected by default, run with
    ``pytest -m network`` when the list is touched or looks stale."""
    import urllib.request

    with urllib.request.urlopen(f"{url}.das", timeout=60) as response:
        assert response.status == 200, label
        das = response.read().decode("utf-8", "replace")

    match = re.search(r'featureType\s+"([^"]+)"', das)
    assert match, f"{label}: no featureType in the DAS"
    assert match.group(1) == _group_of(label), (
        f"{label}: declares {match.group(1)!r}, label says {_group_of(label)!r}"
    )


# --------------------------------------------------------------------------
# the link from TSP to the catalog


def test_app_url_is_absolute_and_carries_the_panel_prefix(monkeypatch):
    """``/Catalog`` is served at ``/panel/Catalog``: docker-compose mounts
    ``metviz/catalog`` as ``/Catalog`` inside a server running under that
    prefix. TSP linked to the unprefixed path, which 404s."""
    import common.panel_assets as pa

    monkeypatch.setattr(pa, "_ASSET_BASE", "https://metviz.met.no/panel/assets")
    assert pa.app_url("Catalog") == "https://metviz.met.no/panel/Catalog"
    assert pa.app_url("/Catalog") == "https://metviz.met.no/panel/Catalog"


def test_app_url_falls_back_root_relative_in_dev(monkeypatch):
    """Dev serves the apps from the root, so there is no prefix to add."""
    import common.panel_assets as pa

    monkeypatch.setattr(pa, "_ASSET_BASE", "")
    assert pa.app_url("Catalog") == "/Catalog"


def test_tsp_links_to_the_catalog_through_app_url():
    """A root-relative href is wrong twice over here: it misses the prefix,
    and because TSP is EMBEDDED it resolves against the embedding site --
    cvl.eo.esa.int would be asked for our catalogue."""
    import pathlib

    source = (pathlib.Path(__file__).resolve().parent.parent / "metviz" / "TSP" / "main.py").read_text()
    assert 'app_url("Catalog")' in source
    assert "href='/Catalog'" not in source
