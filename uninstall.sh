#!/usr/bin/env bash
set -euo pipefail

purge=0
dry_run=0
for arg in "$@"; do
  case "$arg" in
    --purge) purge=1 ;;
    --dry-run) dry_run=1 ;;
    -h|--help)
      echo 'Usage: uninstall.sh [--dry-run] [--purge]'
      echo 'Keep the checkout. --purge also removes Ultron settings, models, board, state and cache. External vaults are untouched.'
      exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

run() {
  printf '%q ' "$@"
  printf '\n'
  if ((!dry_run)); then "$@"; fi
}

root=$(dirname "$(realpath "$0")")
config=$HOME/.config/ultron
unit=$HOME/.config/systemd/user/ultron.service
plugin=$(sed -n 's/^ *"id": *"\([[:alnum:]][[:alnum:]_.-]*\)".*/\1/p' "$root/orb/manifest.json")
[[ $plugin == *.ultron-orb ]] || { echo 'Invalid orb plugin ID' >&2; exit 1; }
dest=$HOME/.config/omarchy/plugins/$plugin

if [[ -f $unit || -L $unit ]]; then
  run systemctl --user disable --now ultron.service
  run rm -f -- "$unit" "$HOME/.config/systemd/user/default.target.wants/ultron.service"
  run systemctl --user daemon-reload
fi
if [[ -e $dest || -L $dest ]]; then
  if command -v omarchy >/dev/null && command -v omarchy-shell >/dev/null; then
    run omarchy plugin remove "$plugin" --yes
  else
    run rm -rf -- "$dest"
  fi
fi
for link in "$config/ultron" "$HOME/.local/bin/ultron"; do
  if [[ -L $link && $(readlink "$link") == */brain/.venv/bin/ultron ]]; then
    run rm -f -- "$link"
  fi
done
run rm -f -- "$config/mcp.json"
for entry in ultron.desktop ultron-board.desktop; do
  launcher=${XDG_DATA_HOME:-$HOME/.local/share}/applications/$entry
  if [[ -f $launcher ]] && grep -Eq '^Exec=.*[/ ]?ultron([ "]+|$)' "$launcher"; then
    run rm -f -- "$launcher"
  fi
done
if ((purge)); then
  run rm -rf -- "$config" "$HOME/.local/share/ultron" "$HOME/.local/state/ultron" "$HOME/.cache/ultron"
  for base in "${XDG_DATA_HOME:-}" "${XDG_STATE_HOME:-}" "${XDG_CACHE_HOME:-}"; do
    if [[ $base == /* && $base != / ]]; then run rm -rf -- "$base/ultron"; fi
  done
else
  echo 'Kept user data and settings. Pass --purge to remove them.'
fi
echo "Kept checkout at $root."
