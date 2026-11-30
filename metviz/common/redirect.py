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

"""Safe client-side redirect component for Panel."""

from __future__ import annotations

import panel as pn
import param


class Redirector(pn.reactive.ReactiveHTML):
    """Trigger a browser navigation from the server side, without ``eval``.

    Set :attr:`url` (via :meth:`redirect`) to an absolute or relative URL and
    the browser navigates there using ``window.location.assign``. The value is
    reset to ``''`` after the redirect fires so the component can be reused.
    """

    url = param.String(
        default="",
        allow_None=False,
        doc="Target URL. Setting this triggers a client-side redirect.",
    )

    def __init__(self) -> None:
        super().__init__(height=0, width=0, margin=0)

    def redirect(self, target_url: str) -> None:
        """Navigate the browser to *target_url*."""
        self.url = target_url

    _template = "<div id='pn-redirector'></div>"
    _scripts = {
        "url": """
        if (data.url !== '') {
            window.location.assign(data.url);
            data.url = '';
        }
        """
    }
