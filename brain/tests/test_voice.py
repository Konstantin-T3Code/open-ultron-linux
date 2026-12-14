import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ultron import audio, brain, config, daemon, models
from ultron.wake import Candidate, VoskDetector


class VoiceTests(unittest.TestCase):
    def test_abbreviations_across_stream_boundaries(self):
        for short in ("z. B.", "d. h.", "usw.", "bzw.", "ca.", "Nr.", "Dr.",
                      "Hr.", "Fr.", "inkl.", "e.g.", "i.e.", "etc.", "Mr.", "Mrs.", "K."):
            with self.subTest(short=short):
                spoken = []
                parser = brain.Sentences(spoken.append)
                for char in f"Siehe {short} Mayer. Weiter!":
                    parser.feed(char)
                parser.finish()
                self.assertEqual(spoken, [f"Siehe {short} Mayer.", "Weiter!"])

    @patch("ultron.audio.orb")
    @patch("ultron.daemon.respond")
    def test_follow_up_only(self, respond, orb):
        transcriber = Mock()
        for text in ("Stopp!", "STOP.", "Sei still…"):
            transcriber.transcribe.return_value = (text, "de")
            self.assertFalse(daemon.process(None, transcriber, None, follow_up=True))
        respond.assert_not_called()
        self.assertTrue(daemon.process(None, transcriber, None))
        respond.assert_called_once()

    @patch("ultron.audio.synthesize", return_value=(None, 16000))
    def test_interruption_skips_remaining_sentences(self, synth):
        wake = Mock()
        b = brain.Brain()
        wake.play_interruptibly.side_effect = lambda *a: a[-1].set()
        b.ask = lambda text, lang, emit, mark: (emit("Hallo."), emit("Weiter."))
        daemon.respond(b, daemon.Timeline("ask"), "Test", "de", wake=wake)
        wake.play_interruptibly.assert_called_once()
        self.assertTrue(b.cancel.is_set())

    @patch("ultron.audio.orb")
    @patch("ultron.audio.sd.OutputStream")
    def test_abort_after_current_chunk(self, output, orb):
        import numpy as np

        cancel = threading.Event()
        stream = output.return_value.__enter__.return_value
        stream.write.side_effect = lambda chunk: cancel.set()
        audio.play(np.ones(16000), 16000, Mock(), cancel)
        stream.abort.assert_called_once()
        stream.write.assert_called_once()
        self.assertEqual(len(stream.write.call_args.args[0]), 960)

    @patch("ultron.audio.play")
    def test_no_self_trigger(self, play):
        wake = object.__new__(audio.WakeWord)
        wake.words = {"all tron"}
        wake.wait = Mock()
        wake.play_interruptibly("Ich bin Ultron.", None, 16000, None, threading.Event())
        wake.wait.assert_not_called()
        play.assert_called_once()

    def test_confidence_debounce_and_log(self):
        wake = object.__new__(audio.WakeWord)
        wake.words = {"all tron"}
        wake.last = float("-inf")
        detector = object.__new__(VoskDetector)
        detector.words = wake.words
        detector.rec = Mock()
        detector.rec.Result.side_effect = [
            '{"text":"all tron","result":[{"conf":1},{"conf":0.1}]}',
            '{"text":"all tron","result":[{"conf":1},{"conf":0.9}]}',
        ]
        result = detector.feed(b"")
        with patch.dict(audio.settings, wake_confidence=0.5, wake_debounce_seconds=2), \
                self.assertLogs("ultron.audio", "INFO") as logs:
            self.assertFalse(wake.accept(result, False))
            result = detector.feed(b"")
            self.assertTrue(wake.accept(result, True))
            self.assertFalse(wake.accept(result, True))
        self.assertEqual(len(logs.output), 3)
        self.assertIn("all tron", logs.output[1])

    def test_delayed_echo_at_different_gain(self):
        import numpy as np

        rng = np.random.default_rng(42)
        pcm = np.repeat(rng.random(40), audio.FRAME)
        mic = np.r_[np.zeros(4 * audio.FRAME), pcm[:-4 * audio.FRAME]]
        frames = (mic * 5000).astype("<i2").reshape(-1, 2 * audio.FRAME)
        score = audio.echo_score([f.tobytes() for f in frames], pcm, audio.RATE, len(mic))
        self.assertGreater(score, 0.99)
        wake = object.__new__(audio.WakeWord)
        wake.words = {"all tron"}
        wake.last = float("-inf")
        result = Candidate("ultron", 1, 1, 0)
        self.assertFalse(wake.accept(result, True, score))

    def test_mic_throttle(self):
        wake = object.__new__(audio.WakeWord)
        wake.last_mic_warning = float("-inf")
        with patch("ultron.audio.time.monotonic", side_effect=[0, 5, 59, 60]), \
                self.assertLogs("ultron.audio", "WARNING") as logs:
            for _ in range(4):
                wake.mic_warning("unavailable")
        self.assertEqual(len(logs.output), 2)

    def test_spoken_failure(self):
        for lang, error, prefix in [("de", TimeoutError(), "Entschuldigung"),
                                    ("en", RuntimeError(), "Sorry")]:
            b = brain.Brain()
            b.proc = Mock(stdin=io.BytesIO())
            b.proc.poll.return_value = None
            b._events = Mock(side_effect=error)
            spoken = []
            with patch.object(b, "_stop"), self.assertLogs("ultron.brain", "WARNING"):
                answer = b.ask("Test", lang, spoken.append, Mock())
            self.assertEqual(spoken, [answer])
            self.assertTrue(answer.startswith(prefix))

    @patch("ultron.brain.os.killpg")
    @patch("ultron.brain.subprocess.Popen")
    def test_restart_reads_persona(self, popen, kill):
        b = brain.Brain()
        with patch.object(Path, "read_text", side_effect=["old", "new"]):
            b._ensure()
            b._stop()
            b._ensure()
            self.assertTrue(popen.call_args.args[0][-1].startswith("new"))

    def test_config_creation_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            with patch.object(models, "PATH", path), patch.object(models, "download"), \
                    patch.object(models, "VOSK", ()), patch.object(models, "WHISPER", Path(tmp)), \
                    patch.object(models, "WAKE_MODEL", Path(tmp) / "base"), \
                    patch.object(models, "VOICES", Path(tmp)):
                models.setup()
                self.assertEqual(path.read_text(), config.DEFAULTS)
                path.write_text('volume = 0.4\n[voices]\nen = "en_US-amy-medium"')
                models.setup()
                values = config.load(path)
                self.assertEqual(values["volume"], 0.4)
                self.assertEqual(values["voices"]["en"], "en_US-amy-medium")
                self.assertIn("de", values["voices"])
