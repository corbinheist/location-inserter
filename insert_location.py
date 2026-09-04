#!/usr/bin/env python3
"""Get current GPS location and reverse-geocode it for insertion into emails."""

import subprocess
import sys

from location import format_location_lines, get_location, reverse_geocode


def main():
    try:
        lat, lon, alt = get_location()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    place = reverse_geocode(lat, lon)
    for line in format_location_lines(lat, lon, alt, place):
        print(line)


if __name__ == "__main__":
    main()
