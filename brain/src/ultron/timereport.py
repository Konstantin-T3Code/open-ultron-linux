"""Zeitbericht für Ultron: wie lange du wirklich am Projekt gearbeitet hast.

Zwei Quellen, getrennt ausgewiesen:
- gemessen: Orb-Tracker, Tagesdateien ~/.local/state/ultron/time/YYYY-MM-DD.json.
  Der Orb zählt 15-s-Schritte nur, wenn du in den letzten 30 s Tastatur oder Maus
  benutzt hast UND ein Projektfenster im Fokus ist. Nur diese Zahlen sind „aktiv“.
- geschätzt: Claude-Code-Transkripte des Projekts (*.jsonl), ausschließlich für die
  Zeit VOR dem Start des Trackers (TRACKER_START). Gezählt werden nur deine eigenen
  getippten Prompts in den Haupt-Chats; Antworten, Tool-Ergebnisse und Sub-Agent-
  Sitzungen (Briefs von T3 Code) zählen nicht. Je Prompt höchstens PROMPT_CAP Sekunden
  vor dem Prompt (Schreibzeit), damit Wartezeiten auf die KI nicht mitzählen.

Aufruf (im brain-Ordner):
    uv run python -m ultron.timereport
    ... [--period today|yesterday|week|all] [--short]
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from .config import project_dir, settings, transcript_folder
from .tools_common import local_tz

LOCAL_TZ = local_tz()
TRACKER_START = datetime.fromisoformat(settings["tracker_start"]) if settings["tracker_start"] else None
PROMPT_CAP = 120.0  # s: höchstens so viel Schreib-/Lesezeit vor jedem Prompt
PROJECT_NAME = settings["project_name"]
CHAT_THREAD = settings["chat_thread"]
TRACKER_DIR = Path.home() / ".local/state/ultron/time"
TRANSCRIPT_DIR = (
    Path(settings["transcript_dir"]).expanduser() if settings["transcript_dir"]
    else Path.home() / ".claude/projects" / transcript_folder(project_dir)
)
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MACHINE_PREFIX = "[T3 Code:"  # Nachrichten, die T3 an Sub-Agents schickt, sind keine Prompts des Menschen
PERIOD_PREFIX = {"today": "Heute", "yesterday": "Gestern", "week": "Diese Woche", "all": "Insgesamt"}


@dataclass(frozen=True)
class Event:
    when: datetime  # timezone-aware
    human: bool  # nur True für einen echten Prompt des Menschen


@dataclass
class Session:
    session_id: str
    title: str
    events: list[Event] = field(default_factory=list)
    delegated: bool = False  # Sub-Agent-Sitzung: ihr erster Prompt ist ein Brief von T3 Code


@dataclass
class TrackerDay:
    project: float = 0.0
    threads: dict[str, float] = field(default_factory=dict)
    windows: dict[str, float] = field(default_factory=dict)


# Geschätzt: Sitzungs-ID -> (Titel, Sekunden)
Estimate = dict[str, tuple[str, float]]


@dataclass
class DayTotals:
    day: date
    tracker: TrackerDay | None  # gemessen
    estimate: Estimate  # geschätzt (nur Zeit vor TRACKER_START)

    @property
    def measured(self) -> float:
        return self.tracker.project if self.tracker else 0.0

    @property
    def estimated(self) -> float:
        return sum(seconds for _, seconds in self.estimate.values())

    @property
    def project(self) -> float:
        return self.measured + self.estimated

    def measured_thread(self, title: str) -> float:
        return self.tracker.threads.get(title, 0.0) if self.tracker else 0.0

    def estimated_thread(self, title: str) -> float:
        return sum(seconds for name, seconds in self.estimate.values() if name == title)


# ---------- Hilfsfunktionen ----------

def _valid_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _seconds(value) -> float:
    return float(value) if _valid_number(value) else 0.0


def _clean_map(obj) -> dict[str, float]:
    """Nur die Einträge mit einer endlichen Zahl >= 0 (Schlüssel als Text)."""
    if not isinstance(obj, dict):
        return {}
    return {str(key): float(value) for key, value in obj.items() if _valid_number(value)}


def _parse_ts(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def fmt_duration(seconds: float) -> str:
    """Deutsche Dauer, auf ganze Minuten gerundet: '1 Stunde 20 Minuten', '55 Minuten'."""
    minutes = int(seconds / 60 + 0.5)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} {'Stunde' if hours == 1 else 'Stunden'}")
    if minutes or not hours:
        parts.append(f"{minutes} {'Minute' if minutes == 1 else 'Minuten'}")
    return " ".join(parts)


def split_by_day(start: datetime, end: datetime) -> dict[date, float]:
    """Sekunden je lokalem Tag, Intervalle über Mitternacht werden geteilt."""
    seconds: dict[date, float] = defaultdict(float)
    cursor = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)
    while cursor < end:
        local_day = cursor.astimezone(LOCAL_TZ).date()
        midnight = datetime.combine(local_day + timedelta(days=1), time.min, tzinfo=LOCAL_TZ)
        stop = min(end, midnight.astimezone(timezone.utc))
        seconds[local_day] += (stop - cursor).total_seconds()
        cursor = stop
    return dict(seconds)


# ---------- Tracker-Dateien (gemessen) ----------

def load_tracker(directory: Path) -> dict[date, TrackerDay]:
    days: dict[date, TrackerDay] = {}
    if not directory.is_dir():
        return days
    for path in sorted(directory.glob("*.json")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        days[day] = TrackerDay(
            project=_seconds(data.get("project_seconds")),
            threads=_clean_map(data.get("threads")),
            windows=_clean_map(data.get("windows")),
        )
    return days


# ---------- Claude-Code-Transkripte (geschätzt) ----------

def _user_text(content) -> str:
    """Text einer Nutzer-Nachricht; leer bei Tool-Ergebnissen."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        if any(isinstance(part, dict) and part.get("type") == "tool_result" for part in content):
            return ""
        texts = [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "text"]
        return "\n".join(text for text in texts if isinstance(text, str)).strip()
    return ""


