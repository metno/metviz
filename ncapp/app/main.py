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

"""METAPI — a thin FastAPI front-end that embeds the metviz Panel apps.

This service does not render plots itself. For a given OPeNDAP ``url`` it asks
Bokeh for a ``server_document`` script tag pointing at the appropriate Panel
backend (TSP or TRJ), and returns it either as raw HTML (for iframe/Drupal
embedding) or wrapped in a page template.

Backend URLs are supplied via environment variables with no defaults, so a
misconfigured deployment fails loudly (HTTP 503) instead of silently routing to
the wrong server.
"""

import logging
import os
import sys

sys.path.append("/app")

from contextlib import asynccontextmanager

import branding
import csp_report
import download_api
import uvicorn
from bokeh.embed import server_document
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import AnyHttpUrl
from signing import download_dir
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from utility import DatasetURLNotAllowed, FeatureType, FeatureTypeEnum, guess_feature_type_from_data

logger = logging.getLogger(__name__)

PANEL_TSP_URL: str = os.environ.get("PANEL_TSP_URL", "")
PANEL_TRJ_URL: str = os.environ.get("PANEL_TRJ_URL", "")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure the (shared) download directory exists before serving."""
    download_dir()
    yield


# Set DISABLE_API_DOCS=1 in production: the schema documents /process_data and
# its field constraints, which is a map of the write surface for an attacker.
_DOCS_DISABLED = os.environ.get("DISABLE_API_DOCS", "").lower() in ("1", "true", "yes")

app = FastAPI(
    title="METAPI",
    description="Prototype API to render NetCDF Data [TS, TSP, TRJ] using Panel and Bokeh",
    version="0.0.1",
    lifespan=lifespan,
    docs_url=None if _DOCS_DISABLED else "/docs",
    redoc_url=None if _DOCS_DISABLED else "/redoc",
    openapi_url=None if _DOCS_DISABLED else "/openapi.json",
)
# Anchored to this file, not the process CWD: a relative "templates" only
# resolved because the container happens to set working_dir=/app.
# Templates are cached at import unless TEMPLATE_AUTO_RELOAD is set.
#
# Production serves straight out of a git checkout, so with auto-reload on,
# Jinja picks up a branch switch or a pull on the very next render while the
# Python modules stay as they were — and a template calling something its
# module does not yet define takes the site down with no deploy step. Caching
# makes the working tree inert until the container is recreated.
TEMPLATE_AUTO_RELOAD = os.environ.get("TEMPLATE_AUTO_RELOAD", "").lower() in ("1", "true", "yes")

templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))
# Set on the Environment rather than passed in: Starlette's Jinja2Templates
# does not take auto_reload, and its signature differs across versions.
templates.env.auto_reload = TEMPLATE_AUTO_RELOAD
templates.env.globals.update(branding.template_globals())

# Public embedding API: allow any origin. Credentials are intentionally
# disabled — a wildcard origin with credentials is rejected by browsers and is
# not needed here (the embed script connects to the Panel server directly).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_STATUS_TITLES = {
    404: ("notfound", "Page not found", "That address does not exist on this server. Check the link, or start again from a dataset."),
    403: ("error", "Not available here", "This part of MetViz is not reachable from your network."),
    405: ("error", "Not allowed", "That request method is not supported for this address."),
}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Render HTTP errors as a page for browsers, keeping JSON for API clients.

    Negotiated on Accept rather than returned unconditionally: /getFeatureType
    and /process_data are called programmatically and their callers expect the
    ``{"detail": ...}`` body.
    """
    if "text/html" not in request.headers.get("accept", ""):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    kind, title, message = _STATUS_TITLES.get(
        exc.status_code, ("error", "Something went wrong", "MetViz could not complete that request.")
    )
    # exc.detail is our own text (route guards, validation), never the remote
    # server's output, so it is safe to show and useful for a bad dataset URL.
    detail = exc.detail if exc.status_code != 404 else None
    return templates.TemplateResponse(
        request,
        "status.html",
        {"kind": kind, "code": exc.status_code, "title": title, "message": message, "error": detail},
        status_code=exc.status_code,
    )


# Async download/export pipeline: POST /process_data, GET /results/{token},
# GET /file_results/{token}. See download_api.py.
app.include_router(download_api.router)

# POST /csp-report: where the browsers of real users deliver content-security
# policy violation reports. The policy is sent report-only, so these say what
# an enforcing policy would break before it breaks it. Public and
# unauthenticated by necessity (the reporter is a browser, on sixteen other
# sites), so the route is capped and never raises. See csp_report.py.
app.include_router(csp_report.router)


