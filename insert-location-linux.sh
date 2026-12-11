#!/bin/bash
# Linux / Wayland (Omarchy, Hyprland) counterpart of insert-location.sh.
# Puts the location on the clipboard and pastes it into the focused window.
#
#   insert-location-linux.sh           copy and paste it (hotkey use)
#   insert-location-linux.sh --copy    clipboard only
#
# Needs: uv, wl-copy (wl-clipboard), notify-send, Omarchy's o.universal_paste.
# grpcurl for Starlink.
#
# The paste goes through Hyprland's send_shortcut (Omarchy's universal paste:
# Ctrl+V, or Ctrl+Shift+V in a terminal), which reaches the window with only
# the modifiers it names, so it is safe while the hotkey's keys are still held.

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
  hyprctl dispatch 'o.universal_paste' >/dev/null
fi
