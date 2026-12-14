import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from ultron import config, daemon, timereport, tools_time


class BriefingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state/briefing.json"
        self.enterContext(patch.object(daemon, "BRIEFING_STATE", self.state))
        self.enterContext(patch.dict(daemon.settings, briefing={"enabled": True, "after": "05:00"}))
        self.enterContext(patch("ultron.audio.orb"))
        self.brain = Mock(cancel=threading.Event())
        self.transcriber = Mock()
        self.transcriber.transcribe.return_value = ("Wie spät ist es?", "de")

    def test_time_window_and_config(self):
        self.assertFalse(daemon.briefing_due(datetime(2026, 12, 13, 4, 59)))
        self.assertTrue(daemon.briefing_due(datetime(2026, 12, 13, 5)))
        path = self.state.with_suffix(".toml")
        path.parent.mkdir()
        path.write_text('[briefing]\nafter="08:30"\nenabled=true')
        daemon.settings["briefing"] = config.load(path)["briefing"]
        self.assertFalse(daemon.briefing_due(datetime(2026, 12, 13, 8, 29)))
        self.assertTrue(daemon.briefing_due(datetime(2026, 12, 13, 8, 30)))
        daemon.settings["briefing"]["enabled"] = False
        self.assertFalse(daemon.briefing_due(datetime(2026, 12, 13, 23)))

    @patch("ultron.daemon.respond", return_value="Guten Morgen.")
    @patch("ultron.audio.chime")
    @patch("ultron.audio.record")
    def test_first_wake_before_request_and_persistence(self, record, chime, respond):
        now = datetime(2026, 12, 13, 8)
        wake = Mock()
        wake.wait.side_effect = [None, None, KeyboardInterrupt]
        record.side_effect = [b"first", None, b"second", None]
        with patch.object(daemon, "datetime") as clock, self.assertRaises(KeyboardInterrupt):
            clock.now.return_value = now
            daemon.listen(self.brain, self.transcriber, wake)
        self.assertEqual([call.args[2] for call in respond.call_args_list],
                         [daemon.BRIEFING_PROMPT, "Wie spät ist es?", "Wie spät ist es?"])
        self.assertEqual(json.loads(self.state.read_text()), {"date": "2026-12-13"})
        self.assertFalse(daemon.briefing_due(now))
        self.assertTrue(daemon.briefing_due(datetime(2026, 12, 14, 5)))
        self.state.write_text("{")
        with self.assertLogs("ultron.daemon", "WARNING"):
            self.assertTrue(daemon.briefing_due(now))

    @patch("ultron.daemon.respond", return_value="Guten Morgen.")
    def test_phrases_repeat_without_double_briefing(self, respond):
        for i, phrase in enumerate(["Guten Morgen, Ultron!", "BRIEFING.", "Was steht heute an?"]):
            self.transcriber.transcribe.return_value = (phrase, "de")
            daemon.process(self.brain, self.transcriber, None, automatic=i == 0, follow_up=i > 0)
            self.assertEqual(respond.call_count, i + 1)
            self.assertEqual(respond.call_args.args[2], daemon.BRIEFING_PROMPT)
        self.assertFalse(daemon.briefing_requested("Erinnere mich ans Briefing."))

    @patch("ultron.daemon.respond")
    def test_interruption_skips_request_and_state(self, respond):
        self.brain.cancel.set()
        daemon.process(self.brain, self.transcriber, None, automatic=True, wake=Mock())
        respond.assert_called_once()
        self.assertFalse(self.state.exists())

    @patch("ultron.daemon.respond")
    def test_dry_run_never_speaks_or_marks_today(self, respond):
        def ask(text, lang, emit, mark):
            emit("Hallo.")
            emit("Zweiter Satz.")
            return "Zweiter Satz."

        self.brain.ask.side_effect = ask
        with redirect_stdout(io.StringIO()) as output:
            daemon.briefing(self.brain, dry_run=True)
        self.assertEqual(output.getvalue(), "Hallo. Zweiter Satz.\n")
        respond.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_yesterday_measured_only(self):
        today = date(2027, 1, 1)
        yesterday = date(2026, 12, 31)
        tracker = {yesterday: timereport.TrackerDay(project=600), today: timereport.TrackerDay(project=300)}
        estimates = {yesterday: {"id": ("chat", 1200)}}
        report = timereport.build_report("yesterday", today, tracker, estimates, short=True)
        self.assertIn(timereport.fmt_duration(600), report)
        self.assertIn("Messdaten", timereport.build_report("yesterday", today, {}, estimates, short=True))
        with patch.object(tools_time.subprocess, "run", return_value=Mock(returncode=0, stdout=report)) as run:
            self.assertEqual(tools_time.time_report("yesterday"), report)
            self.assertIn("yesterday", run.call_args.args[0])
