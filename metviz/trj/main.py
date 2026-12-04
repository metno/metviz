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

"""Interactive trajectory visualization using Holoviews + ipyleaflet.

This module builds a Panel layout with widgets that allow selecting a
variable and time index from a sample dataset and shows a plot together
with the corresponding location on an ipyleaflet map.
"""

import functools
import os
import sys

# The shared `common` package is mounted at /opt/metviz/common in the container.
# Ensure its parent directory is importable regardless of how PYTHONPATH is set
# (mirrors ncapp's sys.path bootstrap). Override with METVIZ_COMMON_ROOT if the
# deployment mounts it elsewhere.
_COMMON_ROOT = os.environ.get("METVIZ_COMMON_ROOT", "/opt/metviz")
if _COMMON_ROOT not in sys.path:
    sys.path.insert(0, _COMMON_ROOT)

import holoviews as hv
import numpy as np
import panel as pn
import xarray as xr
from bokeh.models import HoverTool
from common.data_access import build_data_access
from common.html import esc
from common.panel_assets import asset_url, localise_ipywidget_assets, set_app_icons
from common.polarmap import GEBCO_POLAR_STEREO_NORTH_CRS, gebco_north_wms_layer
from common.trajectory import (
    drop_missing_positions,
    fit_view,
    latlon_names,
    select_trajectory,
    track_points,
    trajectory_labels,
)
from geographiclib.geodesic import Geodesic
from ipyleaflet import Map, Marker, Polyline
from ipywidgets import HTML

pn.extension(
    "ipywidgets",
    sizing_mode="stretch_width",
    js_files={"drag_splitter": asset_url("drag_splitter.js")},
)

# Serve the ipywidgets bridge's assets ourselves rather than from cdnjs.
localise_ipywidget_assets()

# Tab icon: Panel's own fallback is a relative favicon.ico that nothing serves.
set_app_icons()
hv.extension("bokeh")

PLOT_HEIGHT = 700

pn.config.raw_css.append("""
@media (min-height: 800px) {
  body { overflow-y: hidden; }
}
""")

# Small set of example remote datasets. Keep uppercase for constants.
RESOURCES = {
    "a": "https://thredds.met.no/thredds/dodsC/arcticdata/arctic-passion/UiT-drifters/AWS-ITO/aws_2022.nc",
    "b": "https://thredds.met.no/thredds/dodsC/arcticdata/arctic-passion/UiT-drifters/SIMBA/simba-510_air-temperature2022.nc",
    "c": "https://thredds.niva.no/thredds/dodsC/datasets/norsoop/color_fantasy/merged_acdd_color_fantasy.nc",
    "d": "https://thredds.niva.no/thredds/dodsC/datasets/nrt/color_fantasy.nc",
}


def compute_trajectory_duration(ds, time_dim="time"):
    """
    Computes the total duration of a trajectory in an xarray Dataset.

    Args:
        ds: An xarray Dataset containing a time dimension.
        time_dim: The name of the time dimension in the dataset.
    """
    time_values = ds[time_dim].values
    if len(time_values) < 2:
        return 0.0  # Not enough data to compute duration

    start_time = np.datetime64(time_values[0])
    end_time = np.datetime64(time_values[-1])
    duration = (end_time - start_time) / np.timedelta64(
        1, "s"
    )  # Duration in seconds
    return duration


def calculate_total_geodetic_length(points):
    """
    Calculates the total geodetic length of a sequence of points (lat, lon).

    Args:
        points: A list of tuples, where each tuple is (latitude, longitude).

    Returns:
        The total length in meters (float).
    """
    total_distance = 0.0
    geod = Geodesic.WGS84  # Use the standard WGS84 ellipsoid

    # Iterate through the points from the second point to the end
    # comparing each point with the previous one
    for i in range(1, len(points)):
        lat1, lon1 = points[i - 1]
        lat2, lon2 = points[i]

        # Perform the inverse calculation for the current segment
        g = geod.Inverse(lat1, lon1, lat2, lon2)

        # 's12' is the distance in meters for that segment
        segment_distance = g["s12"]
        total_distance += segment_distance

    return total_distance


