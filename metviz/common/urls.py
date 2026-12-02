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

import ipaddress
import os
import socket
from functools import lru_cache
from urllib.parse import urlparse

import xarray as xr
from pydantic import AnyHttpUrl, BaseModel, ValidationError

# Optional host allowlist. Empty by default: datasets are harvested from
# external catalogues, so any public OPeNDAP host must work. Set
# OPENDAP_ALLOWED_HOSTS to pin to specific hosts ("thredds.met.no" or
# "*.met.no", which also matches met.no itself).
_DEFAULT_ALLOWED_DATASET_HOSTS = ""

# Destinations a dataset URL must never resolve to. Because any public host is
# allowed, this denylist — not the allowlist — is what stops a URL being used to
# reach services that are only reachable from the server.
_DEFAULT_BLOCKED_NETWORKS = ",".join(
    (
        "127.0.0.0/8",  # loopback
        "::1/128",
        "0.0.0.0/8",  # "this network"
        "169.254.0.0/16",  # link-local, incl. 169.254.169.254 cloud metadata
        "fe80::/10",
        "10.0.0.0/8",  # RFC1918 (covers met's 10.242.0.0/15)
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",  # IPv6 unique-local
        "100.64.0.0/10",  # CGNAT
        # met's own 157.249.0.0/16 is deliberately NOT blocked: thredds.met.no
        # lives there, so blocking it would reject the primary data source. It
        # is public address space, reachable from the internet regardless, so a
        # URL pointing into it gains an attacker nothing they did not have.
    )
)


class DatasetURLNotAllowed(ValueError):
    """Raised when a dataset URL is not an allowed http(s) source."""


def allowed_dataset_hosts() -> tuple[str, ...]:
    """Return the configured dataset-host allowlist, lowercased (may be empty)."""
    raw = os.environ.get("OPENDAP_ALLOWED_HOSTS", _DEFAULT_ALLOWED_DATASET_HOSTS)
    return tuple(part.strip().lower() for part in raw.split(",") if part.strip())


def _parse_networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Parse a comma-separated CIDR list, skipping entries that do not parse."""
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return tuple(nets)


def allowed_dataset_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Return CIDRs exempt from :func:`blocked_dataset_networks`.

    For an OPeNDAP server that is genuinely wanted but only reachable on
    private space — a partner THREDDS over a VPN, or one on the same LAN.
    Keep these as narrow as possible (a /32 for a single host): every address
    listed here is one the server can be made to connect to.
    """
    return _parse_networks(os.environ.get("OPENDAP_ALLOWED_NETWORKS", ""))


def blocked_dataset_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Return the networks a dataset URL must not resolve into."""
    # Blank falls back to the default rather than disabling the check: an empty
    # env var is far more likely to be a deployment slip than a decision.
    # Disabling it takes the explicit value "none".
    raw = os.environ.get("OPENDAP_BLOCKED_NETWORKS", "").strip() or _DEFAULT_BLOCKED_NETWORKS
    if raw.lower() == "none":
        return ()
    return _parse_networks(raw)


def _resolved_addresses(host: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    """Return every address *host* resolves to, or the literal if it is an IP."""
    try:
        return (ipaddress.ip_address(host),)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise DatasetURLNotAllowed(f"host does not resolve: {host}") from exc
    return tuple({ipaddress.ip_address(info[4][0]) for info in infos})


def _host_allowed(host: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if pattern == "*":
            return True
        if pattern.startswith("*."):
            if host == pattern[2:] or host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


def validate_dataset_url(url: str, *, label: str = "dataset") -> str:
    """Return *url* stripped, if it is a usable public http(s) source.

    *label* only names the thing in error messages, so a CSW or WMS endpoint
    reads correctly in the UI rather than being reported as a "dataset".

    Guards every server-side fetch. Without it the value reaches
    ``xr.open_dataset``, which also opens local filesystem paths and any host
    reachable from the server, so an unvalidated URL is a file-read and
    internal-network primitive rather than just a bad dataset reference.

    Any public host is accepted, since datasets are harvested from external
    catalogues. What is rejected is a non-http(s) scheme and a host that
    resolves into :data:`_DEFAULT_BLOCKED_NETWORKS`.

    Two limits worth knowing. The address is checked before the fetch, not
    pinned for it, so an attacker controlling DNS could rebind in between. And
    only the first hop is checked: the DAP client will still follow an HTTP
    redirect to a blocked address.
    """
    text = str(url).strip()
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        raise DatasetURLNotAllowed(f"{label} URL must use http or https, got {parsed.scheme or 'no'} scheme")

    # .hostname, not .netloc: it discards userinfo, so a URL like
    # "https://thredds.met.no@attacker.example/x" is judged on attacker.example.
    host = (parsed.hostname or "").lower()
    if not host:
        raise DatasetURLNotAllowed(f"{label} URL has no host")

    patterns = allowed_dataset_hosts()
    if patterns and not _host_allowed(host, patterns):
        raise DatasetURLNotAllowed(f"{label} host is not allowed: {host}")

    blocked = blocked_dataset_networks()
    if blocked:
        exempt = allowed_dataset_networks()
        for address in _resolved_addresses(host):
            # An exemption wins for that address, but every address is still
            # checked: a host resolving to both an exempt and a blocked address
            # is rejected rather than allowed on the strength of one of them.
            if any(address.version == net.version and address in net for net in exempt):
                continue
            for net in blocked:
                if address.version == net.version and address in net:
                    raise DatasetURLNotAllowed(f"{label} host resolves to a blocked address: {host} -> {address}")
    return text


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
