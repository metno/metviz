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

"""TSP Panel app — interactive plots for timeSeries / profile / timeSeriesProfile
OPeNDAP datasets, including multi-station timeseries.

Served as a Panel directory app (``panel serve /TSP``). Two modes:

- No ``url`` session argument: render a landing page with a URL input box and a
  table of example datasets; on submit, detect the featureType and redirect to
  the matching app (``/TSP`` or ``/TRJ``).
- With a ``url``: load the dataset, build the variable/axis/export widgets and
  render the plot.

For multi-station timeseries (datasets with a station/instance dimension) the
app adds a station picker (``AutocompleteInput``) and, when per-station lat/lon
is available, a polar stereographic GEBCO station map below the plot.  Station
selection uses integer indexing (``isel``) so byte-string IDs never cause a
``KeyError``.

Generic helpers live in the shared ``common`` package; plotting lives in
``common.plotting``; this module wires the widgets and callbacks together.

Copyright 2022 MET Norway. Licensed under the Apache License, Version 2.0.
"""

from __future__ import annotations

import os
import sys

# The shared `common` package is mounted at /opt/metviz/common in the container.
# Ensure its parent directory is importable regardless of how PYTHONPATH is set
# (mirrors ncapp's sys.path bootstrap). Override with METVIZ_COMMON_ROOT if the
# deployment mounts it elsewhere.
_COMMON_ROOT = os.environ.get("METVIZ_COMMON_ROOT", "/opt/metviz")
if _COMMON_ROOT not in sys.path:
    sys.path.insert(0, _COMMON_ROOT)

import functools
import threading
import time

import holoviews as hv
import numpy as np
import panel as pn
from bokeh.layouts import Spacer, column
from bokeh.models import Button, Div
from common.data import load_data
from common.data_access import build_data_access
from common.dataprep import datetime_coords
from common.html import esc, safe_url
from common.logging_utils import create_logger
from common.panel_assets import app_url, asset_url, localise_ipywidget_assets, set_app_icons
from common.plotting import plot, plot_quadmesh
from common.stations import (
    first_valid_station,
    select_station,
    station_latlon,
)
from common.stations import (
    station_dim as _detect_station_dim,
)
from common.stations import (
    station_labels as _station_labels_fn,
)
from common.urls import validate_opendap, validate_url
from common.variables import (
    get_axis_candidates,
    get_plottable_vars,
    is_empty,
    sort_axis_candidates,
)
from common.widgets import show_hide_widget
from starlette.templating import Jinja2Templates

pn.param.ParamMethod.loading_indicator = True
hv.extension("bokeh")
pn.extension(
    "ipywidgets",
    js_files={"drag_splitter": asset_url("drag_splitter.js")},
)

# Serve the ipywidgets bridge's assets ourselves rather than from cdnjs.
localise_ipywidget_assets()

# Tab icon: Panel's own fallback is a relative favicon.ico that nothing serves.
set_app_icons()

# On viewports >= 800 px tall the page should not scroll — the content is
# designed to fit within that height.  Below 800 px a scrollbar is acceptable.
pn.config.raw_css.append("""
@media (min-height: 800px) {
  body { overflow-y: hidden; }
}
""")

logger = create_logger(__name__)
logger.info("Starting the application...")

# /assets is where this container's templates live (metviz/assets); /app only
# exists in the ncapp and worker containers, so the old path raised
# TemplateNotFound exactly when a dataset failed to load.
templates = Jinja2Templates(directory=os.environ.get("METVIZ_ASSETS_DIR", "/assets"))

# Resampling-frequency labels shown in the UI.
FREQUENCY_OPTIONS = ["--", "Hourly", "Calendar day", "Weekly", "Month end", "Quarter end", "Yearly"]


def _selected_var_name() -> list[str]:
    """Return the internal variable name(s) for the current selector value."""
    label = variables_selector.value
    return [name for name, display in mapping_var_names.items() if display == label]


