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

"""Offline tests for the timestamped download/export pipeline.

Covered:
  * signed-token round-trip, expiry and tamper detection (``signing``);
  * the background sweeper deleting aged files (``worker``);
  * ``POST /process_data`` returning a token, with Celery/Redis mocked out.

No broker, Redis server or network is required.
"""

import importlib
import time
from pathlib import Path

import pytest
from itsdangerous import BadSignature, SignatureExpired


@pytest.fixture
def signing(tmp_path, monkeypatch):
    """Reload ``signing`` with a temp download dir and known key/TTL."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    monkeypatch.setenv("DOWNLOAD_TTL_SECONDS", "600")
    mod = importlib.import_module("signing")
    return importlib.reload(mod)


def test_token_roundtrip(signing):
    filename = signing.new_filename("nc")
    assert filename.endswith(".nc")

    token = signing.sign_filename(filename)
    recovered, _expiry = signing.unsign_token(token)
    assert recovered == filename


def test_unsign_returns_future_expiry(signing):
    """unsign_token returns the expiry (signed time + TTL), not the signed time.

    The landing-page countdown ticks down to this instant; if it returned the
    signed time the timer would be already-negative and never render.
    """
    import datetime as dt

    token = signing.sign_filename("data.csv")
    _name, expiry = signing.unsign_token(token)
    seconds_left = (expiry - dt.datetime.now(dt.UTC)).total_seconds()
    assert signing.DOWNLOAD_TTL_SECONDS - 5 < seconds_left <= signing.DOWNLOAD_TTL_SECONDS


def test_token_expires(signing, monkeypatch):
    token = signing.sign_filename("data.csv")
    # Force a negative TTL so an immediately-issued token is already expired.
    monkeypatch.setattr(signing, "DOWNLOAD_TTL_SECONDS", -1)
    with pytest.raises(SignatureExpired):
        signing.unsign_token(token)


def test_token_tampered(signing):
    token = signing.sign_filename("data.csv")
    with pytest.raises(BadSignature):
        signing.unsign_token(token + "x")


def test_file_for_token_strips_signature(signing):
    token = signing.sign_filename("abc.nc")
    assert signing.file_for_token(token) == Path(signing.download_dir()) / "abc.nc"


def test_new_filename_includes_slugified_label(signing):
    """A label is slugified into the name, keeping exactly one dot (the ext)."""
    name = signing.new_filename("nc", "UiO-Kongsvegen-AWS.ncml_ta hur")
    assert name.endswith(".nc")
    assert name.count(".") == 1  # dots in the label are collapsed; only the ext dot remains
    assert name.startswith("UiO-Kongsvegen-AWS")
    # token still round-trips back to this exact filename
    assert signing.unsign_token(signing.sign_filename(name))[0] == name


def test_new_filename_without_label(signing):
    name = signing.new_filename("csv")
    assert name.endswith(".csv")
    assert name.count(".") == 1


def test_filename_from_token_ignores_expiry(signing, monkeypatch):
    """The cleanup helper recovers the name even after the token has expired."""
    token = signing.sign_filename("kongsvegen_ab12cd34ef.nc")
    monkeypatch.setattr(signing, "DOWNLOAD_TTL_SECONDS", -1)  # force expiry
    with pytest.raises(SignatureExpired):
        signing.unsign_token(token)
    assert signing.filename_from_token(token) == "kongsvegen_ab12cd34ef.nc"


def test_media_type_by_extension(tmp_path, monkeypatch):
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    download_api = importlib.reload(importlib.import_module("download_api"))
    assert download_api._media_type("x.nc") == "application/x-netcdf"
    assert download_api._media_type("x.csv") == "text/csv"
    assert download_api._media_type("x.pq") == "application/vnd.apache.parquet"
    assert download_api._media_type("x.bin") == "application/octet-stream"


def test_download_label_from_url_and_vars(tmp_path, monkeypatch):
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    download_api = importlib.reload(importlib.import_module("download_api"))
    label = download_api._download_label(
        {"url": "https://x/y/UiO-Kongsvegen-AWS.ncml", "variables": ["ta", "hur", "ts", "ps"]}
    )
    # source basename (sans extension) + first three variables
    assert label == "UiO-Kongsvegen-AWS_ta-hur-ts"


def test_file_expiry_from_mtime(signing, tmp_path):
    """file_expiry returns mtime + TTL for an existing file, None when absent."""
    import datetime as dt

    f = tmp_path / "ready.nc"
    f.write_text("data")
    expiry = signing.file_expiry(f)
    assert expiry is not None
    seconds_left = (expiry - dt.datetime.now(dt.UTC)).total_seconds()
    assert signing.DOWNLOAD_TTL_SECONDS - 5 < seconds_left <= signing.DOWNLOAD_TTL_SECONDS
    assert signing.file_expiry(tmp_path / "missing.nc") is None


def test_landing_failed_export(tmp_path, monkeypatch):
    """A FAILED export surfaces its reason on the landing page."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "filename_from_token", lambda _t: "x.nc")
    monkeypatch.setattr(download_api, "read_status", lambda _t: {"status": "FAILED", "error": "boom"})

    resp = TestClient(main.app).get("/results/whatever")
    assert resp.status_code == 200
    assert "Export failed: boom" in resp.text


