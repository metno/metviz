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

"""The ipywidgets bridge must load its assets from us, not from cdnjs."""

from __future__ import annotations

import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def bridge(monkeypatch):
    """A stand-in for ipywidgets_bokeh.widget.IPyWidget with the CDN defaults."""
    import sys
    import types

    from common import panel_assets

    class IPyWidget:
        __javascript__ = ["https://cdnjs.cloudflare.com/ajax/libs/require.js/2.3.4/require.min.js"]
        __css__ = ["https://cdnjs.cloudflare.com/ajax/libs/font-awesome/4.5.0/css/font-awesome.css"]

    module = types.ModuleType("ipywidgets_bokeh.widget")
    module.IPyWidget = IPyWidget
    pkg = types.ModuleType("ipywidgets_bokeh")
    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh", pkg)
    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh.widget", module)
    return panel_assets, IPyWidget


def _configure(monkeypatch, panel_assets, *, cdn_root, asset_base):
    monkeypatch.setattr(panel_assets, "_PANEL_CDN_ROOT", cdn_root)
    monkeypatch.setattr(panel_assets, "_ASSET_BASE", asset_base)


def test_assets_are_repointed_at_our_own_origin(bridge, monkeypatch):
    panel_assets, widget = bridge
    _configure(
        monkeypatch,
        panel_assets,
        cdn_root="https://metviz.met.no/panel/panel-cdn/",
        asset_base="https://metviz.met.no/panel/assets",
    )
    assert panel_assets.localise_ipywidget_assets() is True

    everything = widget.__javascript__ + widget.__css__
    assert everything, "nothing was set"
    for url in everything:
        assert url.startswith("https://metviz.met.no/"), url
        assert "cdnjs" not in url and "cdn.holoviz.org" not in url
    # Font Awesome 5 needs the v4 shim: the bridge's markup uses v4 class names.
    assert any("v4-shims" in url for url in widget.__css__)
    assert any("require.min.js" in url for url in widget.__javascript__)


def test_urls_are_absolute(bridge, monkeypatch):
    """Embedded pages resolve relative URLs against the embedding site."""
    panel_assets, widget = bridge
    _configure(
        monkeypatch,
        panel_assets,
        cdn_root="https://metviz.met.no/panel/panel-cdn/",
        asset_base="https://metviz.met.no/panel/assets",
    )
    panel_assets.localise_ipywidget_assets()
    for url in widget.__javascript__ + widget.__css__:
        assert "://" in url, f"relative URL would break when embedded: {url}"


def test_unconfigured_leaves_the_cdn_defaults_alone(bridge, monkeypatch):
    """Misconfiguration must fall back to the CDN, not to a broken URL."""
    panel_assets, widget = bridge
    before_js = list(widget.__javascript__)
    before_css = list(widget.__css__)
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base="")

    assert panel_assets.localise_ipywidget_assets() is False
    assert widget.__javascript__ == before_js
    assert widget.__css__ == before_css


def test_a_rootless_url_is_rejected(bridge, monkeypatch):
    """An empty PUBLIC_HOST yields 'https:///...'; that must not be used."""
    panel_assets, widget = bridge
    before = list(widget.__javascript__)
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base="/panel/assets")
    panel_assets.localise_ipywidget_assets()
    assert widget.__javascript__ == before


def test_missing_bridge_is_not_an_error(monkeypatch):
    """ipywidgets_bokeh absent simply means nothing references the CDN."""
    import sys

    from common import panel_assets

    monkeypatch.setitem(sys.modules, "ipywidgets_bokeh.widget", None)
    assert panel_assets.localise_ipywidget_assets() is False


def test_requirejs_is_vendored():
    """It has no local copy in any installed package, so we ship one."""
    vendored = REPO / "metviz" / "assets" / "vendor" / "require.min.js"
    assert vendored.is_file()
    assert vendored.stat().st_size > 10_000
    assert "requirejs" in vendored.read_text(errors="ignore")[:200]


def test_every_app_localises_its_assets():
    """All four served apps must call it, or one of them keeps using the CDN."""
    for app in ("TSP", "trj", "catalog", "OGC_client"):
        source = (REPO / "metviz" / app / "main.py").read_text()
        assert "localise_ipywidget_assets()" in source, app


