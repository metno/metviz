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

"""Per-site branding for the pages ncapp serves.

MetViz is embedded by several sites, so the pages a user lands on directly —
the download page and the error pages — carry the branding of whichever site
sent them. Brands are JSON files in ``brands/``; see the README there.

Logos are inlined as data URIs rather than linked: ncapp deliberately has no
static mount, and these are the pages shown when something is broken, so they
should not depend on another service being up. A brand whose logo is missing
renders a type-only header instead of failing.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# MetViz is run by one organisation for every site that embeds it, so
# attribution and licence are fixed; only the header theme follows the origin.
PROVIDER = "MET Norway"
PROVIDER_URL = "https://www.met.no"
SOURCE_URL = "https://github.com/metno/metviz"
LICENSE_NAME = "GNU GPL v3.0"
LICENSE_URL = "https://www.gnu.org/licenses/gpl-3.0.html"
COPYRIGHT = "Copyright © 2025 MET Norway"

_BRANDS_DIR = Path(__file__).parent / "brands"
#: Shared with main.py, which serves the site icons from the same directory.
ASSETS_DIR = Path(os.environ.get("METVIZ_ASSETS_DIR", "/assets"))

_FALLBACK_COLORS = {
    "header_background": "#003366",
    "header_text": "#ffffff",
    "link": "#005499",
    "link_dark": "#7fb3e3",
}


@dataclass(frozen=True)
class Brand:
    key: str
    product: str
    org: str
    org_url: str
    logo: str | None = None
    origins: tuple[str, ...] = ()
    colors: dict[str, str] = field(default_factory=dict)

    def color(self, name: str) -> str:
        return self.colors.get(name) or _FALLBACK_COLORS[name]

    @property
    def logo_data_uri(self) -> str | None:
        return _logo_data_uri(self.logo) if self.logo else None


_BUILTIN_DEFAULT = Brand(
    key="adc",
    product="Arctic Data Centre",
    org="MET Norway",
    org_url="https://www.met.no",
    logo="ADC_logo.png",
)


@lru_cache(maxsize=32)
def _logo_data_uri(filename: str) -> str | None:
    """Return *filename* from the assets dir as a data URI, or None if unreadable."""
    path = ASSETS_DIR / filename
    try:
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError as exc:
        logger.warning("brand logo unavailable at %s (%s); using a text-only header", path, exc)
        return None
    suffix = path.suffix.lower()
    media = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
    return f"data:{media.get(suffix, 'image/png')};base64,{encoded}"


def _load() -> tuple[dict[str, Brand], Brand]:
    """Load every brands/*.json. A malformed file is skipped, not fatal."""
    brands: dict[str, Brand] = {}
    default: Brand | None = None
    for path in sorted(_BRANDS_DIR.glob("*.json")):
        try:
            raw = json.loads(path.read_text())
            brand = Brand(
                key=raw["key"],
                product=raw["product"],
                org=raw["org"],
                org_url=raw["org_url"],
                logo=raw.get("logo"),
                origins=tuple(h.strip().lower() for h in raw.get("origins", []) if h.strip()),
                colors=dict(raw.get("colors") or {}),
            )
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("skipping unreadable brand %s: %s", path.name, exc)
            continue
        brands[brand.key] = brand
        if raw.get("default"):
            default = brand
    if not brands:
        logger.warning("no brands loaded from %s; falling back to the built-in default", _BRANDS_DIR)
        brands = {_BUILTIN_DEFAULT.key: _BUILTIN_DEFAULT}
    return brands, default or next(iter(brands.values()))


def _build_origin_index(brands: dict[str, Brand]) -> tuple[dict[str, Brand], list[tuple[str, Brand]]]:
    """Index brands by origin: exact hosts, plus ".suffix" entries for wildcards."""
    exact: dict[str, Brand] = {}
    suffix: list[tuple[str, Brand]] = []
    for brand in brands.values():
        for origin in brand.origins:
            if origin.startswith("*."):
                suffix.append((origin[1:], brand))  # "*.met.no" -> ".met.no"
                exact.setdefault(origin[2:], brand)  # bare met.no matches too
            else:
                exact.setdefault(origin, brand)
    return exact, suffix


BRANDS, DEFAULT_BRAND = _load()
_EXACT, _SUFFIX = _build_origin_index(BRANDS)


def _host(value: str | None) -> str:
    """Hostname from an Origin/Referer URL or a Host header value, lowercased."""
    if not value:
        return ""
    parsed = urlparse(value if "//" in value else f"//{value}")
    return (parsed.hostname or "").lower()


def brand_for_host(host: str) -> Brand | None:
    if not host:
        return None
    if host in _EXACT:
        return _EXACT[host]
    for suffix, brand in _SUFFIX:
        if host.endswith(suffix):
            return brand
    return None


def resolve_brand(request) -> Brand:
    """Pick the brand for *request*; see brands/README.md for the precedence.

    Never raises: a page that is already reporting an error must still render.
    """
    try:
        requested = request.query_params.get("brand")
        if requested and requested.lower() in BRANDS:
            return BRANDS[requested.lower()]

        for candidate in (
            request.headers.get("origin"),
            request.headers.get("referer"),
            request.headers.get("host"),
        ):
            brand = brand_for_host(_host(candidate))
            if brand is not None:
                return brand
    except Exception as exc:  # noqa: BLE001 - branding must never break a response
        logger.warning("brand resolution failed (%s); using the default", exc)
    return DEFAULT_BRAND


def template_globals() -> dict[str, object]:
    """Values and helpers every served page can reference."""
    return {
        "brand_for": resolve_brand,
        "brand_provider": PROVIDER,
        "brand_provider_url": PROVIDER_URL,
        "brand_source_url": SOURCE_URL,
        "brand_license": LICENSE_NAME,
        "brand_license_url": LICENSE_URL,
        "brand_copyright": COPYRIGHT,
    }
