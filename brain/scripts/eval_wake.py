"""Silent, offline wake-word evaluation. Cache one corpus for paired comparisons."""

import argparse
import json
import os
import time
import wave
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np
from piper_tts import PiperVoice, SynthesisConfig

from ultron.models import DATA, VOICES
from ultron.wake import RATE

CONFUSABLE = [
    "Ultra",
    "Neutron",
    "Elektron",
    "Patron",
    "Ulrich",
    "alter Ton",
    "Waltraud",
]
SENTENCES = {
    "de": [
        "Was steht morgen auf dem Plan?",
        "Mach bitte die Musik etwas leiser.",
        "Ich warte noch auf die Antwort von Ulrich.",
        "Wie spät ist es in Wien und wann fährt der nächste Zug?",
        "Kannst du mir alle Termine für diese Woche vorlesen?",
        "Der neue Bildschirm ist ultra hell und hat einen guten Ton.",
        "Wir haben die Rechnung schon gestern überwiesen.",
        "Heute wird es kälter und am Nachmittag soll es regnen.",
        "Ein Elektron ist viel leichter als ein Neutron.",
        "Das klingt wie ein alter Ton aus dem Radio.",
        "Die nächste Folge beginnt in wenigen Minuten.",
        "Bitte erinnere mich am Freitag an den Termin beim Zahnarzt.",
    ],
    "en": [
        "What's on the board for tomorrow?",
        "Please turn the volume all the way down.",
        "I'll try to call you after lunch.",
        "The train is late and we may have to take a different route.",
        "How many hours did I spend working on the project?",
        "The new laptop has an ultra bright screen.",
        "They were all drawn to the sound of the music.",
        "The weather forecast says it might rain this afternoon.",
        "An electron is much lighter than a neutron.",
        "Please open the calendar and tell me what's next.",
        "That's all for today, thanks for listening.",
        "Could you remind me to buy some apples on the way home?",
    ],
}


def mix(samples, kind, rng):
    # Ground truth ends at the last active dry sample, before room decay.
    active = np.flatnonzero(np.abs(samples) > 0.02 * np.max(np.abs(samples)))
    samples = samples[active[0] : active[-1] + 1]
    samples *= 0.06 / np.sqrt(np.mean(samples**2))
    start = int(rng.uniform(0.35, 0.55) * RATE)
    end = start + len(samples)
    x = np.pad(samples, (start, RATE))
    if kind != "clean":
        impulse = rng.normal(size=round(RATE * 0.18)) * np.exp(
            -np.arange(round(RATE * 0.18)) / 550
        )
        impulse *= 0.45 / np.linalg.norm(impulse)
        impulse[0] = 1
        x = np.convolve(x, impulse)[: len(x)]
        noise = rng.normal(size=len(x))
        if kind == "music":
            t = np.arange(len(x)) / RATE
            for hz in (196, 247, 294, 392, 494, 588):
                noise += np.sin(2 * np.pi * hz * t + rng.uniform(0, 6)) * (
                    1 + np.sin(13 * t)
                )
        snr = 8 if kind == "music" else 16
        x += (
            noise
            * np.sqrt(np.mean(x[start:end] ** 2) / np.mean(noise**2))
            * 10 ** (-snr / 20)
        )
    return (np.clip(x, -1, 1) * 32767).astype("<i2"), end


