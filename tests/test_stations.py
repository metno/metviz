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

"""Tests for common.stations — multi-station timeseries helpers."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def multi_station_ds() -> xr.Dataset:
    """3 stations × 5 time steps, with station_id as the instance dim.

    ``station_id`` is registered as a bytes coordinate (|S7) so
    ``station_labels`` has a real string to decode, matching the CanSWE layout.
    """
    times = pd.date_range("2020-01-01", periods=5, freq="D")
    station_ids = np.array([b"ST001  ", b"ST002  ", b"ST003  "], dtype="|S7")
    data = np.arange(15, dtype=float).reshape(3, 5)
    data[0, :] = np.nan  # first station is all-NaN
    return xr.Dataset(
        {
            "air_temperature": (["station_id", "time"], data),
            "latitude": ("station_id", [70.0, 71.0, 72.0]),
            "longitude": ("station_id", [15.0, 16.0, 17.0]),
        },
        coords={
            "time": times,
            "station_id": station_ids,  # bytes coordinate — decoded by station_labels
        },
    )


@pytest.fixture
def cf_role_ds() -> xr.Dataset:
    """Dataset with a cf_role=timeseries_id variable."""
    times = pd.date_range("2020-01-01", periods=4, freq="D")
    ids = np.array(["OSLO", "BERGEN"], dtype="U10")
    data = np.ones((2, 4))
    return xr.Dataset(
        {
            "station_name": xr.DataArray(ids, dims=["site"], attrs={"cf_role": "timeseries_id"}),
            "temperature": (["site", "time"], data),
        },
        coords={"time": times},
    )


@pytest.fixture
def no_station_ds() -> xr.Dataset:
    """Plain timeseries with no station dimension."""
    times = pd.date_range("2020-01-01", periods=5, freq="D")
    return xr.Dataset(
        {"air_temperature": ("time", np.arange(5.0))},
        coords={"time": times},
    )


# ---------------------------------------------------------------------------
# station_dim
# ---------------------------------------------------------------------------

def test_station_dim_well_known_name(multi_station_ds):
    from common.stations import station_dim
    assert station_dim(multi_station_ds) == "station_id"


def test_station_dim_cf_role(cf_role_ds):
    from common.stations import station_dim
    assert station_dim(cf_role_ds) == "site"


def test_station_dim_none(no_station_ds):
    from common.stations import station_dim
    assert station_dim(no_station_ds) is None


# ---------------------------------------------------------------------------
# infer_feature_type
# ---------------------------------------------------------------------------

def test_infer_feature_type_timeseries(multi_station_ds):
    from common.stations import infer_feature_type
    assert infer_feature_type(multi_station_ds) == "timeseries"


def test_infer_feature_type_none_no_station(no_station_ds):
    from common.stations import infer_feature_type
    # No station dimension → None
    assert infer_feature_type(no_station_ds) is None


def test_infer_feature_type_none_no_time():
    from common.stations import infer_feature_type
    ds = xr.Dataset({"x": ("station_id", [1.0, 2.0])})
    # Has station dim but no datetime coord → None
    assert infer_feature_type(ds) is None


# ---------------------------------------------------------------------------
# station_labels
# ---------------------------------------------------------------------------

def test_station_labels_bytes(multi_station_ds):
    from common.stations import station_labels
    labels = station_labels(multi_station_ds, "station_id")
    # Bytes decoded, stripped of null/space padding
    assert labels[0] == "ST001"
    assert labels[1] == "ST002"
    assert labels[2] == "ST003"


def test_station_labels_cf_role(cf_role_ds):
    from common.stations import station_labels
    labels = station_labels(cf_role_ds, "site")
    assert labels == ["OSLO", "BERGEN"]


def test_station_labels_fallback_integers():
    from common.stations import station_labels
    times = pd.date_range("2020-01-01", periods=3, freq="D")
    ds = xr.Dataset(
        {"temp": (["station", "time"], np.ones((2, 3)))},
        coords={"time": times},
    )
    labels = station_labels(ds, "station")
    assert labels == ["0", "1"]


# ---------------------------------------------------------------------------
# select_station
# ---------------------------------------------------------------------------

def test_select_station(multi_station_ds):
    from common.stations import select_station
    sliced = select_station(multi_station_ds, "station_id", 1)
    assert "station_id" not in sliced.dims
    assert sliced["air_temperature"].dims == ("time",)
    assert float(sliced["air_temperature"].isel(time=0)) == 5.0  # row 1, col 0


# ---------------------------------------------------------------------------
# station_latlon
# ---------------------------------------------------------------------------

def test_station_latlon_found(multi_station_ds):
    from common.stations import station_latlon
    result = station_latlon(multi_station_ds, "station_id")
    assert result is not None
    assert len(result) == 3
    assert result[0] == [70.0, 15.0]


def test_station_latlon_none_when_time_varying():
    """lat/lon indexed by time, not station → should return None."""
    from common.stations import station_latlon
    times = pd.date_range("2020-01-01", periods=3, freq="D")
    ds = xr.Dataset(
        {
            "temp": (["station_id", "time"], np.ones((2, 3))),
            "latitude": (["station_id", "time"], np.ones((2, 3))),
            "longitude": (["station_id", "time"], np.ones((2, 3))),
        },
        coords={"time": times},
    )
    assert station_latlon(ds, "station_id") is None


def test_station_latlon_none_when_missing():
    from common.stations import station_latlon
    times = pd.date_range("2020-01-01", periods=3, freq="D")
    ds = xr.Dataset(
        {"temp": (["station_id", "time"], np.ones((2, 3)))},
        coords={"time": times},
    )
    assert station_latlon(ds, "station_id") is None


# ---------------------------------------------------------------------------
# first_valid_station
# ---------------------------------------------------------------------------

def test_first_valid_station_skips_all_nan(multi_station_ds):
    from common.stations import first_valid_station
    # Station 0 is all-NaN → should return index 1
    idx = first_valid_station(multi_station_ds, "station_id", ["air_temperature"])
    assert idx == 1


def test_first_valid_station_fallback_to_zero():
    from common.stations import first_valid_station
    times = pd.date_range("2020-01-01", periods=3, freq="D")
    ds = xr.Dataset(
        {"temp": (["station_id", "time"], np.ones((2, 3)))},
        coords={"time": times},
    )
    assert first_valid_station(ds, "station_id", ["temp"]) == 0


# ---------------------------------------------------------------------------
# Integration: detect_feature_type infers timeseries
# ---------------------------------------------------------------------------

def test_detect_feature_type_infers_timeseries(multi_station_ds):
    from common.urls import detect_feature_type
    # No explicit featureType attr — should be inferred from structure
    assert detect_feature_type(multi_station_ds) == "timeseries"


def test_detect_feature_type_explicit_wins():
    from common.urls import detect_feature_type
    times = pd.date_range("2020-01-01", periods=3, freq="D")
    ds = xr.Dataset(
        {"temp": (["station_id", "time"], np.ones((2, 3)))},
        coords={"time": times},
        attrs={"featureType": "trajectory"},  # explicit trumps inference
    )
    assert detect_feature_type(ds) == "trajectory"


# ---------------------------------------------------------------------------
# get_plottable_vars with time_dim filter
# ---------------------------------------------------------------------------

def test_get_plottable_vars_time_dim_filter(multi_station_ds):
    from common.variables import get_plottable_vars
    # latitude(station_id) is 1D station metadata — should be excluded when
    # time_dim='time' is set.
    result = get_plottable_vars(multi_station_ds, time_dim="time")
    assert "air_temperature" in result
    # latitude is in _COORD_LIKE_NAMES so is_plottable already rejects it;
    # the time_dim filter would also reject it — either way it must not appear.
    assert "latitude" not in result
    assert "longitude" not in result


def test_get_plottable_vars_no_filter(multi_station_ds):
    from common.variables import get_plottable_vars
    # Without time_dim filter, latitude/longitude are still excluded via
    # _COORD_LIKE_NAMES — but air_temperature must be present.
    result = get_plottable_vars(multi_station_ds)
    assert "air_temperature" in result


# ---------------------------------------------------------------------------
# is_empty with station_dim
# ---------------------------------------------------------------------------

def test_is_empty_station_dim(multi_station_ds):
    from common.variables import is_empty
    # Station 0 is all-NaN → empty
    assert is_empty(multi_station_ds, "air_temperature", station_dim="station_id", station_index=0)
    # Station 1 has data → not empty
    assert not is_empty(multi_station_ds, "air_temperature", station_dim="station_id", station_index=1)