@pn.cache
def _open_dataset(url: str) -> xr.Dataset:
    """Open an xarray dataset from `url` and raise a clear error if it fails."""
    try:
        return xr.open_dataset(url)
    except Exception as exc:
        raise RuntimeError(f"Failed to open dataset {url!r}: {exc}") from exc


# Load an example dataset (small dataset chosen for faster interactivity).

url = (
    pn.state.session_args.get("url")[0].decode("utf8")
    if pn.state.session_args.get("url")
    else RESOURCES["a"]
)
ds_all = _open_dataset(url)

lat_name, lon_name = latlon_names(ds_all)
if lat_name is None or lon_name is None:
    raise RuntimeError(
        f"Cannot find latitude/longitude in dataset. "
        f"Variables present: {list(ds_all.data_vars) + list(ds_all.coords)}"
    )


@functools.cache
def trajectory_ds(index: int) -> xr.Dataset:
    """The `index`-th trajectory, 1-D along time and limited to its valid positions.

    CF trajectory files may carry an instance dimension, e.g. lat(trajectory, time),
    padded with NaN where a trajectory has no record.
    """
    return drop_missing_positions(select_trajectory(ds_all, index))


# One entry per trajectory that has at least one valid position.
trajectories = {
    label: i
    for i, label in enumerate(trajectory_labels(ds_all))
    if trajectory_ds(i).sizes.get("time", 0) > 0
}
if not trajectories:
    raise RuntimeError("No trajectory with valid positions found in the dataset.")

# Identify plottable variables: numeric and varying along the time axis.
plottable_vars = [
    name
    for name in ds_all.data_vars
    if "time" in ds_all[name].dims and np.issubdtype(ds_all[name].dtype, np.number)
]

# Simple safety check for widgets initialization
if not plottable_vars:
    raise RuntimeError("No plottable variables found in the dataset.")


# Widgets
first_traj = next(iter(trajectories.values()))
ds = trajectory_ds(first_traj)

trajectory_select = pn.widgets.Select(
    name="Trajectory",
    options=trajectories,
    value=first_traj,
    width=np.max([len(i) for i in trajectories]) * 10 + 40,
    visible=len(trajectories) > 1,
)

width = np.max([len(i) for i in plottable_vars]) * 10
var_select = pn.widgets.Select(
    name="Data Variable",
    options=plottable_vars,
    value=plottable_vars[0],
    width=width,
)

datetime_slider = pn.widgets.DatetimeSlider(
    name="Datetime Slider",
    start=ds.indexes["time"][0],
    end=ds.indexes["time"][-1],
    value=ds.indexes["time"][0],
    # Grow into the header's spare width but share its line (as a stretch_width
    # widget it would otherwise take a whole line of the wrapping FlexBox).
    styles={"flex": "1 1 300px"},
)

# Checkbox to allow choosing whether to use the throttled slider value
# (updates only on mouse-up) or the immediate slider value (updates
# continuously while dragging). Default to throttled to keep UI snappy.
throttle_checkbox = pn.widgets.Checkbox(
    name="on-release", value=False, width=100
)

# Shared Download + Metadata feature: the two header buttons plus the panels
# they reveal (export wired internally). Both panels start hidden.
data_access = build_data_access(
    ds_all,
    url=url,
    variables=plottable_vars,
    decoded_time=True,
    loading_target=lambda: layout,
)

gebco_polar_stereo_north_crs = GEBCO_POLAR_STEREO_NORTH_CRS
gebco_polar_stereo_north_wms = gebco_north_wms_layer()


def build_line(label: str, index: int) -> Polyline:
    """Polyline for one trajectory, with its length/duration in the popup."""
    sub = trajectory_ds(index)
    locations = track_points(sub)
    total_length_m = calculate_total_geodetic_length(locations)
    duration_hours = compute_trajectory_duration(sub) / 3600.0
    duration_days = duration_hours / 24.0

    line = Polyline(locations=locations, fill=False)
    line.popup = HTML(
        f"""<b>{esc(label)}</b><br><b>Total trajectory length:</b> <br>{total_length_m / 1000:.2f} km<br><b>Total trajectory duration:</b> <br>{duration_hours:.2f} hours ({duration_days:.2f} days)."""
    )
    return line


