import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from unittest.mock import patch
from zoneinfo import ZoneInfo

from ultron import timereport as tr


def setUpModule():
    timezone_patch = patch.object(tr, "LOCAL_TZ", ZoneInfo("Europe/Vienna"))
    timezone_patch.start()
    unittest.addModuleCleanup(timezone_patch.stop)


CHAT = tr.CHAT_THREAD
TODAY = date(2026, 12, 13)  # Sonntag
CUTOFF = datetime(2026, 12, 13, 19, 0, tzinfo=timezone.utc)  # 20:00 Wiener Zeit
BRIEF = "[T3 Code: the agent in T3 thread \"x\" sent this message, not the user.]\n\nAct as the sub-agent."


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def ev(text: str, human: bool) -> tr.Event:
    return tr.Event(utc(text), human)


def line(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def user_prompt(ts: str, text: str) -> dict:
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}


def tool_result(ts: str) -> dict:
    return {
        "type": "user",
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]},
    }


def assistant(ts: str) -> dict:
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": []}}


def session_from(events: list[tr.Event], title: str = CHAT, delegated: bool = False) -> tr.Session:
    return tr.Session(session_id="s1", title=title, events=sorted(events, key=lambda e: e.when), delegated=delegated)


def estimate_total(session: tr.Session, cutoff: datetime = CUTOFF) -> float:
    return sum(tr.estimate_session(session, cutoff).values())


class DurationTest(unittest.TestCase):
    def test_german_durations(self):
        self.assertEqual(tr.fmt_duration(0), "0 Minuten")
        self.assertEqual(tr.fmt_duration(60), "1 Minute")
        self.assertEqual(tr.fmt_duration(55 * 60), "55 Minuten")
        self.assertEqual(tr.fmt_duration(80 * 60), "1 Stunde 20 Minuten")
        self.assertEqual(tr.fmt_duration(2 * 3600), "2 Stunden")
        self.assertEqual(tr.fmt_duration(3600 + 60), "1 Stunde 1 Minute")
        self.assertEqual(tr.fmt_duration(59.6), "1 Minute")


