#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
umask 077
uv sync
# Fail before downloading models if the Python audio stack cannot load.
.venv/bin/python -I -c 'import sounddevice; from piper_tts import PiperVoice'
case "${1:-}" in
  --wizard) .venv/bin/python scripts/render-install.py --wizard </dev/tty ;;
  --defaults) .venv/bin/python scripts/render-install.py --defaults ;;
  "") .venv/bin/python scripts/render-install.py ;;
  *) echo "Usage: $0 [--wizard|--defaults]" >&2; exit 1 ;;
esac
uv run ultron setup
ln -sfnT "$PWD/.venv/bin/ultron" "$HOME/.config/ultron/ultron"
systemctl --user daemon-reload
systemctl --user reenable ultron.service
systemctl --user restart ultron.service
