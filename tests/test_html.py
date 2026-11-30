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

from common.html import dict_to_html, dict_to_html_ul


def test_dict_to_html_simple():
    out = dict_to_html({"title": "X"})
    assert "<b>title</b>: X" in out


def test_dict_to_html_nested():
    out = dict_to_html({"a": {"b": 2}})
    assert "<b>a</b>" in out and "<b>b</b>: 2" in out


def test_dict_to_html_list_value():
    assert "[1, 2]" in dict_to_html({"vals": [1, 2]})


def test_dict_to_html_ul_structure():
    out = dict_to_html_ul({"a": 1})
    assert out.startswith("<ul>") and out.endswith("</ul>")
    assert "<li><b>a</b>: 1</li>" in out
