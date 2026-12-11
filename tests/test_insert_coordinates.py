"""Tests for insert_coordinates.py — the location source is mocked."""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

import insert_coordinates
import location


class TestFormatAtlasCoordinates:
    def test_north_east(self):
        assert insert_coordinates.format_atlas_coordinates(48.85837, 2.29448) == (
            "[48.85837, 2.29448]"
        )

    def test_negative_values(self):
        assert insert_coordinates.format_atlas_coordinates(-33.868820, -151.209296) == (
            "[-33.86882, -151.20930]"
        )

    def test_rounds_to_five_decimals(self):
        assert insert_coordinates.format_atlas_coordinates(47.620422001, -122.349358228) == (
            "[47.62042, -122.34936]"
        )

    def test_negative_zero_is_printed_as_zero(self):
        assert insert_coordinates.format_atlas_coordinates(-0.000001, -0.000004) == (
            "[0.00000, 0.00000]"
        )


class TestMain:
    @patch(
        "insert_coordinates.get_location",
        return_value=location.Position(48.85837, 2.29448, None, "mac", datetime.now(UTC), 5.0),
    )
    def test_prints_coordinates_only(self, mock_loc, capsys):
        insert_coordinates.main()
        captured = capsys.readouterr()
        assert captured.out == "[48.85837, 2.29448]\n"
        assert captured.err == ""

    @patch("insert_coordinates.get_location", side_effect=RuntimeError("No GPS"))
    def test_location_error_exits(self, mock_loc, capsys):
        with pytest.raises(SystemExit) as exc_info:
            insert_coordinates.main()
        assert exc_info.value.code == 1
        assert "No GPS" in capsys.readouterr().err
