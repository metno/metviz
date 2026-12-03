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

"""D-002: a MetViz page may make the browser fetch from three origins, no more.

`PLANNING/decisions/D-002_declared-browser-origins.md` names them: our own
origin, plus `tile.openstreetmap.org` and `wms.gebco.net` for the two map
basemaps. "Zero external origin with two declared exceptions", never "zero
external origin" flat. A fourth origin is a new decision record, not a commit,
and this file is what D-002's `enforced-by` points at (the other half is the
production CSP).

It works the way `tests/test_frame_ancestors.py` does: compare the two things
that drift using the rule a *browser* applies, rather than matching strings.
There the rule was wildcard coverage, which is how it caught an apex domain.
Here the rule is **what the browser does with a reference**, and it is applied
in two passes that cover each other:

1. `test_every_fetching_position_...` reads only *fetching positions* — a
   `src=`, a `<link href=>`, a CSS `url()`, a `.src =` in script, a Panel
   `__javascript__`/`__css__` list, an ipyleaflet layer `url=`. Those are the
   references a browser actually resolves, so a cdnjs `<script>` added to a
   shipped asset fails here however it is spelled.
2. `test_every_absolute_url_...` sweeps *every* absolute `http(s)://` string in
   the same files and demands that each one either be a declared origin or be
   explained by one of the named rules in `_RULES`. A URL no rule explains is a
   failure with "no rule explains this", so new third-party text cannot land
   unnoticed even in a position pass 1 does not know about.

Scope: the files that reach a browser — `metviz/assets/`,
`ncapp/app/templates/`, the Python under `metviz/` and `ncapp/` that emits
URLs, and `ncapp/app/brands/*.json`. Not `tests/` (fixtures ship to nobody, and
`test_urls.py` deliberately holds hostile URLs), not `doc/`, `notebooks/` or
`docker/`.

Offline: nothing here opens a socket.
"""

from __future__ import annotations

import ast
import bisect
import json
import pathlib
import re
import tokenize

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent

# D-002, verbatim. The value is why the origin is allowed, and it is printed in
# the failure message so the next person reads the reason, not just the host.
DECLARED_ORIGINS = {
    "metviz.met.no": "'self' — the app, Panel's mirrored dist, /panel/assets, the vendored RequireJS",
    "tile.openstreetmap.org": "declared exception: the Mercator station basemap",
    "wms.gebco.net": "declared exception: the polar-stereographic bathymetry basemap",
}

# The hosts the two declared exceptions resolve to. OpenStreetMap is reached
# through an xyzservices provider name rather than a URL we write, so the host
# is recorded here and checked against xyzservices itself where it is installed
# (test_basemap_hosts_match_xyzservices).
BASEMAP_HOSTS = {"OpenStreetMap.Mapnik": "tile.openstreetmap.org"}

URL = re.compile(r"""https?://[^\s"'`)>\\]+""")


# ---------------------------------------------------------------- the file set

def _files(root: pathlib.Path, *suffixes: str) -> list[pathlib.Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in suffixes)


def markup_files() -> list[pathlib.Path]:
    """Assets and templates a browser parses, and follows the references of."""
    return _files(REPO / "metviz" / "assets", ".html", ".js", ".css") + _files(
        REPO / "ncapp" / "app" / "templates", ".html"
    )


def python_files() -> list[pathlib.Path]:
    """Every shipped module: any of them can put a URL on a page."""
    return _files(REPO / "metviz", ".py") + _files(REPO / "ncapp", ".py")


def brand_files() -> list[pathlib.Path]:
    return _files(REPO / "ncapp" / "app" / "brands", ".json")


def _is_vendored(path: pathlib.Path) -> bool:
    """A third-party bundle we only host: `*.min.js`, `*.min.css`, or under `vendor/`.

    Their *fetching positions* are checked like everyone's (pass 1) — a cdnjs
    `@import` added to `bootstrap.min.css` still fails. What is exempt is pass
     2's sweep of their prose: upstream's banner comments, error-documentation
    links and SVG namespaces are not text we maintain or can rewrite.
    """
    return path.name.endswith((".min.js", ".min.css")) or "vendor" in path.parts


def host_of(url: str) -> str:
    rest = url.split("//", 1)[1] if "//" in url else url
    return rest.split("/", 1)[0].split("@")[-1].split(":")[0].lower()