# --- The widget CDN (finding F18) -------------------------------------------
#
# Everything above this line uses a stub, which is fine for __javascript__ and
# __css__: they are plain lists. `cdn` is a Bokeh property, and a stub of a
# Bokeh property is exactly the kind of fake that let this bug live for months
# (`#17` self-hosted RequireJS so that RequireJS could fetch from unpkg, with no
# test watching). So these tests use the REAL model and assert on a real
# INSTANCE, which is the only value on the path to the browser.

ASSET_BASE = "https://metviz.met.no/panel/assets"


@pytest.fixture
def real_bridge():
    """The real `IPyWidget`, with every class-level default restored after."""
    from ipywidgets_bokeh.widget import IPyWidget

    descriptor = IPyWidget.__dict__["cdn"]
    missing = object()
    saved_default = descriptor.property._default
    # The fix wraps `__init__`, so a test that applies it must put the original
    # back or every later test in the session gets our cdn injected.
    saved_init = IPyWidget.__init__
    saved_sentinel = getattr(IPyWidget, "_metviz_cdn_injected", missing)
    # `__javascript__` is not defined on the class until something sets it, and
    # `__css__` only exists once `panel.io.ipywidget` has been imported, so
    # restore "absent" as absent rather than as None.
    saved_lists = {name: IPyWidget.__dict__.get(name, missing) for name in ("__javascript__", "__css__")}
    try:
        yield IPyWidget
    finally:
        descriptor.property._default = saved_default
        IPyWidget.__init__ = saved_init
        if saved_sentinel is missing:
            if "_metviz_cdn_injected" in IPyWidget.__dict__:
                delattr(IPyWidget, "_metviz_cdn_injected")
        else:
            IPyWidget._metviz_cdn_injected = saved_sentinel
        for name, value in saved_lists.items():
            if value is missing:
                if name in IPyWidget.__dict__:
                    delattr(IPyWidget, name)
            else:
                setattr(IPyWidget, name, value)


def _instance(IPyWidget):
    """A real model instance.

    `widget=None` is not an option: the constructor calls `get_view_spec()` on
    it. A plain Button needs no ipyleaflet and no network.

    Passes no `cdn=`, deliberately: that is the shape Panel constructs these
    in, so a fix that only works when the caller cooperates fails here.

    If this line raises `TypeError: 'str' object is not callable`, something
    assigned to the property's `_raw_default`, which is a METHOD and not a
    value. That arrives as a test *error* rather than a failure and the
    traceback points into Bokeh rather than at the cause.
    """
    import ipywidgets

    return IPyWidget(widget=ipywidgets.Button(description="x"))


def _doc_json(model) -> str:
    """What the browser is actually sent, as text to search.

    Everything about F18 turns on this and not on what Python reads back, so
    the tests that matter go through a real `Document`.
    """
    from bokeh.document import Document

    doc = Document()
    doc.add_root(model)
    return repr(doc.to_json())


def test_the_cdn_actually_reaches_the_browser(real_bridge, monkeypatch):
    """The whole point of F18, asserted where it is decided: the document.

    This is the test the first version of this work did not have. It had one
    that *looked* like this and used
    `properties_with_values(include_defaults=True)`, commented "literally what
    gets serialised to the browser". That is the one keyword that makes the
    assertion vacuous: Bokeh serialises with `include_defaults=False`, so a
    property equal to its default is dropped. The old fix patched the class
    *default*, every Python-side assertion passed, and production fetched
    widget JS from unpkg.com for a full deploy anyway.
    """
    from common import panel_assets

    IPyWidget = real_bridge
    # Known to discriminate, and the mechanism in one line: unpatched, the
    # document carries NEITHER value. `cdn` equals its default, so Bokeh omits
    # it, and the browser is left with the `https://unpkg.com` compiled into
    # the bridge's own bundle. "No unpkg in the document" is therefore not
    # evidence of anything - which is the other reason the old test passed.
    unpatched = _instance(IPyWidget)
    assert "cdn" not in unpatched.properties_with_values(include_defaults=False)
    before = _doc_json(unpatched)
    assert "unpkg.com" not in before and ASSET_BASE not in before

    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    assert panel_assets.localise_ipywidget_assets() is True

    after = _doc_json(_instance(IPyWidget))
    assert f"{ASSET_BASE}/vendor/npm" in after, "our base is not in the document; the browser is never told"
    assert "unpkg.com" not in after


