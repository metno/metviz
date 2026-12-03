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

"""The sink for content-security-policy violation reports.

The policy ships as ``Content-Security-Policy-Report-Only`` (see the
``secure-headers`` middleware in ``docker-compose.prod.yml``), so it blocks
nothing and instead tells us what the enforcing version *would* block, on real
traffic from the sixteen embedding sites, before it blocks it. This route is
where those reports land. ``seq-I4-enforce-limits`` reads them and decides the
flip.

Three properties this route has to have, because it is public and takes no
auth:

**It never raises.** A report sink that 500s is worse than no sink: it turns
other people's browsers into a source of error noise and tells us nothing. So
the whole body is wrapped, the way ``common.panel_assets`` already does for
best-effort work.

**It accepts and drops rather than refusing.** Over a cap it still answers
``204`` and simply does not record. `seq-I1-observability` may ship nothing
that can refuse a request — refusing is `seq-I4-enforce-limits`' job, and only
once `seq-I2-real-client-ips` has made the source IP real. Returning ``429``
here would also be pointless today: with rootless Docker SNATing every client
to the bridge gateway, a per-IP counter on this route counts the whole
internet as one caller. The caps below are therefore *global*, not per-IP, and
that is deliberate rather than an oversight.

**It is bounded in three directions**, or an unauthenticated POST endpoint
that writes to the log is its own abuse channel: body bytes, reports per
minute, and distinct violations remembered.

Dedup is what makes the soak readable. One reintroduced CDN reference on a
busy embedder would otherwise produce thousands of identical lines, and the
interesting report — the rare one — would be buried in them. So a repeated
violation is counted and logged once per window, with the suppressed count on
the line that does get written.

The counters are per worker process, and ncapp runs ``uvicorn --workers``, so
the real ceiling is the cap times the worker count. For a log sink that is
fine and it is not worth a round trip to Redis to tighten; it is written down
here so nobody reads the default as an exact number.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import OrderedDict
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import Response

logger = logging.getLogger(__name__)

router = APIRouter()


def _positive_int_env(name: str, default: int) -> int:
    """A cap from the environment, falling back loudly rather than to zero.

    An unparseable or non-positive value must not silently disable the cap it
    configures: that is how a protection becomes absent while looking present.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not a number; using %d", name, raw, default)
        return default
    if value <= 0:
        logger.warning("%s=%d is not positive; using %d", name, value, default)
        return default
    return value


# Defaults set by epifanio, 2026-12-03. A CSP report is a few hundred bytes to
# a few kB; 64 kB is room for a long blocked URL and a batched reports+json
# body without being a useful place to push data.
MAX_BYTES = _positive_int_env("CSP_REPORT_MAX_BYTES", 65536)
RATE_PER_MINUTE = _positive_int_env("CSP_REPORT_RATE_PER_MINUTE", 240)
DEDUP_SECONDS = _positive_int_env("CSP_REPORT_DEDUP_SECONDS", 600)

# A batched reports+json body may carry many reports; this bounds the work one
# request can ask for.
MAX_REPORTS_PER_BODY = 32
# Bounds the dedup table. The signature is normalised to origins and
# directives precisely so that it cannot be grown without limit by a caller
# choosing fresh URLs -- but a cap costs nothing and removes the question.
MAX_SIGNATURES = 512

_window_start = 0.0
_window_count = 0
# signature -> [monotonic time it was last logged, reports suppressed since]
_seen: OrderedDict[tuple[str, str, str], list] = OrderedDict()


def _within_rate_limit(now: float) -> bool:
    """A fixed one-minute window. Checked before the body is read, because
    reading the body is the cost a flood is trying to spend."""
    global _window_start, _window_count
    if now - _window_start >= 60.0:
        _window_start = now
        _window_count = 0
    _window_count += 1
    return _window_count <= RATE_PER_MINUTE


