import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from ultron import audio
from ultron.wake import (
    FRAME,
    Candidate,
    SpeechGate,
    WhisperDetector,
    match_wake,
    settings,
)


class MatcherTests(unittest.TestCase):
    def test_exact_and_split(self):
        for phrase in (
            "Ultron",
            "ULTRÓN!",
            "Hey, Ul Tron.",
            "ul-tron",
            "Ultron. Ultron.",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(match_wake(phrase)[1], 1)
        self.assertEqual(match_wake("Do not log this, Ultron!")[0], "ultron")

    def test_phonetic(self):
        for phrase in ("Ultra-on", "ultra on", "Altron", "Voltron", "Ultrun"):
            with self.subTest(phrase=phrase):
                self.assertEqual(match_wake(phrase)[1], 0.9)

    def test_reject_confusables_and_substrings(self):
        for phrase in (
            "",
            "Ultra",
            "Neutron",
            "Elektron",
            "Patron",
            "Ulrich",
            "alter Ton",
            "Waltraud",
            "Ultrasonic",
            "myultron",
            "Ultronium",
            "Ultron. Ultra.",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(match_wake(phrase)[1], 0)

    def test_second_decode_can_veto_and_cache_is_cleared(self):
        detector = object.__new__(WhisperDetector)
        detector.model = Mock()
        primary = Mock(text="Ultron.", avg_logprob=-0.2, no_speech_prob=0.1)
        for word, accepted in (("Ultra", False), ("Neutron", False), ("Voltron", True)):
            detector.decode = Mock(side_effect=[primary, Mock(text=word)])
            detector.model.cached = object()
            candidate = detector.confirm(None)
            self.assertEqual(candidate.passes(), accepted)
            self.assertIsNone(detector.model.cached)
            self.assertNotIn("Ultron", detector.decode.call_args.args[1])
        detector.decode = Mock(side_effect=RuntimeError)
        detector.model.cached = object()
        with self.assertRaises(RuntimeError):
            detector.confirm(None)
        self.assertIsNone(detector.model.cached)

    def test_thresholds(self):
        with patch.dict(
            settings, wake_match=0.95, wake_probability=0.6, wake_no_speech=0.4
        ):
            self.assertTrue(Candidate("ultron", 0.6, 1, 0.4).passes())
            self.assertFalse(Candidate("altron", 0.9, 0.9, 0).passes())
            self.assertFalse(Candidate("ultron", 0.59, 1, 0.1).passes())
            self.assertFalse(Candidate("ultron", 0.9, 1, 0.41).passes())


class GateTests(unittest.TestCase):
    @patch.dict(settings, wake_rms=0.003, wake_pause_ms=210)
    def test_short_noise_ignored_then_exactly_one_window(self):
        detector = object.__new__(WhisperDetector)
        detector.reset()
        detector.confirm = Mock()
        detector.gate.vad = Mock()
        detector.gate.vad.is_speech.return_value = True
        silent = bytes(2 * FRAME)
        speech = np.full(FRAME, 2048, dtype="<i2").tobytes()
        for data in (
            [silent] * 50 + [speech] * 3 + [silent] * 10 + [speech] * 15 + [silent] * 6
        ):
            detector.feed(data)
        detector.confirm.assert_not_called()
        for _ in range(25):
            detector.feed(silent)
        detector.confirm.assert_called_once()
        window = detector.confirm.call_args.args[0]
        self.assertEqual(window.shape, (50 * FRAME,))
        self.assertEqual(window[-8 * FRAME], 2048 / 32768)

    def test_no_speech_no_window(self):
        gate = SpeechGate()
        gate.vad = Mock()
        gate.vad.is_speech.return_value = False
        for data in (
            [bytes(FRAME * 2)] * 50
            + [b"\x00\x40" * FRAME] * 20
            + [bytes(FRAME * 2)] * 15
        ):
            self.assertIsNone(gate.feed(data))

    @patch("ultron.audio.microphone")
    @patch("ultron.audio.orb")
    def test_live_meter_and_final_reset(self, orb, microphone):
        sent = threading.Event()
        orb.side_effect = lambda cmd, level: sent.set() if float(level) > 0 else None
        stream = microphone.return_value.__enter__.return_value
        stream.read.return_value = (np.full(FRAME, 1024, dtype="<i2").tobytes(), False)

        def capture(read, wait):
            read()
            self.assertTrue(sent.wait(1))

        with patch("ultron.audio.capture", capture):
            audio.record()
        self.assertTrue(
            all(0 <= float(call.args[1]) <= 1 for call in orb.call_args_list)
        )
        orb.assert_called_with("level", "0")
