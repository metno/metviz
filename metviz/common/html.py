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

"""Render dataset values as HTML, escaped.

Everything built here is handed to a Bokeh ``Div``, an ipyleaflet ``HTML``
popup or a Panel pane, all of which render their string as MARKUP -- that is
the point of them, and the literal ``<b>``/``<br>`` in the callers' format
strings is there to be rendered.

So every value interpolated into that markup has to be escaped, because the
values are not ours:

* dataset attributes, variable ``long_name``/``units`` and trajectory names
  come out of a file at a URL the visitor chooses (``?url=`` on the embed
  routes; ``allowed_dataset_hosts()`` is empty by default, so any public host
  is accepted, by design -- see ``common/urls.py``);
* CSW record titles and URLs come from whatever catalogue answered;
* the ``?url=`` parameter itself is reflected back into the "Invalid URL"
  and "Can't load dataset" messages, which is the shortest path of the lot:
  a crafted link needs no hostile dataset at all.

And the CSP cannot save us here. ``script-src`` carries ``'unsafe-inline'``
because Bokeh and Panel emit inline ``<script>`` blocks, and that permits
inline event handlers too, so an ``onerror=`` smuggled into one of these
strings runs.

``esc`` and ``safe_url`` are therefore the only two ways a value may enter
markup in this codebase, and ``tests/test_html_escaping.py`` walks the AST of
every app module to hold that -- a new popup cannot quietly interpolate raw.
"""

from __future__ import annotations

import html as _html  # stdlib; this module shadows the name only inside `common`
import json
from typing import Any
from urllib.parse import urlsplit

#: Schemes allowed to reach an ``href``. Anything else -- ``javascript:``,
#: ``data:``, ``vbscript:`` -- is a click-to-execute hole that escaping alone
#: does not close, because the quotes stay intact and the browser still
#: follows the URL.
_SAFE_URL_SCHEMES = frozenset({"http", "https"})


def esc(value: Any) -> str:
    """Escape *value* for interpolation into markup.

    ``quote=True``, so a value is safe inside an attribute as well as in text
    -- callers should not have to know which they are writing. ``None``
    becomes the empty string rather than the text "None".
    """
    return _html.escape("" if value is None else str(value), quote=True)


def safe_url(value: Any) -> str:
    """Escape *value* for an ``href``/``src``, or return "" if it is not http(s).

    Escaping is necessary but not sufficient for a URL: ``esc`` keeps a
    ``javascript:`` URL from breaking out of the attribute, and the browser
    then runs it on click anyway. Relative URLs are rejected as well; every
    link we build is absolute.
    """
    if value is None:
        return ""
    text = str(value).strip()
    try:
        scheme = urlsplit(text).scheme.lower()
    except ValueError:  # malformed enough that urlsplit gives up
        return ""
    return esc(text) if scheme in _SAFE_URL_SCHEMES else ""


def _format_value(value: Any, level: int, renderer) -> str:
    """Render one attribute value, escaped.

    The *renderer* branch returns markup this module has already escaped, so
    it is passed through untouched -- escaping it again would show the reader
    ``&lt;li&gt;``. The other two branches are leaves and are escaped here.
    """
    if isinstance(value, dict):
        return renderer(value, level + 1)
    if isinstance(value, list):
        return esc(json.dumps(value))
    return esc(value)


def dict_to_html(dd: dict, level: int = 0) -> str:
    """Render *dd* as indented ``<br>``-separated bold key/value lines."""
    text = ""
    for key, value in dd.items():
        indent = "&nbsp;" * (4 * level)
        text += f"<br>{indent}<b>{esc(key)}</b>: {_format_value(value, level, dict_to_html)}"
    return text


def dict_to_html_ul(dd: dict, level: int = 0) -> str:
    """Render *dd* as nested ``<ul>``/``<li>`` lists."""
    text = "<ul>"
    for key, value in dd.items():
        text += f"<li><b>{esc(key)}</b>: {_format_value(value, level, dict_to_html_ul)}</li>"
    return text + "</ul>"