# --------------------------------------------------------------------------
# Site icons
# --------------------------------------------------------------------------
# Served from the ROOT because that is where a browser looks when a page
# declares no <link rel="icon">, and two of ours cannot declare one: the embed
# endpoints return a bare <script> with no <head> at all, and iOS asks for
# /apple-touch-icon.png directly because Panel's template cannot emit a custom
# one (see common/panel_assets.set_app_icons).
#
# Read once at import, like the brand logos in branding.py and for the same
# reason: these are wanted exactly when something else is broken, so they must
# not depend on a disk read succeeding at request time.
_ICON_TYPES = {"favicon.ico": "image/x-icon", "apple-touch-icon.png": "image/png"}


def _load_icons() -> dict[str, bytes]:
    """Read the site icons from the assets dir. A missing one is skipped."""
    loaded: dict[str, bytes] = {}
    for name in _ICON_TYPES:
        try:
            loaded[name] = (branding.ASSETS_DIR / name).read_bytes()
        except OSError as exc:
            logger.warning("site icon %s unavailable (%s); it will 404", name, exc)
    return loaded


_ICONS = _load_icons()


def _icon_response(name: str):
    if name not in _ICONS:
        raise HTTPException(status_code=404, detail="Not found")
    return Response(
        content=_ICONS[name],
        media_type=_ICON_TYPES[name],
        # A day: long enough that the tab icon is not refetched on every page
        # of a session, short enough that replacing the logo takes effect
        # without anyone having to think about cache busting.
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return _icon_response("favicon.ico")


@app.get("/apple-touch-icon.png", include_in_schema=False)
async def apple_touch_icon():
    return _icon_response("apple-touch-icon.png")


def _embed_response(panel_url: str, url: str, render: bool, request: Request):
    """Return the embed script for *panel_url*, raw or wrapped in the template."""
    if not panel_url:
        raise HTTPException(status_code=503, detail="Panel URL environment variable is not set")
    script = server_document(url=panel_url, arguments={"url": url})
    if not render:
        return HTMLResponse(content=script, status_code=200)
    # Request-first signature: the legacy (name, context) form still works on
    # the pinned Starlette 0.41 but was removed in 1.x.
    return templates.TemplateResponse(request, "index.html", {"script": script})


@app.get("/TSP")
async def tsp(url: str, request: Request, render: bool = False):
    """Embed the TSP (timeSeries / profile / timeSeriesProfile) Panel app."""
    return _embed_response(PANEL_TSP_URL, url, render, request)


@app.get("/TRJ")
async def trj(url: str, request: Request, render: bool = False):
    """Embed the trajectory Panel app."""
    return _embed_response(PANEL_TRJ_URL, url, render, request)


@app.get("/bokehplot")
async def bokehplot(
    feature_type: FeatureTypeEnum,
    request: Request,
    render: bool = False,
    url: AnyHttpUrl = Query(..., description="Enter a valid OPeNDAP url"),
):
    """Embed the Panel app matching an explicitly-supplied featureType."""
    if feature_type in (
        FeatureTypeEnum.TIMESERIES,
        FeatureTypeEnum.TIMESERIESPROFILE,
        FeatureTypeEnum.PROFILE,
    ):
        panel_url = PANEL_TSP_URL
    elif feature_type == FeatureTypeEnum.TRAJECTORY:
        panel_url = PANEL_TRJ_URL
    else:
        return HTMLResponse(
            content=f"Plotting not implemented yet for featureType: {feature_type}",
            status_code=422,
        )
    return _embed_response(panel_url, str(url), render, request)


@app.get("/getFeatureType")
async def get_feature_type(url: AnyHttpUrl = Query(..., description="Enter a valid OPeNDAP url")):
    """Return the CF ``featureType`` advertised by the dataset at *url*."""
    try:
        return {"feature_type": guess_feature_type_from_data(url)}
    except DatasetURLNotAllowed as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        # The underlying exception text is not echoed: it carries the remote
        # server's error output, which turns this endpoint into a probe for
        # whatever host the caller named.
        logger.warning("getFeatureType could not open the dataset: %s", exc)
        return HTMLResponse(status_code=423, content="URL cannot be opened as an OPeNDAP dataset")


@app.get("/metviz")
async def metviz(
    url: str,
    request: Request,
    feature_type: str,
    guess_featuretype: bool,
    render: bool = False,
):
    """Embed a Panel app, optionally guessing the featureType from the data.

    When ``guess_featuretype`` is false, ``feature_type`` is validated against
    the allowed set; trajectory data routes to the TRJ app, everything else to
    the TSP app.
    """
    resolved_type = None
    if not guess_featuretype:
        try:
            resolved_type = FeatureType(value=feature_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if resolved_type is not None and resolved_type.value == FeatureTypeEnum.TRAJECTORY:
        panel_url = PANEL_TRJ_URL
    else:
        panel_url = PANEL_TSP_URL
    return _embed_response(panel_url, url, render, request)


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
