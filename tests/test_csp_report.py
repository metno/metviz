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

"""The CSP report sink: public, unauthenticated, and must never misbehave.

Three things are being pinned, and none of them is "it parses JSON":

1. It **always answers 204**, whatever arrives — malformed, enormous, empty,
   the wrong format, the wrong shape. `seq-I1-observability` may ship nothing
   that can refuse a request, and a report sink that 500s turns other
   people's browsers into a source of error noise while telling us nothing.
2. It is **bounded** in body bytes, reports per minute and distinct
   violations remembered. An unauthenticated POST that writes to the log is
   otherwise its own abuse channel.
3. It **deduplicates**, because one reintroduced CDN reference on a busy
   embedder would otherwise bury the rare, interesting report under thousands
   of identical lines.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    import csp_report
    import main

    csp_report._reset_for_tests()
    with TestClient(main.app) as c:
        yield c
    csp_report._reset_for_tests()


def _report_uri_body(blocked="https://cdn.example.org/x.js", directive="script-src-elem"):
    return {
        "csp-report": {
            "document-uri": "https://metviz.met.no/panel/TSP",
            "referrer": "https://sios-svalbard.org/page",
            "violated-directive": directive,
            "effective-directive": directive,
            "original-policy": "default-src 'self'; report-uri /csp-report",
            "disposition": "report",
            "blocked-uri": blocked,
            "status-code": 200,
        }
    }


def _reports_json_body(blocked="https://cdn.example.org/x.js", directive="img-src"):
    return [
        {
            "age": 12,
            "type": "csp-violation",
            "url": "https://metviz.met.no/panel/TSP",
            "user_agent": "Mozilla/5.0",
            "body": {
                "documentURL": "https://metviz.met.no/panel/TSP",
                "effectiveDirective": directive,
                "blockedURL": blocked,
                "disposition": "report",
                "originalPolicy": "default-src 'self'",
            },
        }
    ]


# --- it records what it is sent -------------------------------------------


def test_a_report_uri_violation_is_logged(client, caplog):
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post(
            "/csp-report",
            content=json.dumps(_report_uri_body()),
            headers={"content-type": "application/csp-report"},
        )
    assert response.status_code == 204
    assert "cdn.example.org" in caplog.text
    assert "script-src-elem" in caplog.text


def test_a_reports_json_violation_is_logged(client, caplog):
    """The current report-to format, which is a LIST of reports, not a dict.

    Both formats ship in the policy, so a sink that reads only one of them
    silently collects nothing from half the browsers that embed us.
    """
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post(
            "/csp-report",
            content=json.dumps(_reports_json_body()),
            headers={"content-type": "application/reports+json"},
        )
    assert response.status_code == 204
    assert "cdn.example.org" in caplog.text
    assert "img-src" in caplog.text


def test_the_query_string_is_not_copied_into_the_log(client, caplog):
    """A document URL can be /TSP?url=<dataset>. The access log records that
    far better; duplicating it here would spread it over two places."""
    body = _report_uri_body()
    body["csp-report"]["document-uri"] = "https://metviz.met.no/TSP?url=https://thredds.met.no/secret"
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    assert "thredds.met.no" not in caplog.text
    assert "metviz.met.no/TSP" in caplog.text


def test_the_original_policy_is_not_logged(client, caplog):
    """It is our own policy echoed back on every single report."""
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(_report_uri_body()))
    assert "report-uri /csp-report" not in caplog.text


# --- it never refuses, whatever arrives -----------------------------------


@pytest.mark.parametrize(
    "label,body,content_type",
    [
        ("not json", b"}{ not json at all", "application/csp-report"),
        ("empty", b"", "application/csp-report"),
        ("whitespace", b"   \n  ", "application/csp-report"),
        ("json null", b"null", "application/csp-report"),
        ("json string", b'"nope"', "application/csp-report"),
        ("json number", b"17", "application/csp-report"),
        ("empty object", b"{}", "application/csp-report"),
        ("empty list", b"[]", "application/reports+json"),
        ("wrapper not a dict", b'{"csp-report": "nope"}', "application/csp-report"),
        ("list of junk", b'[1, "two", null]', "application/reports+json"),
        ("body not a dict", b'[{"type": "csp-violation", "body": 3}]', "application/reports+json"),
        ("other report type", b'[{"type": "deprecation", "body": {}}]', "application/reports+json"),
        ("no content type", b'{"csp-report": {}}', None),
        ("html content type", b"<html></html>", "text/html"),
        ("nested deeply", b'{"csp-report": {"blocked-uri": {"a": {"b": 1}}}}', "application/csp-report"),
    ],
)
def test_garbage_still_gets_204(client, label, body, content_type):
    headers = {"content-type": content_type} if content_type else {}
    response = client.post("/csp-report", content=body, headers=headers)
    assert response.status_code == 204, label


def test_an_oversized_body_is_dropped_not_refused(client, caplog):
    """Over the cap it is still 204 — it simply is not recorded. A 429 here
    would be a request this session refused, which it may not do."""
    import csp_report

    body = _report_uri_body(blocked="https://cdn.example.org/" + "a" * (csp_report.MAX_BYTES + 100))
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post("/csp-report", content=json.dumps(body))
    assert response.status_code == 204
    assert "cdn.example.org" not in caplog.text


def test_a_lying_content_length_does_not_get_past_the_cap(client, caplog):
    """The declared length is a shortcut, not the check: the stream is
    counted too, so a understated Content-Length changes nothing."""
    import csp_report

    oversized = json.dumps(_report_uri_body(blocked="https://cdn.example.org/" + "a" * (csp_report.MAX_BYTES + 100)))
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post(
            "/csp-report",
            content=oversized.encode(),
            headers={"content-length": str(len(oversized)), "content-type": "application/csp-report"},
        )
    assert response.status_code == 204
    assert "cdn.example.org" not in caplog.text


def test_the_route_never_raises_even_if_recording_breaks(client, caplog, monkeypatch):
    """The sink is wrapped, so a bug inside it is a log line and not a 500
    delivered to a stranger's browser."""
    import csp_report

    async def boom(_request):
        raise RuntimeError("deliberate")

    monkeypatch.setattr(csp_report, "_record", boom)
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post("/csp-report", content=json.dumps(_report_uri_body()))
    assert response.status_code == 204
    assert "could not record a report" in caplog.text
    assert "deliberate" in caplog.text


