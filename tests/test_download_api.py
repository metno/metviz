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

# An IP literal, not a hostname: validate_dataset_url resolves hostnames to
# screen out internal addresses, and these tests must run offline. 93.184.216.34
# is public and outside every blocked range.
TEST_URL = "https://93.184.216.34/thredds/dodsC/x.nc"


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
    """A FAILED export surfaces its reason, with a truthful status code.

    It used to answer 200, so a browser following a download link saved the
    error page under the export's .nc filename.
    """
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "filename_from_token", lambda _t: "x.nc")
    monkeypatch.setattr(download_api, "read_status", lambda _t: {"status": "FAILED", "error": "boom"})

    resp = TestClient(main.app).get("/results/whatever")
    assert resp.status_code == 500
    assert "boom" in resp.text
    assert "The export failed" in resp.text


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
    # Read at import time, so patch the attribute rather than the env var.
    monkeypatch.setattr(download_api, "_PROCESS_DATA_SECRET", "test-secret")

    client = TestClient(main.app)
    resp = client.post(
        "/process_data",
        json={"url": TEST_URL, "variables": ["t"], "output_format": "nc"},
        headers={"X-Api-Key": "test-secret"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["task_id"] == "fake-task-id"
    assert body["filename"].endswith(".nc")
    # The returned token must verify back to the same filename.
    import signing as signing_mod

    recovered, _ = signing_mod.unsign_token(body["download_token"])
    assert recovered == body["filename"]


def test_process_data_rejects_bad_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "_PROCESS_DATA_SECRET", "test-secret")
    client = TestClient(main.app)
    payload = {"url": TEST_URL, "variables": ["t"], "output_format": "nc"}

    assert client.post("/process_data", json=payload).status_code == 422
    assert client.post("/process_data", json=payload, headers={"X-Api-Key": "wrong"}).status_code == 401


def test_process_data_rejects_traversal_output_format(tmp_path, monkeypatch):
    """output_format becomes the filename extension, so it must not escape the dir."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "_PROCESS_DATA_SECRET", "test-secret")
    client = TestClient(main.app)

    for bad in ("/../../../app/worker.py", "../../etc/cron.d/x", "nc/../../x"):
        resp = client.post(
            "/process_data",
            json={"url": TEST_URL, "variables": ["t"], "output_format": bad},
            headers={"X-Api-Key": "test-secret"},
        )
        assert resp.status_code == 422, bad


def test_new_filename_neutralises_traversal():
    """Defence in depth: the builder itself must not emit an escaping name."""
    import signing as signing_mod

    name = signing_mod.new_filename("/../../../app/worker.py", "label")
    assert "/" not in name
    assert ".." not in name
    assert name.count(".") == 1


def test_process_data_rejects_internal_source_url(tmp_path, monkeypatch):
    """The payload url reaches xr.open_dataset, so internal targets are rejected.

    Every case uses an IP literal or a non-http scheme, so no DNS lookup is
    needed and the test stays offline.
    """
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    import download_api
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(download_api, "_PROCESS_DATA_SECRET", "test-secret")
    client = TestClient(main.app)

    for bad in (
        "/data/Download/other.nc",  # local path: xarray opens these too
        "file:///etc/passwd",
        "http://127.0.0.1:8000/process_data",
        "http://10.242.1.5:8080/admin",  # met internal
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "https://thredds.met.no@127.0.0.1/x.nc",  # userinfo, not the host
    ):
        resp = client.post(
            "/process_data",
            json={"url": bad, "variables": ["t"], "output_format": "nc"},
            headers={"X-Api-Key": "test-secret"},
        )
        assert resp.status_code == 422, bad


def test_process_data_accepts_external_opendap_host(tmp_path, monkeypatch):
    """Harvested external catalogues must keep working: no host allowlist."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_SIGNING_KEY", "test-key")
    # 93.184.216.34 is public and outside every blocked range; an IP literal
    # keeps this offline.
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
    monkeypatch.setattr(download_api, "_PROCESS_DATA_SECRET", "test-secret")

    resp = TestClient(main.app).post(
        "/process_data",
        json={"url": "https://93.184.216.34/thredds/dodsC/x.nc", "variables": ["t"], "output_format": "nc"},
        headers={"X-Api-Key": "test-secret"},
    )
    assert resp.status_code == 201