class TranscriptParsingTest(unittest.TestCase):
    def _parse(self, records: list[dict], name: str = "abc-123.jsonl") -> tr.Session:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text("\n".join(line(r) for r in records) + "\nkaputt{\n", encoding="utf-8")
            return tr.parse_transcript(path)

    def test_classifies_prompts_and_skips_noise(self):
        session = self._parse([
            {"type": "custom-title", "customTitle": "Alter Titel"},
            {"type": "custom-title", "customTitle": CHAT},
            user_prompt("2026-12-13T10:00:00.000Z", "bitte den Orb bauen"),
            tool_result("2026-12-13T10:00:05.000Z"),
            user_prompt("2026-12-13T10:01:00.000Z", "[T3 Code: the agent in T3 thread x sent this message]\n\nmach weiter"),
            {**user_prompt("2026-12-13T10:02:00.000Z", "Caveat"), "isMeta": True},
            assistant("2026-12-13T10:02:10.000Z"),
            {"type": "system", "subtype": "stop_hook_summary", "timestamp": "2026-12-13T10:02:11.000Z"},
            {"type": "assistant", "message": {}},  # ohne Zeitstempel
            {"type": "queue-operation", "timestamp": "2026-12-13T10:03:00.000Z"},
            {"type": "user", "timestamp": "2026-12-13T10:04:00.000Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "Frage mit Liste"}]}},
        ])
        self.assertEqual(session.title, CHAT)
        self.assertEqual(session.session_id, "abc-123")
        self.assertFalse(session.delegated)
        self.assertEqual(
            [(e.when.strftime("%H:%M:%S"), e.human) for e in session.events],
            [
                ("10:00:00", True),   # echter Prompt
                ("10:00:05", False),  # Tool-Ergebnis
                ("10:01:00", False),  # Nachricht von T3 an einen Sub-Agent
                ("10:02:10", False),  # Antwort
                ("10:02:11", False),  # Hook-Meldung
                ("10:04:00", True),   # Prompt als Liste mit Text
            ],
        )

    def test_title_falls_back_to_session_id(self):
        self.assertEqual(self._parse([], name="sess-9.jsonl").title, "sess-9")

    def test_session_started_by_t3_brief_is_delegated(self):
        session = self._parse([
            user_prompt("2026-12-13T10:00:00.000Z", BRIEF),
            assistant("2026-12-13T10:00:10.000Z"),
            user_prompt("2026-12-13T10:05:00.000Z", "Wie läuft's?"),
        ])
        self.assertTrue(session.delegated)
        # Der Mensch hat in dieser Sitzung nie etwas getippt: der Brief ist nicht „human“.
        self.assertEqual([e.human for e in session.events], [False, False, True])

    def test_main_session_with_later_t3_message_is_not_delegated(self):
        session = self._parse([
            user_prompt("2026-12-13T10:00:00.000Z", "verbinde bitte"),
            user_prompt("2026-12-13T10:01:00.000Z", BRIEF),
        ])
        self.assertFalse(session.delegated)


class EstimateTest(unittest.TestCase):
    def test_first_prompt_counts_the_cap_before_it(self):
        self.assertEqual(estimate_total(session_from([ev("2026-12-13T10:00:00Z", True)])), tr.PROMPT_CAP)

    def test_short_gap_to_previous_prompt_is_used(self):
        events = [ev("2026-12-13T10:00:00Z", True), ev("2026-12-13T10:00:45Z", True)]
        self.assertEqual(estimate_total(session_from(events)), tr.PROMPT_CAP + 45)

    def test_long_gap_is_capped_at_two_minutes(self):
        # Zwischen den Prompts hat die KI 20 Minuten gearbeitet: nur 2 Minuten zählen.
        events = [ev("2026-12-13T10:00:00Z", True), ev("2026-12-13T10:20:00Z", True)]
        self.assertEqual(estimate_total(session_from(events)), 2 * tr.PROMPT_CAP)

    def test_assistant_and_tool_events_do_not_count(self):
        # Nur Antworten der KI: keine einzige Sekunde.
        events = [ev("2026-12-13T10:00:00Z", False), ev("2026-12-13T10:01:00Z", False)]
        self.assertEqual(estimate_total(session_from(events)), 0.0)

    def test_gap_is_measured_between_user_prompts_only(self):
        # Die Antwort um 10:01 verkürzt die Lücke nicht und verlängert sie nicht.
        events = [
            ev("2026-12-13T10:00:00Z", True),
            ev("2026-12-13T10:01:00Z", False),
            ev("2026-12-13T10:01:30Z", True),
        ]
        self.assertEqual(estimate_total(session_from(events)), tr.PROMPT_CAP + 90)

    def test_prompts_after_the_tracker_start_are_not_estimated(self):
        # Prompt um 20:00:30 Wiener Zeit (19:00:30 UTC) liegt nach dem Tracker-Start.
        events = [ev("2026-12-13T18:58:00Z", True), ev("2026-12-13T19:00:30Z", True)]
        # Erster Prompt: 120 s davor. Zweiter: Lücke 150 s -> 120 s davor, davon nur 18:58:30-19:00 vor dem Start.
        self.assertEqual(sum(tr.estimate_session(session_from(events), CUTOFF).values()), 120 + 90)
        late = [ev("2026-12-13T19:30:00Z", True)]
        self.assertEqual(tr.estimate_session(session_from(late), CUTOFF), {})

    def test_interval_is_clipped_at_the_cutoff(self):
        # Zweiter Prompt 19:00:30 UTC, Lücke 120 s -> Intervall 18:58:30-19:00:30, geclippt auf 18:58:30-19:00 = 90 s.
        events = [ev("2026-12-13T18:58:30Z", True), ev("2026-12-13T19:00:30Z", True)]
        # Erster Prompt: 120 s davor.
        self.assertEqual(sum(tr.estimate_session(session_from(events), CUTOFF).values()), 120 + 90)

    def test_intervals_across_midnight_are_split_by_local_day(self):
        # 23:01 Wiener Zeit am 14.12. (22:01 UTC am 13.12. wäre 23:01 Wien -> hier 23:01 UTC = 00:01 Wien)
        cutoff = datetime(2026, 12, 14, 19, 0, tzinfo=timezone.utc)
        events = [ev("2026-12-13T22:00:00Z", True), ev("2026-12-13T23:01:00Z", True)]
        parts = tr.estimate_session(session_from(events), cutoff)
        # Erster Prompt: 21:58-22:00 UTC = 120 s am 13.12. Zweiter: 22:59-23:01 UTC = 60 s am 13.12. + 60 s am 14.12.
        self.assertEqual(parts[date(2026, 12, 13)], 180.0)
        self.assertEqual(parts[date(2026, 12, 14)], 60.0)

    def test_delegated_sessions_are_never_estimated(self):
        sessions = [
            session_from([ev("2026-12-13T10:00:00Z", True)], title="Sub-Agent", delegated=True),
            session_from([ev("2026-12-13T10:00:00Z", True)], title=CHAT),
        ]
        estimates = tr.estimate_days(sessions, CUTOFF)
        self.assertEqual(list(estimates[TODAY].values()), [(CHAT, tr.PROMPT_CAP)])


class SplitByDayTest(unittest.TestCase):
    def test_spring_and_fall_days(self):
        for month, day, hours in [(3, 29, 23), (10, 25, 25)]:
            start = datetime(2026, month, day, tzinfo=tr.LOCAL_TZ)
            end = datetime(2026, month, day + 1, tzinfo=tr.LOCAL_TZ)
            self.assertEqual(tr.split_by_day(start, end), {start.date(): hours * 3600})

    def test_split_uses_vienna_midnight(self):
        # 23:30 bis 00:30 Wiener Zeit (UTC+1 im Winter)
        parts = tr.split_by_day(utc("2026-12-13T22:30:00Z"), utc("2026-12-13T23:30:00Z"))
        self.assertEqual(parts, {date(2026, 12, 13): 1800.0, date(2026, 12, 14): 1800.0})


class TrackerFilesTest(unittest.TestCase):
    def test_invalid_values_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "2026-12-13.json").write_text(json.dumps({
                "date": "2026-12-13",
                "project_seconds": -5,
                "threads": {"A": 30, "B": -1, "C": "x", "D": True, "E": 0},
                "windows": {"com.t3tools.T3Code": 30},
            }), encoding="utf-8")
            (folder / "2026-12-12.json").write_text("{kaputt", encoding="utf-8")
            (folder / "notes.json").write_text("{}", encoding="utf-8")
            loaded = tr.load_tracker(folder)
        self.assertEqual(list(loaded), [date(2026, 12, 13)])
        day = loaded[date(2026, 12, 13)]
        self.assertEqual(day.project, 0.0)
        self.assertEqual(day.threads, {"A": 30.0, "E": 0.0})
        self.assertEqual(day.windows, {"com.t3tools.T3Code": 30.0})


