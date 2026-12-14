"""Gemeinsame Helfer für den Ultron-Tools-Server: Pfade, Zeit, sicheres Schreiben."""

from __future__ import annotations

import fcntl
import os
import stat
import tempfile
from datetime import datetime
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import settings


class EditConflict(Exception):
    pass


class InvalidBoardPath(Exception):
    pass


class VaultDisabled(Exception):
    pass


def handle_file_errors(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except EditConflict:
            return "Fehler: Datei wurde zwischenzeitlich geändert. Bitte erneut versuchen."
        except InvalidBoardPath:
            return "Fehler: Unsicherer Board-Pfad."
        except VaultDisabled:
            return "Kein Vault eingerichtet. Bitte vault_path in config.toml setzen."

    return checked


SKIP_DIRS = {".obsidian", ".trash"}

WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
try:
    DEFAULT_TZ = str(Path("/etc/localtime").resolve().relative_to("/usr/share/zoneinfo"))
except (OSError, ValueError):
    DEFAULT_TZ = "UTC"


def vault_root() -> Path:
    """Vault-Wurzel: ULTRON_VAULT oder vault_path (zur Laufzeit gelesen, testbar)."""
    env = os.environ.get("ULTRON_VAULT")
    path = env or settings["vault_path"]
    if not path:
        raise VaultDisabled
    return Path(path).expanduser()


LEGACY_BOARD = "Ultron/Board.md"


def checked_board_path(path: Path) -> Path:
    """Reject symlinks (including dangling ones), special files and traversal."""
    if ".." in path.parts or any(parent.is_symlink() for parent in path.parents):
        raise InvalidBoardPath
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise InvalidBoardPath
    except FileNotFoundError:
        pass
    return path


def board_path() -> Path:
    """Use XDG storage, including for installations with the old default setting."""
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    configured = os.environ.get("ULTRON_BOARD") or settings["board_path"]
    if not configured or configured == LEGACY_BOARD:
        return checked_board_path(data / "ultron/board.md")
    try:
        path = Path(configured).expanduser()
    except RuntimeError as exc:
        raise InvalidBoardPath from exc
    if not path.is_absolute():
        if SKIP_DIRS.intersection(path.parts):
            raise InvalidBoardPath
        # Keep custom relative paths working on existing installations.
        try:
            root = vault_root()
        except VaultDisabled:
            root = data / "ultron"
        path = root / path
    return checked_board_path(path)


def legacy_board_path() -> Path | None:
    try:
        return checked_board_path(vault_root() / LEGACY_BOARD)
    except (VaultDisabled, InvalidBoardPath, RuntimeError):
        return None


def local_tz():
    """Zeitzone: TZ-Umgebungsvariable, sonst Systemzeitzone."""
    name = os.environ.get("TZ") or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def local_now() -> datetime:
    return datetime.now(local_tz())


def atomic_write(path: Path, text: str) -> None:
    """Schreibt via Temp-Datei im selben Ordner und os.replace (keine halben Dateien)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_text_exact(path: Path) -> str:
    """Liest Text ohne Zeilenende-Umwandlung, damit Dateiinhalt unverändert bleibt."""
    # Check the opened inode too, in case the file changed since path validation.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8", newline="") as fh:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise EditConflict
        return fh.read()


def save_edit(path: Path, original: str | None, updated: str) -> None:
    """Serialize Ultron writers across atomic replacements and reject stale edits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # The directory inode remains stable when os.replace swaps the file.
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise EditConflict
        try:
            current = read_text_exact(path)
        except FileNotFoundError:
            current = None
        if current != original:
            raise EditConflict
        atomic_write(path, updated)
    finally:
        os.close(fd)


def friendly(message: str) -> str:
    """Kurze Fehlermeldung für die Sprachausgabe."""
    return f"Fehler: {message}"
