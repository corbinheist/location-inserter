#!/usr/bin/env python3
"""Add place links to the `location:` property of Obsidian daily notes.

Sources: every labelled line of the phone log, and the start position of each
Garmin activity in a health-ledger lake (read only). Each position is matched to
the nearest atlas note with `coordinates:` within MATCH_RADIUS_KM. A position
inside the radius of the Home note gives `[[Home]]`. A position with no match
gives an unresolved link in the atlas naming format, `<Place> <ISO3>`, or
`<Place> <state>` in the USA.

Design rules:
- The writer only adds links. It never removes a link.
- It changes only daily notes that exist. It never creates one.
- It edits the frontmatter line by line and never re-serializes YAML.
- A second run with the same data changes nothing.
- Each matched atlas note (and the Home note) gets `last_visited: YYYY-MM` for the
  newest month of a match. The writer never moves `last_visited` back.
- When Corbin makes a note from an unresolved link that the writer wrote, the next
  run fills its empty `coordinates:` with the position behind the link. The note
  can be in atlas/ or at the vault root. The writer never overwrites a value.

Usage:
  daily_note_location.py [--days N] [--dry-run] [--no-commit] [--vault PATH]
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import math
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from location import PHONE_LOG_PATH, read_phone_log_lines

DEFAULT_VAULT = Path.home() / "git" / "corbin-vault"
DEFAULT_LAKE = Path.home() / "git" / "health-ledger" / "data" / "lake" / "raw" / "garmin" / "api"
ARCHIVE_PATH = Path.home() / ".local" / "share" / "location-inserter" / "phone-log.txt"
LOCK_PATH = Path.home() / ".local" / "state" / "location-inserter-writer.lock"
# Every (day, link) pair the writer added. A pair in this file is never added again,
# so a link that Corbin removes stays removed.
WRITTEN_PATH = Path.home() / ".local" / "state" / "location-inserter-written.json"
# {unresolved link name: [lat, lon]} for the links the writer wrote without a note.
UNRESOLVED_PATH = Path.home() / ".local" / "state" / "location-inserter-unresolved.json"
HOME_NOTE = Path("home") / "Home.md"
HOME_LINK = "Home"
MATCH_RADIUS_KM = 25.0
GIT_AUTHOR = "Location Writer <location-writer@automation.local>"
# Nominatim allows one request per second.
GEOCODE_PAUSE_S = 1.1

_COORD_INLINE = re.compile(r"^coordinates:\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]\s*$")
_COORD_KEY = re.compile(r"^coordinates:\s*$")
_LIST_NUMBER = re.compile(r"^\s+-\s*(-?[\d.]+)\s*$")
_LINK = re.compile(r"\[\[([^\]|#]+)")
_LIST_ITEM = re.compile(r"^(\s*)-(\s|$)")
_UNSAFE_LINK_CHARS = re.compile(r"[\[\]|#^]")
# `YYYY-MM`, or a full date that counts as its month.
_MONTH_VALUE = re.compile(r"^(\d{4}-\d{2})(?:-\d{2})?$")


class UnsupportedShape(ValueError):
    """The note has a `location:` value that the writer does not edit safely."""


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    path: Path | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Sample:
    day: date
    lat: float
    lon: float
    source: str


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def notify(title: str, body: str) -> None:
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(
            ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
            check=False,
            capture_output=True,
            timeout=10,
        )


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Frontmatter
# ---------------------------------------------------------------------------


def frontmatter_bounds(lines: list[str]) -> tuple[int, int] | None:
    """Return (start, end) line indexes of the frontmatter fences, or None."""
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return 0, i
    return None


def read_coordinates(text: str) -> tuple[float, float] | None:
    """Read `coordinates:` as `[lat, lon]` or as a two-item YAML list."""
    lines = text.split("\n")
    bounds = frontmatter_bounds(lines)
    if bounds is None:
        return None
    fm = lines[bounds[0] + 1 : bounds[1]]
    for i, line in enumerate(fm):
        m = _COORD_INLINE.match(line)
        if m:
            return float(m[1]), float(m[2])
        if _COORD_KEY.match(line):
            values = []
            for item in fm[i + 1 : i + 3]:
                n = _LIST_NUMBER.match(item)
                if n:
                    values.append(float(n[1]))
            if len(values) == 2:
                return values[0], values[1]
    return None


def _link_name(item: str) -> str | None:
    """Return the note name of the first link in a list item, without a folder path."""
    m = _LINK.search(item)
    return m[1].strip().split("/")[-1] if m else None


def _scalar_items(scalar: str) -> list[str]:
    """Split the value after `location:` into list-item texts.

    Raises UnsupportedShape for a block scalar (`>` or `|`), which the writer does
    not edit.
    """
    value = re.sub(r"\s+#.*$", "", scalar).strip()
    if value.startswith("#"):
        value = ""
    if not value:
        return []
    if value[0] in ">|":
        raise UnsupportedShape(f"block scalar: location: {value}")
    if value.startswith("[") and not value.startswith("[["):
        if not value.endswith("]"):
            raise UnsupportedShape(f"unclosed flow list: location: {value}")
        inner = value[1:-1].strip()
        return [item.strip() for item in inner.split(",") if item.strip()]
    return [value]


def add_location_links(text: str, links: list[str]) -> str:
    """Add each missing `[[link]]` to the `location:` list. Never remove one.

    An inline value (`location: "[[A]]"` or `location: ["[[A]]", "[[B]]"]`) becomes
    a block list. A link with a folder path counts as present. Raises
    UnsupportedShape for a note that the writer must not edit: CRLF line endings,
    or a block scalar.
    """
    if "\r\n" in text:
        raise UnsupportedShape("CRLF line endings")
    lines = text.split("\n")
    bounds = frontmatter_bounds(lines)
    if bounds is None:
        return text
    _, end = bounds
    key = next((i for i in range(1, end) if re.match(r"^location:", lines[i])), None)

    if key is None:
        new_items = [f'  - "[[{link}]]"' for link in links]
        if not new_items:
            return text
        return "\n".join(lines[:end] + ["location:", *new_items] + lines[end:])

    scalar_items = _scalar_items(lines[key][len("location:") :])
    items_end = key + 1
    while items_end < end and _LIST_ITEM.match(lines[items_end]):
        items_end += 1
    block_items = lines[key + 1 : items_end]
    if scalar_items and block_items:
        raise UnsupportedShape("location: has both an inline value and list items")

    indent = _LIST_ITEM.match(block_items[0])[1] if block_items else "  "
    item_lines = block_items or [f"{indent}- {item}" for item in scalar_items]
    present = {name for line in item_lines if (name := _link_name(line))}
    new_items = [f'{indent}- "[[{link}]]"' for link in links if link not in present]
    if not new_items:
        return text
    return "\n".join(lines[:key] + ["location:", *item_lines, *new_items] + lines[items_end:])


def update_last_visited(text: str, month: str) -> str:
    """Set `last_visited:` to month (`YYYY-MM`) when it is empty or older.

    The writer never moves the value back. A full date (`YYYY-MM-DD`) counts as its
    month. A note with no `last_visited:` key gets the key at the end of the
    frontmatter. Raises UnsupportedShape for CRLF line endings, a list value, or a
    value that is not a month or a date.
    """
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"not a YYYY-MM month: {month}")
    if "\r\n" in text:
        raise UnsupportedShape("CRLF line endings")
    lines = text.split("\n")
    bounds = frontmatter_bounds(lines)
    if bounds is None:
        return text
    _, end = bounds
    key = next((i for i in range(1, end) if re.match(r"^last_visited:", lines[i])), None)
    new_line = f"last_visited: {month}"
    if key is None:
        return "\n".join(lines[:end] + [new_line] + lines[end:])
    if key + 1 < end and _LIST_ITEM.match(lines[key + 1]):
        raise UnsupportedShape("last_visited: has list items")
    value = re.sub(r"\s+#.*$", "", lines[key][len("last_visited:") :]).strip()
    if value.startswith("#"):
        value = ""
    value = value.strip("\"'")
    if value:
        m = _MONTH_VALUE.match(value)
        if not m:
            raise UnsupportedShape(f"last_visited: {value}")
        if m[1] >= month:
            return text
    return "\n".join(lines[:key] + [new_line] + lines[key + 1 :])


def fill_coordinates(text: str, lat: float, lon: float) -> str:
    """Set an empty `coordinates:` to `[lat, lon]`. Never overwrite a value.

    Empty is `coordinates:` with no list items, or `coordinates: []`. A note with
    no `coordinates:` key is unchanged. Raises UnsupportedShape for CRLF line
    endings.
    """
    if "\r\n" in text:
        raise UnsupportedShape("CRLF line endings")
    lines = text.split("\n")
    bounds = frontmatter_bounds(lines)
    if bounds is None:
        return text
    _, end = bounds
    key = next((i for i in range(1, end) if re.match(r"^coordinates:", lines[i])), None)
    if key is None:
        return text
    value = re.sub(r"\s+#.*$", "", lines[key][len("coordinates:") :]).strip()
    if value.startswith("#"):
        value = ""
    if value not in ("", "[]"):
        return text
    if not value and key + 1 < end and _LIST_ITEM.match(lines[key + 1]):
        return text
    new_line = f"coordinates: [{lat:.4f}, {lon:.4f}]"
    return "\n".join(lines[:key] + [new_line] + lines[key + 1 :])


# ---------------------------------------------------------------------------
# Places and samples
# ---------------------------------------------------------------------------


def load_places(vault: Path) -> tuple[list[Place], Place | None]:
    """Return the atlas places with coordinates, and the Home place."""
    places = []
    for path in sorted((vault / "atlas").glob("*.md")):
        coords = read_coordinates(path.read_text(encoding="utf-8", errors="ignore"))
        if coords:
            places.append(Place(path.stem, *coords, path=path))
    home = None
    home_path = vault / HOME_NOTE
    if home_path.exists():
        coords = read_coordinates(home_path.read_text(encoding="utf-8", errors="ignore"))
        if coords:
            home = Place(HOME_LINK, *coords, path=home_path)
    return places, home


def phone_samples(path: Path) -> list[Sample]:
    try:
        rows = read_phone_log_lines(str(path))
    except OSError:
        return []
    return [Sample(ts.date(), lat, lon, "phone") for lat, lon, _alt, ts in rows]


def garmin_samples(lake: Path, first: date, last: date) -> list[Sample]:
    """Start positions of the Garmin activities between first and last (local dates)."""
    samples = []
    for year in range(first.year, last.year + 1):
        for path in sorted((lake / str(year)).glob("*.activity-*.json")):
            if path.name.endswith((".details.json", ".hrzones.json")):
                continue
            try:
                day = date.fromisoformat(path.name[:10])
            except ValueError:
                continue
            if not first <= day <= last:
                continue
            try:
                activity = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            lat, lon = activity.get("startLatitude"), activity.get("startLongitude")
            start = (activity.get("startTimeLocal") or "")[:10]
            if lat is None or lon is None:
                continue
            # The local start date wins over the file-name date when it parses.
            with contextlib.suppress(ValueError):
                day = date.fromisoformat(start)
            samples.append(Sample(day, float(lat), float(lon), "garmin"))
    return samples


def match_place(sample: Sample, places: list[Place], home: Place | None) -> Place | None:
    """Return the place for a sample, or None when no place is inside the radius."""
    if home and haversine_km(sample.lat, sample.lon, home.lat, home.lon) <= MATCH_RADIUS_KM:
        return home
    best = None
    for place in places:
        d = haversine_km(sample.lat, sample.lon, place.lat, place.lon)
        if d <= MATCH_RADIUS_KM and (best is None or d < best[0]):
            best = (d, place)
    return best[1] if best else None


def match(sample: Sample, places: list[Place], home: Place | None) -> str | None:
    """Return the link for a sample, or None when no place is inside the radius."""
    place = match_place(sample, places, home)
    return place.name if place else None


def visit_months(samples: list[Sample], places: list[Place], home: Place | None) -> dict[Path, str]:
    """Return {note path: newest YYYY-MM} for the matched places."""
    visits: dict[Path, str] = {}
    for sample in samples:
        place = match_place(sample, places, home)
        if place is None or place.path is None:
            continue
        month = sample.day.strftime("%Y-%m")
        if visits.get(place.path, "") < month:
            visits[place.path] = month
    return visits


def unresolved_name(lat: float, lon: float) -> str | None:
    """Return `<Place> <ISO3>` (or `<Place> <state>` in the USA) for a position."""
    import pycountry
    from geopy.exc import GeopyError
    from geopy.geocoders import Nominatim

    geolocator = Nominatim(user_agent="location-inserter-macos/1.0", timeout=10)
    try:
        result = geolocator.reverse(f"{lat}, {lon}", language="en", zoom=14)
    except (GeopyError, OSError):
        return None
    if not result or not result.raw.get("address"):
        return None
    addr = result.raw["address"]
    place = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("hamlet")
        or addr.get("municipality")
    )
    cc = (addr.get("country_code") or "").upper()
    if not place or not cc:
        return None
    place = _UNSAFE_LINK_CHARS.sub(" ", place).strip()
    if cc == "US":
        state = (addr.get("ISO3166-2-lvl4") or "").removeprefix("US-")
        return f"{place} {state or 'USA'}"
    country = pycountry.countries.get(alpha_2=cc)
    return f"{place} {country.alpha_3 if country else cc}"


def links_for_day(
    samples: list[Sample],
    places: list[Place],
    home: Place | None,
    geocode=None,
    pause_s: float = GEOCODE_PAUSE_S,
) -> list[str]:
    """Return the links for one day's samples, in order of first appearance."""
    return resolve_links(samples, places, home, geocode, pause_s)[0]


