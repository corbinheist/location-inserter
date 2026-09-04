#!/usr/bin/env python3
"""On-demand: get current location and push it into every configured signature."""

import subprocess
import sys

import signature_pipeline
from location import get_location, reverse_geocode


def main() -> int:
    try:
        lat, lon, alt = get_location()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error getting location: {e}", file=sys.stderr)
        return 1

    place = reverse_geocode(lat, lon)
    results = signature_pipeline.update_all(lat, lon, alt, place)

    failed = False
    for email, status in results:
        print(f"  {email}: {status}")
        if status != "ok":
            failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