# --- it is bounded --------------------------------------------------------


def test_identical_reports_are_deduplicated(client, caplog):
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        for _ in range(25):
            client.post("/csp-report", content=json.dumps(_report_uri_body()))
    lines = [r for r in caplog.records if "would block" in r.getMessage()]
    assert len(lines) == 1, f"expected one line, got {len(lines)}"


def test_a_different_violation_is_not_deduplicated_away(client, caplog):
    """Dedup must not be so coarse that it hides the rare report, which is
    the one worth seeing."""
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        for _ in range(5):
            client.post("/csp-report", content=json.dumps(_report_uri_body()))
        client.post(
            "/csp-report",
            content=json.dumps(_report_uri_body(blocked="https://evil.example.net/y.js")),
        )
    assert "evil.example.net" in caplog.text


def test_two_assets_from_one_blocked_origin_make_one_line(client, caplog):
    """The dedup key keeps the blocked ORIGIN, not the path, so one bad host
    does not get a fresh line for every file it serves."""
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        for n in range(10):
            client.post(
                "/csp-report",
                content=json.dumps(_report_uri_body(blocked=f"https://cdn.example.org/asset{n}.js")),
            )
    lines = [r for r in caplog.records if "would block" in r.getMessage()]
    assert len(lines) == 1, f"expected one line, got {len(lines)}"


