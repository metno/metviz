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

"""Helpers for trajectory datasets: extract the track, its bounds, and a couple
of summary stats. Kept free of any map/UI dependency so apps can reuse them.
"""

from __future__ import annotations

import numpy as np
import xarray as xr

_LAT_NAMES = ("latitude", "lat", "Latitude", "LATITUDE", "lat_obs", "y")
_LON_NAMES = ("longitude", "lon", "Longitude", "LONGITUDE", "lon_obs", "x")
_LAT_UNITS = ("degrees_north", "degree_north", "degree_N", "degrees_N", "degreeN", "degreesN")
_LON_UNITS = ("degrees_east", "degree_east", "degree_E", "degrees_E", "degreeE", "degreesE")

# CF/NetCDF fill sentinel (same constant as dataprep.FILL_VALUE, duplicated to
# keep this module import-free from the rest of common/).
_FILL_VALUE = 9.96921e36


def _find_var(
    ds: xr.Dataset, names: tuple[str, ...], standard_name: str, units: tuple[str, ...]
) -> str | None:
    # CF attributes first (standard_name, then units), then well-known names.
    for attr, wanted in (("standard_name", (standard_name,)), ("units", units)):
        for name, var in ds.variables.items():
            if var.attrs.get(attr) in wanted:
                return name
    for name in names:
        if name in ds.variables:
            return name
    return None


def latlon_names(ds: xr.Dataset) -> tuple[str | None, str | None]:
    """Return the (latitude, longitude) variable names present in *ds*, or None."""
    return (
        _find_var(ds, _LAT_NAMES, "latitude", _LAT_UNITS),
        _find_var(ds, _LON_NAMES, "longitude", _LON_UNITS),
    )


def trajectory_dim(ds: xr.Dataset, time_dim: str = "time") -> str | None:
    """Return the CF instance dimension (e.g. ``trajectory``), or None.

    That is the dimension of the ``cf_role = trajectory_id`` variable, falling
    back to any non-time dimension of the latitude variable (CF orthogonal /
    incomplete multidimensional layout, ``lat(trajectory, time)``).
    """
    for var in ds.variables.values():
        if var.attrs.get("cf_role") == "trajectory_id" and var.ndim == 1:
            return var.dims[0]
    lat_name, _ = latlon_names(ds)
    if lat_name is not None:
        extra = [d for d in ds[lat_name].dims if d != time_dim]
        if len(extra) == 1:
            return extra[0]
    return None


def select_trajectory(ds: xr.Dataset, index: int = 0, time_dim: str = "time") -> xr.Dataset:
    """Collapse the instance dimension so every variable is 1-D along *time_dim*.

    Single-trajectory files (no instance dimension) are returned unchanged.
    """
    dim = trajectory_dim(ds, time_dim)
    if dim is None or dim == time_dim or dim not in ds.dims:
        return ds
    return ds.isel({dim: index})


def trajectory_labels(ds: xr.Dataset, time_dim: str = "time") -> list[str]:
    """Return one display label per trajectory (a single label if there is no
    instance dimension). Uses the ``cf_role = trajectory_id`` values when
    present, otherwise the instance coordinate; duplicates get an index suffix.
    """
    dim = trajectory_dim(ds, time_dim)
    if dim is None or dim == time_dim or dim not in ds.dims:
        return ["trajectory"]
    ids = next(
        (
            var.values
            for var in ds.variables.values()
            if var.attrs.get("cf_role") == "trajectory_id" and var.dims == (dim,)
        ),
        ds[dim].values if dim in ds.variables else range(ds.sizes[dim]),
    )
    labels = [
        (v.decode(errors="replace") if isinstance(v, bytes) else str(v)).strip() or f"{dim} {i}"
        for i, v in enumerate(ids)
    ]
    if len(set(labels)) < len(labels):
        labels = [f"{label} [{i}]" for i, label in enumerate(labels)]
    return labels


def drop_missing_positions(ds: xr.Dataset, time_dim: str = "time") -> xr.Dataset:
    """Drop time steps whose position is missing (NaN padding or CF fill value).

    Handles both NaN-padded CF incomplete multidimensional layout and raw
    fill-value sentinels (9.96921e36) that were not decoded by xarray.
    """
    lat_name, lon_name = latlon_names(ds)
    if lat_name is None or lon_name is None or time_dim not in ds.dims:
        return ds
    if ds[lat_name].dims != (time_dim,) or ds[lon_name].dims != (time_dim,):
        return ds
    lats = ds[lat_name].values.astype(float)
    lons = ds[lon_name].values.astype(float)
    lats[lats == _FILL_VALUE] = np.nan
    lons[lons == _FILL_VALUE] = np.nan
    valid = np.isfinite(lats) & np.isfinite(lons)
    return ds if valid.all() else ds.isel({time_dim: valid})


