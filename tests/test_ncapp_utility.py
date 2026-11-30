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

import pytest
from pydantic import ValidationError
from utility import FeatureType, FeatureTypeEnum, guess_feature_type_from_data


def test_feature_type_accepts_valid():
    assert FeatureType(value="timeSeries").value == FeatureTypeEnum.TIMESERIES


def test_feature_type_rejects_invalid():
    with pytest.raises(ValidationError):
        FeatureType(value="not-a-feature-type")


def test_guess_feature_type_bad_url_raises():
    with pytest.raises(ValueError):
        guess_feature_type_from_data("/definitely/not/a/dataset.nc")
