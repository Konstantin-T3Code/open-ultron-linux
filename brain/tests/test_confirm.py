"""Tests für ultron.confirm. Läuft mit: uv run python -m unittest discover -s tests -p "test_confirm.py"

Alles ist gemockt: kein echtes omarchy-shell, kein echtes notify-send, kein Schreiben in ~/.local/state.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ultron import confirm


def _ipc_answer(answer: str | None, ipc_out: str = "ok\n", rc: int = 0):
    """Baut einen Fake für subprocess.run: beantwortet den IPC-Aufruf und legt bei Bedarf die Antwort ab."""
    seen: dict = {}

    def fake_run(argv, **kwargs):
        if argv[0] == confirm.OMARCHY_SHELL:
            request = json.loads(argv[3])
            seen["request"] = request
            seen["argv"] = list(argv)
            seen["dir_mode"] = stat.S_IMODE(os.stat(Path(request["result"]).parent).st_mode)
            if answer is not None:
                Path(request["result"]).write_text(answer, encoding="utf-8")
            return subprocess.CompletedProcess(argv, rc, ipc_out, "")
        raise AssertionError(f"unerwarteter Aufruf: {argv}")

    return fake_run, seen


class ConfirmTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        patcher = mock.patch.object(confirm, "STATE_DIR", self.state_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class OrbPathTests(ConfirmTestCase):
    def test_orb_yes(self) -> None:
        fake, seen = _ipc_answer("yes")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake) as run:
            self.assertTrue(confirm.ask("Titel", "Detail", timeout_s=5))
        self.assertEqual(run.call_count, 1, "Notify-Fallback darf bei Orb-Antwort nicht laufen")
        self.assertEqual(seen["argv"][:3], [confirm.OMARCHY_SHELL, "ultron", "confirm"])
        self.assertEqual(seen["request"]["title"], "Titel")
        self.assertEqual(seen["request"]["detail"], "Detail")
        self.assertEqual(sorted(seen["request"]), ["detail", "id", "result", "timeout", "title"])

    def test_busy_or_expired_card_cannot_approve(self):
        for status, timeout in [("busy", 5), ("ok", 0)]:
            fake, _ = _ipc_answer("yes", ipc_out=status)
            with mock.patch.object(confirm.subprocess, "run", side_effect=fake) as run:
                self.assertFalse(confirm.ask("T", "D", timeout))
                run.assert_called_once()

    def test_result_must_not_be_symlink(self):
        target = Path(self._tmp.name) / "other"
        target.write_text("yes")
        link = target.with_name("result")
        link.symlink_to(target)
        self.assertIsNone(confirm._read_answer(link))

    def test_request_path_matches_id_and_runtime_dir(self):
        fake, seen = _ipc_answer("yes")
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=self._tmp.name), \
                mock.patch.object(confirm.subprocess, "run", side_effect=fake):
            self.assertTrue(confirm.ask("T", "D"))
        req = seen["request"]
        self.assertEqual(Path(req["result"]), Path(self._tmp.name) / ("ultron-confirm-" + req["id"]) / "result")
        self.assertEqual(stat.S_IMODE((self.state_dir / confirm.LOG_NAME).stat().st_mode), 0o600)

    def test_orb_no(self) -> None:
        fake, _ = _ipc_answer("no\n")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake) as run:
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=5))
        self.assertEqual(run.call_count, 1)

    def test_orb_timeout_returns_false_without_second_prompt(self) -> None:
        """Karte wurde gezeigt, aber niemand antwortet: False, und KEIN zweiter Dialog per Notification."""
        fake, _ = _ipc_answer(None)
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake) as run:
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=0))
        self.assertEqual(run.call_count, 1, "notify-send darf nach einer gezeigten Orb-Karte nicht starten")

    def test_orb_garbage_answer_is_not_yes(self) -> None:
        fake, _ = _ipc_answer("maybe")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=0))

    def test_orb_answer_with_surrounding_whitespace_is_accepted(self) -> None:
        fake, _ = _ipc_answer("  YES \n")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            self.assertTrue(confirm.ask("Titel", "Detail", timeout_s=5))

    def test_temp_dir_is_private_and_removed(self) -> None:
        fake, seen = _ipc_answer("yes")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            confirm.ask("Titel", "Detail", timeout_s=5)
        self.assertEqual(seen["dir_mode"], 0o700)
        self.assertFalse(Path(seen["request"]["result"]).parent.exists(), "Temp-Verzeichnis muss gelöscht werden")

    def test_temp_dir_removed_after_timeout(self) -> None:
        fake, seen = _ipc_answer(None)
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            confirm.ask("Titel", "Detail", timeout_s=0)
        self.assertFalse(Path(seen["request"]["result"]).parent.exists())


class FallbackTests(ConfirmTestCase):
    def _notify(self, stdout: str, rc: int = 0):
        def fake_run(argv, **kwargs):
            if argv[0] == confirm.OMARCHY_SHELL:
                raise FileNotFoundError(argv[0])
            if argv[0] == confirm.NOTIFY_SEND:
                return subprocess.CompletedProcess(argv, rc, stdout, "")
            raise AssertionError(f"unerwarteter Aufruf: {argv}")

        return fake_run

    def test_ipc_missing_notify_yes(self) -> None:
        with mock.patch("ultron.confirm.subprocess.run", side_effect=self._notify("yes\n")) as run:
            self.assertTrue(confirm.ask("Titel", "Detail", timeout_s=45))
        notify_argv = run.call_args_list[-1].args[0]
        self.assertEqual(notify_argv[0], "notify-send")
        for flag in ("--action=yes=Ja", "--action=no=Nein", "--wait", "--expire-time=45000", "-a", "Ultron"):
            self.assertIn(flag, notify_argv)
        self.assertEqual(notify_argv[-2:], ["Titel", "Detail"])

    def test_notification_rejects_failed_or_ambiguous_yes_and_escapes_markup(self):
        for output, status in [("yes", 1), ("no\nyes", 0)]:
            with mock.patch.object(confirm.subprocess, "run", side_effect=self._notify(output, status)) as run:
                self.assertFalse(confirm.ask("Titel", "<b>x</b>"))
                self.assertEqual(run.call_args.args[0][-1], "&lt;b&gt;x&lt;/b&gt;")

    def test_ipc_missing_notify_no(self) -> None:
        with mock.patch("ultron.confirm.subprocess.run", side_effect=self._notify("no\n")):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=45))

    def test_ipc_missing_notify_timeout_or_dismissed(self) -> None:
        with mock.patch("ultron.confirm.subprocess.run", side_effect=self._notify("")):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=45))

    def test_ipc_unknown_method_answer_falls_back(self) -> None:
        """omarchy-shell antwortet mit Fehlertext statt 'ok' (Funktion fehlt noch): Fallback."""
        def fake_run(argv, **kwargs):
            if argv[0] == confirm.OMARCHY_SHELL:
                return subprocess.CompletedProcess(argv, 0, "unknown method\n", "")
            return subprocess.CompletedProcess(argv, 0, "yes\n", "")

        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake_run):
            self.assertTrue(confirm.ask("Titel", "Detail", timeout_s=5))

    def test_ipc_nonzero_exit_falls_back(self) -> None:
        fake, _ = _ipc_answer("yes", ipc_out="ok\n", rc=1)
        def combined(argv, **kwargs):
            if argv[0] == confirm.NOTIFY_SEND:
                return subprocess.CompletedProcess(argv, 0, "no\n", "")
            return fake(argv, **kwargs)

        with mock.patch("ultron.confirm.subprocess.run", side_effect=combined):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=5))

    def test_both_paths_missing_returns_false(self) -> None:
        with mock.patch("ultron.confirm.subprocess.run", side_effect=FileNotFoundError("nope")):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=5))


class SafetyTests(ConfirmTestCase):
    def test_exception_inside_returns_false(self) -> None:
        with mock.patch("ultron.confirm.subprocess.run", side_effect=RuntimeError("kaputt")):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=5))

    def test_mkdtemp_failure_returns_false(self) -> None:
        with mock.patch("ultron.confirm.tempfile.mkdtemp", side_effect=OSError("voll")):
            self.assertFalse(confirm.ask("Titel", "Detail", timeout_s=5))

    def test_sanitize_strips_control_and_format_chars(self) -> None:
        raw = "Hallo\x00\x07Welt\x1b[31m‮Evil\nZeile\tTab"
        cleaned = confirm.sanitize(raw)
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("‮", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\t", cleaned)
        self.assertIn("Hallo", cleaned)
        self.assertIn("Welt", cleaned)
        self.assertIn("Zeile Tab", cleaned)

    def test_sanitize_limits_length_to_200(self) -> None:
        self.assertEqual(len(confirm.sanitize("x" * 500)), 200)

    def test_sanitize_collapses_whitespace(self) -> None:
        self.assertEqual(confirm.sanitize("  a   b  "), "a b")

    def test_ask_sanitizes_before_ipc(self) -> None:
        fake, seen = _ipc_answer("no")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            confirm.ask("Titel\x00\n", "x" * 300 + "\x1b", timeout_s=5)
        self.assertEqual(seen["request"]["title"], "Titel")
        self.assertLessEqual(len(seen["request"]["detail"]), 200)
        self.assertNotIn("\x1b", seen["request"]["detail"])

    def test_decision_is_logged_without_detail(self) -> None:
        fake, _ = _ipc_answer("yes")
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            confirm.ask("Bitwarden durchsuchen?", "Geheimer Suchbegriff XYZ", timeout_s=5)
        log = (self.state_dir / "confirm.log").read_text(encoding="utf-8")
        self.assertIn("Bitwarden durchsuchen?", log)
        self.assertIn("\tyes\t", log)
        self.assertIn("\torb\t", log)
        self.assertNotIn("Geheimer Suchbegriff", log)

    def test_timeout_is_logged_as_none(self) -> None:
        fake, _ = _ipc_answer(None)
        with mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            confirm.ask("Titel", "Detail", timeout_s=0)
        self.assertIn("\tnone\t", (self.state_dir / "confirm.log").read_text(encoding="utf-8"))

    def test_logging_failure_does_not_break_answer(self) -> None:
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("keine Verzeichnis-Datei", encoding="utf-8")  # STATE_DIR kann so nicht angelegt werden
        fake, _ = _ipc_answer("yes")
        with mock.patch.object(confirm, "STATE_DIR", blocker), \
                mock.patch("ultron.confirm.subprocess.run", side_effect=fake):
            self.assertTrue(confirm.ask("Titel", "Detail", timeout_s=5))


if __name__ == "__main__":
    unittest.main()
