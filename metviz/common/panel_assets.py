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

"""Point the ipywidgets bridge at assets we serve, instead of cdnjs.

Panel's own resources are already self-hosted (``PANEL_CDN_ROOT`` plus the
mirror the entrypoint builds). The two that remain come from the ipywidgets
bridge, which hardcodes cdnjs URLs as class attributes:

- ``ipywidgets_bokeh.widget.IPyWidget.__javascript__`` -> RequireJS
- ``IPyWidget.__css__``, patched by ``panel.io.ipywidget`` -> Font Awesome 4

Both are plain lists, so they can be reassigned before the apps serve. Font
Awesome needs nothing vendored: Panel bundles Font Awesome 5 along with its
official ``v4-shims`` compatibility stylesheet, which is exactly what the
hardcoded v4 reference is for. RequireJS has no local copy anywhere, so it is
vendored in ``metviz/assets/vendor``.

URLs must be absolute. The apps are embedded by other sites, so a relative URL
would resolve against the embedding page's origin.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# Served by the entrypoint's panel-cdn static dir; same value Panel uses for
# its own resources, so the two cannot disagree about where the mirror is.
_PANEL_CDN_ROOT = os.environ.get("PANEL_CDN_ROOT", "").strip()
# metviz/assets, served by panel serve's "assets" static dir.
_ASSET_BASE = os.environ.get("METVIZ_ASSET_BASE", "").strip()


def _panel_dist_url() -> str | None:
    """Absolute URL of the mirrored panel dist, or None if not configured."""
    if not _PANEL_CDN_ROOT or "://" not in _PANEL_CDN_ROOT:
        return None
    try:
        from panel.io.resources import JS_VERSION
    except ImportError:
        return None
    return f"{_PANEL_CDN_ROOT.rstrip('/')}/{JS_VERSION}/dist"


def localise_ipywidget_assets() -> bool:
    """Repoint the bridge's CDN assets locally. Returns True if anything changed.

    Never raises: failing to self-host an asset must not stop the app serving,
    it just leaves that asset on the public CDN.
    """
    try:
        from ipywidgets_bokeh.widget import IPyWidget
    except ImportError:
        return False  # bridge not installed; nothing references the CDN

    changed = False
    try:
        dist = _panel_dist_url()
        if dist:
            # all.min.css is already loaded from the mirror; v4-shims maps the
            # v4 class names the bridge's markup still uses onto Font Awesome 5.
            IPyWidget.__css__ = [
                f"{dist}/bundled/font-awesome/css/all.min.css",
                f"{dist}/bundled/font-awesome/css/v4-shims.min.css",
            ]
            changed = True
        else:
            logger.warning("PANEL_CDN_ROOT not usable; Font Awesome stays on the public CDN")

        if _ASSET_BASE and "://" in _ASSET_BASE:
            IPyWidget.__javascript__ = [f"{_ASSET_BASE.rstrip('/')}/vendor/require.min.js"]
            changed = True
        else:
            logger.warning("METVIZ_ASSET_BASE not usable; RequireJS stays on the public CDN")
    except Exception as exc:  # noqa: BLE001 - self-hosting is best-effort
        logger.warning("could not localise ipywidget assets (%s); using the public CDN", exc)

    return changed
