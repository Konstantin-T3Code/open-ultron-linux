"""Installer checks use disposable homes. No live session, network or audio."""
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from ultron import config, daemon, wake

ROOT = Path(__file__).resolve().parents[2]


def render(home, mode, answers=""):
    subprocess.run(
        [sys.executable, "-I", ROOT / "brain/scripts/render-install.py", mode],
        env={**os.environ, "HOME": str(home)},
        text=True,
        input=answers,
        check=True,
    )
    return home / ".config/ultron/config.toml"


def test_first_run(tmp_path):
    path = render(tmp_path, "--wizard", 'too many\nNova\nfr\nen\nAda "AI"\nDr. Ö\n~/My Notes\n')
    values = config.load(path)
    assert values["assistant_name"] == 'Ada "AI"'
    assert values["address"] == "Dr. Ö"
    assert values["vault_path"] == "~/My Notes"
    assert values["languages"] == ["English"]
    assert values["wake_word"] == "Nova"
    with patch.dict(config.settings, values):
        assert daemon.language("Hallo") == "en"
        assert wake.match_wake("Hey NOVA!") == ("nova", 1)
        assert not wake.match_wake("supernova")[1]
        assert not wake.match_wake("Ultron")[1]
        detector = object.__new__(wake.WhisperDetector)
        detector.model = Mock()
        heard = Mock(text="Nova", avg_logprob=-0.1, no_speech_prob=0)
        detector.decode = Mock(side_effect=[heard, heard, heard, Mock(text="other")])
        assert detector.confirm(None).passes()
        assert not detector.confirm(None).passes()


@pytest.mark.parametrize("mode", ["--defaults", "--wizard"])
def test_updates_preserve_even_legacy_settings(tmp_path, mode):
    path = tmp_path / ".config/ultron/config.toml"
    path.parent.mkdir(parents=True)
    original = b'# unchanged\r\naddress = "Captain"\r\n'
    path.write_bytes(original)
    render(tmp_path, mode)
    assert path.read_bytes() == original


def test_piped_install_and_uninstall(tmp_path):
    # Only expose explicit utilities. All systemd, git and uv operations below
    # are stubs, even when run inside a real Omarchy session.
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("bash", "dirname", "realpath", "ln", "rm", "sed", "readlink", "grep"):
        (tools / name).symlink_to(shutil.which(name))

    def stub(name, script):
        tool = tools / name
        tool.write_text("#!/bin/bash\nset -eu\n" + script + "\n")
        tool.chmod(0o755)

    for name in ("curl", "pw-play", "pw-record", "claude", "sudo"):
        stub(name, "exit 99")
    stub("ldconfig", "echo libportaudio.so.2 libsndfile.so.1")
    stub("systemctl", 'echo "$*" >>"$HOME/calls"')
    stub("uv", 'echo "$*" >>"$HOME/calls"')
    stub("git", """
echo "$*" >>"$HOME/calls"
case "$*" in
  *"remote get-url origin") echo https://github.com/example/open-ultron-linux.git ;;
  *"branch --show-current") echo main ;;
esac
""")
    dest = tmp_path / "with spaces"
    env = {"HOME": str(tmp_path), "PATH": str(tools), "ULTRON_OWNER": "example",
           "ULTRON_INSTALL_DIR": str(dest), "PYTHON": sys.executable}
    script = (ROOT / "install.sh").read_text()

    def install(*flags):
        return subprocess.run(
            ["bash", "-s", "--", "--yes", *flags], env=env, input=script,
            capture_output=True, text=True, check=True,
        ).stdout

    log = tmp_path / "calls"
    assert "headless" in install("--dry-run")
    assert not log.exists() and not dest.exists()
    # Pre-populate the files the fake clone would have created.
    brain = dest / "brain"
    (brain / ".venv/bin").mkdir(parents=True)
    python = brain / ".venv/bin/python"
    python.write_text('#!/bin/bash\nexec "$PYTHON" "$@"\n')
    python.chmod(0o755)
    for name in ("install.sh", "scripts/render-install.py", "systemd/ultron.service", "mcp.json"):
        (brain / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / "brain" / name, brain / name)
    install()
    assert "clone --branch main" in log.read_text()
    assert "--user restart ultron.service" in log.read_text()
    path = tmp_path / ".config/ultron/config.toml"
    assert tomllib.loads(path.read_text()) == dict(tomllib.loads(config.DEFAULTS), wake_word="Ultron")
    (dest / ".git").mkdir()
    path.write_text('address = "Existing"\n')
    install()
    assert "pull --ff-only origin main" in log.read_text()
    assert path.read_text() == 'address = "Existing"\n'
    link = path.parent / "ultron"
    assert link.is_symlink()
    launcher = tmp_path / ".local/share/applications/ultron-board.desktop"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("Exec=ultron board\n")
    unit = tmp_path / ".config/systemd/user/ultron.service"
    assert unit.is_file()
    subprocess.run([ROOT / "uninstall.sh"], env=env, check=True)
    assert "--user disable --now ultron.service" in log.read_text()
    assert not link.is_symlink() and not unit.exists() and not launcher.exists()
    assert path.exists()
    subprocess.run([ROOT / "uninstall.sh", "--purge"], env=env, check=True)
    assert not path.exists()