# One line per trajectory; the selected one is highlighted (see style_lines).
lines = {i: build_line(label, i) for label, i in trajectories.items()}


def style_lines(selected: int) -> None:
    for i, line in lines.items():
        if i == selected:
            line.color, line.weight, line.opacity = "green", 4, 1.0
        else:
            line.color, line.weight, line.opacity = "gray", 2, 0.6


def trajectory_view(index: int):
    """Map (center, zoom) framing the `index`-th trajectory."""
    return fit_view(
        track_points(trajectory_ds(index)),
        gebco_polar_stereo_north_crs["proj4def"],
        gebco_polar_stereo_north_crs["resolutions"],
    )


# Create the map, zoomed to the extent of the selected trajectory.
initial_center, initial_zoom = trajectory_view(first_traj)
m = Map(
    center=initial_center,
    zoom=initial_zoom,
    max_zoom=len(gebco_polar_stereo_north_crs["resolutions"]) - 1,
    crs=gebco_polar_stereo_north_crs,
    basemap=gebco_polar_stereo_north_wms,
)
for line in lines.values():
    m.add(line)
style_lines(first_traj)


# Attach a private attribute to hold the active marker, avoiding globals.
m._marker = None


def on_trajectory_change(event) -> None:
    """Switch the slider range, highlight and map view to the new trajectory."""
    times = trajectory_ds(event.new).indexes["time"]
    # Widen the bounds first so the new value never falls outside them.
    datetime_slider.param.update(
        start=min(times[0], datetime_slider.start), end=max(times[-1], datetime_slider.end)
    )
    datetime_slider.param.update(value=times[0], start=times[0], end=times[-1])
    style_lines(event.new)
    m.center, m.zoom = trajectory_view(event.new)


trajectory_select.param.watch(on_trajectory_change, "value")


# method to convert integer time index to datetime
def index_to_datetime(idx: int) -> pn.widgets.DatetimeSlider:
    """Convert integer time index `idx` to a datetime value from `ds.time`."""
    try:
        return ds.indexes["time"][idx]
    except Exception:
        return ds.indexes["time"][0]


def makeplot(variable: str, idx, trajectory: int) -> hv.Overlay:
    """Build the Holoviews plot for `variable` at datetime `idx` and update the map.

    Parameters
    - variable: name of the data variable in `ds` to plot
    - idx: a datetime-like object that matches entries in `ds.time`
    - trajectory: index of the trajectory to plot (see `trajectory_ds`)

    Returns a Holoviews overlay (curve + vertical line indicating the selected index).
    """
    ds = trajectory_ds(trajectory)

    vline = hv.VLine(idx).opts(color="red", line_width=2.0, responsive=True, min_height=400)

    # Determine axis labels from dataset attributes when available.
    # Prefer `long_name` and include `units` when present, e.g. "Temperature (K)".
    # X axis: time coordinate
    try:
        time_da = ds["time"]
        time_long = (
            time_da.attrs.get("long_name")
            if hasattr(time_da, "attrs")
            else None
        )
        time_units = (
            time_da.attrs.get("units") if hasattr(time_da, "attrs") else None
        )
    except Exception:
        time_long = None
        time_units = None

    xlabel = time_long or "Time"
    if time_units:
        xlabel = f"{xlabel} ({time_units})"

    # Y axis: selected variable
    y_da = ds[variable]
    y_long = y_da.attrs.get("long_name") if hasattr(y_da, "attrs") else None
    y_units = y_da.attrs.get("units") if hasattr(y_da, "attrs") else None
    ylabel = y_long or variable
    if y_units:
        ylabel = f"{ylabel} ({y_units})"

    hover = HoverTool(
        tooltips=[
            ("time", "@time{%F}"),
            (
                variable,
                f"@{{{variable}}}{{%0.2f}}",
            ),  # use @{ } for field names with spaces
        ],
        formatters={
            "@time": "datetime",  # use 'datetime' formatter for '@date' field
            f"@{{{variable}}}": "printf",  # use 'printf' formatter for '@{adj close}' field
            # use default 'numeral' formatter for other fields
        },
        # display a tooltip whenever the cursor is vertically in line with a glyph
        mode="vline",
    )

    # Curve for the selected variable. Enable a grid for easier reading
    # of the curve values. Also set axis labels using the discovered
    # `long_name` and `units`.
    fig = hv.Curve(ds[variable]).opts(
        fontsize=12,
        framewise=True,
        responsive=True,
        show_grid=True,
        xlabel=xlabel,
        ylabel=ylabel,
        tools=[hover],
        min_height=400,
    )

    # Find nearest time index and move the map marker there
    indexer = ds.indexes["time"].get_indexer([idx], method="nearest")
    pos = int(indexer[0]) if len(indexer) and indexer[0] >= 0 else 0

    center_lat = float(ds[lat_name].isel(time=pos).values)
    center_lon = float(ds[lon_name].isel(time=pos).values)
    center: tuple[float, float] = (center_lat, center_lon)

    # Remove previous marker (if any) and add a new one at the selected time
    if getattr(m, "_marker", None) is not None:
        try:
            m.remove(m._marker)
        except Exception:
            # ignore removal errors; we'll replace marker below
            pass

    timestep = ds.time[pos].dt.strftime("%Y-%m-%dT%H:%M:%S").values
    value = float(ds[variable].isel(time=pos).values)
    marker_message = HTML()
    marker_message.value = (
        f"<p><b>Time</b>: {esc(timestep)}<br />"
        f"<b>Location</b>: {esc(center_lat)}, {esc(center_lon)}<br />"
        f"<b>{esc(ylabel)}</b>: {esc(value)}</p>"
    )
    try:
        marker = Marker(location=center, draggable=False)
        m.add(marker)

        marker.popup = marker_message
        m._marker = marker
        m.center = center
    except Exception as e:
        print(f"Marker error: {e}")

    # Return the combined Holoviews object
    return fig * vline


