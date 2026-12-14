"""Bitwarden-Tools über die offizielle `bw`-CLI.

Regeln:
- Suche, TOTP und Passwortkopie verlangen vorher eine Bestätigung auf dem Bildschirm
  (confirm.ask). Nur die Statusabfrage läuft ohne Bestätigung.
- Der Sitzungsschlüssel kommt aus ~/.local/state/ultron/bw_session (Rechte 600) und wird nur
  als Umgebungsvariable BW_SESSION übergeben, nie auf der Kommandozeile und nie protokolliert.
- Passwörter, Notizen und URLs verlassen dieses Modul nie als Rückgabetext, Log oder Fehlertext.
  Der Passwort-Pfad schreibt direkt in die Zwischenablage (wl-copy, Eingabe über stdin).
- bw: Argumentlisten, Timeout 15 s, stdin geschlossen (kein Passwort-Prompt).
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import time
from pathlib import Path

from ultron import confirm
from ultron.tools_common import friendly

TIMEOUT_S = 15
SEARCH_LIMIT = 5
CODE_PERIOD_S = 30
CLEAR_AFTER_S = 30
QUERY_MAX = 80
NAME_MAX = 60

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "ultron"
SESSION_FILE = STATE_DIR / "bw_session"
BW_FALLBACK = Path.home() / ".local" / "bin" / "bw"

HINT_LOGIN = "Bitte einmal anmelden: bw login, danach entsperren im brain-Ordner mit scripts/ultron-bw-unlock."
HINT_UNLOCK = "Bitte entsperren im brain-Ordner mit scripts/ultron-bw-unlock."
DENIED = "Abgebrochen: keine Bestätigung auf dem Bildschirm."

STATE_TEXT = {
    "unauthenticated": ("nicht angemeldet", HINT_LOGIN),
    "locked": ("gesperrt", HINT_UNLOCK),
    "unlocked": ("entsperrt", ""),
}


class _Failure(Exception):
    """Fehler mit einer Meldung, die gefahrlos vorgelesen werden darf."""


def _safe(func):
    """Macht jede Tool-Funktion exception-frei: nur geprüfte Meldungen verlassen das Modul."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> str:
        try:
            return func(*args, **kwargs)
        except _Failure as exc:
            return friendly(str(exc))
        except Exception:  # noqa: BLE001 - bewusst generisch, damit kein Detail durchsickert
            return friendly("Bitwarden konnte nicht angesprochen werden.")

    return wrapper


def _clean(text: str, limit: int) -> str:
    """Text für Sprache und Anzeige: ohne Steuerzeichen, gekürzt."""
    return confirm.sanitize(text, limit)


def _bw_path() -> str:
    return shutil.which("bw") or str(BW_FALLBACK)


def _session_key() -> str | None:
    """Liest den Sitzungsschlüssel. Verweigert Dateien, die für andere lesbar sind."""
    try:
        fd = os.open(SESSION_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, encoding="utf-8") as fh:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise _Failure("Unsichere Sitzungsdatei. Bitte ultron-bw-unlock erneut ausführen.")
        key = fh.read().strip()
    return key or None


