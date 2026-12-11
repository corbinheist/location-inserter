#!/usr/bin/env python3
"""Print the current position in the atlas `coordinates:` format, for insertion at cursor."""

import subprocess
import sys

from location import get_location


def format_atlas_coordinates(lat, lon):
    """Return `[lat, lon]` with 5 decimals (about 1 m), the format of the atlas notes."""
    # Adding 0.0 turns a rounded -0.0 into 0.0, so the output never shows "-0.00000".
    return f"[{round(lat, 5) + 0.0:.5f}, {round(lon, 5) + 0.0:.5f}]"


def main():
    try:
        position = get_location()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    print(format_atlas_coordinates(position.lat, position.lon))


if __name__ == "__main__":
    main()
