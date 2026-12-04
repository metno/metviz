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

"""The example datasets the Search Catalog offers.

Here rather than in the app so it can be checked without starting Panel:
``tests/test_examples.py`` reads the labels offline, and a ``network`` test
fetches every one and asserts its real ``featureType`` matches the group its
label claims. That is the control that matters -- one of these had pointed at
a collection that no longer exists, and the catalog offered it regardless.
"""

from __future__ import annotations

# Example datasets, grouped by featureType, offered until CSW search lands.
#
# Every entry was fetched (``<url>.das``) when it was added, and the label is
# the dataset's own ``title`` attribute, not a guess -- "Time Series Profile 2"
# used to point at arcticdata/met.no/obs-temp, a collection that no longer
# exists at all, and nothing said so. Each group needs at least two live
# entries, because these are what anyone demonstrating MetViz reaches for.
_THREDDS = "https://thredds.met.no/thredds/dodsC"
_NODC = "https://opendap1.nodc.no/thredds/dodsC"

EXAMPLE_RESOURCES = {
    # --- timeSeries
    "Time series — SYNOP Svalbard Airport": f"{_THREDDS}/arcticdata/obsSynop/01008",
    "Time series — SYNOP Ny-Ålesund": f"{_THREDDS}/arcticdata/obsSynop/01007",
    "Time series — SYNOP Tromsø/Langnes": f"{_THREDDS}/arcticdata/obsSynop/01025",
    "Time series — SYNOP Bodø VI": f"{_THREDDS}/arcticdata/obsSynop/01152",
    "Time series — Kongsvegen AWS sw200": f"{_THREDDS}/arcticdata/infranor/UiO-Kongsvegen-AWS/UiO-Kongsvegen-AWS-sw200-agg.ncml",
    "Time series — Kongsvegen AWS sw210": f"{_THREDDS}/arcticdata/infranor/UiO-Kongsvegen-AWS/UiO-Kongsvegen-AWS-sw210-agg.ncml",
    # --- profile
    "Profile — Station M chemistry (v2)": f"{_NODC}/chemistry/StationM/StationM_2008_2019_v2.nc",
    "Profile — Station M chemistry (v1)": f"{_NODC}/chemistry/StationM/StationM_2008_2019_v1.nc",
    "Profile — SIMBA-510 thermistor chain temperatures": f"{_THREDDS}/arcticdata/arctic-passion/UiT-drifters/SIMBA/simba-510_temperatures2022.nc",
    "Profile — SIMBA-510 heating-induced temperature difference": f"{_THREDDS}/arcticdata/arctic-passion/UiT-drifters/SIMBA/simba-510_tdeltas2022.nc",
    # --- timeSeriesProfile
    "Time series profile — Permafrost JUVVASSHØE": f"{_THREDDS}/arcticdata/frost2netcdf-permafrost/SN15270/SN15270-aggregated.ncml",
    "Time series profile — Permafrost ISKORAS II": f"{_THREDDS}/arcticdata/frost2netcdf-permafrost/SN97710/SN97710-aggregated.ncml",
    "Time series profile — Permafrost SNØHEIM": f"{_THREDDS}/arcticdata/frost2netcdf-permafrost/SN9380/SN9380-aggregated.ncml",
    "Time series profile — Permafrost SN99868": f"{_THREDDS}/arcticdata/frost2netcdf-permafrost/SN99868/SN99868-aggregated.ncml",
    # --- trajectory
    "Trajectory — UiT drifter AWS-ITO 2022": f"{_THREDDS}/arcticdata/arctic-passion/UiT-drifters/AWS-ITO/aws_2022.nc",
    "Trajectory — UiT drifter SIMBA-510 air temperature": f"{_THREDDS}/arcticdata/arctic-passion/UiT-drifters/SIMBA/simba-510_air-temperature2022.nc",
}
