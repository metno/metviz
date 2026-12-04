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

"""Point the ipywidgets bridge at assets we serve, instead of a public CDN.

Panel's own resources are already self-hosted (``PANEL_CDN_ROOT`` plus the
mirror the entrypoint builds). Three things remained on public CDNs, all of
them reached through ``ipywidgets_bokeh``:

- ``ipywidgets_bokeh.widget.IPyWidget.__javascript__`` -> RequireJS (cdnjs)
- ``IPyWidget.__css__``, patched by ``panel.io.ipywidget`` -> Font Awesome 4
  (cdnjs)
- ``IPyWidget.cdn`` -> ``https://unpkg.com``, the base the bridge fetches
  widget *code* from at runtime (finding F18)

The first two are plain lists, so they can be reassigned before the apps serve.
Font Awesome needs nothing vendored: Panel bundles Font Awesome 5 along with
its official ``v4-shims`` compatibility stylesheet, which is exactly what the
hardcoded v4 reference is for. RequireJS has no local copy anywhere, so it is
vendored in ``metviz/assets/vendor``.

The third is different in kind and is the reason this module exists at all.
Every page that draws a map renders an ``ipyleaflet`` widget, and the bridge
loads that widget's JavaScript from ``cdn`` *at runtime*, so the URL appears
nowhere in our source and ``tests/test_external_origins.py`` cannot see it.

``cdn`` is only the BASE: the bridge appends ``/<package>@<version>/dist/index``
and then, on the version production runs, hands that to RequireJS, which appends
``.js`` again and loads it as a ``<script>``. Both spellings are therefore
vendored, because the two bridge generations disagree about which one is
requested. ``vendor/npm/README.md`` has the table and the reasoning; read it
before changing anything under ``vendor/npm/``.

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


# Where the vendored npm tree is served from, relative to METVIZ_ASSET_BASE.
# The bridge appends "/<package>@<version>/dist/<file>" to this, so it is a
# base directory and not a file. See vendor/npm/README.md.
_NPM_SUBPATH = "/vendor/npm"


def _repoint_widget_cdn(IPyWidget, url: str) -> None:
    """Override the class default of ``IPyWidget.cdn`` to *url*.

    ``cdn`` is a **Bokeh property**, not a plain list like ``__javascript__``,
    so none of the obvious ways to set it work and the wrong ones fail
    *silently*. Verified against Bokeh 3.9.1 / ipywidgets_bokeh 1.8.0:

    - ``IPyWidget.cdn = url`` replaces the ``PropertyDescriptor`` and breaks
      the property outright.
    - ``IPyWidget.cdn.default_value = url`` is the trap: ``default_value`` does
      not exist on the descriptor (``hasattr`` is ``False``), so that line
      invents an attribute Bokeh never reads, raises nothing, and leaves the
      default at ``https://unpkg.com``. It looks exactly like a working fix.
    - ``...property._default = url`` is what takes, and it is the only thing
      assigned here.
    - ``...property._raw_default`` must NOT be assigned. It is a *method* that
      returns ``_default``; storing a string there makes the property raise
      ``TypeError: 'str' object is not callable`` on construction.

    ``_default`` is a private Bokeh attribute and there is no public route to
    it: ``cdn`` is a documented *constructor* parameter, but Panel builds these
    models itself (``panel.pane.ipywidget.IPyWidget._get_ipywidget`` passes only
    its own pane params), so nothing of ours is at the construction site to pass
    ``cdn=``. The class default is therefore the only lever, which is why
    ``tests/test_panel_assets.py`` asserts on a real model instance: that test
    is the only thing standing between us and a silent regression on the next
    Bokeh upgrade.
    """
    try:
        descriptor = IPyWidget.__dict__["cdn"]
    except KeyError:  # pragma: no cover - the property would have to be renamed
        logger.warning("IPyWidget has no 'cdn' property; widget JS stays on the public CDN")
        return
    descriptor.property._default = url
    # The non-circular read: this is the route Bokeh itself takes to a class
    # default (class_default -> themed_default -> _raw_default() -> _default).
    # Reading back _default would only prove the assignment happened.
    actual = IPyWidget.lookup("cdn").class_default(IPyWidget)
    if actual != url:
        logger.warning(
            "could not repoint IPyWidget.cdn (reads %r, wanted %r); widget JS stays on the public CDN",
            actual,
            url,
        )


def asset_url(name: str) -> str:
    """Absolute URL for a file in ``metviz/assets``, for the browser to fetch.

    Panel's ``js_files``/``css_files`` go into the document as ``<script src>``
    and ``<link href>`` exactly as given, and nothing rewrites them afterwards.
    A root-relative ``/assets/x.js`` is therefore wrong twice over:

    - behind the proxy the apps are served under ``/panel``, so it misses the
      prefix and 404s (the splitter never loaded in production);
    - and the apps are EMBEDDED, so a root-relative URL resolves against the
      embedding site - ``cvl.eo.esa.int`` would be asked for our asset.

    That second one is the same hazard this module's other URLs are absolute
    for. Falls back to the root-relative path when ``METVIZ_ASSET_BASE`` is
    unset, which is the dev case where the apps are served from the root.
    """
    leaf = name.lstrip("/")
    if _ASSET_BASE and "://" in _ASSET_BASE:
        return f"{_ASSET_BASE.rstrip('/')}/{leaf}"
    logger.warning("METVIZ_ASSET_BASE not usable; %s stays root-relative", leaf)
    return f"/assets/{leaf}"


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
            base = _ASSET_BASE.rstrip("/")
            IPyWidget.__javascript__ = [f"{base}/vendor/require.min.js"]
            _repoint_widget_cdn(IPyWidget, f"{base}{_NPM_SUBPATH}")
            changed = True
        else:
            logger.warning("METVIZ_ASSET_BASE not usable; RequireJS stays on the public CDN")
    except Exception as exc:  # noqa: BLE001 - self-hosting is best-effort
        logger.warning("could not localise ipywidget assets (%s); using the public CDN", exc)

    return changed
