#!/bin/bash
# Linux / Wayland (Omarchy, Hyprland) counterpart of insert-location.sh.
# Types the location at the cursor with wtype and leaves it on the clipboard.
#
#   insert-location-linux.sh           type it at the cursor (hotkey use)
#   insert-location-linux.sh --copy    clipboard only
#
# Needs: uv, wtype, wl-copy (wl-clipboard), notify-send. grpcurl for Starlink.

dir="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

output=$(uv run --quiet --no-project --with-requirements "$dir/requirements.txt" \
  python3 "$dir/insert_location.py" --cached 2>&1)

if [ $? -ne 0 ]; then
  notify-send -u critical "Insert location failed" "$output"
  echo "$output" >&2
  exit 1
fi

printf '%s' "$output" | wl-copy

if [ "$1" = "--copy" ]; then
  notify-send "Location copied" "$output"
else
  # Let the hotkey's modifiers come up before typing into the focused window.
  sleep 0.15
  wtype "$output"
fi