def resolve_links(
    samples: list[Sample],
    places: list[Place],
    home: Place | None,
    geocode=None,
    pause_s: float = GEOCODE_PAUSE_S,
) -> tuple[list[str], dict[str, tuple[float, float]]]:
    """Return the links for one day's samples, and the position of each geocoded link.

    The links are in order of first appearance. geocode defaults to
    unresolved_name, looked up at call time. Calls to it are at least pause_s
    apart.
    """
    geocode = geocode or unresolved_name
    links: list[str] = []
    positions: dict[str, tuple[float, float]] = {}
    unmatched: list[Sample] = []
    for sample in samples:
        name = match(sample, places, home)
        if name is None:
            if all(
                haversine_km(sample.lat, sample.lon, u.lat, u.lon) > MATCH_RADIUS_KM
                for u in unmatched
            ):
                unmatched.append(sample)
            continue
        if name not in links:
            links.append(name)
    for i, sample in enumerate(unmatched):
        if i:
            time.sleep(pause_s)
        name = geocode(sample.lat, sample.lon)
        if name and name not in links:
            links.append(name)
            positions[name] = (sample.lat, sample.lon)
    return links, positions


# ---------------------------------------------------------------------------
# Phone-log archive, git
# ---------------------------------------------------------------------------


def archive_phone_log(source: Path, archive: Path) -> int:
    """Append each phone-log line that the archive does not hold. Return the count."""
    try:
        new_lines = source.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    archive.parent.mkdir(parents=True, exist_ok=True)
    known = set(archive.read_text(encoding="utf-8").splitlines()) if archive.exists() else set()
    added = [line for line in new_lines if line.strip() and line not in known]
    if added:
        with archive.open("a", encoding="utf-8") as f:
            f.write("\n".join(added) + "\n")
    return len(added)


