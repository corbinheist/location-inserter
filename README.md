# location-inserter

A macOS and Linux (Wayland) utility that inserts your current GPS coordinates and reverse-geocoded place name at the cursor. Designed for use in email drafts (Mimestream, Mail, etc.) via Raycast or an Automator Quick Action.

**Example output:**

```
47.49°N, 121.80°W, 0.00m
North Bend, United States
```

## How it works

A Swift helper binary (`get_location.swift`) wrapped in a minimal `.app` bundle handles CoreLocation authorization and retrieves GPS coordinates. A Python script (`insert_location.py`) calls the helper, reverse-geocodes the coordinates via Nominatim, and prints the formatted result.

The `.app` bundle is required because macOS only shows the Location Services permission prompt to applications with a proper `Info.plist`.

## Setup

Requires macOS, Xcode command-line tools, and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/corbinheist/location-inserter.git
cd location-inserter
make install
```

Test it:

```sh
.venv/bin/python3 insert_location.py
```

The first run will trigger a Location Services permission prompt — click Allow.

## Raycast (recommended)

The included `insert-location.sh` is a [Raycast Script Command](https://github.com/raycast/script-commands).

1. Open **Raycast Settings → Extensions → Script Commands → Add Directories**
2. Add the `location-inserter` directory
3. The **"Insert Location"** command will appear in Raycast
4. Optionally assign a hotkey in the command's settings

First use will prompt for Accessibility permission (System Events keystroke simulation for pasting).

## Automator Quick Action (alternative)

1. Open **Automator** → **New Document** → **Quick Action**
2. Set **"Workflow receives"** to **no input** in **any application**
3. Add **Run Shell Script** (`/bin/zsh`):
   ```
   /path/to/location-inserter/.venv/bin/python3 /path/to/location-inserter/insert_location.py
   ```
4. Add **Copy to Clipboard**
5. Add **Run AppleScript**:
   ```applescript
   on run {input, parameters}
       delay 0.1
       tell application "System Events" to keystroke "v" using command down
       return input
   end run
   ```
6. Save as "Insert Location"
7. Assign a keyboard shortcut in **System Settings → Keyboard → Keyboard Shortcuts → Services**

## Linux (Omarchy / Hyprland)

Linux has no CoreLocation, so `insert_location.py` takes the best fix available, in order:

1. **Override** — `LOCATION_INSERTER_LLA="lat,lon[,alt]"`, or that line in `~/.config/location-inserter/override`
2. **Starlink dish GNSS** — via `grpcurl` to `192.168.100.1:9200` (set `LOCATION_INSERTER_DISH` to change it). Needs *Allow access on local network* enabled in the Starlink app.
3. **IP geolocation** — `ipinfo.io`, city-level. A VPN moves it to the exit node.

When the fix has no altitude (an IP fix, or an override without one), the altitude is the ground elevation at that point from the Open-Meteo elevation API — for an IP fix, the terrain height at the city centroid. If that lookup fails too, it shows `N/A`.

Requires `uv`, `wtype`, `wl-clipboard` and `libnotify` (all present on Omarchy); `grpcurl` for the dish.

```sh
ln -s "$PWD/insert-location-linux.sh" ~/.local/bin/insert-location
insert-location --copy   # test: copies it and shows a notification
```

`insert-location` types the text at the cursor with `wtype` and leaves it on the clipboard. Bind it in `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + SHIFT + L", "Insert location", "insert-location")
```

For a Raycast-style searchable entry, add to `~/.config/omarchy/extensions/omarchy-menu.jsonc`:

```jsonc
"location": {"icon":"󰍎","label":"Location","aliases":["sig","signature"]},
"location.type": {"icon":"󰌌","label":"Type location","action":"insert-location"},
"location.copy": {"icon":"󰆏","label":"Copy location","action":"insert-location --copy"},
```

## Permissions (macOS)

Three one-time grants are required:

| Permission | Why | Where |
|---|---|---|
| Location Services | GPS access | System Settings → Privacy & Security → Location Services |
| Accessibility | Keystroke simulation (paste) | System Settings → Privacy & Security → Accessibility |
| Automation | Control System Events | Prompted automatically on first use |
