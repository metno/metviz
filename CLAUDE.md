# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

MetViz visualizes CF-compliant meteorological data served over OPeNDAP (and OGC
WMS/CSW services). It renders timeSeries / profile / timeSeriesProfile and
trajectory datasets, and lets users export time-sliced/resampled subsets as
NetCDF/CSV/Parquet via time-limited download links.

## Commands

Tests (offline by default — network/live-OPeNDAP tests are deselected via the
`network` marker in `pytest.ini`):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-test.txt
.venv/bin/pytest                              # all offline tests
.venv/bin/pytest tests/test_dataprep.py       # one file
.venv/bin/pytest tests/test_dataprep.py::test_is_monotonic_increasing  # one test
.venv/bin/pytest -m network                   # only the live-endpoint tests
```

Lint: `ruff check .` (config in `ruff.toml`; `E501`/`B008` ignored, `E402`
allowed in the directory-app `main.py` files that bootstrap `sys.path` before
importing).

Run the full stack locally: `docker compose up --build` (see Services below).

## Architecture

Two cooperating runtimes, plus Redis. They share the `common` package and a
`DOWNLOAD_SIGNING_KEY` so download tokens verify across process boundaries.

- **`ncview`** (port 7000) — `panel serve` of four *directory apps*:
  `metviz/TSP` (timeSeries/profile/timeSeriesProfile plots), `metviz/trj`
  (trajectory), `metviz/catalog` (dataset picker), `metviz/OGC_client` (WMS/CSW
  map demo, legacy/pending refactor). The serve command lives in
  `docker/entrypoint.sh`.
- **`ncapp`** (port 8000) — FastAPI "METAPI" (`ncapp/app/main.py`). Does **not**
  render plots; it returns Bokeh `server_document` embed scripts pointing at the
  Panel backends, and hosts the async download API (`ncapp/app/download_api.py`).
- **`worker`** — Celery worker (+embedded beat) running the export task and a
  periodic sweeper that deletes expired download files (`ncapp/app/worker.py`).
- **`redis`** — Celery broker/result backend + per-task download metadata.

### The `common` package is shared by both runtimes

`metviz/common/` is mounted at `/opt/metviz/common` and imported as
`from common... import ...` by the Panel apps **and** by the Celery export
worker. Each app `main.py` (and `conftest.py`) bootstraps `sys.path` to make
`common` importable (`METVIZ_COMMON_ROOT`, default `/opt/metviz`). When changing
a `common` module, remember a regression can break either the GUI or the export.

Critical constraint: **`common/dataprep.py` is the single source of truth for
how a dataset is opened and cleaned**, so a downloaded file reproduces exactly
what was plotted. It deliberately imports only `numpy`/`xarray` (no
`panel`/`holoviews`) so the worker can reuse it without the GUI stack. Anything
Panel-aware (the session cache, feature-type/monotonic summary) lives in the
thin wrapper `common/data.py` (`load_data`). Plotting (`common/plotting.py`) is
pure functions of `(ds, choices)` — no global/UI state; widget wiring lives in
each app's `main.py`.

**Shared code is not a shared environment, and "reproduces exactly" has a
floor.** `common/dataprep.py` importing only `numpy`/`xarray` is what makes it
reusable; it is not what makes two runtimes agree. xarray dispatches reductions
to whichever of `bottleneck`, `numbagg`, `flox` and `dask` happens to be
importable, so **a resample result depends on which optional packages are
installed, not only on this code**. Measured 2026-12-04: removing those four
from the export image changed 248 of 450 float32 cells in a resampled CSV
(~1–2 ULP, up to 2.7e-07 relative). They are therefore pinned in
`ncapp/requirements.txt` as hard requirements with a comment saying why —
dropping them as "unused" is a silent change to every downloaded file.
`ncview` and `ncapp` still run **different** versions of xarray, numpy and
bottleneck, so a plot and its download agree to float32 precision rather than
literally; both sides are pinned, so the gap is recorded rather than drifting.
Unifying them is `TODO_gitlab_container_build.md`'s, not a thing to fix in
passing.

### Feature-type routing

CF `featureType` decides which app handles a dataset.
`common/urls.py:detect_feature_type` reads it (falling back to `cdm_data_type`),
and `common/routing.py:target_app_for` maps it to `TSP` or `TRJ` (unknown →
`TSP`). The Catalog/OGC apps use this to redirect after dataset selection; the
ncapp `/getFeatureType`/`/metviz` endpoints mirror it server-side. ERDDAP
datasets that expose no coordinates are repaired in
`dataprep.fix_erddap_dataset` (de-prefixes `s.<var>` names) so the variable
names the UI offers match what the export worker selects.

### Download / export pipeline (the tricky part)

1. The TSP/TRJ download panel (`common/data_access.py`) assembles an export spec
   and POSTs it via `common/download.py:get_download_link` to
   `POST /process_data`.
2. `download_api.py` signs a random filename with `itsdangerous.TimestampSigner`
   into a **download token**, enqueues the Celery `process_data` task (writing to
   that exact filename), and returns the token.
3. `worker.process_data` re-opens the source with `dataprep.open_decoded`
   (same path as the plot), subsets variables, masks `FILL_VALUE` (9.96921e36) →
   NaN, time-slices, optionally resamples, and writes NetCDF/CSV/Parquet.
4. `GET /results/{token}` serves a landing page with a live countdown;
   `GET /file_results/{token}` returns the bytes. Both re-check the token age
   against `DOWNLOAD_TTL_SECONDS`; expiry raises `SignatureExpired` and deletes
   the file. There is **no static file mount** — an expired link cannot fetch
   the file. The beat sweeper removes files that expire un-downloaded.

Token signing/config is duplicated on both sides intentionally:
`ncapp/app/signing.py` (server) and `common/download.py` (Panel client) must
keep key/dir/filename conventions identical. `DOWNLOAD_SIGNING_KEY` **must be
stable across redeploys** or in-flight links break (`update_service.sh`
persists a generated key in `$HOME/.metviz_download_signing_key`).

### Endpoint vs. browser URLs

In `docker-compose.yml`, `PROCESSING_ENDPOINT` is called server-side by the
Panel app (internal service address OK), but `DOWNLOAD_ENDPOINT` is put into a
link shown in the user's browser, so it must be browser-reachable (the public
host in production).

### State the deploy depends on that is *not* in git

Three things production needs that no file in this repository holds. Each was
added by `seq-I2-real-client-ips` (audit WP-3, F5/F6/F7) and each fails in a way
that does not look like a missing config.

- **`PANEL_COOKIE_SECRET` in `.env` is mandatory.** `docker/entrypoint.sh` used
  to hardcode `--cookie-secret my_super_safe_cookie_secret` in this public
  repository. It now takes the value from the environment with **no fallback**
  and exits non-zero if it is unset in production (dev falls back, keyed on
  `PANEL_AUTORELOAD`). Panel reads this variable *itself*, so the
  `--cookie-secret` flag must stay off the `panel serve` line — passing both
  makes bokeh refuse to start ("Supply cookie secret either using environment
  variable or via explicit argument, not both"), which is a crash loop and a
  502, not a warning. A fresh host or a restored `.env` without this key will
  not start ncview. `docker compose -f docker-compose.prod.yml config` renders
  the value, but it cannot catch the both-ways conflict — only starting the
  process does.
- **The rootless Docker port driver.** Rootlesskit's default `builtin` port
  driver proxies inbound connections from inside the network namespace, so
  Traefik saw `172.18.0.1` as the client for *every* request and no source-IP
  rule or per-IP rate limit could work. The fix is a systemd drop-in
  (`~/.config/systemd/user/docker.service.d/port-driver.conf`) setting
  `DOCKERD_ROOTLESS_ROOTLESSKIT_PORT_DRIVER=slirp4netns`.
  `docker/install_rootless_docker.sh` writes it on a fresh install; an existing
  host needs it applied by hand plus `systemctl --user restart docker`, which
  restarts the whole stack. It costs throughput: ~100 MB/s to ~57 MB/s on a
  5.6 MB transfer, measured. Do **not** rely on rootlesskit's
  `--source-ip-transparent`, which defaults to true and did nothing here.
- **`MET_IP_RANGES` and `TRAEFIK_DASHBOARD_IP_RANGES` in `.env`.** The second
  gates the Traefik dashboard and is set. The first gates the met-internal
  routes and is deliberately **unset**, so `met-nets` still admits everyone:
  `/bokehplot` and `/metviz` turn out to be embed entry points like the public
  `/TSP`, fetched by the end user's browser, so an allowlist there can blank
  the plot on the embedding sites outside met.no. `tests/test_deploy_safety.py`
  asserts that hold so closing it is deliberate; the compose file carries the
  log query that would justify it.

Back `.env` up before touching it — it is the only copy of
`DOWNLOAD_SIGNING_KEY` and `PROCESS_DATA_SECRET` on the box.

### Declared browser origins

A MetViz page may make the browser fetch from exactly three origins: our own
(`'self'`, `metviz.met.no`), `tile.openstreetmap.org` (the Mercator station
basemap) and `wms.gebco.net` (the polar-stereographic bathymetry basemap).
Everything else is served by us — Panel's dist is mirrored under
`PANEL_CDN_ROOT` and the ipywidgets bridge's three CDN assets are repointed at
`METVIZ_ASSET_BASE` by `common/panel_assets.py`: RequireJS and Font Awesome
(both cdnjs), and `IPyWidget.cdn`, the base the bridge fetches widget *code*
from, which defaults to `https://unpkg.com`. RequireJS and the `jupyter-leaflet`
AMD bundle are vendored in `metviz/assets/vendor/` (see `vendor/npm/README.md`
— that tree's layout is dictated by the bridge's loader, not chosen). So the
property is **"zero external origin with two declared exceptions"**, never
"zero external origin" flat. This is decision record `D-002`: a fourth origin
needs a new record, not a commit.

