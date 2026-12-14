import logging
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager
from functools import lru_cache

import numpy as np
import sounddevice as sd
import webrtcvad

from ultron.speech_text import normalize

from .config import preferred_language, settings
from .models import VOICE, VOICES, WAKE_MODEL, WHISPER
from .wake import FRAME, RATE, VoskDetector, WhisperDetector, wake_word

logger = logging.getLogger(__name__)


def orb(*args):
    try:
        subprocess.run(
            ["omarchy-shell", "ultron", *args],
            timeout=0.5,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


@lru_cache(maxsize=2)
def voice(lang):
    from piper_tts import PiperVoice

    return PiperVoice.load(VOICES / (VOICE[lang] + ".onnx"))


def synthesize(text, lang, mark):
    # Dates, times, numbers and abbreviations as words, so Piper reads them well.
    try:
        text = normalize(text, lang)
    except ValueError:
        pass
    speaker = voice(lang)
    rate = speaker.config.sample_rate
    chunks = []
    for part in speaker.synthesize(text):
        chunks.append(part.audio_float_array)
        mark("tts_first_chunk")
    if not chunks:
        return np.empty(0, dtype=np.float32), rate
    pcm = np.concatenate(chunks)
    # Mix in a faint delayed copy, then lower the pitch by about one semitone.
    delay = int(rate * 0.006)
    pcm[delay:] += 0.12 * pcm[:-delay]
    return np.clip(pcm * settings["volume"], -1, 1), round(rate * 0.95)


@contextmanager
def orb_levels():
    """Publish the latest level every 80 ms without blocking audio I/O."""
    stop = threading.Event()
    level = 0.0

    def update(value):
        nonlocal level
        level = min(1.0, max(0.0, float(value)))

    def animate():
        while not stop.is_set():
            started = time.monotonic()
            orb("level", f"{level:.3f}")
            stop.wait(max(0, 0.08 - (time.monotonic() - started)))

    worker = threading.Thread(target=animate, daemon=True)
    worker.start()
    try:
        yield update
    finally:
        stop.set()
        worker.join()
        orb("level", "0")


def play(pcm, rate, mark, cancel=None):
    if not len(pcm):
        return
    size = round(rate * 0.06)
    peak = max(0.01, np.percentile(np.abs(pcm), 95))
    with sd.OutputStream(
        samplerate=rate, channels=1, dtype="float32", latency="low"
    ) as stream:
        orb("speak")
        with orb_levels() as update:
            for i in range(0, len(pcm), size):
                if cancel is not None and cancel.is_set():
                    stream.abort()
                    return
                chunk = pcm[i : i + size]
                update(np.sqrt(np.mean(chunk**2)) * 1.8 / peak)
                if i == 0:
                    mark("playback_start")
                stream.write(chunk)
            stream.stop()


def acknowledge():
    # A softer, lower, shorter sound than the wake chime.
    t = np.arange(int(RATE * 0.09)) / RATE
    tone = 0.04 * np.sin(2 * np.pi * 440 * t) * np.sin(np.pi * t / 0.09) ** 2
    sd.play(tone.astype("float32"), RATE, blocking=True)


def chime():
    t = np.arange(int(RATE * 0.15)) / RATE
    tone = np.sin(2 * np.pi * 660 * t) + 0.45 * np.sin(2 * np.pi * 990 * t)
    sd.play(
        (0.07 * tone * np.sin(np.pi * t / 0.15) ** 2).astype("float32"),
        RATE,
        blocking=True,
    )


def microphone():
    return sd.RawInputStream(
        samplerate=RATE, channels=1, device="pipewire", dtype="int16", blocksize=FRAME
    )


def record(wait=5):
    with microphone() as stream, orb_levels() as update:
        def read():
            data = bytes(stream.read(FRAME)[0])
            pcm = np.frombuffer(data, dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(pcm**2))) / 32768
            # Map an input range of -54 to -18 dBFS onto the orb.
            update((20 * np.log10(max(rms, 1e-6)) + 54) / 36)
            return data

        return capture(read, wait)


def replay(path):
    from faster_whisper.audio import decode_audio

    pcm = (decode_audio(path, sampling_rate=RATE) * 32768).astype("<i2").tobytes()
    size = FRAME * 2
    frames = iter(
        pcm[i : i + size].ljust(size, b"\0") for i in range(0, len(pcm), size)
    )
    return capture(lambda: next(frames, bytes(size)), 5)


def capture(read, wait):
    vad = webrtcvad.Vad(2)
    recent = deque(maxlen=10)
    votes = deque(maxlen=5)
    frames = []
    quiet = 0
    elapsed = 0
    while len(frames) * FRAME < 20 * RATE:
        data = read()
        speech = vad.is_speech(data, RATE)
        if not frames:
            elapsed += FRAME
            recent.append(data)
            votes.append(speech)
            if sum(votes) >= 4:
                frames.extend(recent)
            elif elapsed >= wait * RATE:
                return None
        else:
            frames.append(data)
            quiet = 0 if speech else quiet + 1
            if quiet * 30 >= settings["silence_ms"]:
                break
    return np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768