def _is_human_prompt(text: str) -> bool:
    """Ein echter Prompt: Text, der nicht von T3 Code an einen Sub-Agent geschickt wurde."""
    return bool(text) and not text.startswith(MACHINE_PREFIX)


def parse_transcript(path: Path) -> Session:
    session = Session(session_id=path.stem, title="")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    first_text: str | None = None  # erster Nutzer-Text der Sitzung (entscheidet über „delegiert“)
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if kind == "custom-title":  # der letzte Titel gilt (Umbenennen im Chat)
            title = record.get("customTitle")
            if isinstance(title, str) and title.strip():
                session.title = title.strip()
            continue
        if kind not in ("user", "assistant", "system"):
            continue
        when = _parse_ts(record.get("timestamp"))
        if when is None:
            continue
        if kind == "user":
            if record.get("isMeta"):
                continue
            message = record.get("message")
            text = _user_text(message.get("content") if isinstance(message, dict) else None)
            if first_text is None and text:
                first_text = text
            session.events.append(Event(when, _is_human_prompt(text)))
        else:
            session.events.append(Event(when, False))  # Antworten, Tool-Ergebnisse, Hook-Meldungen
    session.events.sort(key=lambda event: event.when)
    session.delegated = first_text is not None and first_text.startswith(MACHINE_PREFIX)
    if not session.title:
        session.title = session.session_id
    return session


def load_sessions(directory: Path) -> list[Session]:
    if not directory.is_dir():
        return []
    return [parse_transcript(path) for path in sorted(directory.glob("*.jsonl"))]


