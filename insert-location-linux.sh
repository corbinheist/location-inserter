#!/bin/bash
# Linux / Wayland (Omarchy, Hyprland) counterpart of insert-location.sh.
# Types the location at the cursor with wtype and leaves it on the clipboard.
#
#   insert-location-linux.sh           type it at the cursor (hotkey use)
#   insert-location-linux.sh --copy    clipboard only
#
# Needs: uv, wtype, wl-copy (wl-clipboard), notify-send. grpcurl for Starlink.

dir="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
start_ms=$(($(date +%s%N) / 1000000))

# Typing while the hotkey's modifiers are still held turns every character
# into a Super/Shift shortcut (windows open, move to workspaces). Wait until
# no modifier is down (hl.is_key_down sees the physical keyboard); MIN_MS can
# add a floor if a setup ever needs one.
MIN_MS=0
GIVE_UP_MS=3000
MODS='"Super_L","Super_R","Shift_L","Shift_R","Control_L","Control_R","Alt_L","Alt_R"'
mods_held() {
  [ "$(hyprctl repl "for _, k in ipairs({$MODS}) do if hl.is_key_down(k) then return 'held' end end return 'free'" 2>/dev/null)" != free ]
}
elapsed_ms() { echo $(($(date +%s%N) / 1000000 - start_ms)); }
held_seen=no
wait_for_release() {
  while [ "$(elapsed_ms)" -lt "$GIVE_UP_MS" ]; do
    if mods_held; then
      held_seen=yes
    elif [ "$(elapsed_ms)" -ge "$MIN_MS" ]; then
      return 0
    fi
    sleep 0.01
  done
  return 1
}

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
elif wait_for_release; then
  wtype "$output"
  result=typed
else
  notify-send "Location copied, not typed" "A modifier key was still held. Paste it with Ctrl+V."
  result=copied
fi

if [ "$1" != "--copy" ]; then
  state="${XDG_STATE_HOME:-$HOME/.local/state}/location-inserter"
  mkdir -p "$state"
  echo "$(date -Is) $result after $(elapsed_ms)ms, modifier seen held: $held_seen" >> "$state/hotkey.log"
fi