def test_the_cdn_is_in_the_properties_bokeh_transmits(real_bridge, monkeypatch):
    """`include_defaults=False` is the set Bokeh sends. The other one lies."""
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()

    sent = _instance(IPyWidget).properties_with_values(include_defaults=False)
    assert sent.get("cdn") == f"{ASSET_BASE}/vendor/npm"


def test_panel_gets_the_cdn_without_passing_it(real_bridge, monkeypatch):
    """Panel builds these models and passes only its own params.

    So the value has to arrive without any caller of ours asking for it, which
    is why `__init__` is wrapped rather than the construction site changed.
    `_instance` deliberately passes no `cdn=`, the same as Panel.
    """
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()
    assert _instance(IPyWidget).cdn == f"{ASSET_BASE}/vendor/npm"


def test_an_explicit_cdn_from_a_caller_still_wins(real_bridge, monkeypatch):
    """`setdefault`, not an override: a caller that passes `cdn=` keeps it."""
    import ipywidgets
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()
    model = IPyWidget(widget=ipywidgets.Button(description="x"), cdn="https://example.invalid")
    assert model.cdn == "https://example.invalid"


def test_repointing_twice_does_not_nest_the_wrapper(real_bridge, monkeypatch):
    """Every app calls `localise_ipywidget_assets()`; wrappers must not stack."""
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()
    first = IPyWidget.__init__
    panel_assets.localise_ipywidget_assets()
    assert IPyWidget.__init__ is first
    assert _instance(IPyWidget).cdn == f"{ASSET_BASE}/vendor/npm"


def test_the_obvious_patch_is_a_no_op(real_bridge):
    """`IPyWidget.cdn.default_value = url` invents an attribute Bokeh never reads.

    Kept as a one-line proof that the plausible fix does nothing. If a Bokeh
    upgrade ever makes `default_value` exist, this fails - which is what we
    want: it would mean there is now a second, public-looking place to set
    this, and `_repoint_widget_cdn` should be revisited.
    """
    IPyWidget = real_bridge
    assert not hasattr(IPyWidget.cdn, "default_value")
    # And the other trap: `_raw_default` is a method, not a value.
    assert callable(IPyWidget.__dict__["cdn"].property._raw_default)


def test_the_class_default_must_stay_the_public_cdn(real_bridge, monkeypatch):
    """Reads backwards, and is the most important test in this file.

    Bokeh transmits a property only when its value differs from its default.
    So if someone "tidies up" by *also* repointing the class default to our
    base, the injected value becomes equal to it, Bokeh drops it from the
    document, and the browser silently goes back to the bridge's compiled-in
    `https://unpkg.com`. The fix reverts with no test failing anywhere else and
    no symptom this side of a browser.

    Measured, each in a clean interpreter, on `doc.to_json()`:

    - `property._default = url` alone ............ our base absent
    - `cdn=url` at construction .................. our base present
    - `w.cdn = url` after construction ........... our base present
    - BOTH `_default` and `cdn=url` .............. our base **absent**

    Hence: leaving the default pointing at unpkg.com is load-bearing. It is
    what makes our value a non-default that Bokeh has to send.
    """
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()

    assert IPyWidget.lookup("cdn").class_default(IPyWidget) == "https://unpkg.com", (
        "the class default was repointed; that stops Bokeh sending our value"
    )
    # And the consequence that makes it matter.
    assert f"{ASSET_BASE}/vendor/npm" in _doc_json(_instance(IPyWidget))


def test_patching_the_default_too_would_break_serialisation(real_bridge, monkeypatch):
    """Proves the claim above rather than asserting it, so it cannot rot.

    If a future Bokeh starts transmitting defaults, this fails and the comment
    in `_repoint_widget_cdn` needs rewriting - which is the point.
    """
    from common import panel_assets

    IPyWidget = real_bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    panel_assets.localise_ipywidget_assets()
    url = f"{ASSET_BASE}/vendor/npm"
    assert url in _doc_json(_instance(IPyWidget))

    # Now make the mistake deliberately.
    IPyWidget.__dict__["cdn"].property._default = url
    assert url not in _doc_json(_instance(IPyWidget)), (
        "equal to the default and still transmitted; revisit _repoint_widget_cdn"
    )


