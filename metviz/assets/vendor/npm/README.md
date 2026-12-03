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
`_view_module_version = "^0.20"`, so the module name contains no `/`,
`file_name` keeps its default of `index` — **no `.js` extension** — and the one
URL the browser requests is:

```
<cdn>/jupyter-leaflet@^0.20/dist/index
```

which is why the file below is named `index` and not `index.js`, and why the
directory name carries `@^0.20`. Both are what the loader asks for; serving the
tidier spelling would 404. (`unpkg.com` answered the extensionless request with
a redirect to `…/dist/index.js`, which is why the audit's console trace shows
that URL. Our static handler does no such resolution.)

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
| `jupyter-leaflet@^0.20/dist/1f2cc17911c8d4a3fa01.png` | `jupyter-leaflet` | 0.20.0 | MIT | `d6926e36feb2224311ab88e08dd7c0eebdbe34a64b45ee09a8bc38ecab0cd5ee` |
| `jupyter-leaflet@^0.20/dist/e52214306ad12a5c837e.png` | `jupyter-leaflet` | 0.20.0 | MIT | `e41bc4be3d9cc8fcda26990db42fde1990230d352bc5f6f614fe89e163fb4edb` |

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
