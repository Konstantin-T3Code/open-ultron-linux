"""Tests für die Orb-Tools (Bewegen, Wandern, Verstecken). Läuft mit: uv run python -m unittest discover -s tests

Subprocess-Aufrufe werden gemockt; es wird nie echt `omarchy-shell` gestartet.
"""

from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

from ultron import tools_orb
from ultron.tools_orb import orb_move, orb_visibility, orb_wander, spot_for


class SpotMappingTests(unittest.TestCase):
    def test_natural_words_map_to_spots(self) -> None:
        cases = {
            "geh nach links oben": "top-left",
            "Ultron, geh nach links oben": "top-left",
            "oben links": "top-left",
            "links oben": "top-left",
            "obere linke Ecke": "top-left",
            "top left": "top-left",
            "oben rechts": "top-right",
            "rechts oben": "top-right",
            "unten links": "bottom-left",
            "links unten": "bottom-left",
            "unten rechts": "bottom-right",
            "rechts unten": "bottom-right",
            "bottom right": "bottom-right",
            "Ecke": "bottom-right",
            "zurück in die Ecke": "bottom-right",
            "komm in die Mitte": "center",
            "Mitte": "center",
            "in der Mitte": "center",
            "middle": "center",
            "oben": "top",
            "ganz oben": "top",
            "unten": "bottom",
            "links": "left",
            "ganz rechts": "right",
        }
        for phrase, spot in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(spot_for(phrase), spot)

    def test_small_steps_map_to_nudges(self) -> None:
        cases = {
            "ein bisschen nach rechts": "nudge-right",
            "ein wenig nach links": "nudge-left",
            "etwas nach oben": "nudge-up",
            "nach unten": "nudge-down",
            "nach links": "nudge-left",
            "hoch": "nudge-up",
            "runter": "nudge-down",
            "ein Stück nach rechts": "nudge-right",
        }
        for phrase, spot in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(spot_for(phrase), spot)

    def test_ipc_values_are_accepted_as_they_are(self) -> None:
        for spot in tools_orb.REPLIES:
            with self.subTest(spot=spot):
                self.assertEqual(spot_for(spot), spot)

    def test_unknown_phrases_map_to_none(self) -> None:
        for phrase in ["", "   ", "versteck dich", "wie spät ist es", "bleib stehen"]:
            with self.subTest(phrase=phrase):
                self.assertIsNone(spot_for(phrase))


def _done(stdout: str = "ok\n", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class OrbMoveTests(unittest.TestCase):
    def test_calls_ipc_with_argument_list_and_answers_in_german(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", return_value=_done()) as run:
            answer = orb_move("oben links")
        self.assertEqual(answer, "Ich bin jetzt oben links.")
        run.assert_called_once()
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["omarchy-shell", "ultron", "move", "top-left"])
        self.assertNotIn("shell", kwargs)
        self.assertFalse(kwargs.get("shell", False))
        self.assertEqual(kwargs["timeout"], tools_orb.TIMEOUT_S)
        self.assertEqual(kwargs["env"]["OMARCHY_PATH"], os.environ.get("OMARCHY_PATH") or tools_orb.OMARCHY_PATH)

    def test_omarchy_path_defaults_when_unset(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "ultron.tools_orb.subprocess.run", return_value=_done()
        ) as run:
            orb_move("Mitte")
        self.assertEqual(run.call_args[1]["env"]["OMARCHY_PATH"], "/usr/share/omarchy")

    def test_nudge_answer(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", return_value=_done()) as run:
            answer = orb_move("ein bisschen nach rechts")
        self.assertEqual(answer, "Ich bin ein Stück nach rechts gerutscht.")
        self.assertEqual(run.call_args[0][0][-1], "nudge-right")

    def test_unknown_phrase_does_not_call_ipc(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run") as run:
            answer = orb_move("irgendwo am Mond")
        run.assert_not_called()
        self.assertTrue(answer.startswith("Ich weiß nicht"))

    def test_ipc_error_is_reported(self) -> None:
        with mock.patch(
            "ultron.tools_orb.subprocess.run",
            return_value=_done(stdout="", returncode=1, stderr="boom\nkaputt"),
        ):
            answer = orb_move("Mitte")
        self.assertEqual(answer, "Fehler: omarchy-shell meldet: kaputt")

    def test_unexpected_ipc_answer_is_an_error(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", return_value=_done(stdout="unknown position")):
            answer = orb_move("Mitte")
        self.assertTrue(answer.startswith("Fehler:"))

    def test_missing_shell_and_timeout(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(orb_move("Mitte"), "Fehler: omarchy-shell nicht gefunden.")
        with mock.patch(
            "ultron.tools_orb.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="omarchy-shell", timeout=10),
        ):
            self.assertEqual(orb_move("Mitte"), "Fehler: omarchy-shell antwortet nicht.")


class OrbWanderAndVisibilityTests(unittest.TestCase):
    def test_wander_on_and_off(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", return_value=_done()) as run:
            self.assertEqual(orb_wander(True), "Ich fliege jetzt herum.")
            self.assertEqual(run.call_args[0][0], ["omarchy-shell", "ultron", "wander", "on"])
            self.assertEqual(orb_wander(False), "Ich bleibe stehen, wo ich gerade bin.")
            self.assertEqual(run.call_args[0][0], ["omarchy-shell", "ultron", "wander", "off"])

    def test_show_and_hide(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", return_value=_done()) as run:
            self.assertEqual(orb_visibility(False), "Ich verstecke mich.")
            self.assertEqual(run.call_args[0][0], ["omarchy-shell", "ultron", "hide"])
            self.assertEqual(orb_visibility(True), "Ich zeige mich wieder.")
            self.assertEqual(run.call_args[0][0], ["omarchy-shell", "ultron", "show"])

    def test_wander_error_is_reported(self) -> None:
        with mock.patch("ultron.tools_orb.subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(orb_wander(True), "Fehler: omarchy-shell nicht gefunden.")


class RegistrationTests(unittest.TestCase):
    def test_orb_tools_are_registered_on_the_server(self) -> None:
        from ultron import tools_server

        names = {fn.__name__ for fn in tools_server.TOOLS}
        self.assertTrue({"orb_move", "orb_wander", "orb_visibility"} <= names)


if __name__ == "__main__":
    unittest.main()
