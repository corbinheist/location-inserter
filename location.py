"""Shared GPS + reverse-geocoding helpers."""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# The phone appends its position to this file, and Dropbox copies the file to the Mac.
PHONE_LOG_PATH = os.path.expanduser("~/Dropbox/location.txt")

_NUMBER = r"-?\d+(?:\.\d+)?"
_PHONE_LOG_LINE = re.compile(
    rf"^(?P<timestamp>\S+?)\s*LAT:\s*(?P<lat>{_NUMBER})\s*LON:\s*(?P<lon>{_NUMBER})"
    rf"\s*ALT:\s*(?P<alt>{_NUMBER})?\s*PLACE:"
)


# A macOS fix older than this gets a status line on stderr.
STALE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class Position:
    """One position and where it came from.

    source is "mac" (the Swift helper) or "phone" (the phone log).
    fix_time is timezone-aware. alt and accuracy_m are None when unknown.
    """

    lat: float
    lon: float
    alt: float | None
    source: str
    fix_time: datetime
    accuracy_m: float | None

    def age(self, now: datetime | None = None) -> timedelta:
        """Return the time since the fix. A fix time in the future gives zero."""
        now = now or datetime.now(UTC)
        return max(timedelta(0), now - self.fix_time)


def _parse_helper_output(text):
    """Parse `lat,lon,alt,fix_epoch,h_accuracy` from the helper. alt can be empty."""
    parts = text.strip().split(",")
    if len(parts) != 5:
        raise RuntimeError(f"Unexpected helper output: {text.strip()}")
    try:
        lat, lon = float(parts[0]), float(parts[1])
        alt = float(parts[2]) if parts[2] else None
        fix_time = datetime.fromtimestamp(float(parts[3]), UTC)
        accuracy_m = float(parts[4])
    except ValueError as e:
        raise RuntimeError(f"Unexpected helper output: {text.strip()}") from e
    return Position(lat, lon, alt, "mac", fix_time, accuracy_m)


def _get_helper_location():
    """Get the position from the Swift helper binary. Returns a Position."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    helper = os.path.join(script_dir, "LocationInserter.app", "Contents", "MacOS", "get_location")

    if not os.path.exists(helper):
        raise RuntimeError(f"Location helper not found: {helper}")

    result = subprocess.run([helper], capture_output=True, text=True, timeout=30)

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Location helper failed")

    return _parse_helper_output(result.stdout)


def read_phone_log_lines(path=PHONE_LOG_PATH):
    """Read every labelled position in the phone log, oldest first.

    Returns a list of (lat, lon, alt, timestamp). The phone appends one line for
    each position, with no separator between the fields:
    <ISO 8601 timestamp>LAT: <degrees>LON: <degrees>ALT: <metres>PLACE: <text>
    Lines without the LAT, LON, and ALT labels are skipped, because the field
    boundaries in such a line are ambiguous. The PLACE text is not used: the caller
    reverse-geocodes the coordinates. A timestamp with no offset is local time.
    """
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    rows = []
    for line in lines:
        match = _PHONE_LOG_LINE.match(line.strip())
        if not match:
            continue
        try:
            timestamp = datetime.fromisoformat(match["timestamp"])
        except ValueError:
            continue
        if timestamp.tzinfo is None:
            # A timestamp with no offset is local time. Make it timezone-aware.
            timestamp = timestamp.astimezone()
        alt = float(match["alt"]) if match["alt"] else None
        rows.append((float(match["lat"]), float(match["lon"]), alt, timestamp))
    return rows


def read_phone_log(path=PHONE_LOG_PATH):
    """Read the last position in the phone log. Returns (lat, lon, alt, timestamp)."""
    rows = read_phone_log_lines(path)
    if not rows:
        raise RuntimeError(f"No labelled position line in {path}")
    return rows[-1]


def get_location():
    """Get the current position. Returns a Position.

    The Swift helper is the first source. When the helper gives no position, the
    last position in the phone log is the second source, and a status line on
    stderr gives the reason and the age of that position.

    When the macOS fix is older than STALE_AFTER, the phone log is also read, and
    the newer of the two positions is used. A status line gives the source and
    the age.
    """
    try:
        position = _get_helper_location()
    except (RuntimeError, subprocess.TimeoutExpired) as helper_error:
        try:
            lat, lon, alt, timestamp = read_phone_log()
        except (OSError, RuntimeError) as log_error:
            raise RuntimeError(
                f"{helper_error}. Phone log fallback failed: {log_error}"
            ) from helper_error
        # The helper error can hold several lines. The last line gives the cause.
        cause = (str(helper_error).splitlines() or ["no detail"])[-1]
        print(
            f"status: no position from macOS ({cause}); "
            f"using the phone log position from {timestamp.isoformat()} "
            f"({_format_age(timestamp)} old)",
            file=sys.stderr,
        )
        return Position(lat, lon, alt, "phone", timestamp, None)

    if position.age() <= STALE_AFTER:
        return position

    mac_note = (
        f"the macOS position is from {position.fix_time.isoformat()} "
        f"({_format_age(position.fix_time)} old)"
    )
    try:
        lat, lon, alt, timestamp = read_phone_log()
    except (OSError, RuntimeError):
        timestamp = None
    if timestamp is not None and timestamp > position.fix_time:
        print(
            f"status: {mac_note}; using the newer phone log position from "
            f"{timestamp.isoformat()} ({_format_age(timestamp)} old)",
            file=sys.stderr,
        )
        return Position(lat, lon, alt, "phone", timestamp, None)
    print(f"status: {mac_note}", file=sys.stderr)
    return position


def _format_age(timestamp):
    """Return the age of a timestamp as text, for example '2 h 5 min'."""
    now = datetime.now(timestamp.tzinfo)
    minutes = max(0, int((now - timestamp).total_seconds() // 60))
    days, rem = divmod(minutes, 1440)
    hours, mins = divmod(rem, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {mins} min"
    return f"{mins} min"


def reverse_geocode(lat, lon):
    """Reverse-geocode coordinates via Nominatim. Returns "City, Country", or None.

    A network or geocoder failure gives None. Other errors, for example a
    missing geopy package, are raised.
    """
    from geopy.exc import GeopyError
    from geopy.geocoders import Nominatim

    geolocator = Nominatim(user_agent="location-inserter-macos/1.0")
    try:
        result = geolocator.reverse(f"{lat}, {lon}", language="en")
    except (GeopyError, OSError):
        return None
    if result and result.raw.get("address"):
        addr = result.raw["address"]
        city = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("hamlet")
            or addr.get("county")
        )
        country = addr.get("country")
        parts = [p for p in (city, country) if p]
        if parts:
            return ", ".join(parts)
    return None


def format_coordinate(value, pos_suffix, neg_suffix):
    """Format a coordinate value with direction suffix."""
    suffix = pos_suffix if value >= 0 else neg_suffix
    return f"{abs(value):.2f}{suffix}"


def format_location_line(lat, lon, alt, place):
    """Return the one-line location string for the at-cursor output.

    When alt is None (no valid altitude), the line has no altitude part.
    When place is None (geocoding failed), the line has no place part.
    """
    parts = [format_coordinate(lat, "°N", "°S"), format_coordinate(lon, "°E", "°W")]
    if alt is not None:
        parts.append(f"{alt:.2f}m")
    line = ", ".join(parts)
    return f"{line} | {place}" if place else line
