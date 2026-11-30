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

"""Helpers for multi-station timeseries datasets.

A "multi-station timeseries" is a dataset whose variables are 2-D,
shaped ``(station_dim, time)``, where the station dimension is either
declared via ``cf_role = timeseries_id`` or has a well-known name
(``station``, ``station_id``, …).  The helpers here detect that
dimension, build display labels for the picker, select one station with
integer indexing (safe for byte-string IDs), and locate per-station
lat/lon for the station map.
"""

from __future__ import annotations

import numpy as np
import xarray as xr

from .dataprep import FILL_VALUE, datetime_coords

# Well-known station/site dimension names (lower-cased).
_STATION_DIM_NAMES: frozenset[str] = frozenset({
    "station", "station_id", "stations",
    "site", "site_id",
    "platform", "platform_id",
    "buoy", "mooring", "instrument",
    "obs_id", "location",
})


def station_dim(ds: xr.Dataset) -> str | None:
    """Return the station/instance dimension name, or ``None``.

    Resolution order:
    1. The dimension of a 1-D variable with ``cf_role = timeseries_id``.
    2. Any dataset dimension whose lower-cased name is in
       ``_STATION_DIM_NAMES``.
    """
    for var in ds.variables.values():
        if var.attrs.get("cf_role") == "timeseries_id" and var.ndim == 1:
            return var.dims[0]
    for dim in ds.dims:
        if dim.lower() in _STATION_DIM_NAMES:
            return dim
    return None


def infer_feature_type(ds: xr.Dataset) -> str | None:
    """Return ``'timeseries'`` when both a time coordinate and a station
    dimension are present, otherwise ``None``.

    Used as a last-resort fallback by :func:`common.urls.detect_feature_type`
    for datasets that carry no ``featureType`` or ``cdm_data_type`` attribute.
    """
    if not datetime_coords(ds):
        return None
    return "timeseries" if station_dim(ds) is not None else None


def _decode_bytes(v) -> str:
    """Decode ``bytes``/``np.bytes_`` to ``str``, stripping null padding."""
    if isinstance(v, (bytes, np.bytes_)):
        return v.decode(errors="replace").rstrip("\x00").strip()
    return str(v).strip()


def station_labels(ds: xr.Dataset, dim: str) -> list[str]:
    """Return one display label per station along *dim*.

    Preference order:
    1. The variable with ``cf_role = timeseries_id`` whose only dimension
       is *dim*.
    2. A variable named ``<dim>``, ``<dim>_name``, ``<dim>_id``,
       ``station_name``, or ``platform_name`` whose only dimension is *dim*
       and whose dtype is character/string/object.
    3. Plain integer indices (``"0"``, ``"1"``, …).
    """
    # 1. CF timeseries_id variable
    for _name, var in ds.variables.items():
        if var.attrs.get("cf_role") == "timeseries_id" and var.dims == (dim,):
            return [_decode_bytes(v) or f"{dim} {i}" for i, v in enumerate(var.values)]

    # 2. Well-known label variable
    for candidate in (dim, f"{dim}_name", f"{dim}_id", "station_name", "platform_name"):
        if candidate not in ds.variables:
            continue
        var = ds.variables[candidate]
        if var.dims != (dim,):
            continue
        # Only use string/bytes variables as labels; numeric coordinates are
        # not human-readable station identifiers.
        if var.dtype.kind in "SUOb" or np.issubdtype(var.dtype, np.bytes_):
            return [_decode_bytes(v) or f"{dim} {i}" for i, v in enumerate(var.values)]

    # 3. Integer indices
    return [str(i) for i in range(ds.sizes[dim])]


def select_station(ds: xr.Dataset, dim: str, index: int) -> xr.Dataset:
    """Return a 1-D (time-only) slice by integer station *index*.

    Always uses ``isel`` so byte-string station IDs never cause a
    ``KeyError`` the way ``.sel()`` would.
    """
    return ds.isel({dim: index})


def station_latlon(ds: xr.Dataset, dim: str) -> list[list[float]] | None:
    """Return per-station ``[[lat, lon], ...]`` or ``None`` when unavailable.

    Only 1-D lat/lon variables indexed *solely* by the station dimension are
    considered (not time-varying tracks).  Returns ``None`` when no such
    variables are found.
    """
    from .trajectory import latlon_names  # lazy to avoid circular imports

    lat_name, lon_name = latlon_names(ds)
    if lat_name is None or lon_name is None:
        return None
    lat_var = ds.variables.get(lat_name)
    lon_var = ds.variables.get(lon_name)
    if lat_var is None or lon_var is None:
        return None
    # Must be 1-D and indexed only by the station dimension.
    if lat_var.dims != (dim,) or lon_var.dims != (dim,):
        return None
    lats = np.asarray(lat_var.values, dtype=float).ravel()
    lons = np.asarray(lon_var.values, dtype=float).ravel()
    lats[lats == FILL_VALUE] = np.nan
    lons[lons == FILL_VALUE] = np.nan
    return [[float(la), float(lo)] for la, lo in zip(lats, lons, strict=False)]


def first_valid_station(
    ds: xr.Dataset,
    dim: str,
    var_names: list[str],
) -> int:
    """Return the index of the first station that has at least one finite value.

    Probes the first variable in *var_names* to stay cheap (one element per
    station candidate).  Falls back to 0 if nothing is found.
    """
    if not var_names or dim not in ds.dims:
        return 0
    var = next((v for v in var_names if v in ds.data_vars), None)
    if var is None:
        return 0
    da = ds[var]
    if dim not in da.dims:
        return 0
    n = ds.sizes[dim]
    for i in range(min(n, 200)):
        try:
            vals = da.isel({dim: i}).values.astype(float)
            vals[vals == FILL_VALUE] = np.nan
            if np.any(np.isfinite(vals)):
                return i
        except Exception:
            pass
    return 0
