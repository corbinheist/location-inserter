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

    @patch("insert_location.load_config", return_value=location.LocationConfig())
    @patch("insert_location.load_identity", return_value=IDENTITY)
    @patch("insert_location.reverse_geocode")
    @patch(
        "insert_location.get_location",
        return_value=location.Position(
            62.14,
            -48.22,
            11277.6,
            "adsb",
            datetime.now(UTC),
            None,
            flight="FI681",
            route="KEF-SEA",
            flight_level=370,
        ),
    )
    def test_inflight_skips_geocoding_and_formats_fl(
        self, mock_loc, mock_geo, mock_id, mock_cfg, capsys
    ):
        insert_location.main()
        mock_geo.assert_not_called()
        captured = capsys.readouterr()
        assert captured.out == (
            "---\n"
            "Corbin Heist\n"
            "62.14°N, 48.22°W, 11278m (FL370) | FI681 KEF-SEA\n"
            "+1 (555) 555 5555 | c@example.com\n"
        )


class TestParseFlightNumber:
    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            ("Flight to Seattle (FI 681)", "FI681"),
            ("Flight to Reykjavík (FI 319)", "FI319"),
            ("Flight to London (BA48)", "BA48"),
            ("Flight AS1042 to SFO", "AS1042"),
            ("Flight at 10:30 AS1042", "AS1042"),
            ("fly to Seattle at 10:30 FI 681", "FI681"),
            ("FI681 KEF-SEA", "FI681"),
            ("SK 4681 OSL -> ARN", "SK4681"),
            ("U2 8321 LGW-OSL", "U28321"),
        ],
    )
    def test_matches_valid_flight_titles(self, title, expected):
        assert location.parse_flight_number(title) == expected

    @pytest.mark.parametrize(
        "title",
        [
            "",
            "Q4 2026 Planning",
            "VM 114 Upgrade",
            "Meet in Room B204",
            "1:1 with Corbin",
            "Flight planning notes to 2026",
            "Review FI specs",
        ],
    )
    def test_rejects_non_flight_titles(self, title):
        assert location.parse_flight_number(title) is None


class TestFormatLocationLineFlightLevel:
    def test_flight_level_rounds_meters_and_pads_fl(self):
        line = location.format_location_line(
            62.14, -48.22, 11277.6, "FI681 KEF-SEA", flight_level=370
        )
        assert line == "62.14°N, 48.22°W, 11278m (FL370) | FI681 KEF-SEA"

    def test_flight_level_three_digit_padding(self):
        line = location.format_location_line(
            47.45, -122.31, 3048.0, "AS123 SEA-SFO", flight_level=100
        )
        assert line == "47.45°N, 122.31°W, 3048m (FL100) | AS123 SEA-SFO"


class TestFetchElevation:
    def test_returns_elevation_msl_m(self):
        mock_resp = MagicMock()
        mock_resp.read.return_value = (
            b'{"lat":47.49,"lon":-121.8,"elevation_msl_m":150.75,"has_land_tile":true}'
        )
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp) as mock_open:
            elev = location.fetch_elevation(
                47.49, -121.8, "https://elevation.example.com/world/elevation"
            )
        assert elev == pytest.approx(150.75)
        req = mock_open.call_args.args[0]
        assert "lat=47.490000" in req.full_url
        assert "lon=-121.800000" in req.full_url

    def test_network_error_returns_none(self):
        with patch("location.urllib.request.urlopen", side_effect=OSError("unreachable")):
            assert (
                location.fetch_elevation(
                    47.49, -121.8, "https://elevation.example.com/world/elevation"
                )
                is None
            )

    @pytest.mark.parametrize(
        "bad_url",
        [
            "file:///etc/passwd",
            "not-a-url",
            "https:///no-host",
            "https://[::1/bad",
        ],
    )
    def test_invalid_or_disallowed_url_returns_none(self, bad_url):
        with patch("location.urllib.request.urlopen") as mock_open:
            assert location.fetch_elevation(47.49, -121.8, bad_url) is None
        mock_open.assert_not_called()

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_ground_fix_without_altitude_uses_dsm_fallback(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0, stdout=helper_line(lat=47.49, lon=-121.8, alt=""), stderr=""
        )
        cfg = location.LocationConfig(
            elevation_url="https://elevation.example.com/world/elevation",
            enable_flight_lookup=False,
        )
        with patch("location.fetch_elevation", return_value=150.75) as mock_elev:
            pos = location.get_location(config=cfg)
        assert pos.alt == pytest.approx(150.75)
        mock_elev.assert_called_once_with(
            47.49, -121.8, "https://elevation.example.com/world/elevation"
        )

    @patch("location.subprocess.run")
    @patch("location.os.path.exists", return_value=True)
    def test_ground_fix_with_altitude_skips_dsm_fallback(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=helper_line(alt="42.0"), stderr="")
        cfg = location.LocationConfig(
            elevation_url="https://elevation.example.com/world/elevation",
            enable_flight_lookup=False,
        )
        with patch("location.fetch_elevation") as mock_elev:
            pos = location.get_location(config=cfg)
        assert pos.alt == pytest.approx(42.0)
        mock_elev.assert_not_called()


