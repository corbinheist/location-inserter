"""Shared GPS, DSM elevation, in-flight ADS-B, and reverse-geocoding helpers."""

import json
import math
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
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

# Maximum age of an ADS-B position returned by Flightradar24.
ADSB_MAX_AGE = timedelta(minutes=30)

FEET_TO_METERS = 0.3048
FLIGHT_LEVEL_MIN_FEET = 10000

FR24_LIVE_FULL_URL = "https://fr24api.flightradar24.com/api/live/flight-positions/full"
USER_AGENT = "location-inserter/1.0"

# Match IATA flight numbers in calendar titles such as:
# - "Flight to Seattle (FI 681)"
# - "Flight AS123"
# - "FI681 KEF-SEA"
_PAREN_FLIGHT_RE = re.compile(r"\(\s*([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\s*\)")
_KEYWORD_FLIGHT_RE = re.compile(
    r"(?i:\b(?:flight|fly)\b).*?\b([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\b"
)
_ROUTE_FLIGHT_RE = re.compile(
    r"\b([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\b(?=.*\b[A-Z]{3}\s*(?:->|[-–—>→])\s*[A-Z]{3}\b)"
)


@dataclass(frozen=True)
class LocationConfig:
    """Optional runtime settings loaded from identity.toml or environment variables."""

    elevation_url: str | None = None
    fr24_keychain_service: str = "fr24-api"
    fr24_keychain_account: str = "location-inserter"
    flight_calendars: tuple[str, ...] = ()
    flight_window_buffer_minutes: int = 45
    enable_flight_lookup: bool = True


@dataclass(frozen=True)
class Position:
    """One position and where it came from.

    source is "mac" (the Swift helper), "phone" (the phone log), or "adsb"
    (Flightradar24 live position during an active flight).
    fix_time is timezone-aware. alt and accuracy_m are None when unknown.
    """

    lat: float
    lon: float
    alt: float | None
    source: str
    fix_time: datetime
    accuracy_m: float | None
    flight: str | None = None
    route: str | None = None
    flight_level: int | None = None

    def age(self, now: datetime | None = None) -> timedelta:
        """Return the time since the fix. A fix time in the future gives zero."""
        now = now or datetime.now(UTC)
        return max(timedelta(0), now - self.fix_time)


def parse_flight_number(title: str) -> str | None:
    """Extract a normalized IATA flight designator (e.g. 'FI681') from a calendar title."""
    if not title:
        return None
    for pattern in (_PAREN_FLIGHT_RE, _ROUTE_FLIGHT_RE):
        match = pattern.search(title)
        if match:
            return f"{match.group(1).upper()}{match.group(2)}"
    kw_match = _KEYWORD_FLIGHT_RE.search(title)
    if kw_match:
        return f"{kw_match.group(1)}{kw_match.group(2)}"
    return None