def _bridge_module_url(cdn: str, module: str, version: str) -> str:
    """The URL `ipywidgets_bokeh` builds for a widget module.

    A transcription of `split_package` / `get_cdn_url` from
    `ipywidgets_bokeh/dist/ipywidgets_bokeh.js`, which both loader generations
    build identically. `file_name` defaults to `"index"` with NO extension, and
    `version` goes in verbatim.

    **This is the configured base, not necessarily the URL fetched**, and the
    difference bit us once:

    - **1.7.0** (what production runs) feeds it to
      `requirejs.config({paths: {<name>: <this>}})` and then `requirejs([name])`
      - so **RequireJS appends `.js`** and loads it as a `<script>`. The real
        request is `.../dist/index.js`, governed by CSP `script-src`.
    - **1.8.0** fetches this path verbatim with `fetch()` and evaluates it with
      `new Function()`. The real request is `.../dist/index`, governed by
      `connect-src`.

    So both spellings must be served. `test_both_spellings_are_vendored` is the
    assertion that keeps that true; do not "tidy" either file away.
    """
    package_name, file_name = module, "index"
    sep = module.find("/")
    if sep != -1 and module.startswith("@"):
        sep = module.find("/", sep + 1)
    if sep != -1:
        package_name, file_name = module[:sep], module[sep + 1 :]
    return f"{cdn}/{package_name}@{version}/dist/{file_name}"


def _vendored_path(url: str):
    """Map a served asset URL back to the file in the repo that answers it."""
    assert url.startswith(ASSET_BASE + "/"), url
    return REPO / "metviz" / "assets" / url[len(ASSET_BASE) + 1 :]


def test_jupyter_leaflet_is_vendored_at_the_url_the_bridge_will_request():
    """A Python test cannot see the browser fetch, but it can see a 404.

    The layout is dictated by the loader, not chosen: get the directory name or
    the extension wrong and the browser 404s against our own host instead of
    succeeding against unpkg - which is invisible to every other check here,
    and shows up only as a map that silently fails to draw.
    """
    from ipyleaflet import Map

    leaflet_map = Map()
    url = _bridge_module_url(
        f"{ASSET_BASE}/vendor/npm",
        leaflet_map._view_module,
        leaflet_map._view_module_version,
    )
    path = _vendored_path(url)
    assert path.is_file(), f"the bridge will request {url}, which nothing answers"
    # RequireJS (1.7.0, production) appends .js to the configured paths entry.
    js = path.with_name(path.name + ".js")
    assert js.is_file(), f"RequireJS will request {url}.js, which nothing answers"
    head = path.read_text(errors="ignore")[:400]
    # It must be the AMD build from npm, not the JupyterLab federated bundle
    # that the ipyleaflet wheel ships (which the loader cannot use).
    assert head.lstrip().startswith("/*!") or "define(" in head, head[:120]
    assert 'define(["module","@jupyter-widgets/base"]' in head, head[:200]


def test_every_asset_the_vendored_bundle_references_is_vendored_too():
    """The bundle resolves its hashed assets against its own directory.

    `module.uri` -> webpack `publicPath`, so a missing PNG is fetched from us
    and 404s. Parsed out of the bundle rather than listed by hand, so an
    upgrade that changes the hashes cannot pass this quietly.
    """
    import re

    from ipyleaflet import Map

    leaflet_map = Map()
    url = _bridge_module_url(
        f"{ASSET_BASE}/vendor/npm",
        leaflet_map._view_module,
        leaflet_map._view_module_version,
    )
    bundle = _vendored_path(url)
    referenced = set(re.findall(r'\.p\s*\+\s*"([^"]+)"', bundle.read_text(errors="ignore")))
    assert referenced, "expected the bundle to reference at least one hashed asset"
    for name in sorted(referenced):
        assert (bundle.parent / name).is_file(), f"{name} is referenced but not vendored"


