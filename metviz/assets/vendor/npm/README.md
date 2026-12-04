# Vendored npm packages

This directory is the **base** that `ipywidgets_bokeh` fetches widget code from.
`common/panel_assets.py` points `IPyWidget.cdn` here, replacing the upstream
default of `https://unpkg.com` (finding F18).

Unlike `../require.min.js`, this is not a file the bridge references by URL. It
is a *base directory*, and the bridge builds the rest of the path itself, so the
layout below is not a choice — it is dictated by the loader. Read
`ipywidgets_bokeh/dist/ipywidgets_bokeh.js` before changing any of it:

```js
function split_package(t){ let r=t, o="index", s=t.indexOf("/"); ... }
function get_cdn_url(module, version, cdn){
  const {package_name, file_name} = split_package(module);
  return `${cdn}/${package_name}@${version}/dist/${file_name}`;
}
```

`ipyleaflet` declares `_view_module = "jupyter-leaflet"` and
`_view_module_version = "^0.20"`, so the module name contains no `/` and
`file_name` keeps its default of `index`, giving the base:

```
<cdn>/jupyter-leaflet@^0.20/dist/index
```

**That is the configured base, not necessarily the URL fetched, and the two
loader generations differ — which is why BOTH spellings are vendored here.**

| `ipywidgets_bokeh` | How it loads | Request | CSP directive |
| --- | --- | --- | --- |
| **1.7.0** (production today) | `requirejs.config({paths:{…}})` then `requirejs([name])` | `…/dist/index.js`, as a `<script>` | `script-src` |
| 1.8.0 | `fetch()` on the path verbatim, then `new Function()` | `…/dist/index` | `connect-src` |

RequireJS appends `.js` to a `paths` entry. So production asks for `index.js`
while 1.8.0 asks for `index`, and `docker/requirements.txt` does not pin the
package (finding F8) — an image rebuild can move production from one to the
other with no change of ours. Serving both costs one duplicated file and is the
only version-proof answer;
`tests/test_panel_assets.py::test_both_file_spellings_are_vendored` keeps it true, so
**do not "tidy" either file away.**

**Both version spellings are vendored too, and the paragraph that used to sit
here was wrong about that.** It said the `@0.20.0` URL in the audit's console
trace was `unpkg` resolving the range, "not a second request we must answer —
the loader guards its `paths` config with a `Set` keyed on the module name, so
it configures exactly once." The claim about the loader is correct; the
conclusion drawn from it was not. Configuring once says nothing about *which*
version string wins that one call, and that was the only thing that mattered.
What settled it was two real page loads, measured in Traefik's log by
User-Agent: the browser asks for `@^0.20/dist/index.js` and gets 200, one
request per load. An earlier reading of that log attributed a `@0.20.0` 404 to
the browser; every `@0.20.0` line in it is `curl/8.18.0` from this host's own
egress address, i.e. our own probes - one of them the check that went looking
for exactly that behaviour. Reading the User-Agent column would have shown it
immediately.

Python sends the declared range — `ipyleaflet` sets both
`_view_module_version` and `_model_module_version` to `"^0.20"`, and the string
`0.20.0` appears nowhere in the serialised document — and the browser requests
that same range. `@0.20.0` is therefore vendored as a **hedge, not a
response**: `docker/requirements.txt` pins neither `ipyleaflet` nor the bridge
(finding F8), so an image rebuild can move the version segment with no change
of ours. Same argument as the two file spellings, and it costs nothing: four
paths, one bundle, and git stores identical content once, so a single blob.

That paragraph was also cited as the reason a production deploy was safe. A
claim about what the browser requests needs a browser, or at minimum a server
log — not a reading of the loader's source.

**This is the mistake this file exists to prevent.** The first version of this
work read 1.8.0 in a local venv while production ran 1.7.0, concluded the
request was extensionless, and vendored `index` alone. Every Python test passed.
It would have 404'd against our own host with the maps silently not drawing. The
owner's browser console caught it. Check the installed version before trusting
either row of that table.

## What is pinned, and what is not

