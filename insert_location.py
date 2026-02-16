#!/usr/bin/env python3
"""Get current GPS location and reverse-geocode it for insertion into emails."""

import os
import subprocess
import sys


def get_location():
    """Get location from the Swift helper binary. Returns (lat, lon, alt)."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    helper = os.path.join(
        script_dir, "LocationInserter.app", "Contents", "MacOS", "get_location"
    )

    if not os.path.exists(helper):
        raise RuntimeError(f"Location helper not found: {helper}")

    result = subprocess.run(
        [helper], capture_output=True, text=True, timeout=20
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Location helper failed")

    parts = result.stdout.strip().split(",")
    if len(parts) != 3:
        raise RuntimeError(f"Unexpected helper output: {result.stdout.strip()}")

    return float(parts[0]), float(parts[1]), float(parts[2])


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


def main():
    try:
        lat, lon, alt = get_location()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    lat_str = format_coordinate(lat, "°N", "°S")
    lon_str = format_coordinate(lon, "°E", "°W")
    alt_str = f"{alt:.2f}m" if alt is not None else "N/A"

    place = reverse_geocode(lat, lon)

    print(f"{lat_str}, {lon_str}, {alt_str}")
    print(f"Location: {place}")


if __name__ == "__main__":
    main()
