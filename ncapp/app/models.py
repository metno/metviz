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

"""Pydantic models for the async download/export pipeline.

``DatasetConfig`` is the export specification sent by the Panel TSP app
(``metviz/common/download.py:get_download_link`` POSTs it to ``/process_data``).
``TaskResponse`` is what ``/process_data`` returns: enough for the client to
build a ``/results/{download_token}`` link.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from common.urls import DatasetURLNotAllowed, validate_dataset_url
from pydantic import BaseModel, Field, field_validator


class DatasetConfig(BaseModel):
    """Export selection produced by the TSP download widget."""

    url: str = Field("", description="OPeNDAP URL of the source dataset")

    @field_validator("url")
    @classmethod
    def _url_must_be_allowed(cls, v: str) -> str:
        """Reject disallowed sources here so the caller gets 422, not a dead task.

        The worker re-checks via ``dataprep.open_decoded``; this is the fast path.
        """
        if not v:
            return v
        try:
            return validate_dataset_url(v)
        except DatasetURLNotAllowed as exc:
            raise ValueError(str(exc)) from exc
    variables: list[str] = Field(default_factory=list, description="Variables to export")
    decoded_time: bool = Field(True, description="Whether the dataset's time axis decodes")
    time_range: list[datetime] = Field(default_factory=list, description="[start, end] time slice")
    is_resampled: bool = Field(False, description="Whether to resample before export")
    resampling_frequency: str = Field("raw", description="Pandas resampling frequency label")
    # Constrained, not a free str: this value becomes the filename extension in
    # signing.new_filename, so an arbitrary string is a path-traversal primitive
    # into the worker's write target.
    output_format: Literal["nc", "csv", "pq", "parquet"] = Field("nc", description="Output format: nc | csv | pq")

    model_config = {
        "json_schema_extra": {
            "example": {
                "url": "https://thredds.met.no/thredds/dodsC/alertness/YOPP_supersite/obs/utqiagvik/utqiagvik_obs_timeSeriesProfileSonde_20180201_20180331.nc",
                "variables": ["ta", "hur", "wdir_refmt"],
                "decoded_time": True,
                "time_range": ["2018-07-01T00:00:00", "2018-09-30T23:59:00"],
                "is_resampled": False,
                "resampling_frequency": "raw",
                "output_format": "nc",
            }
        }
    }


class TaskResponse(BaseModel):
    """Result of enqueuing an export job."""

    task_id: str
    download_token: str
    filename: str
    task_status: str
