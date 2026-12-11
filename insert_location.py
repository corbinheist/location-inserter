#!/usr/bin/env python3
"""Get current GPS location and print the signature block for insertion at cursor."""

import os
import subprocess
import sys
import tomllib

from location import format_location_line, get_location, reverse_geocode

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


def format_signature_lines(lat, lon, alt, place, identity):
    """Return the full signature block, or only the location line when no identity is set."""
    location_line = format_location_line(lat, lon, alt, place)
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
        position = get_location()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    place = reverse_geocode(position.lat, position.lon)
    if place is None:
        print("status: no place name, because geocoding failed", file=sys.stderr)
    for line in format_signature_lines(position.lat, position.lon, position.alt, place, identity):
        print(line)


if __name__ == "__main__":
    main()
