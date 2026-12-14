"""Frame-at-a-time wake detection shared by the daemon and silent WAV replay."""

import json
import math
import re
import unicodedata
from collections import deque
from dataclasses import dataclass

import numpy as np
import webrtcvad

from .config import preferred_language, settings
from .models import MODELS, VOSK, WAKE_MODEL

RATE = 16000
FRAME = 480  # 30 ms, also the WebRTC frame size.


@dataclass(frozen=True)
class Candidate:
    text: str
    confidence: float
    match: float
    no_speech: float | None = None
    conflict: str = ""

    def passes(self):
        if self.no_speech is None:  # Vosk gives per-word scores only.
            return self.confidence >= settings["wake_confidence"]
        return (
            not self.conflict
            and self.confidence >= settings["wake_probability"]
            and self.match >= settings["wake_match"]
            and self.no_speech <= settings["wake_no_speech"]
        )


def wake_word():
    return settings.get("wake_word", "Ultron").casefold()


class VoskDetector:
    """Original grammar detector, also used on installs missing Whisper Base."""

    block = FRAME * 2

    def __init__(self):
        import vosk

        vosk.SetLogLevel(-1)
        word = wake_word()
        custom_de = word != "ultron" and preferred_language() == "de"
        self.model = vosk.Model(str(MODELS / VOSK[1 if custom_de else 0]))
        candidates = [word]
        if word == "ultron":
            candidates += ["all tron", "al tron", "ultra on", "all drawn"]
        self.words = {
            phrase
            for phrase in candidates
            if all(self.model.vosk_model_find_word(w) >= 0 for w in phrase.split())
        }
        grammar = json.dumps(sorted(self.words) + ["[unk]"])
        self.rec = vosk.KaldiRecognizer(self.model, RATE, grammar)
        self.rec.SetWords(True)
        self.reset()

    def reset(self):
        self.rec.Reset()
        self.stable = 0
        self.previous = None

    def phrase(self, text):
        tokens = text.split()
        for size in (1, 2):
            phrase = " ".join(tokens[-size:])
            if phrase in self.words:
                return phrase

    def feed(self, data):
        if self.rec.AcceptWaveform(data):
            result = json.loads(self.rec.Result())
        else:
            phrase = self.phrase(json.loads(self.rec.PartialResult())["partial"])
            self.stable = self.stable + 1 if phrase and phrase == self.previous else 1
            self.previous = phrase
            if not phrase or self.stable < 5:
                return None
            result = json.loads(self.rec.FinalResult())
            self.rec.Reset()
        self.previous = None
        text = result.get("text", "")
        phrase = self.phrase(text)
        if phrase:
            count = len(phrase.split())
            words = result.get("result", [])[-count:]
            confidence = min(w["conf"] for w in words) if len(words) == count else 0
            return Candidate(text, confidence, 1)


class SpeechGate:
    """Keep 1.5 s of PCM. Measure the local noise floor before each onset."""

    def __init__(self):
        self.vad = webrtcvad.Vad(2)
        self.frames = deque(maxlen=50)
        self.levels = deque(maxlen=50)
        self.loud = self.quiet = self.peak = self.floor = 0

    def feed(self, data):
        self.frames.append(data)
        pcm = np.frombuffer(data, dtype="<i2").astype(np.float32)
        rms = float(np.sqrt(np.mean(pcm**2))) / 32768
        self.levels.append(rms)
        if not self.loud:
            self.floor = sorted(self.levels)[len(self.levels) // 2]
        threshold = max(
            settings["wake_rms"],
            self.floor * (1.6 if self.loud else 2),
            self.peak * 0.105,
        )
        if self.vad.is_speech(data, RATE) and rms > threshold:
            self.peak = max(self.peak, rms)
            self.loud += 1
            self.quiet = 0
            # Re-estimate the background after a sustained change in noise.
            if self.loud >= self.frames.maxlen:
                self.loud = self.peak = 0
        elif self.loud:
            self.quiet += 1
            if self.quiet * 30 >= settings["wake_pause_ms"]:
                valid = self.loud >= 5 and self.peak > self.floor * 2.8
                self.loud = self.peak = 0
                if valid:
                    raw = b"".join(self.frames).rjust(50 * FRAME * 2, b"\0")
                    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768


def normalized_tokens(text):
    plain = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(
        r"[a-z0-9]+", "".join(c for c in plain if not unicodedata.combining(c))
    )


def match_wake(text):
    """Only score a whole final word or pair. Don't log surrounding speech."""
    tokens = normalized_tokens(text)
    word = wake_word()
    if word != "ultron":
        target = normalized_tokens(word)
        if tokens and tokens[-1:] == target:
            return tokens[-1], 1.0
        return "", 0.0
    for size in (1, 2):
        phrase = "".join(tokens[-size:])
        if phrase == "ultron":
            return " ".join(tokens[-size:]), 1.0
        # Narrow phonetic variants. A general edit-distance rule also
        # accepts "ultra" and words with unrelated prefixes.
        if phrase in {"ultraon", "altron", "oltron", "voltron", "ultronn", "ultrun"}:
            return " ".join(tokens[-size:]), 0.9
    if tokens and ("ultr" in tokens[-1] or tokens[-1].endswith("tron")):
        return tokens[-1][:24], 0.0
    return "", 0.0


class WhisperDetector:
    block = FRAME
    words = frozenset(
        {
            "ultron",
            "ul tron",
            "ultra on",
            "ultra-on",
            "altron",
            "voltron",
            "oltron",
            "ultrun",
            "ultrón",
        }
    )

    def __init__(self):
        from faster_whisper import WhisperModel

        class ShortWindowModel(WhisperModel):
            cached = None

            def encode(self, features):
                # faster-whisper pads to 30 s. Keep 6 s of encoder context
                # (1.5 s of input plus padding) for short CPU inference.
                if self.cached is None:
                    self.cached = super().encode(features[..., :600].copy())
                return self.cached

        if wake_word() != "ultron":
            self.words = frozenset({wake_word()})
        self.model = ShortWindowModel(
            str(WAKE_MODEL),
            device="cpu",
            compute_type="int8",
            cpu_threads=2,
            local_files_only=True,
        )
        self.reset()
        self.confirm(np.zeros(50 * FRAME, dtype=np.float32))

    def reset(self):
        self.gate = SpeechGate()

    def feed(self, data):
        window = self.gate.feed(data)
        if window is not None:
            return self.confirm(window)

    def decode(self, window, prompt):
        segments, _ = self.model.transcribe(
            window,
            language=preferred_language() or "de",
            beam_size=2,
            without_timestamps=True,
            temperature=0,
            max_new_tokens=12,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        return next(iter(segments), None)

    def confirm(self, window):
        # Decode the same encoder output again without the trigger in the
        # prompt. "Ultra" is easily completed to "Ultron" by the first pass.
        try:
            custom = wake_word() != "ultron"
            prompt = wake_word() if custom else "Avengers: Age of Ultron. Ultra, Neutron, alter Ton."
            segment = self.decode(window, prompt)
            if segment is None:
                return None
            text, match = match_wake(segment.text)
            if not text:
                return None
            conflict = ""
            if match:
                check = self.decode(window, None if custom else "Iron Man, Jarvis, Avengers, Tony Stark.")
                other, score = match_wake(check.text) if check else ("", 0)
                if custom and not score:
                    conflict = "unconfirmed"
                elif other and not score:
                    conflict = other
            return Candidate(
                text,
                math.exp(segment.avg_logprob),
                match,
                segment.no_speech_prob,
                conflict,
            )
        finally:
            self.model.cached = None
