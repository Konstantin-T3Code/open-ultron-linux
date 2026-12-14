"""Orb-Tools: Ultron bewegt und zeigt seinen Orb auf dem Desktop.

Die Quickshell-Shell hat dafür die IPC `omarchy-shell ultron move|wander|show|hide`
(siehe orb/Service.qml). Die Befehle laufen als Argumentliste, nie über eine Shell.
"""

from __future__ import annotations

import os
import re
import subprocess

SHELL = "omarchy-shell"
OMARCHY_PATH = "/usr/share/omarchy"  # omarchy-shell refuses to run without it
TIMEOUT_S = 10
OK = "ok"

# IPC-Stelle -> Antwort an den Nutzer.
REPLIES = {
    "top-left": "Ich bin jetzt oben links.",
    "top": "Ich bin jetzt oben in der Mitte.",
    "top-right": "Ich bin jetzt oben rechts.",
    "left": "Ich bin jetzt am linken Rand.",
    "center": "Ich bin jetzt in der Mitte.",
    "right": "Ich bin jetzt am rechten Rand.",
    "bottom-left": "Ich bin jetzt unten links.",
    "bottom": "Ich bin jetzt unten in der Mitte.",
    "bottom-right": "Ich bin jetzt unten rechts, in meiner Ecke.",
    "nudge-left": "Ich bin ein Stück nach links gerutscht.",
    "nudge-right": "Ich bin ein Stück nach rechts gerutscht.",
    "nudge-up": "Ich bin ein Stück nach oben gerutscht.",
    "nudge-down": "Ich bin ein Stück nach unten gerutscht.",
}

# Wortstämme (Präfixe) für Richtungen, deutsch und englisch.
_UP = ("ob", "top", "hoch", "rauf", "up")
_DOWN = ("unt", "bottom", "runter", "down")
_LEFT = ("link", "left")
_RIGHT = ("recht", "right")
_CENTER = {"mitte", "mittig", "center", "centre", "middle", "zentrum", "zentral"}
# Wörter, die ein kleines Stück statt der ganzen Stelle meinen.
_NUDGE = {"nach", "bisschen", "wenig", "etwas", "leicht", "klein", "kleines",
          "stück", "hoch", "rauf", "runter"}
_NUDGE_FOR = {"top": "nudge-up", "bottom": "nudge-down", "left": "nudge-left", "right": "nudge-right"}


def spot_for(text: str) -> str | None:
    """Übersetzt Nutzerworte ("geh nach links oben", "Mitte", "ein bisschen nach rechts")
    in eine IPC-Stelle. Akzeptiert auch die IPC-Werte selbst (top-left, nudge-up, ...).
    Gibt None zurück, wenn nichts erkennbar ist.
    """
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())
    vertical = horizontal = None
    nudge = center = corner = False
    for word in words:
        if word.startswith(_UP):
            vertical = "top"
        elif word.startswith(_DOWN):
            vertical = "bottom"
        elif word.startswith(_LEFT):
            horizontal = "left"
        elif word.startswith(_RIGHT):
            horizontal = "right"
        if word in _CENTER:
            center = True
        if word in _NUDGE or word.startswith("nudge"):
            nudge = True
        if word == "ecke":
            corner = True

    if vertical and horizontal:
        return f"{vertical}-{horizontal}"
    direction = vertical or horizontal
    if direction:
        return _NUDGE_FOR[direction] if nudge else direction
    if center:
        return "center"
    if corner:
        return "bottom-right"
    return None


def _ipc(*args: str) -> str:
    """Ruft `omarchy-shell ultron <args>`. Gibt "ok" oder eine Fehlermeldung zurück."""
    try:
        env = {**os.environ, "OMARCHY_PATH": os.environ.get("OMARCHY_PATH") or OMARCHY_PATH}
        proc = subprocess.run(
            [SHELL, "ultron", *args],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
            env=env,
        )
    except FileNotFoundError:
        return "Fehler: omarchy-shell nicht gefunden."
    except subprocess.TimeoutExpired:
        return "Fehler: omarchy-shell antwortet nicht."
    answer = (proc.stdout or "").strip()
    if proc.returncode != 0 or answer != OK:
        detail = answer or (proc.stderr or "").strip() or "unbekannter Fehler"
        return f"Fehler: omarchy-shell meldet: {detail.splitlines()[-1]}"
    return OK


def orb_move(where: str) -> str:
    """Bewegt Ultrons Orb auf dem Bildschirm an eine Stelle. Nutze das, wenn der Nutzer Ultron
    bittet, irgendwohin zu gehen oder zu rutschen, zum Beispiel "geh nach links oben", "komm in
    die Mitte", "ein bisschen nach rechts", "zurück in die Ecke", "flieg nach unten".
    `where` sind die Worte des Nutzers oder eine Stelle: "oben links", "oben rechts", "unten links",
    "unten rechts", "oben", "unten", "links", "rechts", "Mitte", "Ecke", oder "nach links",
    "nach rechts", "hoch", "runter" und "ein bisschen nach ..." für ein kleines Stück.
    """
    spot = spot_for(where)
    if spot is None:
        return f'Ich weiß nicht, wohin ich soll ("{where}"). Sag zum Beispiel "oben links" oder "in die Mitte".'
    answer = _ipc("move", spot)
    if answer != OK:
        return answer
    return REPLIES[spot]


def orb_wander(on: bool) -> str:
    """Lässt Ultrons Orb langsam und sanft auf dem Bildschirm herumfliegen (on=True), oder stoppt
    ihn dort, wo er gerade ist (on=False). Nutze on=True, wenn der Nutzer sagt, Ultron soll
    herumfliegen, schweben oder sich umsehen. Nutze on=False bei "bleib stehen", "hör auf" oder
    "bleib, wo du bist".
    """
    answer = _ipc("wander", "on" if on else "off")
    if answer != OK:
        return answer
    return "Ich fliege jetzt herum." if on else "Ich bleibe stehen, wo ich gerade bin."


def orb_visibility(show: bool) -> str:
    """Zeigt Ultrons Orb auf dem Bildschirm (show=True) oder versteckt ihn (show=False).
    Nutze show=False bei "versteck dich", "geh weg" oder "verschwinde", und show=True bei
    "zeig dich", "komm wieder" oder "du darfst wieder sichtbar sein".
    """
    answer = _ipc("show" if show else "hide")
    if answer != OK:
        return answer
    return "Ich zeige mich wieder." if show else "Ich verstecke mich."
