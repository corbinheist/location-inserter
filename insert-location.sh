#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Insert Location
# @raycast.mode silent

# Optional parameters:
# @raycast.icon 📍
# @raycast.packageName Location Inserter

# Documentation:
# @raycast.description Paste the signature block (name, current location, contact) at cursor
# @raycast.author Corbin

output=$(/Users/corbin/git/location-inserter/.venv/bin/python3 /Users/corbin/git/location-inserter/insert_location.py 2>&1)

if [ $? -ne 0 ]; then
  echo "$output"
  exit 1
fi

echo -n "$output" | pbcopy
osascript -e 'tell application "System Events" to keystroke "v" using command down'
