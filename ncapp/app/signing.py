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

"""Shared configuration and signed-token helpers for timestamped downloads.

The download token is a filename *signed* with ``itsdangerous.TimestampSigner``:
the signature proves authenticity (it can't be forged without the key), and the
filename round-trips out of it. **Expiry, however, is anchored to the generated
file's mtime** (``file_expiry`` = mtime + ``DOWNLOAD_TTL_SECONDS``), not the
token's sign time — so a slow export still gives the user the full TTL once the
file is ready, and a file is never deleted before its own TTL elapses. A
background sweeper (see ``worker.py``) removes files past that age.

Key/dir conventions are kept identical to ``metviz/common/download.py`` so the
Panel client and this server agree:
  * ``DOWNLOAD_SIGNING_KEY`` — HMAC key for the signer (env, dev fallback).
  * ``TSPLOT_DOWNLOAD``      — directory where generated files are stored.
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from itsdangerous import TimestampSigner

# Falls back to a clearly-insecure default for local dev only; set a real key
# (shared with the Panel app) in every deployed environment.
SIGNING_KEY: str = os.environ.get("DOWNLOAD_SIGNING_KEY", "insecure-dev-key")

# How long a download link stays valid, in seconds (default 10 minutes).
DOWNLOAD_TTL_SECONDS: int = int(os.environ.get("DOWNLOAD_TTL_SECONDS", "600"))

# Export status stored in Redis (keyed by the download token) is only useful
# while a download is live; expire it a bit after the link so it self-cleans
# instead of accumulating forever.
TASK_META_TTL_SECONDS: int = DOWNLOAD_TTL_SECONDS * 2


def download_dir() -> Path:
    """Return the configured download directory, creating it if needed."""
    path = Path(os.environ.get("TSPLOT_DOWNLOAD") or os.environ.get("DOWNLOAD_DIR", "/tmp/downloads"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_signer() -> TimestampSigner:
    """Return a signer bound to the configured key."""
    return TimestampSigner(SIGNING_KEY)


def _slugify(text: str, maxlen: int = 60) -> str:
    """Reduce arbitrary text to a dot-free, URL/filesystem-safe slug.

    Dots are collapsed along with everything else non-alphanumeric: the signed
    token is ``<filename>.<timestamp>.<sig>``, so the filename must contain
    exactly one dot (the one before the extension) for the token to round-trip.
    """
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:maxlen].strip("-")


def new_filename(output_format: str, label: str = "") -> str:
    """Return a unique, URL-safe filename, optionally prefixed with a label.

    Shape: ``<slug>_<short-uid>.<ext>`` (or ``<short-uid>.<ext>`` when *label*
    is empty). *label* is a human hint (source dataset name + variables); it is
    slugified to stay dot-free so the signed token round-trips. The short random
    suffix keeps on-disk names unique; security is provided by the HMAC
    signature, not by the filename, so a short id is sufficient.
    """
    short_uid = uuid.uuid4().hex[:10]
    slug = _slugify(label)
    stem = f"{slug}_{short_uid}" if slug else short_uid
    # *output_format* is slugified too: it is the one caller-supplied part of the
    # name, and the result is joined onto the download dir to build the worker's
    # write path, so a value containing "/" or ".." would escape that directory.
    ext = _slugify(output_format) or "bin"
    return f"{stem}.{ext}"


def sign_filename(filename: str) -> str:
    """Sign a filename, returning the timestamped download token."""
    return get_signer().sign(filename).decode()


def unsign_token(token: str):
    """Verify a download token against the TTL.

    Returns ``(filename, expiry_datetime)``. ``itsdangerous`` hands back the
    instant the token was *signed*; the link expires ``DOWNLOAD_TTL_SECONDS``
    later, so we add the TTL to get the actual (UTC, tz-aware) expiry that the
    landing-page countdown ticks down to.

    Raises ``itsdangerous`` errors (``SignatureExpired`` / ``BadSignature``) on
    failure.
    """
    filename_bytes, signed_at = get_signer().unsign(
        token, max_age=DOWNLOAD_TTL_SECONDS, return_timestamp=True
    )
    expiry = signed_at + timedelta(seconds=DOWNLOAD_TTL_SECONDS)
    return filename_bytes.decode(), expiry


def filename_from_token(token: str) -> str:
    """Recover the signed filename **without** checking expiry.

    Used by cleanup paths (deleting the file behind an already-expired token),
    where the TTL check has already failed but we still need the name. Lets
    ``itsdangerous`` parse the signature rather than splitting on dots, so it
    stays correct even when the filename itself contains separators. Raises
    ``BadSignature`` if the token was tampered with.
    """
    return get_signer().unsign(token).decode()


def file_for_token(token: str) -> Path:
    """Path to the stored file a token refers to."""
    return download_dir() / filename_from_token(token)


def file_expiry(path: Path) -> datetime | None:
    """When a generated file expires: its mtime + TTL (UTC), or None if absent.

    Expiry is anchored to when the worker *finished writing* the file, not when
    the job was enqueued. So a slow export still gives the user the full TTL to
    download, and a file is never removed before its own TTL has elapsed.
    """
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return datetime.fromtimestamp(mtime, tz=UTC) + timedelta(seconds=DOWNLOAD_TTL_SECONDS)
