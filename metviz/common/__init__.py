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

"""Shared utilities for the metviz Panel applications (``TSP`` and ``trj``).

This package holds code that is reused across the directory-served Panel apps:
URL/feature-type validation, dataset loading, plottable-variable discovery,
metadata/download widget builders and a safe client-side redirect helper.

It is made importable inside the container by mounting ``metviz/common`` and
adding its parent directory to ``PYTHONPATH`` (see ``docker-compose.yml``).
App-specific glue (layout, callbacks) stays inside each app directory.
"""