# -------------------------------------------------------- positions and spans

def _offset_index(text: str) -> list[int]:
    """Start offset of every line, for turning a (row, col) into an offset."""
    starts, pos = [0], 0
    for line in text.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def _offset(starts: list[int], row: int, col: int) -> int:
    return starts[row - 1] + col


def _line_of(starts: list[int], offset: int) -> int:
    return bisect.bisect_right(starts, offset)


def _doc_spans(path: pathlib.Path, text: str) -> list[tuple[int, int]]:
    """Offset spans of comments and docstrings — text a browser never sees."""
    spans: list[tuple[int, int]] = []
    starts = _offset_index(text)
    if path.suffix == ".py":
        try:
            for token in tokenize.generate_tokens(iter(text.splitlines(keepends=True)).__next__):
                if token.type == tokenize.COMMENT:
                    spans.append((_offset(starts, *token.start), _offset(starts, *token.end)))
        except (tokenize.TokenError, IndentationError):  # pragma: no cover - syntax is CI's job
            pass
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                doc = body[0].value
                spans.append((
                    _offset(starts, doc.lineno, doc.col_offset),
                    _offset(starts, doc.end_lineno, doc.end_col_offset),
                ))
        return spans
    for pattern in (r"<!--.*?-->", r"\{#.*?#\}", r"/\*.*?\*/"):
        spans += [(m.start(), m.end()) for m in re.finditer(pattern, text, re.S)]
    if path.suffix == ".js":
        spans += [(m.start(), m.end()) for m in re.finditer(r"^\s*//.*$", text, re.M)]
    return spans


def _in(spans: list[tuple[int, int]], offset: int) -> bool:
    return any(start <= offset < end for start, end in spans)


# ------------------------------------------------- pass 1: fetching positions

# Positions a browser resolves and fetches. Over-inclusive on purpose: a
# false positive here is a pinned reference, which is what D-002 asks for.
MARKUP_FETCH = (
    re.compile(r"""<(?:script|img|iframe|frame|embed|audio|video|source|track|input)\b[^>]*?\bsrc\s*=\s*["']?([^"'\s>]+)""", re.I | re.S),
    re.compile(r"""<link\b[^>]*?\bhref\s*=\s*["']?([^"'\s>]+)""", re.I | re.S),
    re.compile(r"""<object\b[^>]*?\bdata\s*=\s*["']?([^"'\s>]+)""", re.I | re.S),
    re.compile(r"""<form\b[^>]*?\baction\s*=\s*["']?([^"'\s>]+)""", re.I | re.S),
    re.compile(r"""\b(?:srcset|poster|background)\s*=\s*["']([^"']+)["']""", re.I),
)
CSS_FETCH = (
    re.compile(r"""url\(\s*["']?([^"')]+)""", re.I),
    re.compile(r"""@import\s+(?:url\(\s*)?["']([^"']+)["']""", re.I),
)
JS_FETCH = (
    re.compile(r"""\.(?:src|href)\s*=\s*["'`]([^"'`]+)"""),
    re.compile(r"""\b(?:fetch|importScripts|import)\(\s*["'`]([^"'`]+)"""),
    re.compile(r"""\bnew\s+(?:Worker|SharedWorker|EventSource|WebSocket)\(\s*["'`]([^"'`]+)"""),
    re.compile(r"""\.open\(\s*["'][A-Za-z]+["']\s*,\s*["'`]([^"'`]+)"""),
)

# Names whose list elements Panel/Bokeh turn into <script src> / <link href>.
SUBRESOURCE_LISTS = {"__javascript__", "__css__", "__javascript_raw__", "__css_raw__", "js_files", "css_files"}


def _markup_fetches(path: pathlib.Path, text: str):
    patterns = MARKUP_FETCH + CSS_FETCH + JS_FETCH if path.suffix == ".html" else (
        CSS_FETCH if path.suffix == ".css" else JS_FETCH
    )
    starts = _offset_index(text)
    for pattern in patterns:
        for match in pattern.finditer(text):
            ref = match.group(1).strip()
            if ref.lower().startswith(("http://", "https://")):
                yield ref, _line_of(starts, match.start(1))


