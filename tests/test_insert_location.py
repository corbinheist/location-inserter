"""Tests for location.py and insert_location.py — all external dependencies mocked."""

import subprocess
import time
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from geopy.exc import GeocoderUnavailable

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
        assert line == "67.30°N, 14.44°E | Bodø, Norway"

    def test_no_place(self):
        line = location.format_location_line(67.30, 14.44, 5.0, None)
        assert line == "67.30°N, 14.44°E, 5.00m"

    def test_no_altitude_and_no_place(self):
        line = location.format_location_line(67.30, 14.44, None, None)
        assert line == "67.30°N, 14.44°E"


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

        assert result is None

    @patch("location.Nominatim", create=True)
    def test_network_error(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.side_effect = GeocoderUnavailable("Network error")
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            result = location.reverse_geocode(37.78, -122.42)

        assert result is None

    @patch("location.Nominatim", create=True)
    def test_socket_error(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.side_effect = OSError("Connection reset")
        mock_nominatim_cls.return_value = mock_geo

        with patch("geopy.geocoders.Nominatim", mock_nominatim_cls):
            assert location.reverse_geocode(37.78, -122.42) is None

    @patch("location.Nominatim", create=True)
    def test_other_error_is_raised(self, mock_nominatim_cls):
        mock_geo = MagicMock()
        mock_geo.reverse.side_effect = ValueError("a bug, not a network failure")
        mock_nominatim_cls.return_value = mock_geo

        with (
            patch("geopy.geocoders.Nominatim", mock_nominatim_cls),
            pytest.raises(ValueError),
        ):
            location.reverse_geocode(37.78, -122.42)


NO_PHONE_LOG = patch("location.read_phone_log", side_effect=FileNotFoundError("no phone log"))


def helper_line(lat=37.78, lon=-122.42, alt="10.5", age_s=5, accuracy="35.0"):
    """Return one line of helper output for a fix that is age_s seconds old."""
    return f"{lat},{lon},{alt},{time.time() - age_s},{accuracy}\n"


class TestGetLocation:
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_successful_parse(self, mock_exists, mock_run, capsys):
        mock_run.return_value = MagicMock(returncode=0, stdout=helper_line(), stderr="")
        position = location.get_location()
        assert position.lat == pytest.approx(37.78)
        assert position.lon == pytest.approx(-122.42)
        assert position.alt == pytest.approx(10.5)
        assert position.source == "mac"
        assert position.accuracy_m == pytest.approx(35.0)
        assert position.age() < timedelta(minutes=1)
        assert capsys.readouterr().err == ""

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_empty_altitude_gives_none(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=helper_line(alt=""), stderr="")
        assert location.get_location().alt is None

    @NO_PHONE_LOG
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_stale_fix_gives_status_line(self, mock_exists, mock_run, mock_log, capsys):
        mock_run.return_value = MagicMock(
            returncode=0, stdout=helper_line(age_s=3 * 3600), stderr=""
        )
        position = location.get_location()
        assert position.source == "mac"
        err = capsys.readouterr().err
        assert "the macOS position is from" in err
        assert "3 h 0 min old" in err

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_newer_phone_position_replaces_stale_fix(self, mock_exists, mock_run, capsys):
        mock_run.return_value = MagicMock(
            returncode=0, stdout=helper_line(age_s=3 * 3600), stderr=""
        )
        newer = datetime.now(UTC) - timedelta(hours=1)
        with patch("location.read_phone_log", return_value=(60.1, 11.57, 6.59, newer)):
            position = location.get_location()
        assert position.source == "phone"
        assert position.fix_time == newer
        assert "using the newer phone log position" in capsys.readouterr().err

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_older_phone_position_keeps_stale_fix(self, mock_exists, mock_run, capsys):
        mock_run.return_value = MagicMock(
            returncode=0, stdout=helper_line(age_s=3 * 3600), stderr=""
        )
        older = datetime.now(UTC) - timedelta(days=1)
        with patch("location.read_phone_log", return_value=(60.1, 11.57, 6.59, older)):
            position = location.get_location()
        assert position.source == "mac"
        err = capsys.readouterr().err
        assert "the macOS position is from" in err
        assert "phone log" not in err

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_fresh_fix_does_not_read_phone_log(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=helper_line(age_s=60), stderr="")
        with patch("location.read_phone_log") as mock_log:
            assert location.get_location().source == "mac"
        mock_log.assert_not_called()

    @NO_PHONE_LOG
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_old_three_field_output_is_rejected(self, mock_exists, mock_run, mock_log):
        mock_run.return_value = MagicMock(returncode=0, stdout="37.78,-122.42,10.5\n", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            location.get_location()

    @NO_PHONE_LOG
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_non_numeric_field_is_rejected(self, mock_exists, mock_run, mock_log):
        mock_run.return_value = MagicMock(returncode=0, stdout="a,b,c,d,e\n", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            location.get_location()

    @NO_PHONE_LOG
    @patch("location.os.path.exists", return_value=False)
    def test_helper_not_found(self, mock_exists, mock_log):
        with pytest.raises(RuntimeError, match="Location helper not found"):
            location.get_location()

    @NO_PHONE_LOG
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_nonzero_exit(self, mock_exists, mock_run, mock_log):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Location Services denied"
        )
        with pytest.raises(RuntimeError, match="Location Services denied"):
            location.get_location()

    @NO_PHONE_LOG
    @patch(
        "location.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="", timeout=20),
    )
    @patch("location.os.path.exists", return_value=True)
    def test_timeout(self, mock_exists, mock_run, mock_log):
        with pytest.raises(RuntimeError, match="timed out.*Phone log fallback failed"):
            location.get_location()

    @NO_PHONE_LOG
    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_bad_output(self, mock_exists, mock_run, mock_log):
        mock_run.return_value = MagicMock(returncode=0, stdout="garbage", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            location.get_location()

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_helper_failure_uses_phone_log(self, mock_exists, mock_run, capsys):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Error: No location fix within timeout"
        )
        timestamp = datetime(2026, 11, 17, 6, 3, 43, tzinfo=timezone(timedelta(hours=1)))
        with patch("location.read_phone_log", return_value=(60.1, 11.57, 6.59, timestamp)):
            position = location.get_location()
        assert (position.lat, position.lon, position.alt) == (60.1, 11.57, 6.59)
        assert position.source == "phone"
        assert position.fix_time == timestamp
        assert position.accuracy_m is None
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "No location fix within timeout" in captured.err
        assert "phone log position from 2026-11-17T06:03:43+01:00" in captured.err

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_helper_success_does_not_read_phone_log(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=helper_line(), stderr="")
        with patch("location.read_phone_log") as mock_log:
            location.get_location()
        mock_log.assert_not_called()


LABELLED = "2026-11-17T06:03:43+01:00LAT: 60.1234LON: 11.5678ALT: 6.585PLACE: SomewhereNorway"
UNLABELLED = "2026-11-17T06:02:18+01:0060.123411.56785.911SomewhereNorway"


class TestReadPhoneLog:
    def _write(self, tmp_path, text):
        path = tmp_path / "location.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_labelled_line(self, tmp_path):
        lat, lon, alt, timestamp = location.read_phone_log(self._write(tmp_path, LABELLED))
        assert (lat, lon, alt) == (60.1234, 11.5678, 6.585)
        assert timestamp.isoformat() == "2026-11-17T06:03:43+01:00"

    def test_last_labelled_line_wins(self, tmp_path):
        newer = "2026-11-18T09:00:00+01:00LAT: -33.87LON: -151.21ALT: 12PLACE: Somewhere"
        path = self._write(tmp_path, f"{UNLABELLED}\n{LABELLED}\n{newer}\n")
        lat, lon, alt, timestamp = location.read_phone_log(path)
        assert (lat, lon, alt) == (-33.87, -151.21, 12.0)
        assert timestamp.day == 18

    def test_unlabelled_and_blank_lines_are_skipped(self, tmp_path):
        path = self._write(tmp_path, f"{LABELLED}\n{UNLABELLED}\n\n")
        assert location.read_phone_log(path)[0] == 60.1234

    def test_empty_altitude_gives_none(self, tmp_path):
        line = "2026-11-17T06:03:43+01:00LAT: 60.1234LON: 11.5678ALT: PLACE: Somewhere"
        assert location.read_phone_log(self._write(tmp_path, line))[2] is None

    def test_timestamp_without_offset_is_local_and_aware(self, tmp_path):
        line = "2026-11-17T06:03:43LAT: 60.1234LON: 11.5678ALT: 6.585PLACE: Somewhere"
        timestamp = location.read_phone_log(self._write(tmp_path, line))[3]
        assert timestamp.tzinfo is not None
        assert timestamp.replace(tzinfo=None) == datetime(2026, 11, 17, 6, 3, 43)
        position = location.Position(60.1234, 11.5678, 6.585, "phone", timestamp, None)
        assert position.age() > timedelta(0)

    def test_no_labelled_line_raises(self, tmp_path):
        with pytest.raises(RuntimeError, match="No labelled position line"):
            location.read_phone_log(self._write(tmp_path, UNLABELLED + "\n"))

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            location.read_phone_log(str(tmp_path / "absent.txt"))


def position(lat, lon, alt):
    return location.Position(lat, lon, alt, "mac", datetime.now(UTC), 10.0)


class TestPositionAge:
    def test_future_fix_time_gives_zero(self):
        future = location.Position(0, 0, None, "mac", datetime.now(UTC) + timedelta(hours=1), 5)
        assert future.age() == timedelta(0)


class TestMain:
    @patch("insert_location.load_identity", return_value=IDENTITY)
    @patch("insert_location.reverse_geocode", return_value="San Francisco, United States")
    @patch("insert_location.get_location", return_value=position(37.78, -122.42, 10.5))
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
    @patch("insert_location.get_location", return_value=position(0.0, 0.0, 0.0))
    def test_zero_coords(self, mock_loc, mock_geo, mock_id, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert "0.00°N, 0.00°E, 0.00m | Null Island" in captured.out

    @patch("insert_location.load_identity", return_value=None)
    @patch("insert_location.reverse_geocode", return_value=None)
    @patch("insert_location.get_location", return_value=position(48.86, 2.29, None))
    def test_geocoding_failure_omits_place(self, mock_loc, mock_geo, mock_id, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert captured.out == "48.86°N, 2.29°E\n"
        assert "no place name from geocoding" in captured.err

    @patch("insert_location.load_identity", return_value=None)
    @patch("insert_location.get_location", side_effect=RuntimeError("No GPS"))
    def test_location_error_exits(self, mock_loc, mock_id):
        with pytest.raises(SystemExit) as exc_info:
            insert_location.main()
        assert exc_info.value.code == 1
