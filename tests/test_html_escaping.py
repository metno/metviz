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

"""Values interpolated into markup are escaped, and stay escaped.

Two separate controls, because neither covers the other:

* the unit tests below pin what ``common/html.py`` does -- that ``esc``
  escapes quotes as well as angle brackets, that ``safe_url`` drops a
  ``javascript:`` URL rather than merely escaping it, and that a nested
  dict is not escaped twice;
* :func:`test_no_app_module_interpolates_raw_into_markup` walks the AST of
  every module under ``metviz/`` and fails on an f-string that contains
  markup and interpolates anything other than an escaped value. That is the
  one that catches the NEXT popup, which is how all of these got here.

The AST check reads markup f-strings only. A value going into a Markdown
pane, a Jinja template or a Bokeh property by some other route is not in
its scope -- ``metviz/assets/error.html`` is the template case, and Jinja
autoescapes it (asserted below so a future ``| safe`` has to argue).
"""

from __future__ import annotations

import ast
import pathlib

import pytest
from common.html import dict_to_html, dict_to_html_ul, esc, safe_url

REPO = pathlib.Path(__file__).resolve().parent.parent

#: Names that may appear as the whole of an interpolation inside markup. The
#: first two escape; the dict renderers return markup this module escaped as
#: it built it.
ESCAPING_CALLS = frozenset({"esc", "safe_url", "dict_to_html", "dict_to_html_ul"})

#: ``common/html.py`` is where the escaping is implemented, so it is the one
#: module whose markup f-strings interpolate unescaped pieces (an indent, an
#: already-escaped sub-render). Its behaviour is pinned by the unit tests
#: instead -- that is the trade, and it is why those tests are not optional.
SCAN_EXEMPT = {"metviz/common/html.py"}


# --------------------------------------------------------------------------
# esc


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("<img src=x onerror=alert(1)>", "&lt;img src=x onerror=alert(1)&gt;"),
        # quote=True: callers should not have to know whether they are writing
        # text or an attribute value, and several of them write attributes.
        ('a" onmouseover="alert(1)', "a&quot; onmouseover=&quot;alert(1)"),
        ("a' onmouseover='alert(1)", "a&#x27; onmouseover=&#x27;alert(1)"),
        ("plain & simple", "plain &amp; simple"),
        # An ordinary dataset value is untouched, so escaping is invisible in
        # the normal case -- a popup still reads as it did.
        ("Trajectory 3 (drifter 4201)", "Trajectory 3 (drifter 4201)"),
    ],
)
def test_esc_escapes_text_and_attribute_syntax(raw, expected):
    assert esc(raw) == expected


def test_esc_renders_none_as_empty_and_coerces_non_strings():
    """``None`` becomes "" rather than the text "None": the call sites
    replaced an ``or ''`` guard with this. Numbers and numpy scalars arrive
    here too (a time stamp, a latitude), so it coerces rather than assuming
    ``str``."""
    assert esc(None) == ""
    assert esc(3.5) == "3.5"
    assert esc(0) == "0"


# --------------------------------------------------------------------------
# safe_url


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "  javascript:alert(1)",  # leading space: the browser strips it, so do we
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "/results/abc",  # relative: every link we build is absolute
        "",
        None,
    ],
)
def test_safe_url_drops_anything_not_http(url):
    """Escaping is necessary but NOT sufficient for an href: ``esc`` stops a
    ``javascript:`` URL breaking out of the attribute and the browser then
    runs it on click regardless. So the scheme is checked, not just quoted."""
    assert safe_url(url) == ""


def test_safe_url_keeps_http_urls_and_escapes_them():
    assert safe_url("https://thredds.met.no/x?a=1&b=2") == "https://thredds.met.no/x?a=1&amp;b=2"
    assert safe_url("http://example.org/d") == "http://example.org/d"
    # Still escaped, so a quote in a query string cannot end the attribute.
    assert '"' not in safe_url('https://example.org/?q="onload="alert(1)')


# --------------------------------------------------------------------------
# the dict renderers (dataset attrs -- the widest surface: every attribute
# of an attacker-chosen file is rendered by these)


def test_dict_renderers_escape_keys_and_values():
    for render in (dict_to_html, dict_to_html_ul):
        out = render({"<b>key</b>": "<img src=x onerror=alert(1)>"})
        assert "<img" not in out
        assert "&lt;img src=x onerror=alert(1)&gt;" in out
        assert "<b>key</b>: " not in out, "the KEY is attacker-controlled too"
        assert "&lt;b&gt;key&lt;/b&gt;" in out