def test_our_static_handler_actually_answers_that_url():
    """Closest thing to the browser check that still runs offline.

    The tests above prove the pointer moved and that a file sits at the right
    path. This one proves the server we actually run answers the request, by
    mounting `metviz/assets` through the same `StaticFileHandler` that
    `panel serve --static-dirs assets=/assets` uses. A wrongly laid-out tree
    404s against our own host instead of succeeding against unpkg, and that is
    invisible to every other check in this file.

    What it still does not prove: that the browser *made* the request. Only a
    page load with the console open, or the CSP report stream, can show that.
    """
    import asyncio

    from ipyleaflet import Map
    from tornado.httpclient import AsyncHTTPClient, HTTPClientError
    from tornado.web import Application, StaticFileHandler

    leaflet_map = Map()
    url = _bridge_module_url(
        f"{ASSET_BASE}/vendor/npm",
        leaflet_map._view_module,
        leaflet_map._view_module_version,
    )
    request_path = "/panel/assets/" + url[len(ASSET_BASE) + 1 :]
    assets = REPO / "metviz" / "assets"

    async def fetch_all():
        app = Application([(r"/panel/assets/(.*)", StaticFileHandler, {"path": str(assets)})])
        server = app.listen(0, address="127.0.0.1")
        port = next(iter(server._sockets.values())).getsockname()[1]
        client = AsyncHTTPClient()
        try:
            out = {}
            resolved = request_path.replace("@^0.20", "@0.20.0")
            for label, path in (
                ("fetch", request_path),
                ("requirejs", request_path + ".js"),
                # The resolved-version spelling. Served as a hedge against the
                # version segment moving (F8), not because a browser was seen
                # asking for it - see test_both_version_spellings_are_vendored.
                ("resolved-fetch", resolved),
                ("resolved-requirejs", resolved + ".js"),
            ):
                try:
                    response = await client.fetch(f"http://127.0.0.1:{port}{path}")
                    out[label] = (response.code, len(response.body))
                except HTTPClientError as exc:
                    out[label] = (exc.code, 0)
            return out
        finally:
            server.stop()

    result = asyncio.run(fetch_all())
    # BOTH must answer. ipywidgets_bokeh 1.7.0 (production) goes through
    # RequireJS, which appends .js; 1.8.0 fetches the extensionless path. An
    # earlier version of this test asserted the .js spelling must 404, which
    # encoded a wrong reading of the loader and would have shipped maps that
    # silently stopped drawing. Only the console caught it.
    for label in ("fetch", "requirejs", "resolved-fetch", "resolved-requirejs"):
        code, size = result[label]
        assert code == 200, f"our own server does not serve the {label} spelling ({code})"
        assert size > 100_000, f"{label} spelling served {size} bytes; that is not the bundle"


def test_both_version_spellings_are_vendored():
    """Both version spellings are served, as defence against the segment moving.

    **Not because a browser was ever seen asking for `@0.20.0`.** An earlier
    version of this docstring said production's access log caught exactly that.
    It did not: every `@0.20.0` line in that log is `curl/8.18.0` from this
    host's own egress address - our own probes, one of them the very check that
    went looking for the behaviour. The browser lines, measured twice on real
    page loads, are `@^0.20/dist/index.js` at 200, one request per load. The
    declared range is what the document carries and what the browser asks for.

    The honest justification is `docker/requirements.txt` pinning neither
    `ipyleaflet` nor `ipywidgets_bokeh` (finding F8). The version segment comes
    from whatever `_view_module_version` the installed `ipyleaflet` declares, so
    an image rebuild can change it with no change of ours - exactly the argument
    for serving both *file* spellings, and it costs nothing here because git
    stores the identical bundle once.

    So this test pins a cheap hedge, not an observed request. If the hedge is
    ever dropped, nothing in this file should claim a browser asked for it.
    """
    import hashlib

    root = REPO / "metviz" / "assets" / "vendor" / "npm"
    digests = set()
    for spelling in ("jupyter-leaflet@^0.20", "jupyter-leaflet@0.20.0"):
        for leaf in ("index", "index.js"):
            path = root / spelling / "dist" / leaf
            assert path.is_file(), f"{spelling}/dist/{leaf} is not vendored"
            digests.add(hashlib.sha256(path.read_bytes()).hexdigest())
    assert len(digests) == 1, "every vendored spelling must be the same bundle"