def estimate_session(session: Session, cutoff: datetime) -> dict[date, float]:
    """Geschätzte Sekunden je Tag für die Zeit vor dem Tracker.

    Je Prompt des Menschen zählt das Intervall vor dem Prompt, höchstens PROMPT_CAP
    Sekunden und höchstens bis zum vorherigen Prompt. Der erste Prompt bekommt PROMPT_CAP.
    Alles ab dem Tracker-Start wird weggelassen (dort zählt nur gemessene Zeit).
    """
    seconds: dict[date, float] = defaultdict(float)
    previous: datetime | None = None
    for event in session.events:
        if not event.human:
            continue
        gap = PROMPT_CAP if previous is None else min(PROMPT_CAP, (event.when - previous).total_seconds())
        previous = event.when
        end = min(event.when, cutoff)
        start = event.when - timedelta(seconds=max(gap, 0.0))
        if end <= start:
            continue
        for day, amount in split_by_day(start, end).items():
            seconds[day] += amount
    return dict(seconds)


def estimate_days(sessions: list[Session], cutoff: datetime) -> dict[date, Estimate]:
    result: dict[date, Estimate] = defaultdict(dict)
    for session in sessions:
        if session.delegated:  # Sub-Agent-Sitzungen gehören nicht dem Menschen
            continue
        for day, seconds in estimate_session(session, cutoff).items():
            if seconds <= 0:
                continue
            _, total = result[day].get(session.session_id, (session.title, 0.0))
            result[day][session.session_id] = (session.title, total + seconds)
    return dict(result)


# ---------- Bericht ----------

def select_days(period: str, today: date, available: set[date]) -> list[date]:
    if period == "today":
        return [today]
    if period == "yesterday":
        return [today - timedelta(days=1)]
    if period == "week":  # Montag bis heute
        monday = today - timedelta(days=today.weekday())
        return [monday + timedelta(days=offset) for offset in range((today - monday).days + 1)]
    return sorted(day for day in available if day <= today)


def _period_label(period: str, today: date, days: list[date]) -> str:
    if period == "today":
        return f"heute ({today:%d.%m.%Y})"
    if period == "yesterday":
        return f"gestern ({days[0]:%d.%m.%Y})"
    if period == "week" and days:
        return f"diese Woche ({days[0]:%d.%m.%Y} bis {today:%d.%m.%Y})"
    return "alle Tage mit Daten"


def short_text(period: str, totals: list[DayTotals]) -> str:
    measured = sum(day.measured for day in totals)
    estimated = sum(day.estimated for day in totals)
    if period == "yesterday":
        if totals[0].tracker is None:
            return f"Gestern fehlen Messdaten für das Projekt {PROJECT_NAME}."
        return f"Gestern wurden {fmt_duration(measured)} aktive Zeit am Projekt {PROJECT_NAME} gemessen."
    prefix = PERIOD_PREFIX[period]
    if int((measured + estimated) / 60 + 0.5) == 0:
        return f"{prefix} warst du keine Minute aktiv am Projekt {PROJECT_NAME}."
    if int(estimated / 60 + 0.5) == 0:
        return (
            f"{prefix} warst du {fmt_duration(measured)} aktiv am Projekt {PROJECT_NAME}, "
            f"davon {fmt_duration(measured)} gemessen."
        )
    return (
        f"{prefix} warst du {fmt_duration(measured + estimated)} aktiv am Projekt {PROJECT_NAME}, "
        f"davon {fmt_duration(measured)} gemessen und {fmt_duration(estimated)} geschätzt."
    )