def test_landing_processing_when_file_absent(tmp_path, monkeypatch):
    """No file yet + no failure -> the auto-refreshing 'processing' page."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "filename_from_token", lambda _t: "missing.nc")
    monkeypatch.setattr(download_api, "read_status", lambda _t: {})

    resp = TestClient(main.app).get("/results/whatever")
    assert resp.status_code == 200
    assert "Preparing your download" in resp.text


def test_serve_file_when_ready(tmp_path, monkeypatch):
    """A ready, unexpired file is served with the right media type."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import download_api
    import main
    from fastapi.testclient import TestClient

    (tmp_path / "ready.nc").write_text("DATA")
    monkeypatch.setattr(download_api, "filename_from_token", lambda _t: "ready.nc")
    monkeypatch.setattr(download_api, "read_status", lambda _t: {"status": "SUCCESS"})

    resp = TestClient(main.app).get("/file_results/whatever")
    assert resp.status_code == 200
    assert resp.content == b"DATA"
    assert resp.headers["content-type"] == "application/x-netcdf"


def test_sweeper_removes_aged_files(tmp_path, monkeypatch):
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    worker = importlib.reload(importlib.import_module("worker"))

    fresh = tmp_path / "fresh.nc"
    fresh.write_text("x")
    stale = tmp_path / "stale.nc"
    stale.write_text("x")
    # Make the stale file older than the TTL.
    old = time.time() - (worker.DOWNLOAD_TTL_SECONDS + 100)
    import os

    os.utime(stale, (old, old))

    removed = worker.sweep_expired_downloads.run()
    assert removed == 1
    assert fresh.exists()
    assert not stale.exists()


def test_process_data_returns_token(tmp_path, monkeypatch):
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    import download_api
    import main
    from fastapi.testclient import TestClient

    class _FakeTask:
        id = "fake-task-id"
        status = "PENDING"

    class _FakeProcess:
        @staticmethod
        def delay(_config):
            return _FakeTask()

    monkeypatch.setattr(download_api, "process_data", _FakeProcess)

    client = TestClient(main.app)
    resp = client.post(
        "/process_data",
        json={"url": "http://example/x.nc", "variables": ["t"], "output_format": "nc"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["task_id"] == "fake-task-id"
    assert body["filename"].endswith(".nc")
    # The returned token must verify back to the same filename.
    import signing as signing_mod

    recovered, _ = signing_mod.unsign_token(body["download_token"])
    assert recovered == body["filename"]