def _python_fetches(path: pathlib.Path, text: str):
    """Subresource lists and ipyleaflet layer URLs, read from the syntax tree."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign):
            names = (
                [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)]
                + [t.attr for t in getattr(node, "targets", []) if isinstance(t, ast.Attribute)]
                + ([node.target.id] if isinstance(getattr(node, "target", None), ast.Name) else [])
            )
            if set(names) & SUBRESOURCE_LISTS and isinstance(node.value, ast.List | ast.Tuple):
                for element in node.value.elts:
                    if isinstance(element, ast.Constant) and isinstance(element.value, str):
                        yield element.value, element.lineno
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if not (name.endswith("Layer") or name in {"ImageOverlay", "basemap_to_tiles"}):
                continue
            for keyword in node.keywords:
                if keyword.arg == "url" and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                    yield keyword.value.value, keyword.value.lineno


def fetching_positions() -> list[tuple[pathlib.Path, str, int]]:
    found: list[tuple[pathlib.Path, str, int]] = []
    for path in markup_files():
        for ref, line in _markup_fetches(path, path.read_text()):
            found.append((path, ref, line))
    for path in python_files():
        for ref, line in _python_fetches(path, path.read_text()):
            if ref.lower().startswith(("http://", "https://")):
                found.append((path, ref, line))
    return found


# --------------------------------------------- pass 2: one rule per exception

def _rule_documentation(ctx) -> bool:
    """A comment or a docstring. Prose: the browser is never handed it.

    Covers the GPL and Apache licence headers, the vendored-library notes, the
    `thredds.*`/`opendap*` examples written into docstrings, and the prose that
    explains what we moved off cdnjs.
    """
    return _in(ctx["doc_spans"], ctx["offset"])


def _rule_xml_namespace(ctx) -> bool:
    """An XML/SVG namespace or schema identifier. Never dereferenced.

    `xmlns="http://www.w3.org/2000/svg"` and `ISO_OUTPUT_SCHEMA` are names for
    a vocabulary; a browser or an XML parser matches them as strings.
    """
    before = ctx["text"][max(0, ctx["offset"] - 120):ctx["offset"]]
    return bool(re.search(r"""xmlns(:[A-Za-z0-9_-]+)?\s*=\s*["']?$""", before)) or bool(
        # The name the URL is bound to says it is a vocabulary, e.g.
        # `ISO_OUTPUT_SCHEMA =` or `xmlns:xsi=`.
        re.search(r"(?i)[\w.:-]*(schema|namespace|xmlns)[\w.:-]*\s*[:=]", ctx["line_text"])
    )


def _rule_anchor_href(ctx) -> bool:
    """An `<a href>`: navigation if the visitor clicks, not a subresource fetch.

    D-002 governs what a page *fetches* — "any new stylesheet, script, font,
    tile source, WMS layer or image host". A link the visitor may follow is
    neither, which is why the footer may point at met.no and at GitHub.
    """
    before = ctx["text"][max(0, ctx["offset"] - 200):ctx["offset"]]
    return bool(re.search(r"""<a\b[^>]*\bhref\s*=\s*["']?[^"'>]*$""", before, re.I | re.S))


def _rule_dataset_endpoint(ctx) -> bool:
    """An OPeNDAP / THREDDS / CSW service URL: fetched by the server, not the browser.

    D-002's *Binds* paragraph puts these out of scope explicitly — they are
    user-supplied data sources governed by `common/urls.py:validate_dataset_url`,
    a different control with a different reason. The shipped examples and
    defaults are the same kind of thing.
    """
    url, line = ctx["url"], ctx["line_text"]
    path = url.split("//", 1)[-1]
    return (
        any(part in path for part in ("/dodsC/", "/thredds/", "/opendap", "/fileServer/"))
        or path.endswith((".nc", ".ncml"))
        or "csw" in line.lower()
        or "csw" in host_of(url)
    )


def _rule_link_only_global(ctx) -> bool:
    """A `branding.template_globals()` URL the templates only ever put in an `<a href>`.

    Verified, not assumed: `_link_only_globals()` reads the globals, finds each
    placeholder in the templates and requires every occurrence to sit in an
    anchor. Rewrite `<a href="{{ brand_license_url }}">` as a `<link>` and the
    exemption disappears, so this test starts failing.
    """
    return ctx["url"] in set(_link_only_globals().values())


