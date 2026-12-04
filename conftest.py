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

"""Pytest configuration: make the app source trees importable.

The Panel apps are directory-served, so at runtime ``common`` lives on
``PYTHONPATH`` and ``utility`` is local to each app. We mirror that here by
adding ``metviz`` (for ``import common...`` and ``import plotting``) and
``ncapp/app`` (for ``import utility``) to ``sys.path``.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).parent
for path in (ROOT / "metviz", ROOT / "metviz" / "TSP", ROOT / "ncapp" / "app"):
    sys.path.insert(0, str(path))

# In the containers metviz/assets is bind-mounted at /assets, which is where
# branding.py reads brand logos and main.py reads the site icons. Point at the
# real directory so those reads are exercised rather than skipped -- same
# mirroring of runtime as the sys.path block above. setdefault, so a caller
# that wants a different tree still wins.
os.environ.setdefault("METVIZ_ASSETS_DIR", str(ROOT / "metviz" / "assets"))
