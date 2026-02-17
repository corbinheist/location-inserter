"""Tests for insert_location.py — all external dependencies mocked."""

import subprocess
from unittest.mock import MagicMock, patch

import pytest

import insert_location


class TestFormatCoordinate:
    def test_positive_latitude(self):
        assert insert_location.format_coordinate(37.78, "°N", "°S") == "37.78°N"

    def test_negative_latitude(self):
        assert insert_location.format_coordinate(-33.87, "°N", "°S") == "33.87°S"

    def test_positive_longitude(self):
        assert insert_location.format_coordinate(151.21, "°E", "°W") == "151.21°E"

    def test_negative_longitude(self):
        assert insert_location.format_coordinate(-122.42, "°E", "°W") == "122.42°W"

    def test_zero_value(self):
        assert insert_location.format_coordinate(0.0, "°N", "°S") == "0.00°N"

    def test_rounding(self):
        assert insert_location.format_coordinate(37.7749, "°N", "°S") == "37.77°N"
        assert insert_location.format_coordinate(37.776, "°N", "°S") == "37.78°N"


class TestReverseGeocode:
    def _mock_result(self, address):
        result = MagicMock()
        result.raw = {"address": address}
        return result

    @patch("insert_location.Nominatim", create=True)
    def test_city_and_country(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result(
            {"city": "San Francisco", "country": "United States"}
        )
        mock_nominatim_cls.return_value = mock_geo

        # Patch the import inside reverse_geocode
        with patch.dict("sys.modules", {}), patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = insert_location.reverse_geocode(37.78, -122.42)

        assert result == "San Francisco, United States"

    @patch("insert_location.Nominatim", create=True)
    def test_town_fallback(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result(
            {"town": "Smallville", "country": "United States"}
        )
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = insert_location.reverse_geocode(39.0, -95.0)

        assert result == "Smallville, United States"

    @patch("insert_location.Nominatim", create=True)
    def test_country_only(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result({"country": "Antarctica"})
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = insert_location.reverse_geocode(-80.0, 0.0)

        assert result == "Antarctica"

    @patch("insert_location.Nominatim", create=True)
    def test_none_response(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = None
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = insert_location.reverse_geocode(0.0, 0.0)

        assert result == "Geocoding unavailable"

    @patch("insert_location.Nominatim", create=True)
    def test_network_error(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.side_effect = Exception("Network error")
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = insert_location.reverse_geocode(37.78, -122.42)

        assert result == "Geocoding unavailable"


class TestGetLocation:
    @patch("insert_location.subprocess.run")
    @patch("insert_location.os.path.exists", return_value=True)
    def test_successful_parse(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="37.78,-122.42,10.5\n", stderr="")
        lat, lon, alt = insert_location.get_location()
        assert lat == pytest.approx(37.78)
        assert lon == pytest.approx(-122.42)
        assert alt == pytest.approx(10.5)

    @patch("insert_location.os.path.exists", return_value=False)
    def test_helper_not_found(self, mock_exists):
        with pytest.raises(RuntimeError, match="Location helper not found"):
            insert_location.get_location()

    @patch("insert_location.subprocess.run")
    @patch("insert_location.os.path.exists", return_value=True)
    def test_nonzero_exit(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Location Services denied"
        )
        with pytest.raises(RuntimeError, match="Location Services denied"):
            insert_location.get_location()

    @patch(
        "insert_location.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="", timeout=20),
    )
    @patch("insert_location.os.path.exists", return_value=True)
    def test_timeout(self, mock_exists, mock_run):
        with pytest.raises(subprocess.TimeoutExpired):
            insert_location.get_location()

    @patch("insert_location.subprocess.run")
    @patch("insert_location.os.path.exists", return_value=True)
    def test_bad_output(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="garbage", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            insert_location.get_location()


class TestMain:
    @patch("insert_location.reverse_geocode", return_value="San Francisco, United States")
    @patch("insert_location.get_location", return_value=(37.78, -122.42, 10.5))
    def test_full_output(self, mock_loc, mock_geo, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert "37.78°N, 122.42°W, 10.50m" in captured.out
        assert "Location: San Francisco, United States" in captured.out

    @patch("insert_location.reverse_geocode", return_value="Null Island")
    @patch("insert_location.get_location", return_value=(0.0, 0.0, 0.0))
    def test_zero_coords(self, mock_loc, mock_geo, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert "0.00°N, 0.00°E, 0.00m" in captured.out

    @patch("insert_location.get_location", side_effect=RuntimeError("No GPS"))
    def test_location_error_exits(self, mock_loc):
        with pytest.raises(SystemExit) as exc_info:
            insert_location.main()
        assert exc_info.value.code == 1
