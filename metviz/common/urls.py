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

"""URL validation and CF ``featureType`` detection helpers."""

from __future__ import annotations

from functools import lru_cache

import xarray as xr
from pydantic import AnyHttpUrl, BaseModel, ValidationError


class ModelURL(BaseModel):
    """Pydantic model used to validate that a string is a valid HTTP(S) URL.

    Example:
        >>> ModelURL(url="https://thredds.met.no/...")  # ok
        >>> ModelURL(url="ftp://invalid")               # raises ValidationError
    """

    url: AnyHttpUrl


def validate_url(url: str) -> bool:
    """Return ``True`` if *url* is a syntactically valid HTTP(S) URL."""
    try:
        ModelURL(url=str(url))
        return True
    except (ValidationError, TypeError):
        return False


def validate_opendap(url: str) -> bool:
    """Return ``True`` if *url* can actually be opened as a dataset by xarray.

    Times are intentionally left undecoded here: this is a cheap reachability
    check, and decoding can fail on otherwise-valid datasets with non-standard
    calendars.
    """
    try:
        with xr.open_dataset(str(url), decode_times=False):
            return True
    except (TypeError, OSError):
        return False


def detect_feature_type(ds: xr.Dataset) -> str | None:
    """Return the dataset's CF ``featureType`` (lower-cased) or ``None``.

    Resolution order:
    1. The global ``featureType`` attribute (CF-convention DSG datasets).
    2. The ``cdm_data_type`` attribute on the first coordinate's variable
       (some THREDDS/ERDDAP datasets expose it there instead).
    3. Structural inference: ``'timeseries'`` when both a datetime coordinate
       and a station/instance dimension are present (covers datasets that carry
       no explicit featureType, such as many CanSWE-style files).
    """
    feature_type = ds.attrs.get("featureType")
    if feature_type:
        return str(feature_type).lower()

    if ds.coords:
        first_coord = next(iter(ds.coords))
        cdm = ds[first_coord].attrs.get("cdm_data_type")
        if cdm:
            return str(cdm).lower()

    # Lazy import avoids a circular dependency at module load time.
    from .stations import infer_feature_type  # noqa: PLC0415
    return infer_feature_type(ds)


@lru_cache(maxsize=512)
def feature_type_from_url(url: str) -> str | None:
    """Open *url* and return its CF ``featureType``, or ``None`` if unavailable.

    Times are not decoded (only attributes are needed). Returns ``None`` on any
    open/read failure rather than raising, so it is safe to call while
    filtering many candidate datasets.

    Results are cached per process (keyed by URL) so paging back and forth
    through CSW results does not re-open the same datasets.
    """
    try:
        with xr.open_dataset(str(url), decode_times=False) as ds:
            return detect_feature_type(ds)
    except Exception:
        return None
