"""Tests for insert_location.py — all external dependencies mocked."""

import io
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
        lat, lon, alt = insert_location.get_location_macos()
        assert lat == pytest.approx(37.78)
        assert lon == pytest.approx(-122.42)
        assert alt == pytest.approx(10.5)

    @patch("insert_location.os.path.exists", return_value=False)
    def test_helper_not_found(self, mock_exists):
        with pytest.raises(RuntimeError, match="Location helper not found"):
            insert_location.get_location_macos()

    @patch("insert_location.subprocess.run")
    @patch("insert_location.os.path.exists", return_value=True)
    def test_nonzero_exit(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="Location Services denied"
        )
        with pytest.raises(RuntimeError, match="Location Services denied"):
            insert_location.get_location_macos()

    @patch(
        "insert_location.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="", timeout=20),
    )
    @patch("insert_location.os.path.exists", return_value=True)
    def test_timeout(self, mock_exists, mock_run):
        with pytest.raises(subprocess.TimeoutExpired):
            insert_location.get_location_macos()

    @patch("insert_location.subprocess.run")
    @patch("insert_location.os.path.exists", return_value=True)
    def test_bad_output(self, mock_exists, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="garbage", stderr="")
        with pytest.raises(RuntimeError, match="Unexpected helper output"):
            insert_location.get_location_macos()


class TestMain:
    @patch("insert_location.reverse_geocode", return_value="San Francisco, United States")
    @patch("insert_location.get_location", return_value=(37.78, -122.42, 10.5))
    def test_full_output(self, mock_loc, mock_geo, capsys):
        insert_location.main()
        captured = capsys.readouterr()
        assert "37.78°N, 122.42°W, 10.50m" in captured.out
        assert captured.out.splitlines()[1] == "San Francisco, United States"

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


class TestParseLla:
    def test_three_parts(self):
        assert insert_location.parse_lla("47.49,-121.80,150.5\n") == (47.49, -121.80, 150.5)

    def test_two_parts_has_no_altitude(self):
        assert insert_location.parse_lla("47.49, -121.80") == (47.49, -121.80, None)

    def test_bad_input(self):
        with pytest.raises(RuntimeError, match="Expected lat,lon"):
            insert_location.parse_lla("nowhere")


