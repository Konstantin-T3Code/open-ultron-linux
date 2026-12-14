"""Erinnerungs-Tools: Desktop-Benachrichtigungen über die Omarchy-CLI (`omarchy reminder`)."""

from __future__ import annotations

import json
import math
import re
import subprocess
from datetime import UTC, datetime, timedelta

from ultron.tools_common import local_now

OMARCHY = "omarchy"
MAX_MINUTES = 7 * 24 * 60
MESSAGE_MAX = 200
TIMEOUT_S = 15


def _run(*args: str) -> subprocess.CompletedProcess | str:
    """Startet `omarchy reminder …` mit Argumentliste (nie Shell). Gibt Ergebnis oder Fehlertext zurück."""
    try:
        return subprocess.run(
            [OMARCHY, "reminder", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        return "Fehler: omarchy nicht gefunden."
    except subprocess.TimeoutExpired:
        return "Fehler: omarchy antwortet nicht."


def _failure(proc) -> str:
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    return f"Fehler: omarchy meldet: {detail[-1] if detail else 'unbekannter Fehler'}"


def target_from_at(at: str, now: datetime) -> datetime:
    """Zielzeit aus 'HH:MM' (heute, sonst morgen) oder ISO 'YYYY-MM-DDTHH:MM' (lokale Zeit).

    Wirft ValueError bei ungültiger Eingabe oder einem Zeitpunkt in der Vergangenheit.
    """
    s = (at or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour > 23 or minute > 59:
            raise ValueError("Uhrzeit ungültig")
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
    else:
        try:
            parsed = datetime.fromisoformat(s)
        except ValueError as exc:
            raise ValueError("Zeit nicht verstanden. Nutze HH:MM oder YYYY-MM-DDTHH:MM.") from exc
        target = parsed.astimezone(now.tzinfo) if parsed.tzinfo else parsed.replace(tzinfo=now.tzinfo)
    if target.astimezone(UTC).astimezone(now.tzinfo) != target:
        raise ValueError("Diese Ortszeit gibt es wegen der Zeitumstellung nicht.")
    if target.timestamp() <= now.timestamp():
        raise ValueError("Dieser Zeitpunkt liegt in der Vergangenheit.")
    return target


def minutes_until(target: datetime, now: datetime) -> int:
    """Minuten bis zum Ziel, aufgerundet, mindestens 1."""
    return max(1, math.ceil((target.timestamp() - now.timestamp()) / 60))


def _when(target: datetime, now: datetime) -> str:
    if target.date() == now.date():
        return f"{target:%H:%M} Uhr"
    if target.date() == (now + timedelta(days=1)).date():
        return f"morgen {target:%H:%M} Uhr"
    return f"{target:%d.%m.%Y} {target:%H:%M} Uhr"


def reminder_set(message: str, in_minutes: int | None = None, at: str | None = None) -> str:
    """Setzt eine Desktop-Erinnerung. Genau eines angeben: `in_minutes` (z. B. 15) oder `at`
    (Uhrzeit 'HH:MM', heute oder morgen, oder ISO 'YYYY-MM-DDTHH:MM').
    """
    msg = " ".join((message or "").split())
    if not msg:
        return "Fehler: Erinnerungstext fehlt."
    if len(msg) > MESSAGE_MAX:
        return f"Fehler: Text zu lang (max. {MESSAGE_MAX} Zeichen)."
    if msg.startswith("-"):
        return "Fehler: Erinnerungstext darf nicht mit '-' beginnen."
    if (in_minutes is None) == (at is None):
        return "Fehler: Bitte genau eines angeben: in_minutes oder at."

    now = local_now()
    try:
        if in_minutes is not None:
            if isinstance(in_minutes, bool) or int(in_minutes) != in_minutes:
                return "Fehler: in_minutes muss eine ganze Zahl sein."
            minutes = int(in_minutes)
            if not 1 <= minutes <= MAX_MINUTES:
                return f"Fehler: in_minutes muss zwischen 1 und {MAX_MINUTES} liegen."
            target = (now.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(now.tzinfo)
        else:
            target = target_from_at(at, now)
            minutes = minutes_until(target, now)
    except ValueError as exc:
        return f"Fehler: {exc}"

    result = _run(str(minutes), msg)
    if isinstance(result, str):
        return result
    if result.returncode != 0:
        return _failure(result)
    return f"Erinnerung gesetzt für {_when(target, now)} (in {minutes} Min): {msg}"


def _entry_text(entry) -> str:
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return str(entry)
    text = entry.get("message") or entry.get("text") or entry.get("title") or ""
    when = entry.get("atTime") or entry.get("time") or entry.get("at") or entry.get("due") or entry.get("when") or ""
    if text and when:
        return f"{when}: {text}"
    return text or json.dumps(entry, ensure_ascii=False)[:160]


def reminder_list() -> str:
    """Listet die aktiven Erinnerungen auf dem Laptop."""
    result = _run("show", "--json")
    if isinstance(result, str):
        return result
    if result.returncode != 0:
        return _failure(result)
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return "Fehler: omarchy lieferte keine lesbare Liste."
    entries = data.get("reminders") or []
    if not entries:
        return "Keine Erinnerungen aktiv."
    lines = [f"{len(entries)} Erinnerung(en):"]
    lines += [f"- {_entry_text(e)}" for e in entries]
    return "\n".join(lines)


def reminder_clear() -> str:
    """Löscht alle Erinnerungen auf dem Laptop."""
    result = _run("clear")
    if isinstance(result, str):
        return result
    if result.returncode != 0:
        return _failure(result)
    return "Alle Erinnerungen gelöscht."
