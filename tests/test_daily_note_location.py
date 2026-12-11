"""Tests for daily_note_location.py — a synthetic vault, public landmarks only."""

import json
import subprocess
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

import daily_note_location as w

EIFFEL = (48.85837, 2.29448)
BIG_BEN = (51.50073, -0.12463)
SPACE_NEEDLE = (47.62042, -122.34936)

DAILY = """---
parent: "[[2026-W50]]"
tags: journal/daily
mood:
location:
cssClasses:
type: Daily-Note
---
# [[{day}]]

Body text.
"""


def place_note(lat, lon, inline=True):
    coords = f"coordinates: [{lat}, {lon}]" if inline else f"coordinates:\n  - {lat}\n  - {lon}"
    return f"---\naliases:\nparent:\n{coords}\nlast_visited:\n---\n# Place\n"


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "atlas").mkdir(parents=True)
    (root / "home").mkdir()
    (root / "daily-notes").mkdir()
    (root / "atlas" / "Paris FRA.md").write_text(place_note(*EIFFEL))
    (root / "atlas" / "London GBR.md").write_text(place_note(*BIG_BEN, inline=False))
    (root / "atlas" / "France.md").write_text("---\ncoordinates:\n---\n# Country hub\n")
    (root / "home" / "Home.md").write_text(place_note(*SPACE_NEEDLE))
    return root


class TestReadCoordinates:
    def test_inline(self):
        assert w.read_coordinates(place_note(*EIFFEL)) == EIFFEL

    def test_yaml_list(self):
        assert w.read_coordinates(place_note(*BIG_BEN, inline=False)) == BIG_BEN

    def test_empty_values(self):
        assert w.read_coordinates("---\ncoordinates: []\n---\n") is None
        assert w.read_coordinates("---\ncoordinates:\nrating:\n---\n") is None

    def test_no_frontmatter(self):
        assert w.read_coordinates("coordinates: [1, 2]\n") is None


class TestAddLocationLinks:
    def test_empty_key(self):
        text = DAILY.format(day="2026-12-11")
        out = w.add_location_links(text, ["Paris FRA"])
        assert 'location:\n  - "[[Paris FRA]]"\ncssClasses:' in out
        assert out.endswith("Body text.\n")

    def test_keeps_existing_and_adds_missing(self):
        text = DAILY.format(day="d").replace("location:\n", 'location:\n  - "[[Oslo NOR]]"\n')
        out = w.add_location_links(text, ["Oslo NOR", "Paris FRA"])
        assert 'location:\n  - "[[Oslo NOR]]"\n  - "[[Paris FRA]]"\ncssClasses:' in out

    def test_link_with_alias_counts_as_present(self):
        text = DAILY.format(day="d").replace("location:\n", 'location:\n  - "[[Home|NB]]"\n')
        assert w.add_location_links(text, ["Home"]) == text

    def test_never_removes_a_link(self):
        text = DAILY.format(day="d").replace(
            "location:\n", 'location:\n  - "[[Written By Hand]]"\n'
        )
        out = w.add_location_links(text, ["Paris FRA"])
        assert "[[Written By Hand]]" in out

    def test_inline_scalar_becomes_list(self):
        text = DAILY.format(day="d").replace("location:\n", 'location: "[[Oslo NOR]]"\n')
        out = w.add_location_links(text, ["Paris FRA"])
        assert 'location:\n  - "[[Oslo NOR]]"\n  - "[[Paris FRA]]"\n' in out

    def test_missing_key_is_added(self):
        text = "---\ntype: Daily-Note\n---\nBody\n"
        out = w.add_location_links(text, ["Paris FRA"])
        assert out == '---\ntype: Daily-Note\nlocation:\n  - "[[Paris FRA]]"\n---\nBody\n'

    def test_second_run_changes_nothing(self):
        once = w.add_location_links(DAILY.format(day="d"), ["Paris FRA", "Home"])
        assert w.add_location_links(once, ["Paris FRA", "Home"]) == once

    def test_no_frontmatter_is_untouched(self):
        assert w.add_location_links("Body only\n", ["Paris FRA"]) == "Body only\n"


class TestMatch:
    def setup_method(self):
        self.places = [w.Place("Paris FRA", *EIFFEL), w.Place("London GBR", *BIG_BEN)]
        self.home = w.Place("Home", *SPACE_NEEDLE)

    def sample(self, lat, lon):
        return w.Sample(date(2026, 12, 11), lat, lon, "phone")

    def test_nearest_place_inside_radius(self):
        assert w.match(self.sample(48.86, 2.35), self.places, self.home) == "Paris FRA"

    def test_home_inside_radius(self):
        assert w.match(self.sample(47.61, -122.33), self.places, self.home) == "Home"

    def test_outside_every_radius(self):
        assert w.match(self.sample(50.0, 10.0), self.places, self.home) is None


class TestLinksForDay:
    def test_order_and_unmatched_clusters(self):
        places = [w.Place("Paris FRA", *EIFFEL)]
        day = date(2026, 12, 11)
        samples = [
            w.Sample(day, 50.0, 10.0, "phone"),
            w.Sample(day, 50.01, 10.01, "garmin"),  # same cluster as the first
            w.Sample(day, *EIFFEL, "garmin"),
            w.Sample(day, 40.0, -3.0, "garmin"),
        ]
        geocode = MagicMock(side_effect=["Somewhere DEU", "Elsewhere ESP"])
        assert w.links_for_day(samples, places, None, geocode=geocode) == [
            "Paris FRA",
            "Somewhere DEU",
            "Elsewhere ESP",
        ]
        assert geocode.call_count == 2

    def test_geocode_failure_adds_no_link(self):
        sample = w.Sample(date(2026, 12, 11), 50.0, 10.0, "phone")
        assert w.links_for_day([sample], [], None, geocode=lambda *_: None) == []


