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

"""Pydantic models and helpers for the METAPI service.

CF Discrete-Sampling-Geometry featureTypes:
    point              individual points
    timeSeries         a single fixed point varying in time
    trajectory         a single point moving in time
    profile            a vertical profile at a fixed location and time
    timeSeriesProfile  a time series of vertical profiles
    trajectoryProfile  a moving vertical profile (e.g. aircraft or glider)
"""

from enum import StrEnum

import xarray as xr
from common.urls import DatasetURLNotAllowed, validate_dataset_url  # noqa: F401
from pydantic import AnyHttpUrl, BaseModel, field_validator


class FeatureTypeEnum(StrEnum):
    POINT = "point"
    TIMESERIES = "timeSeries"
    TRAJECTORY = "trajectory"
    PROFILE = "profile"
    TIMESERIESPROFILE = "timeSeriesProfile"
    TRAJECTORYPROFILE = "trajectoryProfile"


class FeatureType(BaseModel):
    """Validates that a value is one of the recognised CF featureTypes."""

    value: FeatureTypeEnum


class URLStr(BaseModel):
    """Validates that a string is a well-formed HTTP(S) URL."""

    url: AnyHttpUrl


class OpendapURL(URLStr):
    """A URL that must resolve to an OPeNDAP dataset carrying a featureType."""

    @field_validator("url")
    @classmethod
    def validate_opendap_url(cls, v: AnyHttpUrl) -> AnyHttpUrl:
        try:
            with xr.open_dataset(str(v)) as ds:
                if "featureType" not in ds.attrs:
                    raise ValueError(
                        "URL does not point to a valid OPeNDAP dataset with a featureType attribute"
                    )
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"URL cannot be opened as an OPeNDAP dataset: {exc}") from exc
        return v


def guess_feature_type_from_data(data) -> str | None:
    """Return the ``featureType`` attribute of the dataset at *data*, or ``None``.

    Times are not decoded — only the global attributes are needed. Raises
    ``ValueError`` if the URL cannot be opened as a dataset.
    """
    # This path does not go through common.dataprep, so it needs its own
    # allowlist check before the URL reaches xr.open_dataset.
    url = validate_dataset_url(str(data))
    try:
        with xr.open_dataset(url, decode_times=False) as ds:
            return ds.attrs.get("featureType", None)
    except Exception as exc:
        raise ValueError(f"URL cannot be opened as an OPeNDAP dataset: {exc}") from exc