def load_written(path: Path) -> set[tuple[str, str]]:
    try:
        return {tuple(pair) for pair in json.loads(path.read_text())}
    except (OSError, ValueError, TypeError):
        return set()


def save_written(path: Path, written: set[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(written), indent=1))


def load_unresolved(path: Path) -> dict[str, tuple[float, float]]:
    try:
        data = json.loads(path.read_text())
        return {str(name): (float(pos[0]), float(pos[1])) for name, pos in data.items()}
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
        return {}


def save_unresolved(path: Path, unresolved: dict[str, tuple[float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: list(pos) for name, pos in sorted(unresolved.items())}
    path.write_text(json.dumps(data, indent=1))


def find_place_note(vault: Path, name: str) -> Path | None:
    """Return the note for a link name in atlas/ or at the vault root, or None."""
    for path in (vault / "atlas" / f"{name}.md", vault / f"{name}.md"):
        if path.is_file():
            return path
    return None


def has_uncommitted_changes(vault: Path, note: Path) -> bool:
    """True when the note has staged or unstaged changes, or git cannot tell."""
    result = subprocess.run(
        ["git", "-C", str(vault), "status", "--porcelain", "--", str(note.relative_to(vault))],
        capture_output=True,
        text=True,
    )
    return result.returncode != 0 or bool(result.stdout.strip())


def commit_changes(vault: Path, paths: list[Path], message: str) -> bool:
    rel = [str(p.relative_to(vault)) for p in paths]
    subprocess.run(["git", "-C", str(vault), "add", "--", *rel], check=True)
    staged = subprocess.run(["git", "-C", str(vault), "diff", "--cached", "--quiet", "--", *rel])
    if staged.returncode == 0:
        return False
    subprocess.run(
        ["git", "-C", str(vault), "commit", f"--author={GIT_AUTHOR}", "-m", message, "--", *rel],
        check=True,
        capture_output=True,
    )
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def write_note(
    note: Path, new_text: str, args: argparse.Namespace, touched: list[Path], to_commit: list[Path]
) -> bool:
    """Write the note unless this is a dry run. Return True when the note was written.

    A note with uncommitted edits gets the change but no commit, so the writer
    never commits a human edit under its own author.
    """
    touched.append(note)
    if args.dry_run:
        return False
    clean = args.no_commit or not has_uncommitted_changes(args.vault, note)
    note.write_text(new_text, encoding="utf-8")
    if clean:
        to_commit.append(note)
    else:
        log(f"  {note.name}: has uncommitted edits, not committed")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    ap.add_argument("--lake", type=Path, default=DEFAULT_LAKE)
    ap.add_argument("--phone-log", type=Path, default=Path(PHONE_LOG_PATH))
    ap.add_argument("--days", type=int, default=7, help="days ending today (default 7)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-commit", action="store_true")
    args = ap.parse_args(argv)

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_PATH, "w")  # noqa: SIM115 - held for the whole run
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another run holds the lock, exiting")
        return 0

    today = date.today()
    days = [today - timedelta(days=i) for i in range(args.days)][::-1]
    log(f"window {days[0]}..{days[-1]}{' [dry-run]' if args.dry_run else ''}")

    if not args.dry_run:
        added = archive_phone_log(args.phone_log, ARCHIVE_PATH)
        if added:
            log(f"archived {added} new phone-log line(s)")

    phone = phone_samples(args.phone_log)
    if not any(s.day == today for s in phone):
        log(f"no phone-log line for {today}")
        notify("Location Writer", f"The phone log has no position for {today}")

    samples = phone + garmin_samples(args.lake, days[0], days[-1])
    touched: list[Path] = []
    to_commit: list[Path] = []

    # Fill the coordinates of notes made from unresolved links before the places
    # load, so a filled note matches in this run.
    unresolved = load_unresolved(UNRESOLVED_PATH)
    filled_names: set[str] = set()
    visited_names: set[str] = set()
    for name, (lat, lon) in sorted(unresolved.items()):
        path = find_place_note(args.vault, name)
        if path is None:
            continue
        text = path.read_text(encoding="utf-8")
        if read_coordinates(text) is not None:
            del unresolved[name]
            continue
        try:
            new_text = fill_coordinates(text, lat, lon)
        except UnsupportedShape as e:
            log(f"  {path.name}: coordinates skipped, {e}")
            continue
        if new_text == text:
            log(f"  {path.name}: coordinates not filled, no empty coordinates: key")
            continue
        log(f"  {path.name}: coordinates [{lat:.4f}, {lon:.4f}]")
        filled_names.add(path.stem)
        if write_note(path, new_text, args, touched, to_commit):
            del unresolved[name]

    places, home = load_places(args.vault)
    log(f"{len(places)} atlas places, home {'set' if home else 'NOT SET'}")

    written = load_written(WRITTEN_PATH)
    for day in days:
        note = args.vault / "daily-notes" / f"{day.isoformat()}.md"
        day_samples = [s for s in samples if s.day == day]
        if not note.exists() or not day_samples:
            continue
        key = day.isoformat()
        day_links, positions = resolve_links(day_samples, places, home)
        links = [link for link in day_links if (key, link) not in written]
        if not links:
            continue
        text = note.read_text(encoding="utf-8")
        try:
            new_text = add_location_links(text, links)
        except UnsupportedShape as e:
            log(f"  {note.name}: skipped, {e}")
            continue
        if new_text == text:
            written.update((key, link) for link in links)
            continue
        added = [link for link in links if f"[[{link}]]" not in text]
        log(f"  {note.name}: add {', '.join(added)}")
        if write_note(note, new_text, args, touched, to_commit):
            written.update((key, link) for link in links)
            for link in added:
                if link in positions and find_place_note(args.vault, link) is None:
                    unresolved.setdefault(link, positions[link])

    window = [s for s in samples if days[0] <= s.day <= days[-1]]
    for path, month in sorted(visit_months(window, places, home).items()):
        text = path.read_text(encoding="utf-8")
        try:
            new_text = update_last_visited(text, month)
        except UnsupportedShape as e:
            log(f"  {path.name}: last_visited skipped, {e}")
            continue
        if new_text == text:
            continue
        log(f"  {path.name}: last_visited {month}")
        visited_names.add(path.stem)
        write_note(path, new_text, args, touched, to_commit)

    if not args.dry_run:
        save_written(WRITTEN_PATH, written)
        save_unresolved(UNRESOLVED_PATH, unresolved)
    if not touched:
        log("no changes")
        return 0
    if args.dry_run:
        log(f"dry run: {len(set(touched))} note(s) would change")
        return 0
    if args.no_commit or not to_commit:
        return 0
    to_commit = list(dict.fromkeys(to_commit))
    daily = [p.stem for p in to_commit if p.parent.name == "daily-notes"]
    visited = [p.stem for p in to_commit if p.stem in visited_names]
    filled = [p.stem for p in to_commit if p.stem in filled_names]
    parts = []
    if daily:
        parts.append(f"daily-note places {', '.join(daily)}")
    if visited:
        parts.append(f"last_visited {', '.join(visited)}")
    if filled:
        parts.append(f"coordinates {', '.join(filled)}")
    message = f"location-writer: {'; '.join(parts)}\n\nAutomated by location-inserter"
    try:
        if commit_changes(args.vault, to_commit, message):
            log(f"committed {len(to_commit)} note(s)")
    except subprocess.CalledProcessError as e:
        log(f"commit failed: {e}")
        notify("Location Writer", "The vault commit failed; see location-writer.log")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