class TestLinuxSources:
    def test_override_env(self, monkeypatch):
        monkeypatch.setenv("LOCATION_INSERTER_LLA", "1.5,2.5,3")
        assert insert_location.location_from_override() == (1.5, 2.5, 3.0)

    def test_override_file(self, monkeypatch, tmp_path):
        monkeypatch.delenv("LOCATION_INSERTER_LLA", raising=False)
        f = tmp_path / "override"
        f.write_text("10,20\n")
        monkeypatch.setattr(insert_location, "OVERRIDE_FILE", str(f))
        assert insert_location.location_from_override() == (10.0, 20.0, None)

    def test_override_unset(self, monkeypatch, tmp_path):
        monkeypatch.delenv("LOCATION_INSERTER_LLA", raising=False)
        monkeypatch.setattr(insert_location, "OVERRIDE_FILE", str(tmp_path / "missing"))
        assert insert_location.location_from_override() is None

    @patch("insert_location.starlink_reachable", return_value=True)
    @patch("insert_location.subprocess.run")
    def test_starlink_fix(self, mock_run, _reachable):
        body = '{"getLocation": {"lla": {"lat": 47.5, "lon": -121.8, "alt": 140.2}}}'
        mock_run.return_value = MagicMock(returncode=0, stdout=body)
        assert insert_location.location_from_starlink() == (47.5, -121.8, 140.2)

    @patch("insert_location.starlink_reachable", return_value=True)
    @patch("insert_location.subprocess.run")
    def test_starlink_refused(self, mock_run, _reachable):
        mock_run.return_value = MagicMock(returncode=1, stdout="")
        assert insert_location.location_from_starlink() is None

    @patch("insert_location.starlink_reachable", return_value=True)
    @patch("insert_location.subprocess.run", side_effect=FileNotFoundError)
    def test_starlink_no_grpcurl(self, mock_run, _reachable):
        assert insert_location.location_from_starlink() is None

    @patch("insert_location.starlink_reachable", return_value=False)
    @patch("insert_location.subprocess.run")
    def test_starlink_unreachable_skips_grpcurl(self, mock_run, _reachable):
        assert insert_location.location_from_starlink() is None
        mock_run.assert_not_called()

    @patch("insert_location.socket.create_connection", side_effect=TimeoutError)
    def test_probe_timeout(self, _conn):
        assert insert_location.starlink_reachable() is False

    @patch("insert_location.socket.create_connection")
    def test_probe_connects(self, mock_conn):
        assert insert_location.starlink_reachable() is True
        mock_conn.assert_called_once_with(
            ("192.168.100.1", 9200), timeout=insert_location.STARLINK_PROBE_TIMEOUT
        )

    @patch("insert_location.urllib.request.urlopen")
    def test_ip_fix(self, mock_open):
        resp = MagicMock()
        resp.__enter__.return_value = io.StringIO('{"loc": "47.4957,-121.7868"}')
        mock_open.return_value = resp
        assert insert_location.location_from_ip() == (47.4957, -121.7868, None)

    @patch("insert_location.location_from_ip", return_value=(3.0, 4.0, None))
    @patch("insert_location.location_from_starlink", return_value=None)
    @patch("insert_location.location_from_override", return_value=None)
    def test_falls_back_to_ip(self, *_):
        assert insert_location.get_location_linux() == (3.0, 4.0, None)

    @patch("insert_location.location_from_ip", return_value=(9.0, 9.0, None))
    @patch("insert_location.location_from_starlink", return_value=(1.0, 2.0, 3.0))
    @patch("insert_location.location_from_override", return_value=None)
    def test_starlink_beats_ip(self, *_):
        # Both run at once; the dish's fix wins when it has one.
        assert insert_location.get_location_linux() == (1.0, 2.0, 3.0)

    @patch("insert_location.location_from_ip")
    @patch("insert_location.location_from_starlink")
    @patch("insert_location.location_from_override", return_value=(5.0, 6.0, 7.0))
    def test_override_skips_network(self, _o, mock_starlink, mock_ip):
        assert insert_location.get_location_linux() == (5.0, 6.0, 7.0)
        mock_starlink.assert_not_called()
        mock_ip.assert_not_called()

    @patch("insert_location.location_from_ip", side_effect=OSError("offline"))
    @patch("insert_location.location_from_starlink", return_value=None)
    @patch("insert_location.location_from_override", return_value=None)
    def test_no_source(self, *_):
        with pytest.raises(RuntimeError, match="No location source"):
            insert_location.get_location_linux()


class TestMainNoAltitude:
    @patch("insert_location.ground_elevation", return_value=134.0)
    @patch("insert_location.reverse_geocode", return_value="North Bend, United States")
    @patch("insert_location.get_location", return_value=(47.49, -121.80, None))
    def test_ground_elevation_fills_altitude(self, mock_loc, mock_geo, mock_elev, capsys):
        insert_location.main()
        assert capsys.readouterr().out == "47.49°N, 121.80°W, 134.00m\nNorth Bend, United States\n"
        mock_elev.assert_called_once_with(47.49, -121.80)

    @patch("insert_location.ground_elevation", return_value=None)
    @patch("insert_location.reverse_geocode", return_value="North Bend, United States")
    @patch("insert_location.get_location", return_value=(47.49, -121.80, None))
    def test_altitude_na_when_lookup_fails(self, mock_loc, mock_geo, mock_elev, capsys):
        insert_location.main()
        assert "47.49°N, 121.80°W, N/A" in capsys.readouterr().out

    @patch("insert_location.ground_elevation")
    @patch("insert_location.reverse_geocode", return_value="X")
    @patch("insert_location.get_location", return_value=(1.0, 2.0, 50.0))
    def test_measured_altitude_skips_lookup(self, mock_loc, mock_geo, mock_elev, capsys):
        insert_location.main()
        mock_elev.assert_not_called()


class TestGroundElevation:
    @patch("insert_location.urllib.request.urlopen")
    def test_elevation(self, mock_open):
        resp = MagicMock()
        resp.__enter__.return_value = io.StringIO('{"elevation": [9.0]}')
        mock_open.return_value = resp
        assert insert_location.ground_elevation(59.91, 10.75) == 9.0

    @patch("insert_location.urllib.request.urlopen", side_effect=OSError("offline"))
    def test_offline(self, mock_open):
        assert insert_location.ground_elevation(59.91, 10.75) is None
