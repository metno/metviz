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

"""Norwegian land/coastline basemap (mainland, Svalbard, Jan Mayen).

Natural Earth 10m land clipped to the Norway+Svalbard region (EPSG:4326),
bundled with the package. Rendered as a Leaflet GeoJSON vector layer it
reprojects into any map CRS — including UPS North, which has no tile basemap.
"""

from __future__ import annotations

import json
from pathlib import Path

_LAND_PATH = Path(__file__).parent / "norway_svalbard_land.geojson"


def land_geojson() -> dict:
    """Return the Norwegian land FeatureCollection (a single MultiPolygon)."""
    return json.loads(_LAND_PATH.read_text())
