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

"""Download-link client: POST the export spec to the processing service.

The processing service (``ncapp``) generates and signs the output filename and
returns a ``download_token``; this module just forwards the spec and assembles
the user-facing ``/results`` URL from it.
"""

from __future__ import annotations

import os

import requests


def get_download_link(data: str) -> str:
    """POST a JSON data-spec to the processing service and return a download URL.

    ``data`` is the serialised export specification; the service responds with a
    ``download_token`` that is appended to the configured download endpoint.
    """
    processing_endpoint = os.environ["PROCESSING_ENDPOINT"]
    download_endpoint = os.environ["DOWNLOAD_ENDPOINT"]
    secret = os.environ.get("PROCESS_DATA_SECRET", "")
    headers = {"X-Api-Key": secret} if secret else {}
    response = requests.post(f"{processing_endpoint}/process_data", data=data, headers=headers)
    token = response.json()["download_token"]
    return f"{download_endpoint}/results/{token}"