def test_dict_renderers_do_not_double_escape_nested_markup():
    """The recursive branch returns markup this module just escaped; escaping
    it again would show the reader ``&lt;li&gt;`` instead of a nested list."""
    out = dict_to_html_ul({"outer": {"inner": "<i>v</i>"}})
    assert "<ul><li><b>outer</b>: <ul><li><b>inner</b>: &lt;i&gt;v&lt;/i&gt;</li></ul>" in out
    assert "&lt;li&gt;" not in out
    assert "&lt;ul&gt;" not in out


def test_dict_renderers_escape_inside_lists():
    assert "<x>" not in dict_to_html({"k": ["<x>"]})


# --------------------------------------------------------------------------
# the guard that catches the next one


def _markup_fstrings(tree):
    """Every f-string in *tree* whose literal text contains markup."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr):
            continue
        literal = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
        if "<" in literal and any(isinstance(v, ast.FormattedValue) for v in node.values):
            yield node


def _is_escaped(fmt: ast.FormattedValue) -> bool:
    """True if this interpolation cannot carry markup.

    Either it is a call to one of the escaping helpers, or it has a numeric
    format spec -- ``{x:.2f}`` raises ``TypeError`` on a string, so the value
    provably rendered as a number. A bare ``{x}`` is neither.
    """
    if isinstance(fmt.value, ast.Call):
        func = fmt.value.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name in ESCAPING_CALLS:
            return True
    spec = fmt.format_spec
    if isinstance(spec, ast.JoinedStr):
        text = "".join(v.value for v in spec.values if isinstance(v, ast.Constant))
        if text and text[-1] in "bcdeEfFgGnoxX%":
            return True
    return False


def test_no_app_module_interpolates_raw_into_markup():
    """An f-string that builds markup may only interpolate escaped values.

    This is the control that matters, because every finding behind this file
    was someone adding a popup the way the popup above it was written. The
    values are dataset attributes, CSW record fields and the ``?url=``
    parameter itself -- none of them ours -- and ``script-src`` carries
    ``'unsafe-inline'`` (Bokeh needs it), which permits inline event
    handlers, so an unescaped ``onerror=`` here runs in the visitor's
    browser.

    If a new site is genuinely safe, the fix is to make that visible in the
    code -- call ``esc``, or format the value as a number -- not to add it to
    an allowlist here.
    """
    offenders = []
    for path in sorted((REPO / "metviz").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if rel in SCAN_EXEMPT:
            continue
        for node in _markup_fstrings(ast.parse(path.read_text())):
            for value in node.values:
                if isinstance(value, ast.FormattedValue) and not _is_escaped(value):
                    offenders.append(f"{rel}:{value.lineno}")
    assert not offenders, (
        "raw interpolation into markup at: "
        + ", ".join(offenders)
        + " -- wrap the value in common.html.esc (or safe_url for an href)"
    )


def test_the_guard_can_actually_fail():
    """A scanner that never fires is a scanner nobody notices has broken, and
    this one passes over a tree it must keep passing over. So check it on the
    shapes it is meant to judge."""
    unsafe = ast.parse('x = f"<b>{value}</b>"')
    assert [n for n in _markup_fstrings(unsafe)], "did not even see the f-string"
    assert not all(
        _is_escaped(v)
        for n in _markup_fstrings(unsafe)
        for v in n.values
        if isinstance(v, ast.FormattedValue)
    )

    for safe_src in (
        'x = f"<b>{esc(value)}</b>"',
        'x = f"<a href=\\"{safe_url(u)}\\">x</a>"',
        'x = f"<b>{total / 1000:.2f} km</b>"',
        'x = f"<ul>{dict_to_html_ul(attrs)}</ul>"',
    ):
        tree = ast.parse(safe_src)
        assert all(
            _is_escaped(v)
            for n in _markup_fstrings(tree)
            for v in n.values
            if isinstance(v, ast.FormattedValue)
        ), safe_src

    # Not markup at all, so out of scope either way.
    assert not list(_markup_fstrings(ast.parse('x = f"plain {value}"')))


# --------------------------------------------------------------------------
# the one sink that was already right


def test_the_error_template_is_autoescaped():
    """``metviz/assets/error.html`` renders a traceback that can contain the
    ``?url=`` parameter. Jinja autoescapes it, which is why it needed no
    change -- asserted so that a future ``| safe`` has to argue with a test.
    """
    from fastapi.templating import Jinja2Templates

    env = Jinja2Templates(directory=str(REPO / "metviz" / "assets"))
    out = env.get_template("error.html").render(
        {"error_traceback": "<img src=x onerror=alert(1)>"}
    )
    assert "<img src=x" not in out
    assert "&lt;img src=x onerror=alert(1)&gt;" in out