def _suppressed_since_last_log(signature: tuple[str, str, str], now: float) -> int | None:
    """``None`` to stay quiet about this violation, else how many identical
    ones were swallowed since the last line written about it."""
    entry = _seen.get(signature)
    if entry is not None:
        last_logged, suppressed = entry
        if now - last_logged < DEDUP_SECONDS:
            entry[1] = suppressed + 1
            _seen.move_to_end(signature)
            return None
        _seen[signature] = [now, 0]
        _seen.move_to_end(signature)
        return suppressed
    while len(_seen) >= MAX_SIGNATURES:
        _seen.popitem(last=False)
    _seen[signature] = [now, 0]
    return 0


def _trim_url(raw: object, *, keep_path: bool) -> str:
    """A URL short enough and plain enough to put in a log line.

    The query string is always dropped: a report's document URL can be
    ``/TSP?url=<dataset>``, and the access log already records that far more
    precisely. Keeping it here would duplicate it into a second place.
    """
    if not isinstance(raw, str) or not raw:
        return ""
    if "://" not in raw:
        # CSP reports the keywords bare: "inline", "eval", "data", "blob".
        return raw[:64]
    parts = urlsplit(raw)
    trimmed = f"{parts.scheme}://{parts.netloc}"
    if keep_path and parts.path not in ("", "/"):
        trimmed += parts.path[:200]
    return trimmed[:300]


def _violations(payload: object) -> list[tuple[str, str, str]]:
    """``(directive, blocked, document)`` out of either report format.

    Two formats are in play because the policy sends both ``report-uri`` (the
    deprecated one every browser still supports, ``application/csp-report``)
    and ``report-to`` (the current one, ``application/reports+json``). Between
    them they cover every browser that embeds us, so both have to be read.
    """
    out: list[tuple[str, str, str]] = []

    # report-uri: {"csp-report": {"violated-directive": ..., ...}}
    if isinstance(payload, dict):
        body = payload.get("csp-report")
        if isinstance(body, dict):
            out.append((
                str(body.get("effective-directive") or body.get("violated-directive") or ""),
                _trim_url(body.get("blocked-uri"), keep_path=True),
                _trim_url(body.get("document-uri"), keep_path=True),
            ))
        return out

    # report-to: [{"type": "csp-violation", "url": ..., "body": {...}}, ...]
    if isinstance(payload, list):
        for item in payload[:MAX_REPORTS_PER_BODY]:
            if not isinstance(item, dict) or item.get("type") != "csp-violation":
                continue
            body = item.get("body")
            if not isinstance(body, dict):
                continue
            out.append((
                str(body.get("effectiveDirective") or ""),
                _trim_url(body.get("blockedURL"), keep_path=True),
                _trim_url(body.get("documentURL") or item.get("url"), keep_path=True),
            ))
    return out


async def _read_capped(request: Request) -> bytes | None:
    """The body, or ``None`` if it is over the cap and was dropped unread.

    Stops consuming at the cap rather than reading and discarding: the point
    of the cap is to not spend the bytes.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _record(request: Request) -> None:
    now = time.monotonic()
    if not _within_rate_limit(now):
        return
    raw = await _read_capped(request)
    if not raw or not raw.strip():
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return

    for directive, blocked, document in _violations(payload):
        if not directive and not blocked:
            continue
        # The dedup key keeps only the blocked ORIGIN, so one bad host does
        # not get a fresh line per asset it serves.
        signature = (directive, _trim_url(blocked, keep_path=False), document)
        suppressed = _suppressed_since_last_log(signature, now)
        if suppressed is None:
            continue
        logger.warning(
            "csp-report: %s would block %s on %s%s",
            directive or "(no directive)",
            blocked or "(no uri)",
            document or "(no page)",
            f" [+{suppressed} identical since the last line]" if suppressed else "",
        )


@router.post("/csp-report", include_in_schema=False)
async def csp_report(request: Request) -> Response:
    """Receive a CSP violation report. Always ``204``, whatever arrives."""
    try:
        await _record(request)
    except Exception as exc:  # noqa: BLE001 - a report sink must never raise
        logger.warning("csp-report: could not record a report (%s)", exc)
    return Response(status_code=204)


def _reset_for_tests() -> None:
    """Clear the process-local counters between tests."""
    global _window_start, _window_count
    _window_start = 0.0
    _window_count = 0
    _seen.clear()
