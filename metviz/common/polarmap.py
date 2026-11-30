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

"""Shared map projection helpers for the TSP and TRJ apps.

Provides two projections:

* **Polar stereographic** (EPSG:3996) — centred on the North Pole with the
  standard parallel at 75 °N; backed by a GEBCO WMS layer.  Best for Arctic
  and high-latitude datasets.
* **Web Mercator** — the standard Leaflet / OpenStreetMap CRS (EPSG:3857)
  with no special configuration needed.  Best for mid-latitude datasets such
  as Canadian snow-survey stations.
"""

from __future__ import annotations

import math

import numpy as np

GEBCO_POLAR_STEREO_NORTH_CRS: dict = {
    "name": "EPSG:3996",
    "custom": True,
    "proj4def": (
        "+proj=stere +lat_0=90 +lat_ts=75 +lon_0=0 "
        "+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs +type=crs"
    ),
    "origin": [0.0, -1935824.39],
    "bounds": [[-3333793.82, -3368075.98], [3333793.82, 3368075.98]],
    "resolutions": [
        16384.0, 8192.0, 4096.0, 2048.0, 1024.0,
        512.0, 256.0, 128.0, 64.0, 32.0,
    ],
}


def gebco_north_wms_layer():
    """Return a configured ``WMSLayer`` for GEBCO's north polar view.

    The import of ``ipyleaflet`` is deferred so this module can be imported
    in the test environment where ipyleaflet is not installed.
    """
    from ipyleaflet import WMSLayer  # noqa: PLC0415

    return WMSLayer(
        url=(
            "https://wms.gebco.net/2024/north-polar/mapserv"
            "?request=getcapabilities&service=wms&version=1.3.0"
        ),
        layers="GEBCO_NORTH_POLAR_VIEW_ICE_2024",
        format="image/png",
        transparent=True,
        min_zoom=0,
        attribution="GEBCO",
        crs=GEBCO_POLAR_STEREO_NORTH_CRS,
    )


def mercator_fit_view(
    points: list[list[float]],
) -> tuple[tuple[float, float], int]:
    """Return ``(center, zoom)`` framing *points* on a Web Mercator / OSM map.

    *points* is a list of ``[lat, lon]`` pairs (degrees).  Pairs with
    non-finite coordinates are ignored.  Falls back to ``((0, 0), 2)`` when
    no valid points are present.
    """
    valid = [(la, lo) for la, lo in points if np.isfinite(la) and np.isfinite(lo)]
    if not valid:
        return (0.0, 0.0), 2
    lats = [la for la, _ in valid]
    lons = [lo for _, lo in valid]
    center = (
        (max(lats) + min(lats)) / 2.0,
        (max(lons) + min(lons)) / 2.0,
    )
    span = max(max(lats) - min(lats), max(lons) - min(lons), 0.001)
    zoom = max(1, min(10, int(math.log2(360.0 / span))))
    return center, zoom
