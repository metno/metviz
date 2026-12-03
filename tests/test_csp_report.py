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


def _logged(caplog) -> list[str]:
    """The violation lines the sink actually wrote, in order.

    The assertions below compare the WHOLE line rather than searching it for
    a hostname. That is a stronger check -- it pins the directive, the
    blocked URL and the page together, and it would fail on
    `cdn.example.org.evil.net`, which a substring search passes. It also
    keeps CodeQL's py/incomplete-url-substring-sanitization rule quiet,
    which matters here: CodeQL is the only CI signal this repository has, so
    a test that trains people to read red as noise has a real cost.
    """
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "csp_report" and "would block" in r.getMessage()
    ]


def _line(directive, blocked, page="https://metviz.met.no/panel/TSP", extra=""):
    return f"csp-report: {directive} would block {blocked} on {page}{extra}"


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
    assert _logged(caplog) == [_line("script-src-elem", "https://cdn.example.org/x.js")]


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
    assert _logged(caplog) == [_line("img-src", "https://cdn.example.org/x.js")]


def test_the_query_string_is_not_copied_into_the_log(client, caplog):
    """A document URL can be /TSP?url=<dataset>. The access log records that
    far better; duplicating it here would spread it over two places."""
    body = _report_uri_body()
    body["csp-report"]["document-uri"] = "https://metviz.met.no/TSP?url=https://thredds.met.no/secret"
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    # One assertion covering both halves: the page keeps its path and loses
    # its query, because the whole line is pinned.
    assert _logged(caplog) == [
        _line("script-src-elem", "https://cdn.example.org/x.js", page="https://metviz.met.no/TSP")
    ]
    assert "/secret" not in caplog.text


def test_the_original_policy_is_not_logged(client, caplog):
    """It is our own policy echoed back on every single report."""
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(_report_uri_body()))
    assert "report-uri /csp-report" not in caplog.text


def test_the_modern_directive_field_wins(client, caplog):
    """effective-directive, not violated-directive, when both are present.

    They are not interchangeable: the deprecated violated-directive may
    carry the directive AND its value ("script-src https://..."), which
    would put a URL into the field the dedup key is built from and so give
    every blocked asset its own signature. Both fields held the same value
    in these tests until mutation testing showed the preference was
    unasserted.
    """
    body = _report_uri_body()
    body["csp-report"]["violated-directive"] = "script-src https://cdn.example.org"
    body["csp-report"]["effective-directive"] = "script-src-elem"
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    assert _logged(caplog) == [_line("script-src-elem", "https://cdn.example.org/x.js")]


def test_the_deprecated_directive_field_is_the_fallback(client, caplog):
    """Older browsers send only violated-directive, so it must still work."""
    body = _report_uri_body()
    del body["csp-report"]["effective-directive"]
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    assert _logged(caplog) == [_line("script-src-elem", "https://cdn.example.org/x.js")]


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


def _oversized_body() -> bytes:
    import csp_report

    return json.dumps(
        _report_uri_body(blocked="https://cdn.example.org/" + "a" * (csp_report.MAX_BYTES + 100))
    ).encode()


def test_an_oversized_body_is_dropped_not_refused(client, caplog):
    """Over the cap it is still 204 — it simply is not recorded. A 429 here
    would be a request this session refused, which it may not do.

    This is the Content-Length shortcut: the body is never read at all.
    """
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post("/csp-report", content=_oversized_body())
    assert response.status_code == 204
    assert _logged(caplog) == [], "nothing should have been recorded"


def test_an_oversized_body_with_no_content_length_is_dropped_too(client, caplog):
    """The other half of the cap, and the half that actually protects us.

    A chunked request declares no length, so the Content-Length shortcut
    above cannot fire and the stream itself has to be counted. Without this
    case, deleting the in-stream check left the whole suite green — which is
    what mutation-testing this module turned up, and the reason this test
    exists.
    """
    payload = _oversized_body()

    def chunked():
        for at in range(0, len(payload), 8192):
            yield payload[at : at + 8192]

    with caplog.at_level(logging.WARNING, logger="csp_report"):
        response = client.post(
            "/csp-report", content=chunked(), headers={"content-type": "application/csp-report"}
        )
    assert response.status_code == 204
    assert _logged(caplog) == [], "nothing should have been recorded"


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
    lines = _logged(caplog)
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
    assert _logged(caplog) == [
        _line("script-src-elem", "https://cdn.example.org/x.js"),
        _line("script-src-elem", "https://evil.example.net/y.js"),
    ]


def test_two_assets_from_one_blocked_origin_make_one_line(client, caplog):
    """The dedup key keeps the blocked ORIGIN, not the path, so one bad host
    does not get a fresh line for every file it serves."""
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        for n in range(10):
            client.post(
                "/csp-report",
                content=json.dumps(_report_uri_body(blocked=f"https://cdn.example.org/asset{n}.js")),
            )
    lines = _logged(caplog)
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
    # Two lines in all: the first occurrence, then -- once the window has
    # passed -- one carrying the three it swallowed in between.
    assert _logged(caplog) == [
        _line("script-src-elem", "https://cdn.example.org/x.js"),
        _line("script-src-elem", "https://cdn.example.org/x.js",
              extra=" [+3 identical since the last line]"),
    ]
    # And the counter starts over, rather than growing for ever.
    assert csp_report._seen[signature][1] == 0


def test_the_dedup_table_cannot_grow_without_bound(client, monkeypatch):
    """Otherwise a caller choosing fresh origins is a memory leak.

    The rate cap has to be lifted for this to test anything. With it at its
    default of 240, only the first 240 of these posts are processed, so the
    table stays under 512 whether or not it is bounded — the assertion held
    for the wrong reason, and deleting the bound left the suite green.
    Mutation testing is how that came out.
    """
    import csp_report

    monkeypatch.setattr(csp_report, "MAX_SIGNATURES", 10)
    monkeypatch.setattr(csp_report, "RATE_PER_MINUTE", 10_000)
    for n in range(40):
        client.post(
            "/csp-report",
            content=json.dumps(_report_uri_body(blocked=f"https://host{n}.example.org/x.js")),
        )
    assert len(csp_report._seen) == 10, len(csp_report._seen)


def test_a_long_bare_keyword_is_truncated(client, caplog):
    """blocked-uri is not always a URL — CSP reports "inline", "eval",
    "data" and "blob" bare. Those take a different path through the
    trimmer, and without a cap on it a caller could put 64 kB of their own
    text on one log line."""
    body = _report_uri_body(blocked="eval" + "X" * 5000)
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    (line,) = _logged(caplog)
    blocked = line.split(" would block ")[1].split(" on ")[0]
    assert len(blocked) == 64, len(blocked)
    assert blocked.startswith("eval")


def test_a_very_long_url_is_truncated(client, caplog):
    """Same reasoning for the URL path through the trimmer."""
    body = _report_uri_body(blocked="https://cdn.example.org/" + "b" * 5000)
    with caplog.at_level(logging.WARNING, logger="csp_report"):
        client.post("/csp-report", content=json.dumps(body))
    (line,) = _logged(caplog)
    blocked = line.split(" would block ")[1].split(" on ")[0]
    assert len(blocked) <= 300, len(blocked)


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
    lines = _logged(caplog)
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
    lines = _logged(caplog)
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