def _bw(args: list[str], use_session: bool = True) -> subprocess.CompletedProcess:
    """Ruft `bw` auf. BW_SESSION nur, wenn eine Sitzung vorhanden ist. Liefert das Ergebnis, nie Fehlertext von bw."""
    env = os.environ.copy()
    env.pop("BW_SESSION", None)
    if use_session:
        key = _session_key()
        if key:
            env["BW_SESSION"] = key
    try:
        return subprocess.run(
            [_bw_path(), *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        raise _Failure("bw ist nicht installiert.") from None
    except subprocess.TimeoutExpired:
        raise _Failure("bw antwortet nicht.") from None


def _vault_state() -> str:
    """Zustand des Tresors: 'unauthenticated', 'locked', 'unlocked' oder 'unknown'."""
    proc = _bw(["status"])
    try:
        data = json.loads(proc.stdout or "")
    except ValueError:
        raise _Failure("bw meldet einen unbekannten Zustand.") from None
    status = data.get("status") if isinstance(data, dict) else None
    return status if status in STATE_TEXT else "unknown"


def _state_message(state: str) -> str:
    if state in STATE_TEXT:
        text, hint = STATE_TEXT[state]
        return f"Bitwarden ist {text}. {hint}".rstrip()
    return friendly("bw meldet einen unbekannten Zustand.")


def _unlocked_or_message() -> str | None:
    """None, wenn der Tresor entsperrt ist; sonst eine Meldung mit dem nötigen Schritt."""
    state = _vault_state()
    return None if state == "unlocked" else _state_message(state)


def _items(query: str) -> list[dict]:
    proc = _bw(["list", "items", "--search", query])
    if proc.returncode != 0:
        raise _Failure("Die Einträge konnten nicht gelesen werden.")
    try:
        data = json.loads(proc.stdout or "[]")
    except ValueError:
        raise _Failure("Die Einträge konnten nicht gelesen werden.") from None
    if not isinstance(data, list):
        raise _Failure("Die Einträge konnten nicht gelesen werden.")
    return [item for item in data if isinstance(item, dict)]


def _pick(query: str, items: list[dict]) -> dict | str:
    """Wählt genau einen Eintrag. Gibt sonst eine Meldung zurück (kein Treffer oder mehrdeutig)."""
    named = [i for i in items if isinstance(i.get("name"), str) and isinstance(i.get("id"), str)]
    q = query.casefold()
    exact = [i for i in named if i["name"].casefold() == q]
    if len(exact) == 1:
        return exact[0]
    candidates = exact or [i for i in named if q in i["name"].casefold()]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        return f"Kein Eintrag gefunden für „{query}“."
    names = list(dict.fromkeys(_clean(i["name"], NAME_MAX) for i in candidates))[:SEARCH_LIMIT]
    return (
        f"Mehrere Einträge passen: {', '.join(names)}. "
        "Bitte genauer sagen, welcher gemeint ist."
    )


def _query(text: str) -> str:
    return _clean(text or "", QUERY_MAX).strip()


@_safe
def bitwarden_status() -> str:
    """Sagt, ob Bitwarden angemeldet, gesperrt oder entsperrt ist, mit dem nächsten Schritt."""
    return _state_message(_vault_state())


@_safe
def bitwarden_search(query: str) -> str:
    """Sucht Einträge. Nennt nur Namen und Benutzernamen, niemals Passwörter oder Notizen."""
    q = _query(query)
    if not q:
        return "Bitte einen Suchbegriff nennen."
    if not confirm.ask("Bitwarden durchsuchen?", f"Ultron möchte nach „{q}“ suchen."):
        return DENIED
    message = _unlocked_or_message()
    if message:
        return message
    items = _items(q)
    rows = []
    for item in items[:SEARCH_LIMIT]:
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        login = item.get("login")
        username = login.get("username") if isinstance(login, dict) else None
        label = _clean(name, NAME_MAX)
        if isinstance(username, str) and username.strip():
            label += f" (Benutzer: {_clean(username, NAME_MAX)})"
        rows.append(label)
    if not rows:
        return f"Keine Einträge gefunden für „{q}“."
    more = len(items) - SEARCH_LIMIT
    tail = f" Weitere {more} nicht genannt." if more > 0 else ""
    return "Gefunden: " + "; ".join(rows) + "." + tail


@_safe
def bitwarden_totp(item: str) -> str:
    """Liefert den aktuellen Einmalcode (TOTP) eines Eintrags, Ziffern einzeln gesprochen."""
    q = _query(item)
    if not q:
        return "Bitte einen Eintrag nennen."
    if not confirm.ask("Bitwarden-Code abrufen?", f"Ultron möchte den Einmalcode für „{q}“ abrufen."):
        return DENIED
    message = _unlocked_or_message()
    if message:
        return message
    picked = _pick(q, _items(q))
    if isinstance(picked, str):
        return picked
    proc = _bw(["get", "totp", picked["id"]])
    code = (proc.stdout or "").strip()
    if proc.returncode != 0 or not code:
        return "Für diesen Eintrag gibt es keinen Einmalcode."
    if not re.fullmatch(r"\d{6,8}", code):
        return friendly("bw hat keinen gültigen Code geliefert.")
    remaining = CODE_PERIOD_S - int(time.time()) % CODE_PERIOD_S
    unit = "Sekunde" if remaining == 1 else "Sekunden"
    return f"Der Code für {_clean(picked['name'], NAME_MAX)} ist {' '.join(code)}. Er ist noch {remaining} {unit} gültig."


@_safe
def bitwarden_copy_password(item: str) -> str:
    """Kopiert das Passwort eines Eintrags in die Zwischenablage. Das Passwort wird nie zurückgegeben."""
    q = _query(item)
    if not q:
        return "Bitte einen Eintrag nennen."
    if not confirm.ask(
        "Passwort kopieren?",
        f"Ultron möchte das Passwort für „{q}“ in die Zwischenablage kopieren. Es wird nach 30 Sekunden gelöscht.",
    ):
        return DENIED
    message = _unlocked_or_message()
    if message:
        return message
    picked = _pick(q, _items(q))
    if isinstance(picked, str):
        return picked
    proc = _bw(["get", "password", picked["id"]])
    password = (proc.stdout or "").rstrip("\r\n")
    if proc.returncode != 0 or not password:
        return friendly("Das Passwort konnte nicht gelesen werden.")

    wl_copy = shutil.which("wl-copy")
    if not wl_copy:
        return friendly("wl-copy ist nicht installiert.")
    try:
        # Das Passwort geht über stdin; stdout/stderr sind geschlossen, weil wl-copy im Hintergrund weiterläuft.
        # Expire only this clipboard owner. A delayed --clear would also erase
        # anything copied afterwards. The timer survives an MCP server restart.
        owner = subprocess.Popen(
            ["timeout", "--kill-after=1", str(CLEAR_AFTER_S), wl_copy, "--foreground", "--sensitive"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        with owner.stdin:
            owner.stdin.write(password.encode("utf-8"))
        # Report immediate failures without waiting for clipboard ownership to end.
        if owner.wait(timeout=0.25) != 0:
            return friendly("Die Zwischenablage ist nicht erreichbar.")
    except subprocess.TimeoutExpired:
        threading.Thread(target=owner.wait, daemon=True).start()
    except OSError:
        return friendly("Die Zwischenablage ist nicht erreichbar.")
    return f"Passwort ist für {CLEAR_AFTER_S} Sekunden in der Zwischenablage."
