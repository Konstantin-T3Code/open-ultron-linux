import io
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

from ultron import audio, brain, daemon


def delta(text):
    return {
        "type": "stream_event",
        "event": {
            "type": "content_block_delta",
            "delta": {"type": "text_delta", "text": text},
        },
    }


class PipelineTests(unittest.TestCase):
    @patch("ultron.brain.os.killpg")
    @patch("ultron.brain.subprocess.Popen")
    def test_guard_builtin_tools_and_handle_dead_pipe(self, popen, kill):
        b = brain.Brain()
        b._ensure()
        argv = popen.call_args.args[0]
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(set(argv[argv.index("--tools") + 1].split(",")),
                         {"Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch"})
        hooks = json.loads(argv[argv.index("--settings") + 1])["hooks"]
        guard = hooks["PreToolUse"][0]["hooks"][0]
        self.assertEqual(guard["args"], ["-I", "-m", "ultron.guard"])
        self.assertEqual(guard["onFailure"], "block")
        self.assertEqual(popen.call_args.kwargs["env"]["ULTRON_SESSION"],
                         argv[argv.index("--session-id") + 1])
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__ultron__*")
        proc = popen.return_value
        proc.poll.return_value = None
        proc.stdin.flush.side_effect = BrokenPipeError("private text")
        proc.stdin.close.side_effect = BrokenPipeError()
        with self.assertLogs("ultron.brain", "WARNING") as logs:
            answer = b.ask("test", "en", Mock(), Mock())
        self.assertTrue(answer.startswith("Sorry"))
        self.assertNotIn("private text", str(logs.output))
        proc.stdin.write.assert_called_once()
        proc.stdout.close.assert_called_once()
        self.assertIsNone(b.proc)

    @patch("ultron.audio.voice")
    @patch("ultron.audio.sd.OutputStream")
    def test_empty_piper_output(self, stream, voice):
        voice.return_value.synthesize.return_value = iter(())
        pcm, rate = audio.synthesize("***", "de", Mock())
        audio.play(pcm, rate, Mock())
        stream.assert_not_called()

    def test_partial_text_and_dates(self):
        spoken = []
        parser = brain.Sentences(spoken.append)
        parser.feed("Heute ist der 13.")
        self.assertEqual(spoken, [])
        parser.feed(" Dezember. Es ist")
        self.assertEqual(spoken, ["Heute ist der 13. Dezember."])
        parser.feed(" spät! Gute Nacht")
        parser.finish()
        self.assertEqual(spoken[1:], ["Es ist spät!", "Gute Nacht"])

    def test_pause_then_more_speech(self):
        # A 600 ms break shouldn't end a question.
        votes = [True] * 8 + [False] * 20 + [True] * 8 + [False] * 23
        with patch.object(audio.webrtcvad, "Vad") as vad:
            vad.return_value.is_speech.side_effect = votes
            pcm = audio.capture(lambda: bytes(audio.FRAME * 2), 5)
        self.assertEqual(len(pcm), len(votes) * audio.FRAME)

    def test_silence_timeout(self):
        self.assertIsNone(audio.capture(lambda: bytes(audio.FRAME * 2), 1))

    @patch("ultron.audio.acknowledge")
    @patch("ultron.audio.play")
    @patch("ultron.audio.synthesize", side_effect=lambda text, *a: (text, 16000))
    def test_speaks_during_generation_once_in_order(self, synth, play, cue):
        first = threading.Event()
        play.side_effect = lambda *a: first.set()
        b = brain.Brain()
        b.proc = Mock(stdin=io.BytesIO())
        b.proc.poll.return_value = None

        def events():
            yield delta("Hal")
            yield delta("lo.")
            self.assertTrue(first.wait(2))
            yield delta(" Zweiter Satz!")
            yield {"type": "result", "result": "Hallo. Zweiter Satz!"}

        b._events = events
        daemon.respond(b, daemon.Timeline("ask"), "Test", "de")
        self.assertEqual(
            [x.args[0] for x in play.call_args_list], ["Hallo.", "Zweiter Satz!"]
        )
        self.assertEqual(json.loads(b.proc.stdin.getvalue())["type"], "user")
        cue.assert_not_called()

    @patch("ultron.audio.acknowledge")
    @patch("ultron.audio.play")
    @patch("ultron.audio.synthesize", return_value=(None, 16000))
    def test_tool_cue_only_once(self, synth, play, cue):
        b = Mock()
        heard = threading.Event()
        cue.side_effect = heard.set

        def ask(text, lang, emit, mark):
            mark("tool_start")
            mark("tool_start")
            self.assertTrue(heard.wait(3))
            emit("Fertig.")

        b.ask.side_effect = ask
        daemon.respond(b, daemon.Timeline("ask"), "Board", "de")
        cue.assert_called_once()

    @patch("ultron.brain.os.killpg")
    @patch("ultron.brain.subprocess.Popen")
    def test_session_reuse_idle_and_crash(self, popen, kill):
        procs = [Mock() for _ in range(3)]
        for proc in procs:
            proc.poll.return_value = None
        popen.side_effect = procs
        with brain.Brain() as b:
            b.last = time.monotonic()
            b._ensure()
            self.assertIs(b.proc, procs[0])
            b.last -= brain.IDLE + 1
            b._ensure()
            self.assertIs(b.proc, procs[1])
            procs[1].poll.return_value = 1
            with self.assertLogs("ultron.brain", level="WARNING"):
                b._ensure()
            self.assertIs(b.proc, procs[2])
        self.assertEqual(kill.call_count, 3)