# Bind the function to the widgets and create a dynamic map.
# Helper bound function that selects the slider value source depending on
# the checkbox. It returns `datetime_slider.value_throttled` when the
# checkbox is True, otherwise `datetime_slider.value` for immediate updates.
# We bind the helper so it's reactive to the checkbox and both slider values.
get_idx = pn.bind(
    lambda use_throttled, vt, v: vt if use_throttled else v,
    throttle_checkbox,
    datetime_slider.param.value_throttled,
    datetime_slider.param.value,
)


# Now bind `makeplot` to the variable selector and the resolved index value.
bound_function = pn.bind(
    makeplot, variable=var_select, idx=get_idx, trajectory=trajectory_select
)
dmap = hv.DynamicMap(bound_function)


# The header wraps (FlexBox) so that when the plot column narrows the controls
# flow onto a new line instead of overflowing into the side panels.
layout = pn.FlexBox(
    pn.Column(
        pn.FlexBox(
            trajectory_select, var_select, datetime_slider, throttle_checkbox,
            data_access.download_button, data_access.metadata_button,
            flex_wrap="wrap",
            sizing_mode="stretch_width",
        ),
        pn.Row(
            pn.Column(dmap, sizing_mode="stretch_width",
                      styles={"flex": "1 1 0%", "min-width": "300px"}),
            pn.Spacer(
                width=6, height=PLOT_HEIGHT,
                css_classes=["pn-col-splitter"],
                styles={
                    "cursor": "col-resize",
                    "background": "#d0d0d0",
                    "border-left": "1px solid #bbb",
                    "border-right": "1px solid #bbb",
                    "flex-shrink": "0",
                    "transition": "background 0.15s",
                },
            ),
            pn.Column(m, sizing_mode="stretch_width",
                      styles={"flex": "1 1 0%", "min-width": "300px"}),
            sizing_mode="stretch_width",
        ),
        sizing_mode="stretch_width",
        min_width=400,
    ),
    data_access.download_panel, data_access.metadata_panel,
    flex_wrap="nowrap",
    gap="10px",
)

m.layout.width = '100%'
m.layout.height = f'{PLOT_HEIGHT}px'
m.layout.overflow = 'hidden'

# Make the layout servable in a Panel server or notebook
layout.servable()
