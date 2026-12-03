# Vendored third-party assets

Files here are served to the browser from `/panel/assets/vendor/` so the app
has no runtime dependency on a public CDN. Everything else the front end needs
is either in `metviz/assets` or comes from the installed `panel` package, which
the entrypoint exposes at `/panel/panel-cdn/`.

| File | Version | Licence | Source |
| --- | --- | --- | --- |
| `require.min.js` | 2.3.4 | MIT | `https://cdnjs.cloudflare.com/ajax/libs/require.js/2.3.4/require.min.js` |

`require.min.js` sha256: `01ed95cffe1e3dd22ee99c88ff9646b189dbfa6d0994e98a3e3b7a5d9f492640`

## Why this one is vendored

`ipywidgets_bokeh` hardcodes the cdnjs URL for RequireJS on
`IPyWidget.__javascript__`, and unlike Panel's own bundled assets it ships no
local copy. `common/panel_assets.py` repoints that attribute here.

The pinned version matches what `ipywidgets_bokeh` asks for. If that package is
upgraded and expects a different RequireJS, update this file and the version in
the table together — `tests/test_panel_assets.py` checks the file exists, not
that it is current.