**Two complementary controls, and neither one covers the other.**
`tests/test_external_origins.py` checks every fetching position in the shipped
assets, templates and Python against that set, and makes every other absolute
URL in them name the rule that says a browser does not fetch it (a licence
link, an XML namespace, an `<a href>`, a server-side OPeNDAP/CSW endpoint). It
pins the hosts **we write**, and by design it cannot see a host a dependency
assembles at runtime: `IPyWidget.cdn` was a third external origin for months
with `grep -rn unpkg` over the whole repo finding nothing (finding F18). The
CSP report stream is the only instrument that sees that class, which is why the
report endpoint outlives the report-only soak. `tests/test_panel_assets.py` is
what keeps the repointing honest, and it asserts on a real Bokeh model instance
for a reason that module's docstring explains. Server-side dataset fetches are
a third, separate control, `common/urls.py:validate_dataset_url`.

## Conventions

- Apps are **directory-served Panel apps**: code at module top level runs at
  import/session time; `sys.path` bootstrap blocks at the top of `main.py` are
  load-bearing (hence the `E402` exemptions).
- Mutating Panel/Bokeh widget state from a background thread must go through
  `doc.add_next_tick_callback` (see the empty-variable scan in `TSP/main.py`).
- Tests use small in-memory xarray datasets (`tests/conftest.py`) as stand-ins
  for real OPeNDAP feature types, so they run offline. Keep new tests offline
  unless they genuinely need a live endpoint (then mark them `network`).
