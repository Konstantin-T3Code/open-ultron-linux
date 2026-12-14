#!/bin/bash
# Copies the orb into Omarchy's plugin folder (the shell refuses symlinks)
# enables it, and restarts the shell so the new version runs.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
plugin=$(sed -n 's/^ *"id": *"\([[:alnum:]][[:alnum:]_.-]*\)".*/\1/p' "$src/manifest.json")
[[ $plugin == *.ultron-orb ]] || { echo 'Invalid orb plugin ID' >&2; exit 1; }
dest="$HOME/.config/omarchy/plugins/$plugin"
install -d -m 700 "$HOME/.local/state/ultron" "$HOME/.local/state/ultron/time"
mkdir -p "$dest/shaders" "$dest/i18n"
/usr/lib/qt6/bin/qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o "$dest/shaders/orb.frag.qsb" "$src/shaders/orb.frag"
cp "$src/manifest.json" "$src/Service.qml" "$src/BarWidget.qml" "$src/ConfirmCard.qml" "$src/plasma.png" "$dest/"
cp "$src/i18n/"*.json "$dest/i18n/"
omarchy plugin validate "$dest"
omarchy-shell -q shell rescanPlugins
# The shell does not rebuild a running service on file changes, so restart it.
# A restart while the session is locked could drop the lock, so skip it then.
# The helper exits 0 when locked, 1 when unlocked and 2 when it cannot tell.
lock_state=0
omarchy-hyprland-session-locked 2>/dev/null || lock_state=$?
if ((lock_state != 1)); then
  echo "Session is locked or lock state is unknown: skipping the shell restart. Run 'omarchy restart shell' after unlocking, or log in again." >&2
else
  omarchy restart shell
fi
omarchy plugin list | awk -v id="$plugin" '$1 == id && $2 == "enabled" { found = 1 } END { exit !found }' \
  || omarchy plugin enable "$plugin"
