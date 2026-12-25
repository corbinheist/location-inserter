#!/usr/bin/env python3
"""Get current GPS, DSM, or in-flight ADS-B location and print the signature block."""

import os
import subprocess
import sys
import tomllib

from location import LocationConfig, format_location_line, get_location, reverse_geocode

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
IDENTITY_PATH = os.path.join(REPO_DIR, "identity.toml")


def load_identity(path=IDENTITY_PATH):
    """Read name/phone/email from identity.toml. Returns None when the file is absent."""
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        data = tomllib.load(f)
    missing = [key for key in ("name", "phone", "email") if not data.get(key)]
    if missing:
        raise RuntimeError(f"identity.toml missing keys: {', '.join(missing)}")
    return {"name": data["name"], "phone": data["phone"], "email": data["email"]}


def load_config(path=IDENTITY_PATH) -> LocationConfig:
    """Read optional elevation and flight-tracking settings from identity.toml and env."""
    data = {}
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = tomllib.load(f)
    elevation_url = (
        os.environ.get("LOCATION_INSERTER_ELEVATION_URL", "").strip()
        or str(data.get("elevation_url", "")).strip()
        or None
    )
    raw_cals = data.get("flight_calendars") or []
    calendars = tuple(str(c).strip() for c in raw_cals if str(c).strip())
    buffer_min = int(data.get("flight_window_buffer_minutes", 45))
    return LocationConfig(
        elevation_url=elevation_url,
        fr24_keychain_service=str(data.get("fr24_keychain_service", "fr24-api")).strip(),
        fr24_keychain_account=str(data.get("fr24_keychain_account", "location-inserter")).strip(),
        flight_calendars=calendars,
        flight_window_buffer_minutes=buffer_min,
        enable_flight_lookup=bool(data.get("enable_flight_lookup", True)),
    )


def format_signature_lines(lat, lon, alt, place, identity, flight_level=None):
    """Return the full signature block, or only the location line when no identity is set."""
    location_line = format_location_line(lat, lon, alt, place, flight_level=flight_level)
    if identity is None:
        return [location_line]
    return [
        "---",
        identity["name"],
        location_line,
        f"{identity['phone']} | {identity['email']}",
    ]


def main():
    try:
        identity = load_identity()
        config = load_config()
        position = get_location(config=config)
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if position.source == "adsb" and position.flight:
        place = f"{position.flight} {position.route}" if position.route else position.flight
    else:
        place = reverse_geocode(position.lat, position.lon)
        if place is None:
            print("status: no place name from geocoding", file=sys.stderr)
    for line in format_signature_lines(
        position.lat,
        position.lon,
        position.alt,
        place,
        identity,
        flight_level=position.flight_level,
    ):
        print(line)


if __name__ == "__main__":
    main()
