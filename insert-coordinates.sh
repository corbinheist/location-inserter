#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Insert Coordinates
# @raycast.mode silent

# Optional parameters:
# @raycast.icon 🗺️
# @raycast.packageName Location Inserter

# Documentation:
# @raycast.description Paste the current position as [lat, lon] for an atlas note
# @raycast.author Corbin

# Keep stderr apart from stdout: stdout is the text to paste, and stderr holds
# status lines, for example the source and age of an old position.
repo_dir="$(cd "$(dirname "$(realpath "$0")")" && pwd)"
status_file=$(mktemp)
output=$("$repo_dir/.venv/bin/python3" "$repo_dir/insert_coordinates.py" 2>"$status_file")
exit_code=$?
status=$(cat "$status_file")
rm -f "$status_file"

if [ $exit_code -ne 0 ]; then
  echo "$status"
  exit 1
fi

echo -n "$output" | pbcopy
osascript -e 'tell application "System Events" to keystroke "v" using command down'

# Raycast shows the last line of stdout as a notification in silent mode.
if [ -n "$status" ]; then
  echo "$status"
fi
