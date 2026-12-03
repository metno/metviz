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

"""Every site configured to embed MetViz must also be allowed to frame it.

These are two separate lists — brand files select a theme, frame-ancestors
decides who may embed at all — and they drifted apart once already: five of
the ten sites were themed but could not frame the app, because the policy
allowed only *.met.no.
"""

from __future__ import annotations

import glob
import json
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def configured_origins() -> set[str]:
    origins: set[str] = set()
    for path in glob.glob(str(REPO / "ncapp" / "app" / "brands" / "*.json")):
        origins |= set(json.loads(pathlib.Path(path).read_text()).get("origins", []))
    return origins


def frame_ancestor_sources() -> list[str]:
    compose = (REPO / "docker-compose.prod.yml").read_text()
    match = re.search(r"contentSecurityPolicy=frame-ancestors \$\{FRAME_ANCESTORS:-(.*?)\}\"", compose)
    assert match, "could not find the frame-ancestors default in docker-compose.prod.yml"
    return match.group(1).split()


def _covers(source: str, origin: str) -> bool:
    """Does one frame-ancestors source admit this origin, as a browser reads it?"""
    host = source.removeprefix("https://")
    if host.startswith("*."):
        suffix = host[1:]  # "*.met.no" -> ".met.no"
        # A wildcard matches subdomains only, never the bare domain.
        return origin.endswith(suffix) or (origin.startswith("*.") and origin[1:].endswith(suffix))
    return origin == host


@pytest.mark.parametrize("origin", sorted(configured_origins()))
def test_every_configured_origin_may_frame_us(origin):
    sources = frame_ancestor_sources()
    assert any(_covers(s, origin) for s in sources), (
        f"{origin} has a brand but cannot frame MetViz; add it to frame-ancestors"
    )


def test_policy_is_not_wide_open():
    sources = frame_ancestor_sources()
    assert "*" not in sources
    assert "https://*" not in sources
    assert "'self'" in sources


def test_every_source_is_https():
    for source in frame_ancestor_sources():
        if source.startswith("'"):
            continue
        assert source.startswith("https://"), source


def test_wildcard_entries_also_list_their_bare_domain():
    """A wildcard does not admit its own apex, so sios-svalbard.org needs both."""
    sources = frame_ancestor_sources()
    for source in sources:
        host = source.removeprefix("https://")
        if host.startswith("*."):
            assert f"https://{host[2:]}" in sources, f"{host} listed without its bare domain"
