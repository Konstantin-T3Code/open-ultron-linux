"""Bestätigung auf dem Bildschirm: Ultron darf sensible Aktionen nur nach einer Bestätigung ausführen.

Ablauf:
1. Bevorzugt: Die Desktop-Orb (Quickshell-Plugin) bekommt per IPC `confirm(requestJson)`
   und zeigt eine Karte mit „Ja“/„Nein“. Die Antwort landet in einer Ergebnisdatei.
2. Fallback: Desktop-Benachrichtigung mit zwei Aktionen (notify-send --action).
3. Bei jedem Fehler, Timeout oder unklarer Antwort: False. Die Funktion wirft nie.

IPC-Protokoll (für die Orb-Karte):
- Aufruf: `omarchy-shell ultron confirm <requestJson>` (Argumentliste, keine Shell).
- requestJson: {"id": "<directory suffix>", "title": "...", "detail": "...", "result": "<dir>/result"}
  - title/detail: bereinigt, ohne Steuerzeichen, höchstens 200 Zeichen.
  - result: Pfad in einem privaten Verzeichnis (mode 700). Die Orb schreibt
    `yes` oder `no` (ohne Zeilenende nötig) in genau diese Datei.
- Erwartete Antwort auf stdout: `ok`. Bei „busy“ wird die Anfrage abgelehnt.
- Ultron wartet bis zu `timeout_s` Sekunden, prüft alle 0,2 s auf die Ergebnisdatei,
  und löscht danach das ganze Verzeichnis.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path

OMARCHY_SHELL = "omarchy-shell"
NOTIFY_SEND = "notify-send"
IPC_TIMEOUT_S = 5
POLL_INTERVAL_S = 0.2
TEXT_MAX = 200
STATE_DIR = Path.home() / ".local" / "state" / "ultron"
LOG_NAME = "confirm.log"


def sanitize(text: str, limit: int = TEXT_MAX) -> str:
    """Macht Text für Anzeige sicher: Zeilenumbrüche/Tabs werden Leerzeichen, andere
    Steuer- und Formatzeichen (z. B. Bidi-Overrides) entfallen; danach auf `limit` gekürzt."""
    kept: list[str] = []
    for ch in text:
        if ch in "\t\n\r":
            kept.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        else:
            kept.append(ch)
    return " ".join("".join(kept).split())[:limit]


def _log(title: str, result: str, channel: str) -> None:
    """Protokolliert die Entscheidung (ohne Details und ohne Geheimnisse). Fehler werden verschluckt."""
    try:
        STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        line = f"{datetime.now().astimezone().isoformat(timespec='seconds')}\t{channel}\t{result}\t{title}\n"
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(STATE_DIR / LOG_NAME, flags, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            os.fchmod(fd, 0o600)
            fh.write(line)
    except Exception:  # noqa: BLE001 - Protokoll darf die Antwort nie verhindern
        pass


def _read_answer(result_file: Path) -> str | None:
    """Gibt 'yes' oder 'no' zurück, sobald die Ergebnisdatei eine gültige Antwort enthält."""
    try:
        fd = os.open(result_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return None
            raw = fh.read(33)
        if len(raw) > 32:
            return None
        answer = raw.decode("ascii").strip().lower()
    except (OSError, UnicodeDecodeError):
        return None
    return answer if answer in ("yes", "no") else None


ORB_UNAVAILABLE = object()


def _ask_orb(title: str, detail: str, timeout_s: float, work_dir: Path):
    """IPC-Pfad. Gibt ORB_UNAVAILABLE zurück, wenn die Orb die Anfrage nicht annimmt (dann Fallback),
    sonst 'yes', 'no' oder None (Karte gezeigt, keine Antwort rechtzeitig)."""
    result_file = work_dir / "result"
    request = {
        "id": work_dir.name.removeprefix("ultron-confirm-"),
        "title": title,
        "detail": detail,
        "result": str(result_file),
        # The card closes itself after this many seconds (orb accepts 5-120).
        "timeout": int(min(120, max(5, round(timeout_s)))),
    }
    try:
        proc = subprocess.run(
            [OMARCHY_SHELL, "ultron", "confirm", json.dumps(request, ensure_ascii=False)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=IPC_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ORB_UNAVAILABLE
    if proc.stdout.strip() == "busy":
        return None
    if proc.returncode != 0 or proc.stdout.strip() != "ok":
        return ORB_UNAVAILABLE

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        answer = _read_answer(result_file)
        if answer is not None:
            return answer
        time.sleep(POLL_INTERVAL_S)
    return None


def _ask_notify(title: str, detail: str, timeout_s: float) -> str | None:
    """Fallback über Desktop-Benachrichtigung. Gibt 'yes', 'no' oder None (keine Wahl) zurück."""
    expire_ms = max(1, int(timeout_s * 1000))
    try:
        proc = subprocess.run(
            [
                NOTIFY_SEND,
                "--action=yes=Ja",
                "--action=no=Nein",
                "--wait",
                f"--expire-time={expire_ms}",
                "-a",
                "Ultron",
                "--",
                title,
                html.escape(detail, quote=False),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    answer = proc.stdout.strip()
    return answer if answer in ("yes", "no") else None


def ask(title: str, detail: str, timeout_s: int = 45) -> bool:
    """Fragt auf dem Bildschirm nach „Ja“/„Nein“. True nur bei ausdrücklichem Ja.

    Wirft nie eine Exception: jeder Fehler, auch Timeout, ergibt False.
    """
    clean_title = sanitize(title, 80) or "Ultron fragt"
    clean_detail = sanitize(detail)
    work_dir: Path | None = None
    channel = "orb"
    try:
        runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        work_dir = Path(tempfile.mkdtemp(prefix="ultron-confirm-", dir=runtime))
        answer = _ask_orb(clean_title, clean_detail, timeout_s, work_dir)
        if answer is ORB_UNAVAILABLE:
            # Nur wenn die Orb die Karte nicht angenommen hat, gibt es einen zweiten Versuch.
            channel = "notify"
            answer = _ask_notify(clean_title, clean_detail, timeout_s)
        result = answer or "none"
        _log(clean_title, result, channel)
        return answer == "yes"
    except Exception:  # noqa: BLE001 - bewusst: Bestätigung darf nie einen Absturz auslösen
        _log(clean_title, "error", channel)
        return False
    finally:
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)