# Fixed height of the main plot (slider + figure). Must cover the figure's
# `min_height` from `plot()` (600 for time series) plus its widget slider.
PLOT_HEIGHT = 700


def _fit_plot(widget):
    """Size a ``plot()`` result: follow the column's width, fixed height.

    Left unsized, the returned Column takes its content width (pinning the
    column so the header can't wrap) and Panel promotes the responsive figure
    to `stretch_both`, so the plot height tracked whatever the header and the
    side panels left over. A fixed height keeps it stable.
    """
    widget.sizing_mode = "stretch_width"
    widget.height = PLOT_HEIGHT
    return widget


def _replot() -> None:
    """Rebuild the main plot from the current widget state."""
    with pn.param.set_values(main_app, loading=True):
        # plot_col[0] always holds the holoviews widget; replacing it here
        # keeps the station map tabs (plot_pane's other child) untouched.
        plot_col[0] = _fit_plot(plot(
            var=_selected_var_name(),
            ds=_state["ds_view"],
            dimension=dimension_group.value,
            title=variables_selector.value,
            frequency=frequency_selector.value,
            monotonic=monotonic,
            featureType=featureType,
            invert_yaxis=invert_yaxis_checkbox.value,
            swap_axes=swap_axes_checkbox.value,
        ))


def _refresh_quadmesh() -> None:
    """Replace the QuadMesh plot with one for the current variable."""
    if quadmesh_plot:
        quadmesh_plot.pop(-1)
    quadmesh_plot.insert(-1, plot_quadmesh(_selected_var_name()[0], _state["ds_view"]))


def on_var_select(event) -> None:
    """Rebuild axis candidates for the newly selected variable, then replot."""
    selected = _selected_var_name()
    if not selected:
        return
    options = sort_axis_candidates(_state["ds_view"], get_axis_candidates(_state["ds_view"], selected[0]))
    dimension_group.options = options or ["obs"]
    dimension_group.value = dimension_group.options[0]

    if featureType == "timeseriesprofile" and quadmesh_checkbox is not None:
        quadmesh_checkbox.visible = len(options) >= 2

    _replot()
    logger.info(f"selected variable: {selected}")
    if quadmesh_checkbox is not None and quadmesh_checkbox.value:
        _refresh_quadmesh()


def on_dimension_select(event) -> None:
    _replot()
    logger.info(f"dimension selected: {event.obj.value}")


def on_frequency_select(event) -> None:
    _replot()
    logger.info(f"frequency selected: {event.obj.value}")


def on_invert_yaxis_select(event) -> None:
    _replot()


def on_swap_axes_select(event) -> None:
    _replot()


def on_quadmesh_select(event) -> None:
    """Show/hide the QuadMesh plot in response to the checkbox."""
    with pn.param.set_values(main_app, loading=True):
        if event.obj.value:
            quadmesh_plot.visible = True
            _refresh_quadmesh()
        else:
            quadmesh_plot.visible = False
            if quadmesh_plot:
                quadmesh_plot.pop(-1)
    logger.info(f"quadmesh: {event.obj.value}")


pn.state.onload(callback=lambda: logger.info("server loaded"))
pn.state.on_session_destroyed(callback=lambda ctx: logger.info("session destroyed"))


# ---------------------------------------------------------------------------
# Dashboard (url given) — dataset selection lives in the Search Catalog app.
# ---------------------------------------------------------------------------
if "url" not in pn.state.session_args:
    # No dataset selected: point the user to the Search Catalog app. The href
    # must be absolute -- see app_url: "/Catalog" misses the /panel prefix and,
    # because TSP is embedded, would resolve against the embedding site. It
    # goes through safe_url rather than straight in, so the escaping guard in
    # tests/test_html_escaping.py can see that it is escaped.
    pn.pane.Bokeh(
        column(
            Div(
                text=(
                    "<br><b>No dataset selected.</b><br><br>"
                    f'Open the <a href="{safe_url(app_url("Catalog"))}">Search Catalog</a> '
                    "to choose a dataset, "
                    "or pass <code>?url=&lt;OPeNDAP URL&gt;</code> in the address."
                )
            )
        )
    ).servable()

