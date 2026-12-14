#!/usr/bin/env bash
# curl -fsSL https://raw.githubusercontent.com/Konstantin-T3Code/open-ultron-linux/main/install.sh | bash
set -euo pipefail

OWNER=${ULTRON_OWNER:-'Konstantin-T3Code'}
REPO="https://github.com/$OWNER/open-ultron-linux.git"
DEST=${ULTRON_INSTALL_DIR:-"$HOME/.local/share/open-ultron"}
export PATH="$HOME/.local/bin:$PATH"
YES=0
DRY_RUN=0
ORB=0

die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

approve() {
  local answer
  printf 'Install with: %s\n' "$1"
  if ((YES)); then return; fi
  printf 'Proceed? [y/N] ' >&2
  read -r answer </dev/tty && [[ $answer == [yY] || $answer == [yY][eE][sS] ]]
}

detect_system() {
  local ID=unknown ID_LIKE=''
  # shellcheck source=/dev/null
  if [[ -r /etc/os-release ]]; then . /etc/os-release; fi
  printf 'Detected %s\n' "$ID"
  case " $ID $ID_LIKE " in
    *" arch "*|*" omarchy "*)
      manager=(pacman -S --needed --noconfirm)
      portaudio=portaudio pipewire=pipewire-audio shader=qt6-shadertools
      sndfile=libsndfile
      ;;
    *" debian "*|*" ubuntu "*)
      manager=(apt-get install -y)
      portaudio=libportaudio2 pipewire=pipewire-bin shader=qt6-shader-baker
      sndfile=libsndfile1
      ;;
    *" fedora "*|*" rhel "*)
      manager=(dnf install -y)
      portaudio=portaudio pipewire=pipewire-utils shader=qt6-qtshadertools
      sndfile=libsndfile
      ;;
    *)
      die 'Supported package managers are pacman, apt-get and dnf. See --help for package lists.'
      ;;
  esac
  if has omarchy && has omarchy-shell; then
    ORB=1
  else
    echo 'The orb currently requires the Omarchy shell. On plain Hyprland or another desktop the voice assistant runs headless, without the orb or approval cards.'
  fi
}

check_dependencies() {
  local libs tool
  packages=()
  for tool in git curl; do has "$tool" || packages+=("$tool"); done
  has systemctl || packages+=(systemd)
  libs=$(ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null || true)
  [[ $libs == *libportaudio.so.2* ]] || packages+=("$portaudio")
  [[ $libs == *libsndfile.so.1* ]] || packages+=("$sndfile")
  if ! has pw-record || ! has pw-play; then packages+=("$pipewire"); fi
  if ! has uv && [[ ${manager[0]} == pacman ]]; then packages+=(uv); fi
  if ((ORB)); then
    has Hyprland || packages+=(hyprland)
    has quickshell || has qs || packages+=(quickshell)
    [[ -x /usr/lib/qt6/bin/qsb ]] || packages+=("$shader")
  fi
}

install_dependencies() {
  local tool url
  check_dependencies
  echo 'Piper TTS is installed by uv sync. ultron setup downloads the voices and speech models.'
  if ((${#packages[@]})); then
    echo "Missing system packages: ${packages[*]}"
    echo "  sudo -n ${manager[*]} ${packages[*]}"
  fi
  if ! has uv && [[ ${manager[0]} != pacman ]]; then
    echo 'Missing uv: curl -fsSL https://astral.sh/uv/install.sh | bash'
  fi
  if ! has claude; then
    echo 'Missing Claude Code: curl -fsSL https://claude.ai/install.sh | bash'
    echo 'Run claude to sign in before using the assistant.'
  fi
  if ((DRY_RUN)); then return; fi
  if ((${#packages[@]})); then
    approve "sudo -n ${manager[*]} ${packages[*]}" || die 'Install missing packages and rerun.'
    sudo -n "${manager[@]}" "${packages[@]}" ||
      die "Package installation failed. Install the listed packages manually and rerun."
    check_dependencies
    if ((${#packages[@]})); then die "Still missing: ${packages[*]}"; fi
  fi
  for tool in uv claude; do
    if has "$tool"; then continue; fi
    case "$tool" in
      uv) url=https://astral.sh/uv/install.sh ;;
      claude) url=https://claude.ai/install.sh ;;
    esac
    approve "curl -fsSL $url | bash" || die "Install $tool and rerun."
    curl -fsSL "$url" | bash
    has "$tool" || die "$tool is missing from PATH. Open a new terminal and rerun."
  done
}

checkout() {
  if [[ -d $DEST/.git ]]; then
    echo "Update $DEST from $REPO (fast-forward only)"
    if ((DRY_RUN)); then return; fi
    [[ $(git -C "$DEST" remote get-url origin) == "$REPO" ]] || die 'Unexpected origin, refusing to update.'
    [[ $(git -C "$DEST" branch --show-current) == main ]] || die 'Switch the checkout to main first.'
    git -C "$DEST" pull --ff-only origin main
  else
    echo "Clone $REPO into $DEST"
    if ((DRY_RUN)); then return; fi
    git clone --branch main -- "$REPO" "$DEST"
  fi
}

main() {
  local mode=--wizard
  while (($#)); do
    case "$1" in
      --dry-run) DRY_RUN=1 ;;
      --yes|-y) YES=1; mode=--defaults ;;
      --dir) DEST=${2:?--dir requires a directory}; shift ;;
      -h|--help)
        cat <<'HELP'
Usage: install.sh [--dir PATH] [--dry-run] [--yes]
--dry-run   Show checks and actions without making changes.
--yes       Approve dependency installation and use first-run defaults.
--dir PATH  Override ULTRON_INSTALL_DIR (default ~/.local/share/open-ultron).
Existing config.toml files are preserved. Run claude to sign in.
System packages (plus uv and Claude Code):
  Arch/Omarchy: git curl systemd portaudio libsndfile pipewire-audio uv
  Debian/Ubuntu: git curl systemd libportaudio2 libsndfile1 pipewire-bin
  Fedora: git curl systemd portaudio libsndfile pipewire-utils
Orb only: Omarchy shell, Hyprland, Quickshell, Qt 6 qsb
  (qt6-shadertools / qt6-shader-baker / qt6-qtshadertools).
HELP
        return ;;
      *) die "Unknown option: $1" ;;
    esac
    shift
  done
  if ((!DRY_RUN)); then
    [[ $OWNER != 'Konstantin-T3Code' ]] || die 'Set ULTRON_OWNER to the GitHub owner before installing.'
    if ((!YES)) && ! (exec </dev/tty) 2>/dev/null; then die 'Run in a terminal or pass --yes.'; fi
  fi
  detect_system
  install_dependencies
  checkout
  if [[ -e $HOME/.config/ultron/config.toml ]]; then
    echo 'Preserve existing ~/.config/ultron/config.toml'
  else
    echo "Create ~/.config/ultron/config.toml ($mode: wake word, language, assistant name, address, optional vault)"
  fi
  echo "Run $DEST/brain/install.sh $mode (sync, models, enable and restart ultron.service)"
  if ((!DRY_RUN)); then "$DEST/brain/install.sh" "$mode"; fi
  if ((ORB)); then
    echo "Run $DEST/orb/install.sh (compile shader, enable plugin and reload unlocked shell)"
    if ((!DRY_RUN)); then "$DEST/orb/install.sh"; fi
  fi
  echo 'Check with: systemctl --user status ultron.service'
}

# For curl | bash, parse the entire script before starting installation.
main "$@"
