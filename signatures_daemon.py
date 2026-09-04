#!/usr/bin/env python3
"""Polling entry point — keeps Gmail signatures in sync with current location.

Run by a launchd LaunchAgent every ~20 minutes. Cheap by default: only hits the
Gmail API when the geocoded city changes or the cached state is older than 24h.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import signature_pipeline
from location import get_location, reverse_geocode

STATE_DIR = Path.home() / ".cache" / "location-inserter"
STATE_FILE = STATE_DIR / "last_state.json"
LOG_FILE = Path.home() / "Library" / "Logs" / "location-inserter.log"
REFRESH_INTERVAL = timedelta(hours=24)


def _setup_logging() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("location-inserter")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        fh = logging.FileHandler(LOG_FILE)
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


def _load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _needs_update(state: dict, place: str) -> tuple[bool, str]:
    if state.get("place") != place:
        return True, f"place changed: {state.get('place')!r} -> {place!r}"
    last_iso = state.get("last_updated")
    if not last_iso:
        return True, "no prior update timestamp"
    try:
        last = datetime.fromisoformat(last_iso)
    except ValueError:
        return True, "unparseable prior timestamp"
    age = datetime.now(UTC) - last
    if age > REFRESH_INTERVAL:
        return True, f"stale ({age} since last update)"
    return False, f"unchanged ({age} since last update)"


def main() -> int:
    log = _setup_logging()

    # GPS occasionally isn't ready right after login. One quick retry then bail.
    for attempt in range(2):
        try:
            lat, lon, alt = get_location()
            break
        except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
            if attempt == 0:
                log.warning("location attempt 1 failed (%s); retrying in 5s", e)
                time.sleep(5)
                continue
            log.info("skipping run: %s", e)
            return 0  # don't trigger launchd error backoff for transient GPS issues

    place = reverse_geocode(lat, lon)
    state = _load_state()
    update, reason = _needs_update(state, place)

    if not update:
        log.info("no update needed (%s)", reason)
        return 0

    log.info("updating signatures: %s", reason)
    results = signature_pipeline.update_all(lat, lon, alt, place)
    any_failed = False
    for email, status in results:
        if status == "ok":
            log.info("  %s: ok", email)
        else:
            log.error("  %s: %s", email, status)
            any_failed = True

    if not any_failed:
        _save_state(
            {
                "place": place,
                "lat": lat,
                "lon": lon,
                "last_updated": datetime.now(UTC).isoformat(),
            }
        )
    return 0  # always 0 so launchd doesn't backoff


if __name__ == "__main__":
    sys.exit(main())