The *path* carries `^0.20`, because `ipyleaflet` hardcodes that range and the
loader puts it in the URL verbatim (`widen_version` returns `null` for a spec
that already starts with `^`, so exactly one URL is ever tried). The **bytes are
pinned by us**: that is the whole point of vendoring. `unpkg` resolved the range
at request time to whatever was newest; this directory resolves it once, at
commit time, to the version below.

| File | Package | Version | Licence | sha256 |
| --- | --- | --- | --- | --- |
| `jupyter-leaflet@^0.20/dist/index` | `jupyter-leaflet` | 0.20.0 | MIT | `37814bb4d510842adb403bc7362e76737f6ec2d8835d1d6a63a0398d41eaf38b` |
| `jupyter-leaflet@^0.20/dist/index.js` | `jupyter-leaflet` | 0.20.0 | MIT | the same bundle, byte-identical — see `test_both_file_spellings_are_vendored` |
| `jupyter-leaflet@^0.20/dist/1f2cc17911c8d4a3fa01.png` | `jupyter-leaflet` | 0.20.0 | MIT | `d6926e36feb2224311ab88e08dd7c0eebdbe34a64b45ee09a8bc38ecab0cd5ee` |
| `jupyter-leaflet@^0.20/dist/e52214306ad12a5c837e.png` | `jupyter-leaflet` | 0.20.0 | MIT | `e41bc4be3d9cc8fcda26990db42fde1990230d352bc5f6f614fe89e163fb4edb` |
| `jupyter-leaflet@0.20.0/dist/*` | `jupyter-leaflet` | 0.20.0 | MIT | the same four files, byte-identical — see `test_both_version_spellings_are_vendored` |

0.20.0 is the version of the installed `ipyleaflet` (`requirements-test.txt`
pins `ipyleaflet==0.20.0`), so the JavaScript and the Python agree.

Fetched from the npm registry, not from a CDN mirror:

```
https://registry.npmjs.org/jupyter-leaflet/-/jupyter-leaflet-0.20.0.tgz
sha1 30dd1cf5912d9cd903caaab024a8d4e013510de5   # == npm's published dist.shasum
```

`index` is `package/dist/index.js` from that tarball, copied without
modification; `index.LICENSE.txt` is its companion licence banner.

**The wheel cannot supply these.** `ipyleaflet` does ship JavaScript — about
1.5 MB of it, at `share/jupyter/labextensions/jupyter-leaflet/static/` — but
that is a JupyterLab *federated module* (Module Federation, loaded through
`remoteEntry.<hash>.js`). The bridge wants the **AMD** build, which only the npm
tarball carries, so unlike Panel's dist this tree cannot be mirrored from an
installed package and the files have to be committed.

## Why only three files

`dist/index.js` is a webpack bundle: all 23 of the package's runtime
dependencies (leaflet, proj4, the leaflet plugins) are bundled *into* it, and
its CSS is injected from inside the bundle by `style-loader`. Its AMD header
declares just two dependencies:

```js
define(["module","@jupyter-widgets/base"], ...)
```

`"module"` is synthesised by the loader, and `@jupyter-widgets/base` is one of
four modules the bridge pre-provides from its own bundle
(`new Map([["@jupyter-widgets/base",…],["@jupyter-widgets/controls",…],["@jupyter-widgets/output",…],["@lumino/widgets",…]])`),
so it is served from memory and never fetched. Nothing requests a
`package.json`, because that only happens for dependencies the loader has to
resolve a version for.

The two PNGs are leaflet's marker images. The bundle derives webpack's
`publicPath` from the URL it was loaded from —

```js
var e = new URL(module.uri, document.location);
e.pathname = e.pathname.slice(0, e.pathname.lastIndexOf("/")+1);
s.p = `${e.origin}${e.pathname}`;
```

— so they resolve next to `index`, under this same `dist/` directory. That is
the one reason the layout has to be nested rather than flat.

## If `ipyleaflet` is upgraded

A new `ipyleaflet` may change `_view_module_version`, which changes the
directory name, and its `dist/index.js` may reference different hashed assets.
Check all of it together:

```bash
python -c "from ipyleaflet import Map; m=Map(); print(m._view_module, m._view_module_version)"
```

then re-download the matching npm tarball and list `package/dist/`. Anything in
there other than `index.js` and its licence file is an asset the browser will
request from this directory.