class ReportTest(unittest.TestCase):
    def test_short_sentence_measured_only(self):
        tracker = {TODAY: tr.TrackerDay(project=80 * 60, threads={CHAT: 55 * 60})}
        text = tr.build_report("today", TODAY, tracker, {}, short=True)
        self.assertEqual(
            text,
            "Heute warst du 1 Stunde 20 Minuten aktiv am Projekt Ultron, davon 1 Stunde 20 Minuten gemessen.",
        )

    def test_short_sentence_with_estimate_says_what_is_measured(self):
        tracker = {TODAY: tr.TrackerDay(project=60 * 60)}
        estimates = {TODAY: {"s1": (CHAT, 10 * 60.0)}}
        text = tr.build_report("today", TODAY, tracker, estimates, short=True)
        self.assertEqual(
            text,
            "Heute warst du 1 Stunde 10 Minuten aktiv am Projekt Ultron, "
            "davon 1 Stunde gemessen und 10 Minuten geschätzt.",
        )

    def test_short_sentence_without_activity(self):
        text = tr.build_report("today", TODAY, {}, {}, short=True)
        self.assertEqual(text, "Heute warst du keine Minute aktiv am Projekt Ultron.")

    def test_agent_only_activity_is_not_counted(self):
        # Nur Sub-Agent-Sitzungen: keine Tracker-Daten, keine Schätzung.
        session = session_from([ev("2026-12-13T10:00:00Z", True)], title="Sub", delegated=True)
        estimates = tr.estimate_days([session], CUTOFF)
        text = tr.build_report("today", TODAY, {}, estimates, short=True)
        self.assertEqual(text, "Heute warst du keine Minute aktiv am Projekt Ultron.")

    def test_long_report_separates_measured_and_estimated(self):
        tracker = {TODAY: tr.TrackerDay(project=4800, threads={CHAT: 3300, "Fenster folio": 600})}
        estimates = {TODAY: {
            "87e017fd-caa0-4e2b": (CHAT, 2400.0),
            "51c5d4eb-dbb0": ("Ultron: Zeiterfassung", 360.0),
        }}
        text = tr.build_report("today", TODAY, tracker, estimates, cutoff=CUTOFF.astimezone(tr.LOCAL_TZ))
        self.assertIn("Zeitbericht Ultron: heute (13.12.2026)", text)
        self.assertIn("Sonntag, 13.12.2026", text)
        self.assertIn("Projekt: 2 Stunden 6 Minuten (gemessen 1 Stunde 20 Minuten · geschätzt 46 Minuten)", text)
        self.assertIn(f"- Thread {CHAT}: 55 Minuten", text)
        self.assertIn("- Thread Fenster folio: 10 Minuten", text)
        self.assertIn(f"- {CHAT} (Sitzung 87e017fd): 40 Minuten", text)
        self.assertIn("vor 13.12.2026 20:00 Uhr", text)
        self.assertIn(f"In diesem Chat ({CHAT}): 1 Stunde 35 Minuten (gemessen 55 Minuten · geschätzt 40 Minuten)", text)
        self.assertIn("Gesamt\n  Projekt: 2 Stunden 6 Minuten", text)

    def test_day_without_tracker_says_so(self):
        estimates = {TODAY: {"s1": (CHAT, 120.0)}}
        text = tr.build_report("today", TODAY, {}, estimates)
        self.assertIn("Gemessen (Tracker): keine Daten", text)

    def test_week_runs_from_monday_to_today(self):
        days = tr.select_days("week", TODAY, set())
        self.assertEqual(len(days), 7)
        self.assertEqual(days[0], date(2026, 12, 7))
        self.assertEqual(days[-1], TODAY)

    def test_all_only_uses_days_with_data_up_to_today(self):
        days = tr.select_days("all", TODAY, {date(2026, 12, 1), TODAY, date(2026, 12, 20)})
        self.assertEqual(days, [date(2026, 12, 1), TODAY])

    def test_main_reads_both_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tracker_dir = root / "time"
            transcript_dir = root / "transcripts"
            tracker_dir.mkdir()
            transcript_dir.mkdir()
            (tracker_dir / "2026-12-13.json").write_text(json.dumps({
                "date": "2026-12-13", "project_seconds": 600,
                "threads": {CHAT: 600}, "windows": {"com.t3tools.T3Code": 600},
            }), encoding="utf-8")
            records = [
                {"type": "custom-title", "customTitle": CHAT},
                user_prompt("2026-12-13T18:00:00.000Z", "hallo"),  # vor dem Tracker: geschätzt
                assistant("2026-12-13T18:00:30.000Z"),
                user_prompt("2026-12-13T18:30:00.000Z", "wie spät ist es"),  # vor dem Tracker: geschätzt
                assistant("2026-12-13T18:30:10.000Z"),
            ]
            (transcript_dir / "87e017fd.jsonl").write_text("\n".join(line(r) for r in records), encoding="utf-8")
            (transcript_dir / "sub.jsonl").write_text("\n".join(line(r) for r in [
                {"type": "custom-title", "customTitle": "Sub"},
                user_prompt("2026-12-13T18:00:00.000Z", BRIEF),
            ]), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = tr.main([
                    "--period", "all", "--short",
                    "--tracker-dir", str(tracker_dir), "--transcript-dir", str(transcript_dir),
                    "--tracker-start", "2026-12-13T19:00:00+00:00",
                ])
        self.assertEqual(code, 0)
        self.assertEqual(
            out.getvalue().strip(),
            "Insgesamt warst du 14 Minuten aktiv am Projekt Ultron, "
            "davon 10 Minuten gemessen und 4 Minuten geschätzt.",
        )


if __name__ == "__main__":
    unittest.main()