def test_the_suppressed_count_is_reported_after_the_window(client, caplog):
    """The count is the point of dedup: a line that hides its own volume
    makes a flood look like a single stray report.

    The window is expired by rewinding the stored timestamp rather than by
    sleeping, so the test is deterministic and instant.
    """
    import csp_report

    for _ in range(4):
        client.post("/csp-report", content=json.dumps(_report_uri_body()))
    assert len(csp_report._seen) == 1
    (signature, entry), = csp_report._seen.items()
    assert entry[1] == 3, f"expected 3 suppressed, got {entry[1]}"
    entry[0] -= csp_report.DEDUP_SECONDS + 1  # the window has now passed

    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(_report_uri_body()))
    assert "[+3 identical since the last line]" in caplog.text
    # And the counter starts over, rather than growing for ever.
    assert csp_report._seen[signature][1] == 0


def test_the_dedup_table_cannot_grow_without_bound(client):
    """Otherwise a caller choosing fresh origins is a memory leak."""
    import csp_report

    for n in range(csp_report.MAX_SIGNATURES + 50):
        client.post(
            "/csp-report",
            content=json.dumps(_report_uri_body(blocked=f"https://host{n}.example.org/x.js")),
        )
    assert len(csp_report._seen) <= csp_report.MAX_SIGNATURES


def test_reports_past_the_rate_cap_are_dropped_and_still_204(client, caplog, monkeypatch):
    import csp_report

    monkeypatch.setattr(csp_report, "RATE_PER_MINUTE", 3)
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        codes = [
            client.post(
                "/csp-report",
                content=json.dumps(_report_uri_body(blocked=f"https://h{n}.example.org/x.js")),
            ).status_code
            for n in range(10)
        ]
    assert codes == [204] * 10, "the cap must drop, never refuse"
    lines = [r for r in caplog.records if "would block" in r.getMessage()]
    assert len(lines) == 3, f"expected three recorded, got {len(lines)}"


def test_a_batched_body_cannot_ask_for_unbounded_work(client, caplog):
    import csp_report

    batch = []
    for n in range(csp_report.MAX_REPORTS_PER_BODY + 40):
        batch += _reports_json_body(blocked=f"https://h{n}.example.org/x.js")
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post(
            "/csp-report", content=json.dumps(batch), headers={"content-type": "application/reports+json"}
        )
    assert response.status_code == 204
    lines = [r for r in caplog.records if "would block" in r.getMessage()]
    assert len(lines) <= csp_report.MAX_REPORTS_PER_BODY


# --- the caps are configurable, and fail safe ------------------------------


@pytest.mark.parametrize("bad", ["", "   ", "nonsense", "0", "-5", "12.5"])
def test_a_broken_cap_falls_back_to_the_default(monkeypatch, bad):
    """A cap that reads as zero from a typo'd env var is a protection that is
    absent while looking present."""
    import csp_report

    monkeypatch.setenv("CSP_REPORT_MAX_BYTES", bad)
    assert csp_report._positive_int_env("CSP_REPORT_MAX_BYTES", 65536) == 65536


def test_a_valid_cap_is_read_from_the_environment(monkeypatch):
    import csp_report

    monkeypatch.setenv("CSP_REPORT_MAX_BYTES", "1234")
    assert csp_report._positive_int_env("CSP_REPORT_MAX_BYTES", 65536) == 1234


def test_the_route_is_absent_from_the_published_schema(client):
    """It is public and unauthenticated; it does not need advertising.

    DISABLE_API_DOCS=1 already hides the whole schema in production, but this
    endpoint should not be in it even where the docs are on — a dev machine,
    or a future deployment that forgets the flag.
    """
    import main

    # It exists: proved through the real boundary, since this FastAPI version
    # keeps an included router's routes nested rather than flat in app.routes.
    assert client.post("/csp-report", content=b"{}").status_code == 204

    schema = main.app.openapi()
    assert "/csp-report" not in schema.get("paths", {})
