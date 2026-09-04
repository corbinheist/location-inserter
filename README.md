# location-inserter

A macOS utility that surfaces your current GPS coordinates and reverse-geocoded place name in two ways:

1. **At-cursor insertion** — Raycast / Automator hotkey that pastes your signature block into any text field.
2. **Gmail signature sync** — keeps the location line embedded in your Gmail signature(s) up to date automatically. Mimestream and the Gmail web client pick up the change on next compose.

**Example output** (with `identity.toml` configured):

```
---
Ada Lovelace
47.49°N, 121.80°W, 0.00m | North Bend, United States
+1 (555) 555 5555 | ada@example.com
```

Without `identity.toml`, only the location line is pasted:

```
47.49°N, 121.80°W, 0.00m | North Bend, United States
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

## Gmail signature sync

The signature sync keeps a `{LOCATION_BLOCK}` placeholder inside an HTML signature template fresh, and pushes the rendered result to Gmail via the Gmail API. Mimestream and the Gmail web client pick up the new signature on next compose.

### One-time Google Cloud setup

You need an OAuth client ID. Google requires you to create the project yourself.

1. Go to [console.cloud.google.com](https://console.cloud.google.com), create a project.
2. **APIs & Services → Library → Gmail API → Enable.**
3. **APIs & Services → OAuth consent screen** → **External**, add yourself as a test user. Add the scope `.../auth/gmail.settings.basic`.
4. **APIs & Services → Credentials → Create Credentials → OAuth client ID → Desktop app**. Download the JSON, save it to the repo root as `client_secret.json` (gitignored).

### Configure accounts

```sh
cp accounts.toml.example accounts.toml
# Edit accounts.toml — for now, the only account is you@example.com.
```

Each `[[account]]` entry:

| Field | Meaning |
|---|---|
| `email` | The Gmail sendAs alias whose signature to maintain. |
| `auth_as` | The Google account whose OAuth token authorizes the update (defaults to `email`). |
| `template` | Path to an HTML signature template containing the literal `{LOCATION_BLOCK}` placeholder. |

### Bootstrap the signature template

`bootstrap_signature.py` runs the OAuth flow once, then dumps each of your sendAs aliases' current Gmail signatures into `signatures/<email>.html`:

```sh
.venv/bin/python3 bootstrap_signature.py
```

The first run pops a browser for Google sign-in. The refresh token is stored in the macOS Keychain under the service `location-inserter-gmail`.

Then edit each `signatures/<email>.html` and replace the location line with the literal text `{LOCATION_BLOCK}` (no surrounding tags). For example, if Gmail returns:

```html
<div>---</div>
<div>Ada Lovelace</div>
<div>47.49°N, 121.80°W, 0.00m | North Bend, United States</div>
<div>+1 (555) 555 5555 | ada@example.com</div>
```

Edit it to:

```html
<div>---</div>
<div>Ada Lovelace</div>
<div>{LOCATION_BLOCK}</div>
<div>+1 (555) 555 5555 | ada@example.com</div>
```

The placeholder is substituted with `LAT, LON, ALT | PLACE`.

### On-demand update

```sh
.venv/bin/python3 update_signature.py
```

Or via Raycast — `update-signature.sh` is a Script Command, picked up automatically once you've added the `location-inserter` directory in Raycast settings.

### Automatic updates (LaunchAgent)

```sh
make install-agent
```

This installs `~/Library/LaunchAgents/com.corbinheist.location-inserter.plist` and starts it. The agent:

- runs at login and every 20 minutes,
- only calls the Gmail API when the geocoded city changes (or once daily, whichever comes first),
- caches state at `~/.cache/location-inserter/last_state.json`,
- logs to `~/Library/Logs/location-inserter.log` (tail with `make agent-log`).

To uninstall: `make uninstall-agent`.
