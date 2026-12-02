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

"""Branding and licence details shared by the pages ncapp serves.

The logo is inlined as a data URI rather than linked: ncapp deliberately has
no static mount, and these pages are public, so there is nothing to serve an
image file from. It is read once at import and degrades to a type-only header
if the asset is missing, so a deployment without /assets still renders.
"""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

ORGANISATION = "MET Norway"
PRODUCT = "Arctic Data Centre"
ORGANISATION_URL = "https://www.met.no"
SOURCE_URL = "https://github.com/metno/metviz"
LICENSE_NAME = "GNU GPL v3.0"
LICENSE_URL = "https://www.gnu.org/licenses/gpl-3.0.html"
COPYRIGHT = "Copyright © 2025 MET Norway"

_ASSETS_DIR = Path(os.environ.get("METVIZ_ASSETS_DIR", "/assets"))
_LOGO_FILE = "ADC_logo.png"


def _logo_data_uri() -> str | None:
    """Return the ADC logo as a data URI, or None when the asset is unavailable."""
    path = _ASSETS_DIR / _LOGO_FILE
    try:
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError as exc:
        logger.warning("brand logo unavailable at %s (%s); rendering text-only header", path, exc)
        return None
    return f"data:image/png;base64,{encoded}"


LOGO_DATA_URI = _logo_data_uri()


def template_globals() -> dict[str, object]:
    """Values every served page can reference without being passed them."""
    return {
        "brand_logo": LOGO_DATA_URI,
        "brand_org": ORGANISATION,
        "brand_product": PRODUCT,
        "brand_org_url": ORGANISATION_URL,
        "brand_source_url": SOURCE_URL,
        "brand_license": LICENSE_NAME,
        "brand_license_url": LICENSE_URL,
        "brand_copyright": COPYRIGHT,
    }
