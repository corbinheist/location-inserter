#!/usr/bin/env python3
"""Get current GPS location and reverse-geocode it for insertion into emails."""

import argparse
import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

USER_AGENT = "location-inserter/1.1"

# Linux sources, tried in order. A laptop without a GPS chip has no CoreLocation
# equivalent, so the best fix available wins: an explicit override, then the
# Starlink dish's GNSS (when on Starlink), then IP geolocation (city-level).
STARLINK_DISH = os.environ.get("LOCATION_INSERTER_DISH", "192.168.100.1:9200")
STARLINK_PROTOSET = os.path.expanduser("~/.cache/starlink-viewer/dish.protoset")
OVERRIDE_FILE = os.path.expanduser("~/.config/location-inserter/override")
IP_GEO_URL = "https://ipinfo.io/json"
# A dish on the local network accepts a TCP connection in a few milliseconds;
# off Starlink the connect just hangs, so give up quickly.
STARLINK_PROBE_TIMEOUT = 0.25
# Cache and log, per XDG. The cache holds the last rendered text so a hotkey
# can type it at once; the log is an append-only JSONL history of every run.
CACHE_FILE = os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
    "location-inserter",
    "last.json",
)
LOG_FILE = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "location-inserter",
    "log.jsonl",
)
LOOKUP_CACHE_FILE = os.path.join(os.path.dirname(CACHE_FILE), "lookups.json")
# How long a cached fix may be typed without a fresh lookup. Time is the only
# test: the network says nothing about where we are (travel routers and
# hotspots move with us). A Starlink fix is precise, so it gets a shorter life.
CACHE_TTL = int(os.environ.get("LOCATION_INSERTER_CACHE_TTL", "600"))
STARLINK_CACHE_TTL = min(CACHE_TTL, 120)
# Place names and ground elevations are remembered per point at this many
# decimals (~11 m): reusing them is always correct, whatever the time.
LOOKUP_DECIMALS = 4
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation?latitude={lat}&longitude={lon}"


def parse_lla(text):
    """Parse "lat,lon[,alt]". Returns (lat, lon, alt-or-None)."""
    parts = [p.strip() for p in text.strip().split(",")]
    if len(parts) not in (2, 3):
        raise RuntimeError(f"Expected lat,lon[,alt], got: {text.strip()}")
    alt = float(parts[2]) if len(parts) == 3 and parts[2] else None
    return float(parts[0]), float(parts[1]), alt


def location_from_override():
    """LOCATION_INSERTER_LLA, else the override file's first line. None if unset."""
    value = os.environ.get("LOCATION_INSERTER_LLA")
    if not value and os.path.exists(OVERRIDE_FILE):
        with open(OVERRIDE_FILE) as f:
            value = f.readline()
    return parse_lla(value) if value and value.strip() else None


def starlink_reachable():
    """A quick TCP connect to the dish, so grpcurl only runs when it can answer."""
    host, _, port = STARLINK_DISH.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=STARLINK_PROBE_TIMEOUT):
            return True
    except (OSError, ValueError):
        return False


