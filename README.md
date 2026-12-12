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
git clone https://gitlab.corbin.systems/personal/location-inserter.git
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

## Daily-note location writer

`daily_note_location.py` adds place links to the `location:` property of Obsidian daily notes (`daily-notes/YYYY-MM-DD.md`).

- **Sources:** every labelled line of the phone log, and the start position of each Garmin activity in a health-ledger lake (read only).
- **Match:** the nearest note in `atlas/` with `coordinates:` within 25 km. A position within 25 km of `home/Home.md` gives `[[Home]]`.
- **No match:** an unresolved link in the atlas naming format: `<Place> <ISO3>`, or `<Place> <state>` in the USA. Create the note when you want it on the map.
- **Rules:** the writer only adds links and never removes one. It changes only notes that exist, edits the frontmatter line by line, and changes nothing on a second run with the same data.
- **Your edits win:** a link the writer added once is never added again, so a link you remove stays removed (state: `~/.local/state/location-inserter-written.json`). A note with uncommitted edits gets its link but no commit, so the writer never commits your edits under its own author. A note with CRLF line endings or a block-scalar `location:` is skipped.
- **Extras:** it copies new phone-log lines to `~/.local/share/location-inserter/phone-log.txt`, and it posts a notification when the phone log has no position for today.

```sh
.venv/bin/python3 daily_note_location.py --dry-run --days 7   # show the changes only
.venv/bin/python3 daily_note_location.py                       # write and commit (last 3 days)
```

### Scheduled run (LaunchAgent)

```sh
make install-writer          # daily at 21:30, with --dry-run
make install-writer WRITE=1  # daily at 21:30, writes and commits
make uninstall-writer
```

The log is `~/Library/Logs/location-writer.log`.

## Development

The repository lives at `gitlab.corbin.systems/personal/location-inserter`. GitHub holds a read-only push mirror: do not push to it.

GitLab CI runs `make test` and ruff on Linux. GitLab has no macOS runner yet, so run these on a Mac before you tag a release:

```sh
make build
make lint
make release VERSION=vX.Y.Z && make release-check VERSION=vX.Y.Z
```
