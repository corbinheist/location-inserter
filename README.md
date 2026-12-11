# location-inserter

A macOS utility that pastes your current GPS coordinates and reverse-geocoded place name at the cursor. A Raycast or Automator hotkey pastes your signature block into any text field.

**Example output** (with `identity.toml` configured):

```
---
Ada Lovelace
47.62°N, 122.35°W, 56.00m | Seattle, United States
+1 (555) 555 5555 | ada@example.com
```

Without `identity.toml`, only the location line is pasted:

```
47.62°N, 122.35°W, 56.00m | Seattle, United States
```

## How it works

A Swift helper binary (`get_location.swift`) wrapped in a minimal `.app` bundle handles CoreLocation authorization and retrieves GPS coordinates. A Python script (`insert_location.py`) calls the helper, reverse-geocodes the coordinates via Nominatim, and prints the formatted signature block. The name, phone, and email lines come from `identity.toml` (gitignored):

```sh
cp identity.toml.example identity.toml
# Edit identity.toml with your name, phone, and email.
```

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

### Insert Coordinates

`insert-coordinates.sh` is a second Script Command in the same directory. It pastes the current position as `[48.85837, 2.29448]`: 5 decimals, the `coordinates:` format of the Obsidian atlas notes. Put the cursor after `coordinates: ` in a place note and run the command.

When the position comes from the phone log, or the macOS fix is older than 10 minutes, the Raycast notification shows the source and the age.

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

## Permissions

Three one-time grants are required:

| Permission | Why | Where |
|---|---|---|
| Location Services | GPS access | System Settings → Privacy & Security → Location Services |
| Accessibility | Keystroke simulation (paste) | System Settings → Privacy & Security → Accessibility |
| Automation | Control System Events | Prompted automatically on first use |
