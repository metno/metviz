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
``.js`` again and loads it as a ``<script>``. Several spellings are therefore
vendored, because neither the bridge generation nor the version segment can be
predicted from here. ``vendor/npm/README.md`` has the table and the reasoning;
read it before changing anything under ``vendor/npm/``.

**It is a Bokeh property, and the only question that matters is whether it is
SENT.** Bokeh transmits a property only when its value differs from its
default, so repointing the class *default* changes what Python reads and
changes nothing in the browser: the document carries no ``cdn``, and the
bridge's own JavaScript bundle has ``https://unpkg.com`` compiled into it as
its default. F18 survived its first fix that way, with a green suite, for one
production deploy. A test that asks Python what ``cdn`` is cannot see this; the
test has to assert on the serialised document. See ``_repoint_widget_cdn``.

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


_CDN_PATCHED = "_metviz_cdn_injected"


def _repoint_widget_cdn(IPyWidget, url: str) -> None:
    """Make every ``IPyWidget`` carry ``cdn=url`` explicitly, so it is SENT.

    ``cdn`` is a **Bokeh property**, and the thing that matters about it is not
    what Python reads back but what ends up in the serialised document. Bokeh
    sends only properties whose value differs from their default, so a patched
    *default* is never transmitted and the browser falls back to the JS-side
    default compiled into the bridge's own bundle::

        gl.define((({Any:e,String:t})=>({bundle:[e],cdn:[t,"https://unpkg.com"]})))

    That is how finding F18 survived its own fix: the first version of this
    function assigned ``descriptor.property._default``, every Python-side
    assertion passed, and production kept fetching widget code from
    ``unpkg.com`` because the document carried no ``cdn`` at all.

    Measured, each in a clean interpreter, asserting on ``doc.to_json()``:

    ===========================================  =====================
    strategy                                     our base in the doc
    ===========================================  =====================
    ``property._default = url`` (the old fix)    **no**
    ``cdn=url`` passed at construction           yes
    ``w.cdn = url`` after construction           yes
    both ``_default`` AND ``cdn=url``            **no**
    ===========================================  =====================

    The last row is the trap, and it is why this function does **not** touch
    ``_default``: patching the default makes the explicit value equal to it, at
    which point Bokeh drops it again and the fix silently reverts. The class
    default must stay ``https://unpkg.com``. ``tests/test_panel_assets.py``
    asserts that, which reads backwards until you have been bitten by it.

    Panel constructs these models itself
    (``panel.pane.ipywidget.IPyWidget._get_ipywidget`` passes only its own pane
    params), so we are not the caller and cannot pass ``cdn=``. Wrapping
    ``__init__`` is how the value gets injected anyway, and ``setdefault``
    leaves a caller that does pass ``cdn=`` in charge.
    """
    if "cdn" not in IPyWidget.__dict__:  # pragma: no cover - would need a rename
        logger.warning("IPyWidget has no 'cdn' property; widget JS stays on the public CDN")
        return
    if getattr(IPyWidget, _CDN_PATCHED, None) == url:
        return  # already done; every app calls this, and wrappers must not nest

    original = IPyWidget.__init__

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("cdn", url)
        original(self, *args, **kwargs)

    IPyWidget.__init__ = __init__
    setattr(IPyWidget, _CDN_PATCHED, url)

    # Prove it on a real instance rather than trusting the assignment: build
    # one the way Panel does, with no cdn= of its own, and check the value is
    # one Bokeh will actually transmit.
    try:
        import ipywidgets

        probe = IPyWidget(widget=ipywidgets.Button(description=""))
        sent = probe.properties_with_values(include_defaults=False)
        if sent.get("cdn") != url:
            logger.warning(
                "IPyWidget.cdn is not serialised (document would carry %r); "
                "widget JS stays on the public CDN",
                sent.get("cdn"),
            )
    except Exception as exc:  # noqa: BLE001 - the probe must never break serving
        logger.warning("could not verify IPyWidget.cdn is serialised (%s)", exc)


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


def app_url(path: str) -> str:
    """Absolute URL for another Panel app, e.g. ``app_url("Catalog")``.

    Derived from the same ``METVIZ_ASSET_BASE`` as :func:`asset_url` by
    dropping its trailing ``/assets``, so there is one source of truth for
    "where does the browser reach us". A link between apps has both hazards
    that function's docstring describes -- it misses the ``/panel`` prefix,
    and because the apps are EMBEDDED a root-relative href resolves against
    the embedding site, asking ``cvl.eo.esa.int`` for our catalogue.
    """
    leaf = path.lstrip("/")
    if _ASSET_BASE and "://" in _ASSET_BASE:
        base = _ASSET_BASE.rstrip("/").removesuffix("/assets")
        return f"{base}/{leaf}"
    logger.warning("METVIZ_ASSET_BASE not usable; %s stays root-relative", leaf)
    return f"/{leaf}"


def set_app_icons(doc=None) -> bool:
    """Give this app's page the ADC favicon. Returns True if it was set.

    Panel builds the page from ``panel/_templates/base.html``, which falls
    back to a RELATIVE ``./favicon.ico`` when ``app_favicon`` is absent from
    the document's template variables (``panel/io/server.py``). Under the
    ``/panel`` prefix that resolves to ``/panel/favicon.ico``, which nothing
    serves -- so every app page 404s for its own icon and the tab stays
    blank. Setting the variable suppresses that fallback.

    ``apple_icon`` is set for a second reason. That template emits
    ``<link rel="apple-touch-icon" href="{{apple_icon}}">`` inside an
    ``{% if apple_icon is not defined %}`` block -- an inverted condition, so
    an UNSET value ships an empty href, and an empty href resolves to the
    page itself: iOS downloads the HTML and tries to read it as an image.
    Defining it suppresses both apple-touch links today, and if upstream ever
    fixes the condition our own icon is already the value it will emit. Until
    then iOS falls back to ``/apple-touch-icon.png`` at the origin, which
    ncapp serves.

    Never raises: a missing icon must not stop the app serving.
    """
    try:
        import panel as pn

        target = doc if doc is not None else pn.state.curdoc
        if target is None:  # imported outside a session (tests, tooling)
            return False
        target.template_variables["app_favicon"] = asset_url("favicon.ico")
        target.template_variables["apple_icon"] = asset_url("apple-touch-icon.png")
        return True
    except Exception as exc:  # noqa: BLE001 - never break serving over an icon
        logger.warning("could not set the app icons (%s)", exc)
        return False
