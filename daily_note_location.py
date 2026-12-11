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
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from location import PHONE_LOG_PATH, read_phone_log_lines

DEFAULT_VAULT = Path.home() / "git" / "corbin-vault"
DEFAULT_LAKE = Path.home() / "git" / "health-ledger" / "data" / "lake" / "raw" / "garmin" / "api"
ARCHIVE_PATH = Path.home() / ".local" / "share" / "location-inserter" / "phone-log.txt"
LOCK_PATH = Path.home() / ".local" / "state" / "location-inserter-writer.lock"
HOME_NOTE = Path("home") / "Home.md"
HOME_LINK = "Home"
MATCH_RADIUS_KM = 25.0
GIT_AUTHOR = "Location Writer <location-writer@automation.local>"

_COORD_INLINE = re.compile(r"^coordinates:\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]\s*$")
_COORD_KEY = re.compile(r"^coordinates:\s*$")
_LIST_NUMBER = re.compile(r"^\s+-\s*(-?[\d.]+)\s*$")
_LINK = re.compile(r"\[\[([^\]|#]+)")


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float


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


def add_location_links(text: str, links: list[str]) -> str:
    """Add each missing `[[link]]` to the `location:` list. Never remove one."""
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

    scalar = lines[key][len("location:") :].strip()
    items_end = key + 1
    while items_end < end and re.match(r"^\s+-\s", lines[items_end]):
        items_end += 1
    item_lines = lines[key + 1 : items_end]
    if scalar:
        item_lines = [f"  - {scalar}", *item_lines]

    present = {m.strip() for line in item_lines for m in _LINK.findall(line)}
    new_items = [f'  - "[[{link}]]"' for link in links if link not in present]
    if not new_items:
        return text
    return "\n".join(lines[:key] + ["location:", *item_lines, *new_items] + lines[items_end:])


# ---------------------------------------------------------------------------
# Places and samples
# ---------------------------------------------------------------------------


def load_places(vault: Path) -> tuple[list[Place], Place | None]:
    """Return the atlas places with coordinates, and the Home place."""
    places = []
    for path in sorted((vault / "atlas").glob("*.md")):
        coords = read_coordinates(path.read_text(encoding="utf-8", errors="ignore"))
        if coords:
            places.append(Place(path.stem, *coords))
    home = None
    home_path = vault / HOME_NOTE
    if home_path.exists():
        coords = read_coordinates(home_path.read_text(encoding="utf-8", errors="ignore"))
        if coords:
            home = Place(HOME_LINK, *coords)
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


def match(sample: Sample, places: list[Place], home: Place | None) -> str | None:
    """Return the link for a sample, or None when no place is inside the radius."""
    if home and haversine_km(sample.lat, sample.lon, home.lat, home.lon) <= MATCH_RADIUS_KM:
        return home.name
    best = None
    for place in places:
        d = haversine_km(sample.lat, sample.lon, place.lat, place.lon)
        if d <= MATCH_RADIUS_KM and (best is None or d < best[0]):
            best = (d, place.name)
    return best[1] if best else None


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
    if cc == "US":
        state = (addr.get("ISO3166-2-lvl4") or "").removeprefix("US-")
        return f"{place} {state}".strip()
    country = pycountry.countries.get(alpha_2=cc)
    return f"{place} {country.alpha_3 if country else cc}"


def links_for_day(
    samples: list[Sample], places: list[Place], home: Place | None, geocode=unresolved_name
) -> list[str]:
    """Return the links for one day's samples, in order of first appearance."""
    links: list[str] = []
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
    for sample in unmatched:
        name = geocode(sample.lat, sample.lon)
        if name and name not in links:
            links.append(name)
    return links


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    ap.add_argument("--lake", type=Path, default=DEFAULT_LAKE)
    ap.add_argument("--phone-log", type=Path, default=Path(PHONE_LOG_PATH))
    ap.add_argument("--days", type=int, default=3, help="days ending today (default 3)")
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
    places, home = load_places(args.vault)
    log(f"{len(places)} atlas places, home {'set' if home else 'NOT SET'}")

    touched: list[Path] = []
    for day in days:
        note = args.vault / "daily-notes" / f"{day.isoformat()}.md"
        day_samples = [s for s in samples if s.day == day]
        if not note.exists() or not day_samples:
            continue
        links = links_for_day(day_samples, places, home)
        text = note.read_text(encoding="utf-8")
        new_text = add_location_links(text, links)
        if new_text == text:
            continue
        log(f"  {note.name}: add {', '.join(links)}")
        if not args.dry_run:
            note.write_text(new_text, encoding="utf-8")
        touched.append(note)

    if not touched:
        log("no changes")
        return 0
    if not args.dry_run and not args.no_commit:
        names = ", ".join(p.stem for p in touched)
        message = f"location-writer: daily-note places {names}\n\nAutomated by location-inserter"
        if commit_changes(args.vault, touched, message):
            log(f"committed {len(touched)} note(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