else:
    url = pn.state.session_args.get("url")[0].decode("utf8")
    ds = None
    decoded_time = False
    monotonic = None
    featureType = None

    if not (validate_url(url) and validate_opendap(url)):
        pn.pane.Bokeh(
            column(Div(text=f"<br><b>Invalid URL:</b><br>   {esc(url)}  <br><br> Please provide a valid OPeNDAP URL."))
        ).servable()
    else:
        logger.info(f"Loading dataset: {url}")
        ds, decoded_time, error_log, monotonic, featureType = load_data(url)
        if ds is None:
            error_html = templates.get_template("error.html").render({"error_traceback": error_log})
            error_div = Div(text=error_html, visible=False)
            error_button = Button(label="", height=50, width=50)
            error_button.on_click(functools.partial(show_hide_widget, widget=error_div))
            pn.pane.Bokeh(
                column(Div(text=f"<b>ValueError</b><br><br> Can't load dataset from {esc(url)} "), error_button, error_div)
            ).servable()

    frequency_selector = pn.widgets.Select(options=FREQUENCY_OPTIONS, name="Resampling Frequency")
    frequency_selector.param.watch(on_frequency_select, parameter_names=["value"])

    if ds is not None:
        # -----------------------------------------------------------------
        # Multi-station detection
        # -----------------------------------------------------------------
        station_dim_name = _detect_station_dim(ds)
        multi_station = (
            station_dim_name is not None
            and ds.sizes.get(station_dim_name, 0) > 1
        )
        # Always select a station slice for datasets with a station dim (even
        # single-station ones) so variables are 1-D along time, not 2-D.
        has_station_dim = station_dim_name is not None

        # Discover the time dimension name for `time_dim` filtering.
        _time_coords = datetime_coords(ds)
        _time_dim = _time_coords[0] if _time_coords else None

        if has_station_dim:
            stn_labels = _station_labels_fn(ds, station_dim_name)
            stn_label_to_idx: dict[str, int] = {lbl: i for i, lbl in enumerate(stn_labels)}
            # Only offer variables that vary along the time dimension so station
            # metadata arrays (e.g. elevation(station_id)) are not in the picker.
            plottable_vars = get_plottable_vars(ds, time_dim=_time_dim)
            initial_stn_idx = first_valid_station(ds, station_dim_name, plottable_vars)
            ds_view = select_station(ds, station_dim_name, initial_stn_idx)
        else:
            stn_labels = []
            stn_label_to_idx = {}
            plottable_vars = get_plottable_vars(ds)
            initial_stn_idx = 0
            ds_view = ds

        # Mutable dict so closures (_replot etc.) always see the current view.
        _state: dict = {"ds_view": ds_view, "station_idx": initial_stn_idx}

        logger.info(f"Identified plottable variables: {plottable_vars}")

        # Map internal variable name -> display label ("long_name [name]").
        mapping_var_names = {
            name: f"{ds[name].attrs['long_name']} [{name}]" if "long_name" in ds[name].attrs else name
            for name in plottable_vars
        }

        variables_selector = pn.widgets.Select(options=list(mapping_var_names.values()), name="Data Variable")
        initial_var = _selected_var_name()

        axis_options = (
            sort_axis_candidates(_state["ds_view"], get_axis_candidates(_state["ds_view"], initial_var[0]))
            if initial_var else []
        )
        dimension_group = pn.widgets.RadioBoxGroup(name="Dimension", options=axis_options or ["obs"], inline=False)
        dimension_group.value = dimension_group.options[0]
        # Hide the dimension selector for multi-station timeseries: x is always time.
        dimension_group.visible = not has_station_dim

        if featureType == "timeseriesprofile":
            quadmesh_checkbox = pn.widgets.Checkbox(name="Quadmesh", value=False)
            quadmesh_checkbox.param.watch(on_quadmesh_select, parameter_names=["value"])
            quadmesh_checkbox.visible = len(axis_options) >= 2
        else:
            quadmesh_checkbox = None

        invert_yaxis_checkbox = pn.widgets.Checkbox(name="Invert Y-axis", value=False)
        swap_axes_checkbox = pn.widgets.Checkbox(name="Swap axes", value=False)

        # `empty_status[name]`: True = confirmed empty, False = has data,
        # None = scan not yet finished. Populated by a background thread.
        empty_status: dict[str, bool | None] = {name: None for name in plottable_vars}
        hide_empty_checkbox = pn.widgets.Checkbox(
            name=f"Hide empty (0/{len(plottable_vars)})", value=False
        )

        def _refresh_var_options() -> None:
            """Recompute the selector's options from `hide_empty_checkbox` + `empty_status`."""
            if hide_empty_checkbox.value:
                visible = [n for n in plottable_vars if empty_status.get(n) is not True]
            else:
                visible = list(plottable_vars)
            new_options = [mapping_var_names[n] for n in visible]
            if list(variables_selector.options) == new_options:
                return
            current = variables_selector.value
            variables_selector.options = new_options
            if current not in new_options and new_options:
                variables_selector.value = new_options[0]

        def _record_empty(name: str, verdict: bool) -> None:
            """Doc-thread callback: record one scan result and refresh the UI."""
            empty_status[name] = verdict
            done = sum(1 for v in empty_status.values() if v is not None)
            total = len(plottable_vars)
            hide_empty_checkbox.name = (
                f"Hide empty ({done}/{total})" if done < total else f"Hide empty ({total}/{total})"
            )
            _refresh_var_options()

        def _on_hide_empty_toggle(event) -> None:
            _refresh_var_options()

        hide_empty_checkbox.param.watch(_on_hide_empty_toggle, parameter_names=["value"])

        # Background scan: read each variable off the request thread and stream
        # results back via `doc.add_next_tick_callback`, which is the only safe
        # way to mutate widget state from a thread on Bokeh's IOLoop.
        # For multi-station datasets, probe only the initially selected station to
        # avoid downloading the full 2-D array for every variable.
        _doc = pn.state.curdoc

        def _scan_worker(doc=_doc) -> None:
            t0 = time.time()
            logger.info(f"empty-scan: starting on {len(plottable_vars)} variables")
            empties: list[str] = []
            for name in plottable_vars:
                try:
                    verdict = is_empty(
                        ds,
                        name,
                        station_dim=station_dim_name,
                        station_index=_state["station_idx"],
                    )
                except Exception as exc:
                    logger.warning(f"is_empty({name!r}) failed: {exc}")
                    verdict = False
                if verdict:
                    empties.append(name)
                if doc is not None:
                    doc.add_next_tick_callback(functools.partial(_record_empty, name, verdict))
            logger.info(
                f"empty-scan: done in {time.time() - t0:.2f}s — "
                f"{len(empties)}/{len(plottable_vars)} empty: {empties}"
            )

        if plottable_vars:
            threading.Thread(target=_scan_worker, daemon=True).start()

        # Resampling only applies to monotonic time series.
        frequency_selector.visible = featureType == "timeseries" and bool(monotonic)

        # -----------------------------------------------------------------
        # Station picker (multi-station datasets only)
        # -----------------------------------------------------------------
        if multi_station:
            station_picker = pn.widgets.AutocompleteInput(
                name="Station",
                options=stn_labels,
                value=stn_labels[initial_stn_idx],
                min_characters=0,
                case_sensitive=False,
                width=300,
            )

            def on_station_change(event) -> None:
                idx = stn_label_to_idx.get(event.new)
                if idx is None:
                    return
                _state["station_idx"] = idx
                _state["ds_view"] = select_station(ds, station_dim_name, idx)
                _replot()
                logger.info(f"station selected: {event.new!r} (index {idx})")

            station_picker.param.watch(on_station_change, parameter_names=["value"])
        else:
            station_picker = None

        # -----------------------------------------------------------------
        # Station map (multi-station + lat/lon available)
        # -----------------------------------------------------------------
        station_map_pane = None
        if multi_station:
            latlons = station_latlon(ds, station_dim_name)
            if latlons is not None:
                valid_positions = [
                    [la, lo] for la, lo in latlons
                    if np.isfinite(la) and np.isfinite(lo)
                ]
                if valid_positions:
                    try:
                        from common.polarmap import (
                            GEBCO_POLAR_STEREO_NORTH_CRS,
                            gebco_north_wms_layer,
                            mercator_fit_view,
                        )
                        from common.trajectory import fit_view
                        from ipyleaflet import GeoJSON, Map, basemaps  # noqa: PLC0415

                        # Build a GeoJSON FeatureCollection once — shared between both
                        # map layers (each map needs its own GeoJSON layer instance).
                        _features = [
                            {
                                "type": "Feature",
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [float(lo), float(la)],
                                },
                                "properties": {
                                    "station_index": i,
                                    "label": stn_labels[i],
                                },
                            }
                            for i, (la, lo) in enumerate(latlons)
                            if np.isfinite(la) and np.isfinite(lo)
                        ]
                        _geojson_data = {"type": "FeatureCollection", "features": _features}
                        _point_style = {
                            "radius": 4, "color": "#3388ff", "fillOpacity": 0.7, "weight": 1,
                        }
                        _hover_style = {"radius": 6, "color": "#ff4400", "fillOpacity": 1.0}

                        def _on_station_dot_click(feature, **kwargs) -> None:
                            idx = feature["properties"]["station_index"]
                            if station_picker is not None and idx < len(stn_labels):
                                station_picker.value = stn_labels[idx]

                        # --- Mercator map (OSM basemap) — shown by default ---
                        merc_center, merc_zoom = mercator_fit_view(valid_positions)
                        merc_layer = GeoJSON(
                            data=_geojson_data,
                            point_style=_point_style,
                            hover_style=_hover_style,
                            name="stations",
                        )
                        merc_layer.on_click(_on_station_dot_click)
                        merc_map = Map(
                            center=merc_center,
                            zoom=merc_zoom,
                            basemap=basemaps.OpenStreetMap.Mapnik,
                        )
                        merc_map.add(merc_layer)
                        merc_map.layout.width = "100%"
                        # Reserve ~44 px for the pn.Tabs header so the map column's
                        # total height equals PLOT_HEIGHT and the row doesn't overflow.
                        merc_map.layout.height = f"{PLOT_HEIGHT - 44}px"
                        merc_map.layout.overflow = "hidden"

                        # --- Polar stereographic map (GEBCO) ---
                        polar_center_zoom = fit_view(
                            valid_positions,
                            GEBCO_POLAR_STEREO_NORTH_CRS["proj4def"],
                            GEBCO_POLAR_STEREO_NORTH_CRS["resolutions"],
                        )
                        polar_center, polar_zoom = (
                            polar_center_zoom if polar_center_zoom else ((90.0, 0.0), 0)
                        )
                        polar_layer = GeoJSON(
                            data=_geojson_data,
                            point_style=_point_style,
                            hover_style=_hover_style,
                            name="stations",
                        )
                        polar_layer.on_click(_on_station_dot_click)
                        polar_map = Map(
                            center=polar_center,
                            zoom=polar_zoom,
                            max_zoom=len(GEBCO_POLAR_STEREO_NORTH_CRS["resolutions"]) - 1,
                            crs=GEBCO_POLAR_STEREO_NORTH_CRS,
                            basemap=gebco_north_wms_layer(),
                        )
                        polar_map.add(polar_layer)
                        polar_map.layout.width = "100%"
                        polar_map.layout.height = f"{PLOT_HEIGHT - 44}px"
                        polar_map.layout.overflow = "hidden"

                        station_map_pane = pn.Tabs(
                            ("Mercator", merc_map),
                            ("Polar", polar_map),
                            dynamic=False,
                            sizing_mode="stretch_width",
                        )
                    except Exception as exc:
                        logger.warning(f"station map unavailable: {exc}")

        # -----------------------------------------------------------------
        # Shared Download + Metadata feature
        # -----------------------------------------------------------------
        data_access = build_data_access(
            ds,
            url=url,
            variables=mapping_var_names,
            decoded_time=decoded_time,
            loading_target=lambda: main_app,
            station_dim=station_dim_name,
            station_index_getter=lambda: _state["station_idx"],
        )

        variables_selector.param.watch(on_var_select, parameter_names=["value"])
        dimension_group.param.watch(on_dimension_select, parameter_names=["value"])
        invert_yaxis_checkbox.param.watch(on_invert_yaxis_select, parameter_names=["value"])
        swap_axes_checkbox.param.watch(on_swap_axes_select, parameter_names=["value"])

        logger.info(f"Initial variable: {initial_var}, dimension: {dimension_group.value}")

        # The responsive QuadMesh has no height floor of its own, so its
        # container supplies a definite one.
        quadmesh_plot = pn.Row(sizing_mode="stretch_width", height=500)
        quadmesh_plot.visible = False

        # -----------------------------------------------------------------
        # Layout
        # -----------------------------------------------------------------
        # The header is a wrapping FlexBox: when the plot column narrows
        # (small window, or the Download/Metadata panel opens beside it) the
        # controls flow onto a new line instead of overflowing into the panel.
        header_items = []
        if station_picker is not None:
            header_items.append(station_picker)
        header_items.extend([
            variables_selector,
            pn.Row(Div(text='<font size="2" color="darkslategray">Dimension</font>'), dimension_group),
            frequency_selector,
            pn.Column(invert_yaxis_checkbox, swap_axes_checkbox, hide_empty_checkbox),
            pn.Column(data_access.download_button, data_access.metadata_button),
        ])

        # plot_col holds the holoviews widget at index 0; _replot() replaces
        # that slot so only the chart refreshes, never the adjacent map tabs.
        # With a station map, plot_col and map_col each take half the page width
        # (flex: 1 1 0%). The drag_splitter.js file (loaded via pn.extension
        # js_files above) wires the .pn-col-splitter element for mouse resize.
        plot_col = pn.Column(
            _fit_plot(plot(
                initial_var, _state["ds_view"], dimension_group.value,
                title=variables_selector.value,
                frequency=frequency_selector.value,
                monotonic=monotonic, featureType=featureType,
            )),
            sizing_mode="stretch_width",
            styles={"flex": "1 1 0%", "min-width": "200px"},
        )

        if station_map_pane is not None:
            _drag = pn.Spacer(
                width=6,
                height=PLOT_HEIGHT,
                css_classes=["pn-col-splitter"],
                styles={
                    "cursor": "col-resize",
                    "background": "#d0d0d0",
                    "border-left": "1px solid #bbb",
                    "border-right": "1px solid #bbb",
                    "flex-shrink": "0",
                    "transition": "background 0.15s",
                },
            )
            map_col = pn.Column(
                station_map_pane,
                sizing_mode="stretch_width",
                styles={"flex": "1 1 0%", "min-width": "200px"},
            )
            plot_pane = pn.Row(plot_col, _drag, map_col, sizing_mode="stretch_width")
        else:
            plot_pane = plot_col

        plot_container = pn.Column(
            pn.FlexBox(*header_items, flex_wrap="wrap", sizing_mode="stretch_width"),
            quadmesh_checkbox,
            quadmesh_plot,
            plot_pane,
            Spacer(height=10),
            sizing_mode="stretch_width",
            min_width=400,
        )

        # A CSS FlexBox, not a pn.Row: Row pins its min_width to the sum of
        # its children's widths — including the *hidden* side panels — so the
        # page never narrowed and the plot column slid under the panels.
        main_app = pn.FlexBox(
            plot_container,
            data_access.download_panel, data_access.metadata_panel,
            flex_wrap="nowrap",
            gap="10px",
        )
        main_app.servable()