def _day_block(day: DayTotals, chat: str, cutoff: datetime | None) -> list[str]:
    tracker = day.tracker
    lines = [
        f"{WEEKDAYS[day.day.weekday()]}, {day.day:%d.%m.%Y}",
        f"  Projekt: {fmt_duration(day.project)}   "
        f"(gemessen {fmt_duration(day.measured)} · geschätzt {fmt_duration(day.estimated)})",
    ]
    if tracker is None:
        lines.append("  Gemessen (Tracker): keine Daten (Tracker lief an diesem Tag nicht)")
    else:
        lines.append("  Gemessen (Tracker):")
        for name, seconds in sorted(tracker.threads.items(), key=lambda item: -item[1]):
            lines.append(f"    - Thread {name}: {fmt_duration(seconds)}")
        for name, seconds in sorted(tracker.windows.items(), key=lambda item: -item[1]):
            lines.append(f"    - Fenster {name}: {fmt_duration(seconds)}")
    if day.estimate and cutoff:
        lines.append(f"  Geschätzt (nur deine Prompts, vor {cutoff:%d.%m.%Y %H:%M} Uhr):")
        for session_id, (title, seconds) in sorted(day.estimate.items(), key=lambda item: -item[1][1]):
            lines.append(f"    - {title} (Sitzung {session_id[:8]}): {fmt_duration(seconds)}")
    lines.append(
        f"  In diesem Chat ({chat}): {fmt_duration(day.measured_thread(chat) + day.estimated_thread(chat))}"
        f" (gemessen {fmt_duration(day.measured_thread(chat))} · geschätzt {fmt_duration(day.estimated_thread(chat))})"
    )
    return lines


def long_text(period: str, today: date, totals: list[DayTotals], chat: str, cutoff: datetime | None) -> str:
    days_with_data = [day for day in totals if day.tracker or day.estimate]
    lines = [f"Zeitbericht {PROJECT_NAME}: {_period_label(period, today, [day.day for day in totals])}"]
    if not days_with_data:
        lines += ["", "Keine Daten für diesen Zeitraum."]
        return "\n".join(lines)
    for day in days_with_data:
        lines += [""] + _day_block(day, chat, cutoff)
    measured = sum(day.measured for day in totals)
    estimated = sum(day.estimated for day in totals)
    lines += [
        "",
        "Gesamt",
        f"  Projekt: {fmt_duration(measured + estimated)} "
        f"(gemessen {fmt_duration(measured)} · geschätzt {fmt_duration(estimated)})",
        f"  In diesem Chat ({chat}): "
        f"{fmt_duration(sum(day.measured_thread(chat) + day.estimated_thread(chat) for day in totals))} "
        f"(gemessen {fmt_duration(sum(day.measured_thread(chat) for day in totals))} · "
        f"geschätzt {fmt_duration(sum(day.estimated_thread(chat) for day in totals))})",
    ]
    return "\n".join(lines)


def build_report(
    period: str,
    today: date,
    tracker: dict[date, TrackerDay],
    estimates: dict[date, Estimate],
    chat: str = CHAT_THREAD,
    short: bool = False,
    cutoff: datetime | None = TRACKER_START,
) -> str:
    days = select_days(period, today, set(tracker) | set(estimates))
    totals = [DayTotals(day, tracker.get(day), estimates.get(day, {})) for day in days]
    if short:
        return short_text(period, totals)
    return long_text(period, today, totals, chat, cutoff)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ultron.timereport",
        description="Zeitbericht: gemessene und geschätzte aktive Zeit am Projekt Ultron.",
    )
    parser.add_argument("--period", choices=list(PERIOD_PREFIX), default="today")
    parser.add_argument("--short", action="store_true", help="nur ein kurzer Satz")
    parser.add_argument("--tracker-dir", type=Path, default=TRACKER_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--transcript-dir", type=Path, default=TRANSCRIPT_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--tracker-start", type=datetime.fromisoformat, default=TRACKER_START, help=argparse.SUPPRESS)
    parser.add_argument("--chat", default=CHAT_THREAD, help="Titel des Chats für „in diesem Chat“")
    args = parser.parse_args(argv)

    cutoff = args.tracker_start
    if cutoff and not cutoff.tzinfo:
        cutoff = cutoff.replace(tzinfo=LOCAL_TZ)
    today = datetime.now(LOCAL_TZ).date()
    tracker = load_tracker(args.tracker_dir)
    # The spoken yesterday report uses only tracker data.
    estimates = {} if cutoff is None or (args.short and args.period == "yesterday") else estimate_days(
        load_sessions(args.transcript_dir), cutoff
    )
    print(build_report(args.period, today, tracker, estimates, chat=args.chat, short=args.short, cutoff=cutoff))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
