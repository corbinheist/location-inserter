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
OPERA_HOUSE = (-33.85678, 151.21530)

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


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Keep every test away from the real lock, archive and state files."""
    monkeypatch.setattr(w, "LOCK_PATH", tmp_path / "state" / "writer.lock")
    monkeypatch.setattr(w, "ARCHIVE_PATH", tmp_path / "share" / "phone-log.txt")
    monkeypatch.setattr(w, "WRITTEN_PATH", tmp_path / "state" / "written.json")
    monkeypatch.setattr(w, "UNRESOLVED_PATH", tmp_path / "state" / "unresolved.json")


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
        assert w.links_for_day(samples, places, None, geocode=geocode, pause_s=0) == [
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
        git = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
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


class TestShapes:
    def test_inline_flow_list(self):
        text = DAILY.format(day="d").replace("location:\n", 'location: ["[[A]]", "[[B]]"]\n')
        out = w.add_location_links(text, ["B", "C"])
        assert 'location:\n  - "[[A]]"\n  - "[[B]]"\n  - "[[C]]"\ncssClasses:' in out

    def test_empty_flow_list(self):
        text = DAILY.format(day="d").replace("location:\n", "location: []\n")
        assert 'location:\n  - "[[C]]"\ncssClasses:' in w.add_location_links(text, ["C"])

    def test_comment_after_key(self):
        text = DAILY.format(day="d").replace("location:\n", "location: # where\n")
        assert 'location:\n  - "[[C]]"\ncssClasses:' in w.add_location_links(text, ["C"])

    def test_zero_indent_items_keep_their_indent(self):
        text = DAILY.format(day="d").replace("location:\n", 'location:\n- "[[A]]"\n')
        assert 'location:\n- "[[A]]"\n- "[[C]]"\ncssClasses:' in w.add_location_links(text, ["C"])

    def test_path_link_counts_as_present(self):
        text = DAILY.format(day="d").replace(
            "location:\n", 'location:\n  - "[[atlas/Paris FRA|Paris]]"\n'
        )
        assert w.add_location_links(text, ["Paris FRA"]) == text

    def test_block_scalar_is_unsupported(self):
        text = DAILY.format(day="d").replace("location:\n", "location: >\n  text\n")
        with pytest.raises(w.UnsupportedShape):
            w.add_location_links(text, ["C"])

    def test_crlf_is_unsupported(self):
        with pytest.raises(w.UnsupportedShape):
            w.add_location_links(DAILY.format(day="d").replace("\n", "\r\n"), ["C"])

    def test_body_location_line_is_not_the_key(self):
        text = "---\ntype: x\n---\nlocation: not frontmatter\n"
        out = w.add_location_links(text, ["C"])
        assert out.startswith('---\ntype: x\nlocation:\n  - "[[C]]"\n---\n')
        assert out.endswith("location: not frontmatter\n")


class TestNames:
    def _name(self, address):
        geo = MagicMock()
        result = MagicMock()
        result.raw = {"address": address}
        geo.reverse.return_value = result
        with patch("geopy.geocoders.Nominatim", return_value=geo):
            return w.unresolved_name(0.0, 0.0)

    def test_us_without_state(self):
        assert self._name({"town": "Somewhere", "country_code": "us"}) == "Somewhere USA"

    def test_link_characters_are_removed(self):
        assert self._name({"town": "A|B [x]", "country_code": "fr"}) == "A B  x FRA"


class TestMainSafety(TestMain):
    def test_removed_link_is_not_added_again(self, run):
        assert run() == 0
        self.note.write_text(self.note.read_text().replace('  - "[[Paris FRA]]"\n', ""))
        assert run() == 0
        assert "[[Paris FRA]]" not in self.note.read_text()

    def test_unsupported_note_is_skipped(self, run):
        self.note.write_text(self.note.read_text().replace("location:\n", "location: |\n  x\n"))
        before = self.note.read_text()
        assert run() == 0
        assert self.note.read_text() == before

    def _git_vault(self, vault, monkeypatch):
        monkeypatch.setenv("GIT_COMMITTER_NAME", "test")
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
        git = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
        return git

    def _main(self, vault):
        args = ["--vault", str(vault), "--lake", str(vault / "none")]
        return w.main([*args, "--phone-log", str(self.phone)])

    def test_note_with_human_edits_is_written_but_not_committed(self, run, vault, monkeypatch):
        git = self._git_vault(vault, monkeypatch)
        self.note.write_text(self.note.read_text() + "A human edit.\n")
        assert self._main(vault) == 0
        assert "[[Paris FRA]]" in self.note.read_text()
        log = subprocess.run(
            [*git, "log", "--author=Location Writer", "--name-only", "--format="],
            capture_output=True,
            text=True,
        )
        assert self.note.name not in log.stdout

    def test_other_staged_files_stay_out_of_the_commit(self, run, vault, monkeypatch):
        git = self._git_vault(vault, monkeypatch)
        (vault / "other.md").write_text("staged by a human\n")
        subprocess.run([*git, "add", "other.md"], check=True)
        assert self._main(vault) == 0
        shown = subprocess.run(
            [*git, "show", "--name-only", "--format=%an"], capture_output=True, text=True
        ).stdout
        assert "Location Writer" in shown
        assert "other.md" not in shown

    def test_commit_failure_notifies_and_fails(self, run, vault, monkeypatch):
        self._git_vault(vault, monkeypatch)
        monkeypatch.setattr(
            w,
            "commit_changes",
            MagicMock(side_effect=subprocess.CalledProcessError(1, ["git", "commit"])),
        )
        assert self._main(vault) == 1
        w.notify.assert_called()


class TestLastVisited:
    def _note(self, value):
        return f"---\ncoordinates: [1.0, 2.0]\nlast_visited:{value}\nrating:\n---\n# Place\n"

    def test_empty_value_is_set(self):
        out = w.update_last_visited(self._note(""), "2026-12")
        assert "\nlast_visited: 2026-12\nrating:" in out

    def test_newer_month_replaces_older(self):
        out = w.update_last_visited(self._note(" 2025-11"), "2026-12")
        assert "\nlast_visited: 2026-12\n" in out
        assert "2025-11" not in out

    def test_older_month_never_moves_back(self):
        text = self._note(" 2026-12")
        assert w.update_last_visited(text, "2026-11") == text

    def test_same_month_changes_nothing(self):
        text = self._note(" 2026-12")
        assert w.update_last_visited(text, "2026-12") == text

    def test_full_date_counts_as_its_month(self):
        text = self._note(" 2026-12-03")
        assert w.update_last_visited(text, "2026-12") == text
        out = w.update_last_visited(self._note(" 2026-05-22"), "2026-12")
        assert "\nlast_visited: 2026-12\n" in out

    def test_quoted_value_and_comment(self):
        out = w.update_last_visited(self._note(' "2025-01" # first trip'), "2026-12")
        assert "\nlast_visited: 2026-12\n" in out

    def test_missing_key_is_added_at_the_end(self):
        text = "---\ncoordinates: [1.0, 2.0]\n---\n# Home\n"
        out = w.update_last_visited(text, "2026-12")
        assert out == "---\ncoordinates: [1.0, 2.0]\nlast_visited: 2026-12\n---\n# Home\n"

    def test_text_value_is_unsupported(self):
        with pytest.raises(w.UnsupportedShape):
            w.update_last_visited(self._note(" last summer"), "2026-12")

    def test_list_value_is_unsupported(self):
        with pytest.raises(w.UnsupportedShape):
            w.update_last_visited(self._note("\n  - 2025-01"), "2026-12")

    def test_body_line_is_not_the_key(self):
        text = "---\ntype: x\n---\nlast_visited: 2000-01\n"
        out = w.update_last_visited(text, "2026-12")
        assert out == "---\ntype: x\nlast_visited: 2026-12\n---\nlast_visited: 2000-01\n"

    def test_month_argument_is_checked(self):
        with pytest.raises(ValueError):
            w.update_last_visited(self._note(""), "2026-12-01")


class TestVisitMonths:
    def test_newest_month_per_place(self, vault):
        places, home = w.load_places(vault)
        samples = [
            w.Sample(date(2026, 11, 30), *EIFFEL, "phone"),
            w.Sample(date(2026, 12, 1), *EIFFEL, "garmin"),
            w.Sample(date(2026, 12, 1), 0.0, 0.0, "phone"),
        ]
        visits = w.visit_months(samples, places, home)
        assert visits == {vault / "atlas" / "Paris FRA.md": "2026-12"}

    def test_home_is_a_visit(self, vault):
        places, home = w.load_places(vault)
        visits = w.visit_months([w.Sample(date(2026, 12, 1), *SPACE_NEEDLE, "phone")], places, home)
        assert visits == {vault / "home" / "Home.md": "2026-12"}


class TestMainLastVisited(TestMain):
    def test_matched_place_gets_this_month(self, run, vault):
        assert run() == 0
        month = date.today().strftime("%Y-%m")
        assert f"\nlast_visited: {month}\n" in (vault / "atlas" / "Paris FRA.md").read_text()
        assert "\nlast_visited:\n" in (vault / "atlas" / "London GBR.md").read_text()

    def test_dry_run_leaves_places_alone(self, run, vault):
        before = (vault / "atlas" / "Paris FRA.md").read_text()
        assert run("--dry-run") == 0
        assert (vault / "atlas" / "Paris FRA.md").read_text() == before

    def test_home_updates_once_a_month(self, run, vault, tmp_path):
        stamp = datetime.now().astimezone() - timedelta(minutes=5)
        self.phone.write_text(
            f"{stamp.isoformat()}LAT: {SPACE_NEEDLE[0]}LON: {SPACE_NEEDLE[1]}ALT: 5PLACE: Home\n"
        )
        home = vault / "home" / "Home.md"
        assert run() == 0
        once = home.read_text()
        assert f"\nlast_visited: {date.today():%Y-%m}\n" in once
        assert run() == 0
        assert home.read_text() == once

    def test_commit_names_daily_note_and_place(self, run, vault, monkeypatch):
        monkeypatch.setenv("GIT_COMMITTER_NAME", "test")
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
        git = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
        args = ["--vault", str(vault), "--lake", str(vault / "none")]
        assert w.main([*args, "--phone-log", str(self.phone)]) == 0
        shown = subprocess.run(
            [*git, "show", "--name-only", "--format=%s"], capture_output=True, text=True
        ).stdout
        assert "last_visited Paris FRA" in shown
        assert "atlas/Paris FRA.md" in shown
        assert f"daily-notes/{date.today().isoformat()}.md" in shown


def new_place(coords_line):
    """A note as the place template makes it, with the given coordinates line."""
    head = "---\naliases:\nparent:\n"
    tail = "last_visited:\ntags:\n---\n# [[Sydney AUS]]\n"
    return head + (f"{coords_line}\n" if coords_line is not None else "") + tail


class TestFillCoordinates:
    def test_empty_key_is_filled(self):
        out = w.fill_coordinates(new_place("coordinates:"), *OPERA_HOUSE)
        assert "\ncoordinates: [-33.8568, 151.2153]\n" in out
        assert w.read_coordinates(out) == (-33.8568, 151.2153)

    def test_empty_flow_list_is_filled(self):
        out = w.fill_coordinates(new_place("coordinates: []"), *OPERA_HOUSE)
        assert "\ncoordinates: [-33.8568, 151.2153]\n" in out

    def test_comment_after_empty_key(self):
        out = w.fill_coordinates(new_place("coordinates: # later"), *OPERA_HOUSE)
        assert "\ncoordinates: [-33.8568, 151.2153]\n" in out

    def test_value_is_never_overwritten(self):
        text = new_place("coordinates: [1.0, 2.0]")
        assert w.fill_coordinates(text, *OPERA_HOUSE) == text

    def test_block_list_value_is_never_overwritten(self):
        text = new_place("coordinates:\n  - 1.0\n  - 2.0")
        assert w.fill_coordinates(text, *OPERA_HOUSE) == text

    def test_text_value_is_never_overwritten(self):
        text = new_place("coordinates: somewhere")
        assert w.fill_coordinates(text, *OPERA_HOUSE) == text

    def test_no_key_is_unchanged(self):
        text = new_place(None)
        assert w.fill_coordinates(text, *OPERA_HOUSE) == text

    def test_body_line_is_not_the_key(self):
        text = "---\naliases:\n---\ncoordinates:\n"
        assert w.fill_coordinates(text, *OPERA_HOUSE) == text

    def test_crlf_is_unsupported(self):
        with pytest.raises(w.UnsupportedShape):
            w.fill_coordinates(new_place("coordinates:").replace("\n", "\r\n"), *OPERA_HOUSE)


class TestResolveLinks:
    def test_positions_only_for_geocoded_links(self):
        places = [w.Place("Paris FRA", *EIFFEL)]
        samples = [
            w.Sample(date(2026, 1, 1), *EIFFEL, "phone"),
            w.Sample(date(2026, 1, 1), *OPERA_HOUSE, "phone"),
        ]
        links, positions = w.resolve_links(
            samples, places, None, geocode=lambda *_: "Sydney AUS", pause_s=0
        )
        assert links == ["Paris FRA", "Sydney AUS"]
        assert positions == {"Sydney AUS": OPERA_HOUSE}


class TestUnresolvedState:
    def test_round_trip(self, tmp_path):
        path = tmp_path / "u.json"
        w.save_unresolved(path, {"Sydney AUS": OPERA_HOUSE})
        assert w.load_unresolved(path) == {"Sydney AUS": OPERA_HOUSE}

    @pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"A": [1]}', '{"A": "x"}'])
    def test_bad_file_gives_empty(self, tmp_path, content):
        path = tmp_path / "u.json"
        path.write_text(content)
        assert w.load_unresolved(path) == {}

    def test_missing_file_gives_empty(self, tmp_path):
        assert w.load_unresolved(tmp_path / "none.json") == {}


class TestMainFillCoordinates(TestMain):
    @pytest.fixture
    def sydney(self, run, monkeypatch):
        """A phone-log line at the Opera House, which geocodes to `Sydney AUS`."""
        monkeypatch.setattr(w, "unresolved_name", lambda *_: "Sydney AUS")
        stamp = datetime.now().astimezone() - timedelta(minutes=5)
        self.phone.write_text(
            f"{stamp.isoformat()}LAT: {OPERA_HOUSE[0]}LON: {OPERA_HOUSE[1]}ALT: 5PLACE: Sydney\n"
        )
        return run

    def test_new_note_gets_the_position(self, sydney, vault):
        assert sydney() == 0
        assert '  - "[[Sydney AUS]]"' in self.note.read_text()
        assert w.load_unresolved(w.UNRESOLVED_PATH) == {"Sydney AUS": OPERA_HOUSE}

        note = vault / "Sydney AUS.md"
        note.write_text(new_place("coordinates: []"))
        assert sydney() == 0
        assert "\ncoordinates: [-33.8568, 151.2153]\n" in note.read_text()
        assert w.load_unresolved(w.UNRESOLVED_PATH) == {}

        once = note.read_text()
        assert sydney() == 0
        assert note.read_text() == once

    def test_note_moved_into_atlas_is_filled(self, sydney, vault):
        assert sydney() == 0
        note = vault / "atlas" / "Sydney AUS.md"
        note.write_text(new_place("coordinates:"))
        assert sydney() == 0
        assert w.read_coordinates(note.read_text()) == (-33.8568, 151.2153)

    def test_filled_note_matches_in_the_same_run(self, sydney, vault):
        assert sydney() == 0
        note = vault / "atlas" / "Sydney AUS.md"
        note.write_text(new_place("coordinates:"))
        assert sydney() == 0
        assert f"\nlast_visited: {date.today():%Y-%m}\n" in note.read_text()

    def test_value_set_by_hand_is_kept(self, sydney, vault):
        assert sydney() == 0
        note = vault / "Sydney AUS.md"
        note.write_text(new_place("coordinates: [-33.87, 151.21]"))
        assert sydney() == 0
        assert "\ncoordinates: [-33.87, 151.21]\n" in note.read_text()
        assert w.load_unresolved(w.UNRESOLVED_PATH) == {}

    def test_note_without_the_key_is_kept_pending(self, sydney, vault):
        assert sydney() == 0
        note = vault / "Sydney AUS.md"
        note.write_text(new_place(None))
        assert sydney() == 0
        assert note.read_text() == new_place(None)
        assert "Sydney AUS" in w.load_unresolved(w.UNRESOLVED_PATH)

    def test_dry_run_neither_records_nor_fills(self, sydney, vault):
        assert sydney("--dry-run") == 0
        assert not w.UNRESOLVED_PATH.exists()
        assert sydney() == 0
        note = vault / "Sydney AUS.md"
        note.write_text(new_place("coordinates: []"))
        assert sydney("--dry-run") == 0
        assert note.read_text() == new_place("coordinates: []")
        assert "Sydney AUS" in w.load_unresolved(w.UNRESOLVED_PATH)

    def test_link_to_an_existing_note_is_not_recorded(self, sydney, vault):
        (vault / "Sydney AUS.md").write_text(new_place("coordinates:"))
        assert sydney() == 0
        assert w.load_unresolved(w.UNRESOLVED_PATH) == {}
        assert (vault / "Sydney AUS.md").read_text() == new_place("coordinates:")

    def test_country_hub_with_empty_coordinates_is_untouched(self, sydney, vault):
        assert sydney() == 0
        hub = vault / "atlas" / "France.md"
        before = hub.read_text()
        (vault / "Sydney AUS.md").write_text(new_place("coordinates:"))
        assert sydney() == 0
        assert hub.read_text() == before

    def test_commit_names_the_filled_note(self, sydney, vault, monkeypatch):
        assert sydney() == 0
        monkeypatch.setenv("GIT_COMMITTER_NAME", "test")
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
        git = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        (vault / "Sydney AUS.md").write_text(new_place("coordinates: []"))
        subprocess.run(["git", "init", "-q", str(vault)], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
        args = ["--vault", str(vault), "--lake", str(vault / "none")]
        assert w.main([*args, "--phone-log", str(self.phone)]) == 0
        shown = subprocess.run(
            [*git, "show", "--name-only", "--format=%s"], capture_output=True, text=True
        ).stdout
        assert "coordinates Sydney AUS" in shown
        assert "Sydney AUS.md" in shown