def make_corpus(folder, seed):
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    paths = sorted(
        p
        for directory in (VOICES, DATA.parent / "piper")
        for p in directory.glob("*.onnx")
        if p.name[:2] in SENTENCES
    )
    if not paths:
        raise SystemExit("Install Piper voices with ultron setup first")
    rows = []
    for path in paths:
        print("Synthesizing", path.stem, flush=True)
        voice = PiperVoice.load(path)
        lang = path.name[:2]
        for label, texts in (
            ("wake", ["Ultron", "Hey Ultron"]),
            ("near", CONFUSABLE),
            ("sentence", SENTENCES[lang]),
        ):
            for text in texts:
                variants = [(1.0, 1.0)]
                if label != "sentence":
                    variants += [(0.88, 0.93), (1.14, 1.08)]
                for speed, pitch in variants:
                    config = SynthesisConfig(length_scale=pitch / speed)
                    pcm = np.concatenate(
                        [p.audio_float_array for p in voice.synthesize(text, config)]
                    )
                    step = voice.config.sample_rate * pitch / RATE
                    dry = np.interp(
                        np.arange(0, len(pcm), step), np.arange(len(pcm)), pcm
                    )
                    for kind in ("clean", "noise", "music"):
                        data, end = mix(dry.copy(), kind, rng)
                        name = f"{len(rows):04d}.wav"
                        with wave.open(str(folder / name), "wb") as wav:
                            wav.setparams((1, 2, RATE, 0, "NONE", ""))
                            wav.writeframes(data.tobytes())
                        rows.append(
                            {
                                "file": name,
                                "voice": path.stem,
                                "text": text,
                                "label": label,
                                "speed": speed,
                                "pitch": pitch,
                                "kind": kind,
                                "end": end,
                            }
                        )
    (folder / "cases.json").write_text(json.dumps(rows, indent=2))


def evaluate(folder, detector):
    block = detector.block
    rows = json.loads((folder / "cases.json").read_text())
    cpu = seconds = 0
    for case in rows:
        with wave.open(str(folder / case["file"])) as wav:
            samples = wav.getnframes()
            data = wav.readframes(samples)
        case["seconds"] = samples / RATE
        seconds += case["seconds"]
        case["events"] = []
        detector.reset()
        # Simulate live delivery. A slow inference can leave frames queued.
        free = 0
        start = time.process_time()
        for i in range(0, samples, block):
            frame = data[2 * i : 2 * (i + block)].ljust(2 * block, b"\0")
            tick = time.monotonic()
            candidate = detector.feed(frame)
            free = max(free, (i + block) / RATE) + time.monotonic() - tick
            if candidate:
                case["events"].append(
                    dict(**vars(candidate), at=free, hit=candidate.passes())
                )
        cpu += time.process_time() - start
        hits = [e["at"] for e in case["events"] if e["hit"]]
        case["hit"] = bool(hits)
        if hits:
            case["latency_ms"] = round((hits[0] - case["end"] / RATE) * 1000)
    name = type(detector).__name__
    (folder / f"{name}.json").write_text(json.dumps(rows, indent=2))
    positive = [c for c in rows if c["label"] == "wake"]
    negative = [c for c in rows if c["label"] != "wake"]
    false = [c for c in negative if c["hit"]]
    latency = [c["latency_ms"] for c in positive if c["hit"]]
    duration = sum(c["seconds"] for c in negative)
    print(
        f"{name}: {len(latency)}/{len(positive)} recall {len(latency) / len(positive):.1%}, "
        f"{len(false)} FP / {duration:.1f} s = {len(false) * 3600 / duration:.2f} FP/h, "
        f"{100 * cpu / seconds:.2f}% CPU (one core, mixed audio)"
    )
    if latency:
        print(
            "End to decision, ms (p50/p95/max)", np.percentile(latency, [50, 95, 100])
        )
    for key in ("clean", "noise", "music", "Ultron", "Hey Ultron"):
        group = [c for c in positive if key in (c["text"], c["kind"])]
        print(key, sum(c["hit"] for c in group), "/", len(group))
    print("False alarms:", [(c["file"], c["text"]) for c in false], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", type=Path, help="Local WAV cache and result directory"
    )
    parser.add_argument(
        "--seed", type=int, default=31415, help="Noise seed for new corpora"
    )
    parser.add_argument(
        "--detector", choices=("both", "vosk", "whisper"), default="both"
    )
    args = parser.parse_args()
    if not (args.folder / "cases.json").exists():
        make_corpus(args.folder, args.seed)
    if args.detector != "whisper":
        from ultron.wake import VoskDetector

        evaluate(args.folder, VoskDetector())
    if args.detector != "vosk":
        from ultron.wake import WhisperDetector

        evaluate(args.folder, WhisperDetector())