class TestFetchFr24FlightPosition:
    def test_airborne_flight_returns_adsb_position_with_fl(self):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            b'{"data":[{"flight":"FI681","lat":62.14,"lon":-48.22,"alt":37000,'
            b'"orig_iata":"KEF","dest_iata":"SEA","timestamp":"2026-12-18T19:59:30Z"}]}'
        )
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp) as mock_open:
            pos = location.fetch_fr24_flight_position("FI681", "tok", now=now)
        assert pos is not None
        assert pos.source == "adsb"
        assert pos.lat == pytest.approx(62.14)
        assert pos.lon == pytest.approx(-48.22)
        assert pos.alt == pytest.approx(37000 * 0.3048)
        assert pos.flight == "FI681"
        assert pos.route == "KEF-SEA"
        assert pos.flight_level == 370
        req = mock_open.call_args.args[0]
        assert req.headers["Accept-version"] == "v1"
        assert req.headers["Authorization"] == "Bearer tok"

    def test_on_ground_flight_is_ignored(self):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            b'{"data":[{"flight":"FI681","lat":63.98,"lon":-22.62,"alt":0,'
            b'"timestamp":"2026-12-18T19:59:30Z"}]}'
        )
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp):
            assert location.fetch_fr24_flight_position("FI681", "tok", now=now) is None

    def test_stale_adsb_fix_is_ignored(self):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            b'{"data":[{"flight":"FI681","lat":62.14,"lon":-48.22,"alt":35000,'
            b'"timestamp":"2026-12-18T19:00:00Z"}]}'
        )
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp):
            assert location.fetch_fr24_flight_position("FI681", "tok", now=now) is None

    def test_below_fl_threshold_omits_flight_level(self):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            b'{"data":[{"flight":"FI681","lat":47.45,"lon":-122.31,"alt":4500,'
            b'"timestamp":"2026-12-18T19:59:30Z"}]}'
        )
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp):
            pos = location.fetch_fr24_flight_position("FI681", "tok", now=now)
        assert pos is not None
        assert pos.flight_level is None
        assert pos.alt == pytest.approx(4500 * 0.3048)

    @pytest.mark.parametrize(
        "item_timestamp_json",
        [
            "",
            ',"timestamp":"invalid"',
            ',"timestamp":""',
            ',"timestamp":12345',
            ',"timestamp":null',
        ],
    )
    def test_missing_or_invalid_timestamp_is_skipped(self, item_timestamp_json):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            '{"data":[{"flight":"FI681","lat":62.14,"lon":-48.22,"alt":35000'
            f"{item_timestamp_json}"
            "}]}"
        ).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp):
            assert location.fetch_fr24_flight_position("FI681", "tok", now=now) is None

    def test_bad_timestamp_item_skipped_for_valid_second_item(self):
        now = datetime(2026, 12, 18, 20, 0, 0, tzinfo=UTC)
        payload = (
            b'{"data":['
            b'{"flight":"FI681","lat":60.0,"lon":-40.0,"alt":35000,"timestamp":12345},'
            b'{"flight":"FI681","lat":62.14,"lon":-48.22,"alt":37000,'
            b'"orig_iata":"KEF","dest_iata":"SEA","timestamp":"2026-12-18T19:59:30Z"}'
            b"]}"
        )
        mock_resp = MagicMock()
        mock_resp.read.return_value = payload
        mock_resp.__enter__.return_value = mock_resp
        with patch("location.urllib.request.urlopen", return_value=mock_resp):
            pos = location.fetch_fr24_flight_position("FI681", "tok", now=now)
        assert pos is not None
        assert pos.lat == pytest.approx(62.14)
        assert pos.flight_level == 370


class TestInflightPriority:
    def test_get_location_prefers_active_adsb_over_mac_helper(self, capsys):
        adsb_pos = location.Position(
            62.14,
            -48.22,
            11277.6,
            "adsb",
            datetime.now(UTC),
            None,
            flight="FI681",
            route="KEF-SEA",
            flight_level=370,
        )
        cfg = location.LocationConfig(enable_flight_lookup=True)
        with (
            patch("location.get_inflight_position", return_value=adsb_pos),
            patch("location._get_helper_location") as mock_mac,
        ):
            pos = location.get_location(config=cfg)
        assert pos == adsb_pos
        mock_mac.assert_not_called()

    def test_no_calendar_flights_makes_zero_fr24_calls(self):
        cfg = location.LocationConfig(enable_flight_lookup=True)
        with (
            patch("location.get_active_calendar_flights", return_value=[]),
            patch("location.read_fr24_token") as mock_tok,
            patch("location.fetch_fr24_flight_position") as mock_fr24,
        ):
            assert location.get_inflight_position(cfg) is None
        mock_tok.assert_not_called()
        mock_fr24.assert_not_called()


class TestLoadConfig:
    def test_reads_optional_fields(self, tmp_path):
        path = tmp_path / "identity.toml"
        path.write_text(
            'name = "Ada"\nphone = "1"\nemail = "a@b.c"\n'
            'elevation_url = "https://elevation.example.com/world/elevation"\n'
            'flight_calendars = ["Personal", "Travel"]\n'
            "flight_window_buffer_minutes = 60\n"
        )
        cfg = insert_location.load_config(str(path))
        assert cfg.elevation_url == "https://elevation.example.com/world/elevation"
        assert cfg.flight_calendars == ("Personal", "Travel")
        assert cfg.flight_window_buffer_minutes == 60
        assert cfg.enable_flight_lookup is True
