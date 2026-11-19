"""Shared GPS + reverse-geocoding helpers."""

import os
import re
import subprocess
import sys
from datetime import datetime

# The phone appends its position to this file, and Dropbox copies the file to the Mac.
PHONE_LOG_PATH = os.path.expanduser("~/Dropbox/location.txt")

_NUMBER = r"-?\d+(?:\.\d+)?"
_PHONE_LOG_LINE = re.compile(
    rf"^(?P<timestamp>\S+?)\s*LAT:\s*(?P<lat>{_NUMBER})\s*LON:\s*(?P<lon>{_NUMBER})"
    rf"\s*ALT:\s*(?P<alt>{_NUMBER})?\s*PLACE:"
)


def _get_helper_location():
    """Get location from the Swift helper binary. Returns (lat, lon, alt)."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    helper = os.path.join(script_dir, "LocationInserter.app", "Contents", "MacOS", "get_location")

    if not os.path.exists(helper):
        raise RuntimeError(f"Location helper not found: {helper}")

    result = subprocess.run([helper], capture_output=True, text=True, timeout=30)

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Location helper failed")

    parts = result.stdout.strip().split(",")
    if len(parts) != 3:
        raise RuntimeError(f"Unexpected helper output: {result.stdout.strip()}")

    return float(parts[0]), float(parts[1]), float(parts[2])


def read_phone_log(path=PHONE_LOG_PATH):
    """Read the last position in the phone log. Returns (lat, lon, alt, timestamp).

    The phone appends one line for each position, with no separator between the fields:
    <ISO 8601 timestamp>LAT: <degrees>LON: <degrees>ALT: <metres>PLACE: <text>
    Lines without the LAT, LON, and ALT labels are skipped, because the field
    boundaries in such a line are ambiguous. The PLACE text is not used: the caller
    reverse-geocodes the coordinates.
    """
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    for line in reversed(lines):
        match = _PHONE_LOG_LINE.match(line.strip())
        if not match:
            continue
        try:
            timestamp = datetime.fromisoformat(match["timestamp"])
        except ValueError:
            continue
        alt = float(match["alt"]) if match["alt"] else None
        return float(match["lat"]), float(match["lon"]), alt, timestamp

    raise RuntimeError(f"No labelled position line in {path}")


def get_location():
    """Get the current location. Returns (lat, lon, alt).

    The Swift helper is the first source. When the helper gives no position, the
    last position in the phone log is the second source, and a status line on
    stderr gives the reason and the age of that position.
    """
    try:
        return _get_helper_location()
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
        return lat, lon, alt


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
    """Reverse-geocode coordinates via Nominatim. Returns place name or fallback."""
    try:
        from geopy.geocoders import Nominatim

        geolocator = Nominatim(user_agent="location-inserter-macos/1.0")
        result = geolocator.reverse(f"{lat}, {lon}", language="en")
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
    except Exception:
        pass
    return "Geocoding unavailable"


def format_coordinate(value, pos_suffix, neg_suffix):
    """Format a coordinate value with direction suffix."""
    suffix = pos_suffix if value >= 0 else neg_suffix
    return f"{abs(value):.2f}{suffix}"


def format_location_line(lat, lon, alt, place):
    """Return the one-line location string used in signatures and at-cursor output."""
    lat_str = format_coordinate(lat, "°N", "°S")
    lon_str = format_coordinate(lon, "°E", "°W")
    alt_str = f"{alt:.2f}m" if alt is not None else "N/A"
    return f"{lat_str}, {lon_str}, {alt_str} | {place}"