def test_404_renders_a_page_for_browsers_and_json_for_clients(tmp_path, monkeypatch):
    """The error page is negotiated: API callers must keep the JSON contract."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import main
    from fastapi.testclient import TestClient

    client = TestClient(main.app)

    api = client.get("/no-such-path", headers={"Accept": "application/json"})
    assert api.status_code == 404
    assert api.headers["content-type"].startswith("application/json")
    assert api.json() == {"detail": "Not Found"}

    page = client.get("/no-such-path", headers={"Accept": "text/html,application/xhtml+xml"})
    assert page.status_code == 404
    assert page.headers["content-type"].startswith("text/html")
    assert "Page not found" in page.text
    assert "<svg" in page.text


def test_validation_error_page_keeps_the_detail(tmp_path, monkeypatch):
    """A rejected dataset URL should say why, in both representations."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import main
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    url = "/getFeatureType?url=http://127.0.0.1/x.nc"

    api = client.get(url, headers={"Accept": "application/json"})
    assert api.status_code == 400
    assert "blocked address" in api.json()["detail"]

    page = client.get(url, headers={"Accept": "text/html"})
    assert page.status_code == 400
    assert "blocked address" in page.text


def test_expired_download_is_gone_not_ok(tmp_path, monkeypatch):
    """An expired link must answer 410, not 200 with an HTML body.

    Expiry is driven by file_expiry (mtime + TTL), not by the signature:
    filename_from_token deliberately does not check max_age, so the handlers
    never see SignatureExpired.
    """
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import datetime as dt

    import download_api
    import main
    from fastapi.testclient import TestClient

    (tmp_path / "old.nc").write_bytes(b"DATA")
    monkeypatch.setattr(download_api, "filename_from_token", lambda _t: "old.nc")
    monkeypatch.setattr(download_api, "read_status", lambda _t: {"status": "SUCCESS"})
    monkeypatch.setattr(
        download_api, "file_expiry", lambda _p: dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    )

    resp = TestClient(main.app).get("/results/whatever")
    assert resp.status_code == 410
    assert "expired" in resp.text.lower()
    # The expired file is removed on the way out.
    assert not (tmp_path / "old.nc").exists()


def test_invalid_token_is_not_found(tmp_path, monkeypatch):
    """A tampered token is a 404, and must not echo a 200."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import download_api
    import main
    from fastapi.testclient import TestClient

    def _raise(_t):
        raise BadSignature("bad sig")

    monkeypatch.setattr(download_api, "filename_from_token", _raise)
    resp = TestClient(main.app).get("/results/whatever")
    assert resp.status_code == 404
    assert "not valid" in resp.text.lower()


def test_pages_carry_licence_copyright_and_source(tmp_path, monkeypatch):
    """Every served page advertises the licence, copyright and repository."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import main
    from fastapi.testclient import TestClient

    page = TestClient(main.app).get("/no-such-path", headers={"Accept": "text/html"})
    assert page.status_code == 404
    for expected in ("Arctic Data Centre", "MET Norway", "GNU GPL v3.0", "Copyright", "github.com/metno/metviz"):
        assert expected in page.text, expected


def test_embed_response_carries_no_branding(tmp_path, monkeypatch):
    """render=false is embedded in someone else's page, so it must stay bare.

    Only the standalone render=true variant gets the brand chrome.
    """
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    monkeypatch.setenv("PANEL_TSP_URL", "http://panel.invalid/panel/TSP")
    import importlib

    import main
    from fastapi.testclient import TestClient

    importlib.reload(main)
    client = TestClient(main.app)
    url = "https://93.184.216.34/thredds/dodsC/x.nc"

    embed = client.get(f"/TSP?url={url}")
    assert embed.status_code == 200
    for chrome in ("brand-bar", "Arctic Data Centre", "GNU GPL", "data:image/png;base64", "<!DOCTYPE"):
        assert chrome not in embed.text, chrome

    standalone = client.get(f"/TSP?url={url}&render=true")
    assert standalone.status_code == 200
    assert "brand-bar" in standalone.text
    assert "Arctic Data Centre" in standalone.text
    assert "GNU GPL" in standalone.text
    # The old developer placeholder must not come back.
    assert "External FastAPI Header" not in standalone.text
    assert "some-text" not in standalone.text


@pytest.mark.parametrize(
    "origin,expected_product",
    [
        ("https://sios-svalbard.org", "SIOS"),
        ("https://cvl.eo.esa.int", "Cryosphere Virtual Laboratory"),
        ("https://adc.met.no", "Arctic Data Centre"),
        ("https://unknown.invalid", "Arctic Data Centre"),  # default
    ],
)
def test_page_theme_follows_origin_but_credit_stays_with_the_provider(
    tmp_path, monkeypatch, origin, expected_product
):
    """Header shows the embedding site; the footer always credits MET Norway."""
    monkeypatch.setenv("TSPLOT_DOWNLOAD", str(tmp_path))
    import main
    from fastapi.testclient import TestClient

    page = TestClient(main.app).get(
        "/no-such-path", headers={"Accept": "text/html", "Origin": origin}
    )
    assert page.status_code == 404
    assert expected_product in page.text
    assert "MetViz is provided by" in page.text
    assert "MET Norway" in page.text
    assert "GNU GPL v3.0" in page.text