class TestUnresolvedName:
    def _result(self, address):
        result = MagicMock()
        result.raw = {"address": address}
        return result

    def _name(self, address):
        geo = MagicMock()
        geo.reverse.return_value = self._result(address)
        with patch("geopy.geocoders.Nominatim", return_value=geo):
            return w.unresolved_name(0.0, 0.0)

    def test_iso3_country_code(self):
        assert self._name({"village": "Giverny", "country_code": "fr"}) == "Giverny FRA"

    def test_us_state(self):
        address = {"city": "Seattle", "country_code": "us", "ISO3166-2-lvl4": "US-WA"}
        assert self._name(address) == "Seattle WA"

    def test_no_place_gives_none(self):
        assert self._name({"country_code": "fr"}) is None


class TestGarminSamples:
    def test_reads_start_positions_in_window(self, tmp_path):
        year = tmp_path / "2026"
        year.mkdir()
        (year / "2026-12-10.activity-1.json").write_text(
            json.dumps(
                {
                    "startLatitude": EIFFEL[0],
                    "startLongitude": EIFFEL[1],
                    "startTimeLocal": "2026-12-10 08:00:00",
                }
            )
        )
        (year / "2026-12-10.activity-1.details.json").write_text("{}")
        (year / "2026-12-10.activity-2.json").write_text(json.dumps({"startLatitude": None}))
        (year / "2026-11-01.activity-3.json").write_text(
            json.dumps({"startLatitude": 1.0, "startLongitude": 1.0})
        )
        samples = w.garmin_samples(tmp_path, date(2026, 12, 9), date(2026, 12, 11))
        assert samples == [w.Sample(date(2026, 12, 10), *EIFFEL, "garmin")]


class TestArchivePhoneLog:
    def test_appends_new_lines_only(self, tmp_path):
        source, archive = tmp_path / "location.txt", tmp_path / "archive" / "phone-log.txt"
        source.write_text("line one\nline two\n")
        assert w.archive_phone_log(source, archive) == 2
        source.write_text("line one\nline two\nline three\n")
        assert w.archive_phone_log(source, archive) == 1
        assert archive.read_text() == "line one\nline two\nline three\n"

    def test_missing_source(self, tmp_path):
        assert w.archive_phone_log(tmp_path / "absent", tmp_path / "a.txt") == 0


class TestMain:
    @pytest.fixture
    def run(self, vault, tmp_path, monkeypatch):
        monkeypatch.setattr(w, "LOCK_PATH", tmp_path / "state" / "writer.lock")
        monkeypatch.setattr(w, "ARCHIVE_PATH", tmp_path / "share" / "phone-log.txt")
        monkeypatch.setattr(w, "notify", MagicMock())
        monkeypatch.setattr(w, "unresolved_name", lambda *_: None)
        today = date.today()
        self.note = vault / "daily-notes" / f"{today.isoformat()}.md"
        self.note.write_text(DAILY.format(day=today.isoformat()))
        stamp = datetime.now().astimezone() - timedelta(minutes=5)
        self.phone = tmp_path / "location.txt"
        self.phone.write_text(
            f"{stamp.isoformat()}LAT: {EIFFEL[0]}LON: {EIFFEL[1]}ALT: 35PLACE: Paris\n"
        )
        lake = tmp_path / "lake"
        lake.mkdir()
        base = [
            "--vault",
            str(vault),
            "--lake",
            str(lake),
            "--phone-log",
            str(self.phone),
            "--no-commit",
        ]
        return lambda *extra: w.main([*base, *extra])

    def test_dry_run_changes_nothing(self, run):
        before = self.note.read_text()
        assert run("--dry-run") == 0
        assert self.note.read_text() == before
        assert not w.ARCHIVE_PATH.exists()

    def test_writes_link_and_archives(self, run):
        assert run() == 0
        assert '  - "[[Paris FRA]]"' in self.note.read_text()
        assert w.ARCHIVE_PATH.read_text().count("LAT:") == 1
        once = self.note.read_text()
        assert run() == 0
        assert self.note.read_text() == once

    def test_missing_phone_line_notifies(self, run):
        self.phone.write_text("")
        assert run() == 0
        w.notify.assert_called_once()

    def test_commits_with_own_author(self, run, vault, monkeypatch):
        monkeypatch.setenv("GIT_COMMITTER_NAME", "test")
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(vault),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "init",
            ],
            check=True,
        )
        with patch.object(subprocess, "run", wraps=subprocess.run) as spy:
            w.main(
                [
                    "--vault",
                    str(vault),
                    "--lake",
                    str(vault / "none"),
                    "--phone-log",
                    str(self.phone),
                ]
            )
        commit_calls = [c for c in spy.call_args_list if "commit" in c.args[0]]
        assert commit_calls
        assert f"--author={w.GIT_AUTHOR}" in commit_calls[0].args[0]
