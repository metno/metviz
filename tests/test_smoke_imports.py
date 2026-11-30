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

"""Smoke test: every importable library module loads cleanly against the real
viz stack (catches missing deps, syntax errors, bad top-level statements).

The app entry points (``TSP/main.py``, ``trj/main.py``) are intentionally
excluded — they execute Panel server setup at import time and require a live
session / network.
"""

import importlib

import pytest

LIBRARY_MODULES = [
    "common",
    "common.urls",
    "common.dataprep",
    "common.data",
    "common.variables",
    "common.routing",
    "common.csw",
    "common.html",
    "common.download",
    "common.data_access",
    "common.widgets",
    "common.redirect",
    "common.browser_storage",
    "common.logging_utils",
    "common.plotting",
    "common.plot_panel",
    "common.trajectory",
    "common.wms",
    "utility",  # ncapp feature-type models
]


@pytest.mark.parametrize("module", LIBRARY_MODULES)
def test_module_imports(module):
    assert importlib.import_module(module) is not None
