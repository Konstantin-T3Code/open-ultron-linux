import logging
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .config import DEFAULTS, PATH, settings

logger = logging.getLogger(__name__)
DATA = Path.home() / ".local/share/ultron"
MODELS = DATA / "models"
VOICES = DATA / "voices"
VOSK = ("vosk-model-small-en-us-0.15", "vosk-model-small-de-0.15")
WHISPER = MODELS / "faster-whisper-small"
WAKE_MODEL = MODELS / "faster-whisper-base"
VOICE = settings["voices"]


def download(url, path):
    if path.is_file() and path.stat().st_size:
        return
    logger.info("Downloading %s", path.name)
    tmp = path.with_suffix(path.suffix + ".part")
    subprocess.run(
        [
            "curl",
            "-fsSL",
            "--retry",
            "4",
            "--connect-timeout",
            "15",
            "--speed-limit",
            "1024",
            "--speed-time",
            "60",
            "-o",
            tmp,
            url,
        ],
        check=True,
    )
    tmp.replace(path)


def setup():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    if not PATH.exists():
        PATH.write_text(DEFAULTS)
    VOICES.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    for name in VOSK:
        if not (MODELS / name).exists():
            with tempfile.TemporaryDirectory(dir=MODELS) as folder:
                archive = Path(folder) / (name + ".zip")
                download(f"https://alphacephei.com/vosk/models/{name}.zip", archive)
                with zipfile.ZipFile(archive) as z:
                    z.extractall(folder)
                (Path(folder) / name).rename(MODELS / name)
    for lang, name in VOICE.items():
        locale, speaker, quality = name.split("-")
        base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{locale}/{speaker}/{quality}"
        for suffix in [".onnx.json", ".onnx"]:
            download(f"{base}/{name}{suffix}", VOICES / (name + suffix))
    for folder in (WHISPER, WAKE_MODEL):
        folder.mkdir(parents=True, exist_ok=True)
        for file in ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin"):
            download(
                f"https://huggingface.co/Systran/{folder.name}/resolve/main/{file}",
                folder / file,
            )
    logger.info("Models ready in %s", DATA)