def echo_score(frames, pcm, rate, samples):
    """Compare 30 ms energy envelopes independently of microphone gain."""
    if len(frames) < 6:
        return 0.0
    mic = np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32)
    mic = np.sqrt(np.mean(mic.reshape(-1, FRAME) ** 2, axis=1))
    # Allow for input opening before playback and up to 450 ms of latency.
    start = round(((samples - len(mic) * FRAME) / RATE - 0.45) * rate)
    end = round(samples * rate / RATE)
    ref = np.pad(pcm[max(0, start) : end], (max(0, -start), 0))
    edges = np.round(np.arange(len(mic) + 16) * rate * 0.03).astype(int)
    energy = np.cumsum(np.r_[0., ref.astype(float) ** 2])
    ref = np.sqrt(np.diff(energy[np.minimum(edges, len(ref))]))
    mic -= mic.mean()
    windows = np.lib.stride_tricks.sliding_window_view(ref, len(mic))
    centered = windows - windows.mean(axis=1, keepdims=True)
    norms = np.linalg.norm(centered, axis=1) * np.linalg.norm(mic)
    return float(np.max((centered @ mic) / np.maximum(norms, 1e-8)))


class WakeWord:
    def __init__(self):
        if (WAKE_MODEL / "model.bin").is_file():
            self.detector = WhisperDetector()
        else:
            logger.warning("Whisper Base missing, using Vosk. Run ultron setup.")
            self.detector = VoskDetector()
        self.words = self.detector.words
        logger.info("Wake detector: %s", type(self.detector).__name__)
        self.last = float("-inf")
        self.last_mic_warning = float("-inf")

    def mic_warning(self, exc):
        now = time.monotonic()
        if now - self.last_mic_warning >= 60:
            logger.warning("Audio unavailable: %s", exc)
            self.last_mic_warning = now

    def accept(self, candidate, playback, echo=0.0):
        now = time.monotonic()
        accepted = (
            echo < settings["echo_threshold"]
            and candidate.passes()
            and now - self.last >= settings["wake_debounce_seconds"]
        )
        logger.info("Wake %s text=%r confidence=%.3f match=%.2f no_speech=%.3f "
                    "conflict=%r playback=%s echo=%.2f", "accepted" if accepted else "rejected",
                    candidate.text, candidate.confidence, candidate.match,
                    candidate.no_speech or 0, candidate.conflict, playback, echo)
        if accepted:
            self.last = now
        return accepted

    def wait(self, done=None, cancel=None, reference=None, idle=None):
        check_at = 0
        detector = self.detector
        recent = deque(maxlen=50 * FRAME // detector.block)
        samples = 0
        detector.reset()
        with microphone() as stream:
            while done is None or not done.is_set():
                if idle is not None and time.monotonic() >= check_at:
                    check_at = time.monotonic() + 1
                    sentence = idle()
                    if sentence:
                        return sentence
                data = bytes(stream.read(detector.block)[0])
                if reference is not None:
                    recent.append(data)
                    samples += detector.block
                candidate = detector.feed(data)
                if candidate is None or (done is not None and done.is_set()):
                    continue
                echo = echo_score(recent, *reference, samples) if reference is not None else 0
                if self.accept(candidate, done is not None, echo):
                    if cancel is not None:
                        cancel.set()
                    return

    def play_interruptibly(self, sentence, pcm, rate, mark, cancel):
        # Never treat ordinary speech energy as an interruption. Mute
        # recognition entirely when Piper is about to say the trigger.
        spoken = sentence.casefold()
        if any(word in spoken for word in self.words | {wake_word()}):
            return play(pcm, rate, mark, cancel)
        done = threading.Event()

        def monitor():
            try:
                self.wait(done, cancel, (pcm, rate))
            except (sd.PortAudioError, OSError, ValueError) as exc:
                self.mic_warning(exc)

        worker = threading.Thread(target=monitor, daemon=True)
        worker.start()
        try:
            play(pcm, rate, mark, cancel)
        finally:
            done.set()
            worker.join()


class Transcriber:
    def __init__(self):
        from faster_whisper import WhisperModel

        class UtteranceModel(WhisperModel):
            # faster-whisper otherwise encodes the same 30 s window twice.
            # Match the decoder's exclusion of the final padding frame.
            cached = None

            def detect_language(self, audio=None, features=None, **kwargs):
                if features is not None:
                    features = features[..., :-1]
                return super().detect_language(audio=audio, features=features, **kwargs)

            def encode(self, features):
                if self.cached and np.array_equal(self.cached[0], features):
                    return self.cached[1]
                self.cached = features, super().encode(features)
                return self.cached[1]

        self.model = UtteranceModel(
            str(WHISPER),
            device="cpu",
            compute_type="int8",
            cpu_threads=4,
            local_files_only=True,
        )

        self.transcribe(np.zeros(RATE, dtype=np.float32))

    def transcribe(self, audio):
        options = {
            "beam_size": 1,
            "without_timestamps": True,
            "vad_filter": False,
            "condition_on_previous_text": False,
            "temperature": 0,
        }
        try:
            segments, info = self.model.transcribe(audio, language=preferred_language(), **options)
            lang = info.language
            if lang not in VOICE:
                lang = max(
                    (p, code) for code, p in info.all_language_probs if code in VOICE
                )[1]
                segments, _ = self.model.transcribe(audio, language=lang, **options)
            return "".join(s.text for s in segments).strip(), lang
        finally:
            self.model.cached = None
