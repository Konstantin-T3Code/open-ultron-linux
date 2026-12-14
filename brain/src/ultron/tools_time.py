"""Uhr und Zeiterfassung: aktuelles Datum/Uhrzeit sowie der Zeitbericht aus `ultron.timereport`."""

from __future__ import annotations

import subprocess
import sys

from ultron.tools_common import WEEKDAYS_DE, local_now, local_tz

PERIODS = ("today", "yesterday", "week", "all")
NOT_AVAILABLE = "Zeiterfassung noch nicht verfügbar."
OUTPUT_MAX = 2000
TIMEOUT_S = 60


def now() -> str:
    """Gibt aktuelles lokales Datum, Wochentag und Uhrzeit zurück."""
    dt = local_now()
    return f"{WEEKDAYS_DE[dt.weekday()]}, {dt:%d.%m.%Y}, {dt:%H:%M} Uhr ({local_tz().key})"


def time_report(period: str = "today") -> str:
    """Zeitbericht (Zeiterfassung) für `period`: today, yesterday, week oder all."""
    p = (period or "today").strip().lower()
    if p not in PERIODS:
        return "Fehler: period muss today, yesterday, week oder all sein."
    cmd = [
        sys.executable,
        "-m",
        "ultron.timereport",
        "--period",
        p,
        "--short",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return NOT_AVAILABLE
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        return NOT_AVAILABLE
    if len(out) > OUTPUT_MAX:
        out = out[:OUTPUT_MAX] + "\n… (gekürzt)"
    return out