def test_both_file_spellings_are_vendored():
    """`index` and `index.js` must both exist, with identical bytes.

    Which one the browser asks for depends on the installed `ipywidgets_bokeh`,
    and the two generations disagree:

    - 1.7.0 configures a RequireJS `paths` entry and calls `requirejs([name])`,
      so RequireJS appends `.js` and loads a `<script>` -> `index.js`.
    - 1.8.0 calls `fetch()` on the path verbatim -> `index`.

    `docker/requirements.txt` does not pin the package (finding F8), so an image
    rebuild can move production from one to the other without any change of
    ours. Serving both is the only version-proof answer, and it is cheap.

    This test exists because the first version of this work read 1.8.0 in a
    local venv while production ran 1.7.0, vendored `index` alone, and would
    have 404'd against our own host with the maps silently not drawing.
    """
    import hashlib

    from ipyleaflet import Map

    leaflet_map = Map()
    base = _vendored_path(
        _bridge_module_url(
            f"{ASSET_BASE}/vendor/npm",
            leaflet_map._view_module,
            leaflet_map._view_module_version,
        )
    )
    extensioned = base.with_name(base.name + ".js")
    for path in (base, extensioned):
        assert path.is_file(), f"{path.name} is not vendored"
    digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in (base, extensioned)}
    assert len(digests) == 1, "the two spellings must be the same bundle"


# --- Panel's js_files/css_files must be absolute (Beside the queue) ----------


def test_asset_url_is_absolute_when_configured(bridge, monkeypatch):
    panel_assets, _ = bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base=ASSET_BASE)
    assert panel_assets.asset_url("drag_splitter.js") == f"{ASSET_BASE}/drag_splitter.js"
    # A leading slash in the caller's name must not produce a double slash.
    assert panel_assets.asset_url("/drag_splitter.js") == f"{ASSET_BASE}/drag_splitter.js"


def test_asset_url_falls_back_rather_than_raising(bridge, monkeypatch):
    """Dev serves the apps from the root, where the root-relative path is right."""
    panel_assets, _ = bridge
    _configure(monkeypatch, panel_assets, cdn_root="", asset_base="")
    assert panel_assets.asset_url("drag_splitter.js") == "/assets/drag_splitter.js"


def test_no_app_ships_a_root_relative_asset_url():
    """`js_files`/`css_files` reach the browser verbatim, so they must be absolute.

    Two independent bugs in one literal, which is why this is pinned rather than
    just fixed: behind the proxy the apps live under `/panel`, so
    `/assets/x.js` 404s (the drag splitter never loaded in production); and the
    apps are *embedded*, so a root-relative URL resolves against the embedding
    site and asks `cvl.eo.esa.int` for our asset.

    `tests/test_external_origins.py` cannot catch this class: it scans for
    *absolute* URLs naming a foreign host, and the whole problem here is a URL
    with no host at all. The two tests are complementary in the same way the
    origin test and the CSP report stream are.

    `metviz/assets/custom_index.html` is deliberately out of scope, and for a
    narrower reason than "a script rewrites it". That template derives its
    prefix by stripping trailing slashes from `window.location.pathname`, so the
    rewrite is only correct one level deep: it is Panel's `--index` page and
    is served *only* at `/panel/`, where the pathname strips to `/panel` and the
    logo resolves to `/panel/assets/ADC_logo.png` (200). Served at an app route
    it would yield `/panel/TSP/assets/ADC_logo.png`, which 404s. Measured, along
    with `APP_PREFIX` appearing 5 times in `GET /panel/` and 0 times in
    `GET /panel/TSP`.

    So that literal is safe because of where it is served, not because runtime
    rewrites make literals safe in general - and a `curl` of the literal 404s
    for both the safe and the broken case, which is why this test looks at the
    call sites Panel emits verbatim rather than at the strings themselves.
    """
    import re

    pattern = re.compile(r"(?:js_files|css_files)\s*=\s*\{(.*?)\}", re.S)
    checked = 0
    for app in ("TSP", "trj", "catalog", "OGC_client"):
        source = (REPO / "metviz" / app / "main.py").read_text()
        for block in pattern.findall(source):
            checked += 1
            for literal in re.findall(r'["\'](/[^"\']*)["\']', block):
                raise AssertionError(
                    f"{app}/main.py passes the root-relative {literal!r} to Panel; "
                    "use common.panel_assets.asset_url() so it is absolute"
                )
    assert checked, "expected at least one js_files/css_files block to check"
