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

"""Small helpers to render nested dictionaries (dataset attrs) as HTML."""

from __future__ import annotations

import json
from typing import Any


def _format_value(value: Any, level: int, renderer) -> str:
    if isinstance(value, dict):
        return renderer(value, level + 1)
    if isinstance(value, list):
        return json.dumps(value)
    return str(value)


def dict_to_html(dd: dict, level: int = 0) -> str:
    """Render *dd* as indented ``<br>``-separated bold key/value lines."""
    text = ""
    for key, value in dd.items():
        indent = "&nbsp;" * (4 * level)
        text += f"<br>{indent}<b>{key}</b>: {_format_value(value, level, dict_to_html)}"
    return text


def dict_to_html_ul(dd: dict, level: int = 0) -> str:
    """Render *dd* as nested ``<ul>``/``<li>`` lists."""
    text = "<ul>"
    for key, value in dd.items():
        text += f"<li><b>{key}</b>: {_format_value(value, level, dict_to_html_ul)}</li>"
    return text + "</ul>"