def _rule_embedding_origin(ctx) -> bool:
    """A brand file's `origins`: who may *embed* us, which is not a fetch.

    Enforced by `frame-ancestors` and pinned by `tests/test_frame_ancestors.py`.
    """
    return ctx["path"] in brand_files() and ctx["url"] in _brand_values(ctx["path"], "origins")


def _rule_brand_org_link(ctx) -> bool:
    """A brand file's `org_url`: the embedding organisation's own page, for a link."""
    return ctx["path"] in brand_files() and ctx["url"] in _brand_values(ctx["path"], "org_url")


# Order matters only for the name in the failure message.
_RULES = {
    "documentation": _rule_documentation,
    "xml-namespace": _rule_xml_namespace,
    "anchor-href": _rule_anchor_href,
    "dataset-endpoint": _rule_dataset_endpoint,
    "link-only-global": _rule_link_only_global,
    "embedding-origin": _rule_embedding_origin,
    "brand-org-link": _rule_brand_org_link,
}


def _brand_values(path: pathlib.Path, key: str) -> set[str]:
    raw = json.loads(path.read_text())
    value = raw.get(key)
    if isinstance(value, str):
        return {value}
    return set(value or ())


def _link_only_globals() -> dict[str, str]:
    """`{placeholder: url}` for template globals used only inside `<a href>`."""
    import branding

    urls = {
        name: value
        for name, value in branding.template_globals().items()
        if isinstance(value, str) and value.lower().startswith(("http://", "https://"))
    }
    templates = {path: path.read_text() for path in _files(REPO / "ncapp" / "app" / "templates", ".html")}
    verified = {}
    for name, url in urls.items():
        placeholder = re.compile(r"\{\{\s*" + re.escape(name) + r"\s*(\|[^}]*)?\}\}")
        anchor = re.compile(r"""<a\b[^>]*\bhref\s*=\s*["']\{\{\s*""" + re.escape(name) + r"""\s*(\|[^}]*)?\}\}""", re.I | re.S)
        total = sum(len(placeholder.findall(text)) for text in templates.values())
        anchored = sum(len(anchor.findall(text)) for text in templates.values())
        if total and total == anchored:
            verified[name] = url
    return verified


def absolute_urls() -> list[dict]:
    """Every absolute URL in the shipped, authored files, with its context."""
    found = []
    for path in markup_files() + python_files() + brand_files():
        if _is_vendored(path):
            continue
        text = path.read_text()
        starts = _offset_index(text)
        spans = _doc_spans(path, text)
        for match in URL.finditer(text):
            url = match.group(0).rstrip(".,;:\"')")
            line = _line_of(starts, match.start())
            found.append({
                "path": path,
                "url": url,
                "host": host_of(url),
                "offset": match.start(),
                "line": line,
                "line_text": text.splitlines()[line - 1],
                "text": text,
                "doc_spans": spans,
            })
    return found


def _rule_for(ctx) -> str | None:
    for name, rule in _RULES.items():
        if rule(ctx):
            return name
    return None


def _where(ctx_or_tuple) -> str:
    if isinstance(ctx_or_tuple, dict):
        path, line = ctx_or_tuple["path"], ctx_or_tuple["line"]
    else:
        path, line = ctx_or_tuple[0], ctx_or_tuple[2]
    return f"{path.relative_to(REPO)}:{line}"


# ------------------------------------------------------------------ the tests

def test_the_file_set_is_not_empty():
    """A rename that empties the scan would make every test below vacuous."""
    assert len(markup_files()) >= 5, markup_files()
    assert len(python_files()) >= 20, len(python_files())
    assert brand_files(), "no brand files found"
    assert absolute_urls(), "no URLs found at all — the scan is broken, not the code"


@pytest.mark.parametrize(
    "path,ref,line",
    [pytest.param(*f, id=f"{f[0].relative_to(REPO)}:{f[2]}") for f in fetching_positions()],
)
def test_every_fetching_position_names_a_declared_origin(path, ref, line):
    """Pass 1. What the browser resolves must be an origin D-002 allows."""
    host = host_of(ref)
    assert host in DECLARED_ORIGINS, (
        f"{path.relative_to(REPO)}:{line} makes the browser fetch from {host!r}, "
        f"which D-002 does not declare: {ref}\n"
        f"Declared: {', '.join(sorted(DECLARED_ORIGINS))}. A fourth origin needs a new "
        f"decision record (PLANNING/decisions/), not a commit."
    )