def location_from_starlink():
    """The dish's GNSS fix via grpcurl. Needs "Allow access on local network"
    enabled in the Starlink app. None when the dish is unreachable or refuses."""
    if not starlink_reachable():
        return None
    cmd = ["grpcurl", "-plaintext", "-connect-timeout", "1", "-max-time", "3"]
    if os.path.exists(STARLINK_PROTOSET):
        cmd += ["-protoset", STARLINK_PROTOSET]
    cmd += ["-d", '{"get_location":{}}', STARLINK_DISH, "SpaceX.API.Device.Device/Handle"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        lla = json.loads(result.stdout).get("getLocation", {}).get("lla")
    except ValueError:
        return None
    if not lla or "lat" not in lla:
        return None
    return float(lla["lat"]), float(lla["lon"]), float(lla.get("alt", 0.0))


def location_from_ip():
    """City-level fix from the public IP. No altitude."""
    req = urllib.request.Request(IP_GEO_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=5) as resp:
        loc = json.load(resp).get("loc")
    if not loc:
        raise RuntimeError("IP geolocation returned no position")
    lat, lon, _ = parse_lla(loc)
    return lat, lon, None


def ground_elevation(lat, lon):
    """Terrain height (m above sea level) at the point, or None if unavailable.
    Used when the fix carries no altitude, e.g. an IP fix at a city centroid."""
    url = ELEVATION_URL.format(lat=lat, lon=lon)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return float(json.load(resp)["elevation"][0])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def get_fix_linux():
    """Best available fix on Linux. Returns (lat, lon, alt-or-None, source).

    The Starlink probe and the IP lookup run at once; the dish still wins
    when it answers, so the IP lookup only costs time it would have waited."""
    fix = location_from_override()
    if fix:
        return (*fix, "override")
    with ThreadPoolExecutor(max_workers=2) as pool:
        ip_fix = pool.submit(location_from_ip)
        fix = pool.submit(location_from_starlink).result()
        if fix:
            return (*fix, "starlink")
        try:
            return (*ip_fix.result(), "ip")
        except OSError as e:
            raise RuntimeError(f"No location source available: {e}") from e


def get_location_linux():
    """Best available fix on Linux. Returns (lat, lon, alt-or-None)."""
    return get_fix_linux()[:3]


def get_fix():
    """Returns (lat, lon, alt-or-None, source) from the platform's location source."""
    if sys.platform == "darwin":
        return (*get_location_macos(), "corelocation")
    return get_fix_linux()


def get_location():
    """Returns (lat, lon, alt-or-None) from the platform's location source."""
    return get_fix()[:3]


def get_location_macos():
    """Get location from the Swift helper binary. Returns (lat, lon, alt)."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    helper = os.path.join(script_dir, "LocationInserter.app", "Contents", "MacOS", "get_location")

    if not os.path.exists(helper):
        raise RuntimeError(f"Location helper not found: {helper}")

    result = subprocess.run([helper], capture_output=True, text=True, timeout=20)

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

        geolocator = Nominatim(user_agent=USER_AGENT)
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


def _load_lookups():
    try:
        with open(LOOKUP_CACHE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_lookups(lookups):
    tmp = LOOKUP_CACHE_FILE + ".tmp"
    _write_private(tmp, json.dumps(lookups), os.O_TRUNC)
    os.replace(tmp, LOOKUP_CACHE_FILE)


def resolve():
    """A fresh fix, its altitude and place. Returns a record dict."""
    lat, lon, alt, source = get_fix()
    alt_source = source if alt is not None else None

    key = f"{lat:.{LOOKUP_DECIMALS}f},{lon:.{LOOKUP_DECIMALS}f}"
    lookups = _load_lookups()
    known = lookups.get(key, {})
    place = known.get("place")
    if alt is None and known.get("ground") is not None:
        alt, alt_source = known["ground"], "ground"

    # Both lookups need only the fix, so run whichever are missing at once.
    with ThreadPoolExecutor(max_workers=2) as pool:
        place_future = pool.submit(reverse_geocode, lat, lon) if place is None else None
        if alt is None:
            alt = ground_elevation(lat, lon)
            alt_source = "ground" if alt is not None else None
            if alt is not None:
                known["ground"] = alt
        if place_future:
            place = place_future.result()
            if place != "Geocoding unavailable":
                known["place"] = place

    if known and lookups.get(key) != known:
        lookups[key] = known
        with contextlib.suppress(OSError):
            _save_lookups(lookups)
    return {
        "lat": lat,
        "lon": lon,
        "alt": alt,
        "alt_source": alt_source,
        "source": source,
        "place": place,
    }


def render(record):
    """The two lines that get inserted."""
    lat_str = format_coordinate(record["lat"], "°N", "°S")
    lon_str = format_coordinate(record["lon"], "°E", "°W")
    alt = record["alt"]
    alt_str = f"{alt:.2f}m" if alt is not None else "N/A"
    return f"{lat_str}, {lon_str}, {alt_str}\n{record['place']}"


def _write_private(path, text, mode):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | mode, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def save_cache(record):
    tmp = CACHE_FILE + ".tmp"
    _write_private(tmp, json.dumps(record), os.O_TRUNC)
    os.replace(tmp, CACHE_FILE)


def load_cache(now=None):
    """The cached record if it is still young enough to type, else None."""
    try:
        with open(CACHE_FILE) as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None
    now = time.time() if now is None else now
    ttl = STARLINK_CACHE_TTL if record.get("source") == "starlink" else CACHE_TTL
    age = now - record.get("ts", 0)
    if not 0 <= age <= ttl:
        return None
    return record


def log(record, mode):
    """Append one line to the JSONL history. Never fails the insert."""
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "mode": mode, **record}
    with contextlib.suppress(OSError):
        _write_private(LOG_FILE, json.dumps(entry, ensure_ascii=False) + "\n", os.O_APPEND)


def refresh_in_background():
    """Re-resolve after the cached text is out, detached from our stdout so the
    caller's $(...) is not held open."""
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--refresh"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--cached",
        action="store_true",
        help="print the cached fix if still fresh, then refresh it in the background",
    )
    group.add_argument(
        "--refresh", action="store_true", help="update the cache and log; print nothing"
    )
    args = parser.parse_args(argv)

    if args.cached and location_from_override() is None:
        cached = load_cache()
        if cached:
            print(render(cached))
            log(
                {k: v for k, v in cached.items() if k != "ts"}
                | {"age_s": round(time.time() - cached["ts"])},
                "cached",
            )
            sys.stdout.flush()
            refresh_in_background()
            return

    try:
        record = resolve()
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not args.refresh:
        print(render(record))
        sys.stdout.flush()
    log(record, "refresh" if args.refresh else "fresh")
    with contextlib.suppress(OSError):
        save_cache({**record, "ts": time.time()})


if __name__ == "__main__":
    main()
