"""Tests for location.py and insert_location.py — all external dependencies mocked."""

import subprocess
from unittest.mock import MagicMock, patch

import pytest

import insert_location
import location


class TestFormatCoordinate:
    def test_positive_latitude(self):
        assert location.format_coordinate(37.78, "°N", "°S") == "37.78°N"

    def test_negative_latitude(self):
        assert location.format_coordinate(-33.87, "°N", "°S") == "33.87°S"

    def test_positive_longitude(self):
        assert location.format_coordinate(151.21, "°E", "°W") == "151.21°E"

    def test_negative_longitude(self):
        assert location.format_coordinate(-122.42, "°E", "°W") == "122.42°W"

    def test_zero_value(self):
        assert location.format_coordinate(0.0, "°N", "°S") == "0.00°N"

    def test_rounding(self):
        assert location.format_coordinate(37.7749, "°N", "°S") == "37.77°N"
        assert location.format_coordinate(37.776, "°N", "°S") == "37.78°N"


class TestFormatLocationLine:
    def test_one_line(self):
        line = location.format_location_line(37.78, -122.42, 10.5, "San Francisco, United States")
        assert line == "37.78°N, 122.42°W, 10.50m | San Francisco, United States"

    def test_none_altitude(self):
        line = location.format_location_line(67.30, 14.44, None, "Bodø, Norway")
        assert line == "67.30°N, 14.44°E, N/A | Bodø, Norway"


IDENTITY = {"name": "Corbin Heist", "phone": "+1 (555) 555 5555", "email": "c@example.com"}


class TestLoadIdentity:
    def test_missing_file_returns_none(self, tmp_path):
        assert insert_location.load_identity(str(tmp_path / "identity.toml")) is None

    def test_parses_toml(self, tmp_path):
        path = tmp_path / "identity.toml"
        path.write_text(
            'name = "Corbin Heist"\nphone = "+1 (555) 555 5555"\nemail = "c@example.com"\n'
        )
        assert insert_location.load_identity(str(path)) == IDENTITY

    def test_missing_key_raises(self, tmp_path):
        path = tmp_path / "identity.toml"
        path.write_text('name = "Corbin Heist"\n')
        with pytest.raises(RuntimeError, match="phone, email"):
            insert_location.load_identity(str(path))


class TestFormatSignatureLines:
    def test_full_block(self):
        lines = insert_location.format_signature_lines(67.30, 14.44, 0.0, "Bodø, Norway", IDENTITY)
        assert lines == [
            "---",
            "Corbin Heist",
            "67.30°N, 14.44°E, 0.00m | Bodø, Norway",
            "+1 (555) 555 5555 | c@example.com",
        ]

    def test_no_identity_falls_back_to_location_line(self):
        lines = insert_location.format_signature_lines(67.30, 14.44, 0.0, "Bodø, Norway", None)
        assert lines == ["67.30°N, 14.44°E, 0.00m | Bodø, Norway"]


class TestReverseGeocode:
    def _mock_result(self, address):
        result = MagicMock()
        result.raw = {"address": address}
        return result

    @patch("location.Nominatim", create=True)
    def test_city_and_country(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result(
            {"city": "San Francisco", "country": "United States"}
        )
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(37.78, -122.42)

        assert result == "San Francisco, United States"

    @patch("location.Nominatim", create=True)
    def test_town_fallback(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result(
            {"town": "Smallville", "country": "United States"}
        )
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(39.0, -95.0)

        assert result == "Smallville, United States"

    @patch("location.Nominatim", create=True)
    def test_country_only(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = self._mock_result({"country": "Antarctica"})
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(-80.0, 0.0)

        assert result == "Antarctica"

    @patch("location.Nominatim", create=True)
    def test_none_response(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.return_value = None
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(0.0, 0.0)

        assert result == "Geocoding unavailable"

    @patch("location.Nominatim", create=True)
    def test_network_error(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.side_effect = Exception("Network error")
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(37.78, -122.42)

        assert result == "Geocoding unavailable"


class TestGetLocation:
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_successful_parse(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="37.78,-122.42,10.5\n", stderr="")
        lat, lon, alt = location.get_location()
        assert lat == pytest.approx(37.78)
        assert lon == pytest.approx(-122.42)
        assert alt == pytest.approx(10.5)

    @patch("location.os.path.exists", return_value=False)
    def test_helper_not_found(self, mock_exists):
        with pytest.raises(RuntimeError, match="Location helper not found"):
            location.get_location()

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_nonzero_exit(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Location Services denied"
        )
        with pytest.raises(RuntimeError, match="Location Services denied"):
            location.get_location()

    @patch(
        "location.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="", timeout=20),
    )
    @patch("location.os.path.exists", return_value=True)
    def test_timeout(self, mock_exists, mock_run):
        with pytest.raises(subprocess.TimeoutExpired):
            location.get_location()

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_bad_output(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="garbage", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            location.get_location()


class TestMain:
    @patch("insert_location.load_identity", return_value=IDENTITY)
    @patch("insert_location.reverse_geocode", return_value="San Francisco, United States")
    @patch("insert_location.get_location", return_value=(37.78, -122.42, 10.5))
    def test_full_output(self, mock_loc, mock_geo, mock_id, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert captured.out == (
            "---\n"
            "Corbin Heist\n"
            "37.78°N, 122.42°W, 10.50m | San Francisco, United States\n"
            "+1 (555) 555 5555 | c@example.com\n"
        )

    @patch("insert_location.load_identity", return_value=None)
    @patch("insert_location.reverse_geocode", return_value="Null Island")
    @patch("insert_location.get_location", return_value=(0.0, 0.0, 0.0))
    def test_zero_coords(self, mock_loc, mock_geo, mock_id, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert "0.00°N, 0.00°E, 0.00m | Null Island" in captured.out

    @patch("insert_location.load_identity", return_value=None)
    @patch("insert_location.get_location", side_effect=RuntimeError("No GPS"))
    def test_location_error_exits(self, mock_loc, mock_id):
        with pytest.raises(SystemExit) as exc_info:
            insert_location.main()
        assert exc_info.value.code == 1