@pytest.mark.parametrize("ctx", absolute_urls(), ids=_where)
def test_every_absolute_url_is_declared_or_explained_by_a_rule(ctx):
    """Pass 2. Every other absolute URL needs a named reason to be there."""
    if ctx["host"] in DECLARED_ORIGINS:
        return
    rule = _rule_for(ctx)
    assert rule is not None, (
        f"{_where(ctx)} references {ctx['host']!r} and no rule explains it: {ctx['url']}\n"
        f"If a browser fetches it, D-002 needs a new record (it declares only "
        f"{', '.join(sorted(DECLARED_ORIGINS))}). If a browser does not, add the rule that "
        f"says why to _RULES in this file — one of: {', '.join(_RULES)}."
    )


def test_the_third_party_hosts_are_exactly_the_two_declared_exceptions():
    """The set itself, not just each member: a third one and a lost one both fail."""
    hosts = {host_of(ref) for _, ref, _ in fetching_positions()}
    hosts |= {BASEMAP_HOSTS[name] for name in basemaps_used() if name in BASEMAP_HOSTS}
    third_party = hosts - {"metviz.met.no"}
    assert third_party == {"tile.openstreetmap.org", "wms.gebco.net"}, (
        f"the browser's third-party hosts are now {sorted(third_party)}; D-002 declares "
        "exactly tile.openstreetmap.org and wms.gebco.net. Adding one or dropping one is a "
        "new decision record, not a commit."
    )


def basemaps_used() -> set[str]:
    """`basemaps.<Provider>.<Name>` referenced in shipped code, outside prose."""
    names: set[str] = set()
    for path in python_files():
        text = path.read_text()
        spans = _doc_spans(path, text)
        for match in re.finditer(r"\bbasemaps\.([A-Za-z_][\w.]*)", text):
            if not _in(spans, match.start()):
                names.add(match.group(1))
    return names


def test_every_basemap_used_has_a_recorded_tile_host():
    """An unknown basemap is an unknown tile host, so it is an undeclared origin."""
    unknown = basemaps_used() - set(BASEMAP_HOSTS)
    assert not unknown, (
        f"basemap(s) {sorted(unknown)} are used but their tile host is not recorded in "
        "BASEMAP_HOSTS. Record it — and if it is not one of D-002's three origins, it needs "
        "a new decision record first."
    )


def test_basemap_hosts_match_xyzservices():
    """Keep BASEMAP_HOSTS honest against the provider registry that resolves it."""
    xyzservices = pytest.importorskip("xyzservices", reason="xyzservices is not installed")
    for name, host in BASEMAP_HOSTS.items():
        provider = xyzservices.providers
        for part in name.split("."):
            provider = provider[part]
        assert host_of(provider.build_url(x=1, y=1, z=1)) == host, name


def test_the_gebco_wms_layer_is_the_only_hardcoded_layer_url():
    """The polar basemap: one layer URL in the tree, and it is GEBCO's."""
    layers = [
        (path, ref, line)
        for path in python_files()
        for ref, line in _python_fetches(path, path.read_text())
    ]
    assert [(_where(entry), host_of(entry[1])) for entry in layers] == [
        ("metviz/common/polarmap.py:60", "wms.gebco.net")
    ], layers


def test_the_link_only_globals_are_the_ones_we_expect():
    """The anchor exemption covers these three and nothing wider."""
    assert set(_link_only_globals()) == {"brand_provider_url", "brand_source_url", "brand_license_url"}


def test_brand_org_urls_are_never_fetched_by_a_template():
    """`org_url` is link metadata; a template must not turn it into a subresource."""
    for path in _files(REPO / "ncapp" / "app" / "templates", ".html"):
        text = path.read_text()
        for ref, line in _markup_fetches(path, text):
            assert "org_url" not in ref, f"{path.relative_to(REPO)}:{line} fetches a brand org_url: {ref}"
        assert not re.search(r"""<link\b[^>]*org_url""", text, re.I | re.S), path