def get_active_calendar_flights(
    calendars: tuple[str, ...] = (),
    buffer_minutes: int = 45,
) -> list[str]:
    """Return deduplicated flight numbers from macOS Calendar events active right now."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    helper = os.path.join(
        script_dir, "LocationInserter.app", "Contents", "MacOS", "get_active_flight"
    )
    if not os.path.exists(helper):
        return []

    cmd = [helper, "--buffer-minutes", str(buffer_minutes)]
    for cal_name in calendars:
        cmd.extend(["--calendar", cal_name])

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0 or not result.stdout.strip():
        return []

    try:
        events = json.loads(result.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(events, list):
        return []

    flights: list[str] = []
    seen: set[str] = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        code = parse_flight_number(str(event.get("title", "")))
        if code and code not in seen:
            seen.add(code)
            flights.append(code)
    return flights


def read_fr24_token(
    service: str = "fr24-api",
    account: str = "location-inserter",
) -> str | None:
    """Read the Flightradar24 API token from FR24_API_TOKEN or macOS login Keychain."""
    env_token = os.environ.get("FR24_API_TOKEN", "").strip()
    if env_token:
        return env_token
    if not service:
        return None
    try:
        proc = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                account,
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    token = proc.stdout.strip()
    return token or None


def _parse_iso_utc(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def fetch_fr24_flight_position(
    flight_number: str,
    token: str,
    timeout: float = 4.0,
    now: datetime | None = None,
) -> Position | None:
    """Query Flightradar24 live flight positions and return an airborne Position, or None."""
    query = urllib.parse.urlencode({"flights": flight_number})
    req = urllib.request.Request(
        f"{FR24_LIVE_FULL_URL}?{query}",
        headers={
            "Accept": "application/json",
            "Accept-Version": "v1",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None

    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list) or not items:
        return None

    ref_now = now or datetime.now(UTC)
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
            alt_ft = float(item["alt"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(alt_ft)):
            continue
        if alt_ft <= 0:
            continue
        fix_time = _parse_iso_utc(item.get("timestamp"))
        if fix_time is None or ref_now - fix_time > ADSB_MAX_AGE:
            continue

        alt_m = alt_ft * FEET_TO_METERS
        flight_level = round(alt_ft / 100.0) if alt_ft >= FLIGHT_LEVEL_MIN_FEET else None
        flight_code = str(item.get("flight") or flight_number).strip().upper()
        orig = str(item.get("orig_iata") or "").strip().upper()
        dest = str(item.get("dest_iata") or "").strip().upper()
        route = f"{orig}-{dest}" if orig and dest else None
        return Position(
            lat=lat,
            lon=lon,
            alt=alt_m,
            source="adsb",
            fix_time=fix_time,
            accuracy_m=None,
            flight=flight_code,
            route=route,
            flight_level=flight_level,
        )
    return None


def get_inflight_position(config: LocationConfig | None = None) -> Position | None:
    """Return a live ADS-B Position when an active flight is on the calendar, else None."""
    cfg = config or LocationConfig()
    if not cfg.enable_flight_lookup:
        return None
    flights = get_active_calendar_flights(
        calendars=cfg.flight_calendars,
        buffer_minutes=cfg.flight_window_buffer_minutes,
    )
    if not flights:
        return None
    token = read_fr24_token(cfg.fr24_keychain_service, cfg.fr24_keychain_account)
    if not token:
        print(
            f"status: active flight {flights[0]} on calendar, but no Flightradar24 API token",
            file=sys.stderr,
        )
        return None
    for flight_no in flights:
        pos = fetch_fr24_flight_position(flight_no, token)
        if pos is not None:
            label = f"{pos.flight} {pos.route}" if pos.route else pos.flight
            print(f"status: in flight via ADS-B ({label})", file=sys.stderr)
            return pos
    return None


def fetch_elevation(
    lat: float, lon: float, elevation_url: str, timeout: float = 2.0
) -> float | None:
    """Query a DSM point elevation endpoint and return elevation_msl_m, or None on error."""
    if not elevation_url:
        return None
    try:
        parsed = urllib.parse.urlsplit(elevation_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return None
        query = urllib.parse.urlencode({"lat": f"{lat:.6f}", "lon": f"{lon:.6f}"})
        sep = "&" if "?" in elevation_url else "?"
        req = urllib.request.Request(
            f"{elevation_url}{sep}{query}",
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("elevation_msl_m")
    if value is None:
        return None
    try:
        elev = float(value)
    except (TypeError, ValueError):
        return None
    return elev if math.isfinite(elev) else None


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


def _enrich_ground_altitude(position: Position, config: LocationConfig | None) -> Position:
    """Fill a missing ground altitude from the configured DSM elevation endpoint."""
    if position.alt is not None:
        return position
    elevation_url = (
        (config.elevation_url if config else None)
        or os.environ.get("LOCATION_INSERTER_ELEVATION_URL", "").strip()
        or None
    )
    if not elevation_url:
        return position
    elev = fetch_elevation(position.lat, position.lon, elevation_url)
    if elev is None:
        return position
    return replace(position, alt=elev)


def get_location(config: LocationConfig | None = None):
    """Get the current position. Returns a Position.

    When config enables flight lookup and an active flight is airborne on
    Flightradar24, that live ADS-B position is returned first.

    Otherwise, the Swift helper is the first ground source. When the helper gives
    no position, the last position in the phone log is the second source, and a
    status line on stderr gives the reason and the age of that position.

    When the macOS fix is older than STALE_AFTER, the phone log is also read, and
    the newer of the two positions is used. When the resulting ground position
    has no altitude and an elevation_url is configured, the DSM endpoint fills it.
    """
    if config is not None:
        inflight = get_inflight_position(config)
        if inflight is not None:
            return inflight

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
        return _enrich_ground_altitude(Position(lat, lon, alt, "phone", timestamp, None), config)

    if position.age() <= STALE_AFTER:
        return _enrich_ground_altitude(position, config)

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
        return _enrich_ground_altitude(Position(lat, lon, alt, "phone", timestamp, None), config)
    print(f"status: {mac_note}", file=sys.stderr)
    return _enrich_ground_altitude(position, config)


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


def format_location_line(lat, lon, alt, place, flight_level=None):
    """Return the one-line location string for the at-cursor output.

    When alt is None (no valid altitude), the line has no altitude part.
    When flight_level is set (for example 370), altitude prints in whole metres
    with the flight level suffix: '11278m (FL370)'.
    When place is None (geocoding failed), the line has no place part.
    """
    parts = [format_coordinate(lat, "°N", "°S"), format_coordinate(lon, "°E", "°W")]
    if alt is not None:
        if flight_level is not None:
            parts.append(f"{round(alt)}m (FL{flight_level:03d})")
        else:
            parts.append(f"{alt:.2f}m")
    line = ", ".join(parts)
    return f"{line} | {place}" if place else line