def fit_view(
    points: list[list[float]],
    proj4def: str,
    resolutions: list[float],
    size_px: tuple[int, int] = (600, 400),
    padding: float = 0.8,
) -> tuple[tuple[float, float], int] | None:
    """Return ``((lat, lon), zoom)`` framing *points* on a map in a projected CRS.

    The extent is measured in the map projection (*proj4def*), so it stays
    correct near the pole where lat/lon boxes are meaningless. *zoom* indexes
    *resolutions* (metres per pixel, coarsest first, as in Proj4Leaflet): the
    finest level at which the track fits in *padding* of the *size_px* view.
    """
    if not points:
        return None
    from pyproj import Transformer  # lazy: optional dependency

    fwd = Transformer.from_crs("EPSG:4326", proj4def, always_xy=True)
    xs, ys = fwd.transform([p[1] for p in points], [p[0] for p in points])
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    zoom = 0
    for level, res in enumerate(resolutions):
        if width / res <= size_px[0] * padding and height / res <= size_px[1] * padding:
            zoom = level
    lon, lat = fwd.transform(
        (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, direction="INVERSE"
    )
    return (float(lat), float(lon)), zoom


def track_points(ds: xr.Dataset) -> list[list[float]]:
    """Return the trajectory as a list of ``[lat, lon]`` points (``[]`` if absent).

    Filters out both NaN and CF fill-value sentinels (9.96921e36).
    """
    lat_name, lon_name = latlon_names(ds)
    if lat_name is None or lon_name is None:
        return []
    lats = np.asarray(ds[lat_name].values, dtype=float).ravel()
    lons = np.asarray(ds[lon_name].values, dtype=float).ravel()
    lats[lats == _FILL_VALUE] = np.nan
    lons[lons == _FILL_VALUE] = np.nan
    return [
        [float(la), float(lo)]
        for la, lo in zip(lats, lons, strict=False)
        if np.isfinite(la) and np.isfinite(lo)
    ]


def track_bounds(points: list[list[float]]) -> list[list[float]] | None:
    """Return ``[[min_lat, min_lon], [max_lat, max_lon]]`` for fit-bounds, or None."""
    if not points:
        return None
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    return [[min(lats), min(lons)], [max(lats), max(lons)]]


def geodesic_length_km(points: list[list[float]]) -> float:
    """Total along-track distance in km (WGS84 geodesic)."""
    if len(points) < 2:
        return 0.0
    from geographiclib.geodesic import Geodesic  # lazy: optional dependency

    geod = Geodesic.WGS84
    total_m = sum(
        geod.Inverse(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])["s12"]
        for i in range(1, len(points))
    )
    return total_m / 1000.0


def to_datetime64(x) -> np.datetime64 | None:
    """Coerce a Bokeh tap/hover x into ``numpy.datetime64`` (ms), or ``None``.

    Depending on the axis/version, Bokeh hands back a ``datetime.datetime``,
    a pandas ``Timestamp``, a ``datetime64``, or a numeric epoch in
    milliseconds — accept all of them.
    """
    if x is None:
        return None
    if isinstance(x, (int, float, np.integer, np.floating)):
        return np.datetime64(int(x), "ms")
    return np.datetime64(x).astype("datetime64[ms]")


def nearest_index_for_time(times, x) -> int | None:
    """Return the index in *times* nearest to a tapped/hovered x.

    *x* may be a datetime, Timestamp, datetime64, or numeric epoch ms (see
    :func:`to_datetime64`). Returns ``None`` if *x* is ``None`` or *times* empty.
    """
    target = to_datetime64(x)
    if target is None:
        return None
    times = np.asarray(times).astype("datetime64[ms]")
    if times.size == 0:
        return None
    return int(np.abs(times - target).argmin())


def duration_hours(ds: xr.Dataset, time_dim: str = "time") -> float:
    """Total trajectory duration in hours (0 if fewer than two timestamps)."""
    if time_dim not in ds.variables:
        return 0.0
    times = np.asarray(ds[time_dim].values)
    if times.size < 2:
        return 0.0
    seconds = (np.datetime64(times[-1]) - np.datetime64(times[0])) / np.timedelta64(1, "s")
    return float(seconds) / 3600.0
