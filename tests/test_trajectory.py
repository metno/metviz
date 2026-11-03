import numpy as np
import pandas as pd
import pytest
import xarray as xr
from common.trajectory import (
    drop_missing_positions,
    duration_hours,
    fit_view,
    geodesic_length_km,
    latlon_names,
    nearest_index_for_time,
    select_trajectory,
    to_datetime64,
    track_bounds,
    track_points,
    trajectory_labels,
)


def _traj_ds(lat_name="latitude", lon_name="longitude"):
    time = pd.date_range("2022-01-01", periods=3, freq="h")
    return xr.Dataset(
        {
            "air_temperature": ("time", [1.0, 2.0, 3.0]),
            lat_name: ("time", [60.0, 60.5, 61.0]),
            lon_name: ("time", [10.0, 10.5, 11.0]),
        },
        coords={"time": time},
    )


def test_latlon_names_variants():
    assert latlon_names(_traj_ds()) == ("latitude", "longitude")
    assert latlon_names(_traj_ds("lat", "lon")) == ("lat", "lon")


def test_latlon_names_from_cf_attributes():
    ds = _traj_ds("y", "x")
    ds["y"].attrs["standard_name"] = "latitude"
    ds["x"].attrs["units"] = "degrees_east"
    assert latlon_names(ds) == ("y", "x")


def _multi_traj_ds():
    # CF orthogonal multidimensional layout, as written by trajan:
    # lat(trajectory, time) plus a cf_role=trajectory_id variable.
    time = pd.date_range("2026-09-24", periods=3, freq="30min")
    ds = xr.Dataset(
        {
            "name": ("trajectory", [b"a", b"b"], {"cf_role": "trajectory_id"}),
            "lat": (("trajectory", "time"), [[68.0, 68.1, 68.2], [60.0, 60.1, 60.2]],
                    {"standard_name": "latitude"}),
            "lon": (("trajectory", "time"), [[14.0, 14.1, 14.2], [5.0, 5.1, 5.2]],
                    {"standard_name": "longitude"}),
        },
        coords={"trajectory": [0, 1], "time": time},
    )
    return ds


def test_select_trajectory_collapses_instance_dim():
    ds = select_trajectory(_multi_traj_ds())
    assert ds["lat"].dims == ("time",)
    assert track_points(ds) == [[68.0, 14.0], [68.1, 14.1], [68.2, 14.2]]
    assert select_trajectory(_multi_traj_ds(), index=1)["lat"].values[0] == 60.0


def test_select_trajectory_without_cf_role_uses_lat_dims():
    ds = _multi_traj_ds().drop_vars("name")
    assert select_trajectory(ds)["lon"].dims == ("time",)


def test_select_trajectory_leaves_single_trajectory_untouched():
    ds = _traj_ds()
    assert select_trajectory(ds) is ds


def test_trajectory_labels():
    assert trajectory_labels(_multi_traj_ds()) == ["a", "b"]
    assert trajectory_labels(_multi_traj_ds().drop_vars("name")) == ["0", "1"]
    assert trajectory_labels(_traj_ds()) == ["trajectory"]
    dup = _multi_traj_ds()
    dup["name"].values[:] = [b"x", b"x"]
    assert trajectory_labels(dup) == ["x [0]", "x [1]"]


def test_drop_missing_positions_trims_padding():
    ds = _multi_traj_ds()
    ds["lat"][1, 0] = np.nan
    sub = drop_missing_positions(select_trajectory(ds, index=1))
    assert sub.sizes["time"] == 2
    assert track_points(sub)[0] == [60.1, 5.1]
    full = select_trajectory(ds, index=0)
    assert drop_missing_positions(full) is full


_POLAR_STEREO = (
    "+proj=stere +lat_0=90 +lat_ts=75 +lon_0=0 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs"
)
_RESOLUTIONS = [16384.0, 8192.0, 4096.0, 2048.0, 1024.0, 512.0, 256.0, 128.0, 64.0, 32.0]


def test_fit_view_zooms_in_on_small_tracks():
    small = [[68.0, 14.0], [68.1, 14.1]]  # ~10 km
    large = [[60.0, -10.0], [80.0, 40.0]]  # thousands of km
    (lat, lon), zoom_small = fit_view(small, _POLAR_STEREO, _RESOLUTIONS)
    assert 68.0 < lat < 68.1 and 14.0 < lon < 14.1
    _, zoom_large = fit_view(large, _POLAR_STEREO, _RESOLUTIONS)
    assert zoom_small > zoom_large
    # A single point fits at every level, so the finest one is chosen.
    assert fit_view([[68.0, 14.0]], _POLAR_STEREO, _RESOLUTIONS)[1] == len(_RESOLUTIONS) - 1
    assert fit_view([], _POLAR_STEREO, _RESOLUTIONS) is None


def test_track_points_and_bounds():
    points = track_points(_traj_ds())
    assert points == [[60.0, 10.0], [60.5, 10.5], [61.0, 11.0]]
    assert track_bounds(points) == [[60.0, 10.0], [61.0, 11.0]]


def test_track_points_empty_without_latlon():
    ds = xr.Dataset({"v": ("time", [1.0, 2.0])}, coords={"time": [0, 1]})
    assert track_points(ds) == []
    assert track_bounds([]) is None


def test_track_points_skips_nonfinite():
    ds = _traj_ds()
    ds["latitude"][1] = np.nan
    assert track_points(ds) == [[60.0, 10.0], [61.0, 11.0]]


def test_duration_hours():
    assert duration_hours(_traj_ds()) == pytest.approx(2.0)


def test_geodesic_length_positive():
    # ~moving NE across a few tenths of a degree -> tens of km, monotonic increase.
    length = geodesic_length_km(track_points(_traj_ds()))
    assert length > 0


def test_nearest_index_for_time_accepts_various_x_types():
    times = pd.date_range("2022-01-01", periods=5, freq="h").values
    # epoch ms (numeric)
    epoch_ms = int(times[2].astype("datetime64[ms]").astype("int64"))
    assert nearest_index_for_time(times, epoch_ms) == 2
    # a python datetime (what Bokeh actually passes for a datetime axis)
    assert nearest_index_for_time(times, pd.Timestamp(times[3]).to_pydatetime()) == 3
    # a numpy datetime64
    assert nearest_index_for_time(times, times[1]) == 1
    # 20 min past times[3] still snaps to 3
    near3 = int(times[3].astype("datetime64[ms]").astype("int64")) + 20 * 60 * 1000
    assert nearest_index_for_time(times, near3) == 3
    assert nearest_index_for_time(times, None) is None


def test_to_datetime64_handles_datetime_and_epoch():
    ts = pd.Timestamp("2022-01-01T03:00:00")
    assert to_datetime64(ts.to_pydatetime()) == np.datetime64("2022-01-01T03:00:00", "ms")
    epoch_ms = int(ts.value // 1_000_000)
    assert to_datetime64(epoch_ms) == np.datetime64("2022-01-01T03:00:00", "ms")
    assert to_datetime64(None) is None
