import logging
import re
import tomllib
from datetime import datetime
from pathlib import Path

PATH = Path.home() / ".config/ultron/config.toml"
PROJECT_DIR = Path(__file__).resolve().parents[3]
FREIHEIT = """[freiheit]
modus = "opus_wacht"
projekte = ["~/Projects", "~/code"]
agent_modell = "sonnet"
waechter_modell = "opus"
"""
DEFAULTS = """assistant_name = "Ultron"
user_name = ""
address = ""
languages = ["German", "English"]
vault_path = ""
board_path = ""
board_port = 7655
project_dir = ""
project_name = "Ultron"
chat_thread = "Ultron"
transcript_dir = ""
tracker_start = ""

wake_confidence = 0.30  # Vosk fallback: minimum word score
wake_probability = 0.52 # Whisper: minimum exp(avg_logprob)
wake_match = 0.85       # minimum similarity to the wake word
wake_no_speech = 0.55   # maximum Whisper no-speech probability
wake_rms = 0.003        # minimum speech RMS relative to full scale
wake_pause_ms = 210     # quiet tail before checking the last 1.5 s
echo_threshold = 0.85
wake_debounce_seconds = 2.0
volume = 0.85
follow_up_seconds = 6
silence_ms = 690

[voices]
de = "de_DE-thorsten-medium"
en = "en_US-ryan-high"

[briefing]
enabled = true
after = "05:00"

""" + FREIHEIT


def transcript_folder(path):
    return re.sub(r"[^a-zA-Z0-9]", "-", str(path))


def freedom(values):
    defaults = tomllib.loads(FREIHEIT)["freiheit"]
    table = values.get("freiheit", {})
    if not isinstance(table, dict):
        raise TypeError("Invalid [freiheit]")
    policy = {key: table.get(key, value) for key, value in defaults.items()}
    if policy["modus"] not in ("opus_wacht", "frei", "alles_bestaetigen"):
        raise ValueError("Invalid freiheit.modus")
    for key in ("agent_modell", "waechter_modell"):
        if not isinstance(policy[key], str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", policy[key]):
            raise ValueError(f"Invalid freiheit.{key}")
    projects = policy["projekte"]
    if not isinstance(projects, list) or not all(
        isinstance(p, str) and p.isprintable() and p.startswith(("~/", "/"))
        and Path(p).expanduser().resolve() not in (Path.home(), Path("/"))
        for p in projects
    ):
        raise ValueError("Invalid freiheit.projekte")
    return policy


def valid_wake_word(word):
    return isinstance(word, str) and bool(re.fullmatch(r"[a-zA-ZäöüÄÖÜß]{1,32}", word))


def preferred_language():
    return {("German",): "de", ("English",): "en"}.get(tuple(settings["languages"]))


def load(path=PATH):
    settings = tomllib.loads(DEFAULTS)
    if not path.exists():
        return settings
    try:
        values = tomllib.loads(path.read_text())
        settings["freiheit"] = freedom(values)
        if "wake_word" in values:
            if not valid_wake_word(values["wake_word"]):
                raise ValueError("wake_word must be a single German or English word")
            settings["wake_word"] = values["wake_word"]
        for key, default in settings.items():
            if isinstance(default, str):
                value = values.get(key, default)
                if not isinstance(value, str) or any(c in value for c in "\r\n\0"):
                    raise ValueError(f"{key} must be a single line of text")
                settings[key] = value.strip() or default
        port = values.get("board_port", settings["board_port"])
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("board_port must be an integer between 1 and 65535")
        settings["board_port"] = port
        if settings["tracker_start"]:
            datetime.fromisoformat(settings["tracker_start"])
        languages = values.get("languages", settings["languages"])
        if not isinstance(languages, list) or not languages or not all(
            isinstance(lang, str) and lang.strip() and lang.isprintable() for lang in languages
        ):
            raise ValueError("languages must be a non-empty list of language names")
        settings["languages"] = languages
        for key, low, high in [
            ("wake_confidence", 0, 1), ("wake_debounce_seconds", 0, 60),
            ("wake_probability", 0, 1), ("wake_match", 0.5, 1), ("wake_no_speech", 0, 1),
            ("wake_rms", 0, 1), ("wake_pause_ms", 60, 600),
            ("echo_threshold", 0.1, 1),
            ("volume", 0, 1), ("follow_up_seconds", 0, 120), ("silence_ms", 30, 5000),
        ]:
            value = values.get(key, settings[key])
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError(f"{key} must be between {low} and {high}")
            settings[key] = value
        briefing = values.get("briefing", {})
        enabled = briefing.get("enabled", settings["briefing"]["enabled"])
        after = briefing.get("after", settings["briefing"]["after"])
        if not isinstance(enabled, bool) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", after):
            raise ValueError("briefing requires a boolean enabled and HH:MM after")
        settings["briefing"] = {"enabled": enabled, "after": after}
        for lang, default in settings["voices"].items():
            name = values.get("voices", {}).get(lang, default)
            if not re.fullmatch(rf"{lang}_[A-Z]{{2}}-[\w]+-[\w]+", name):
                raise ValueError(f"Invalid Piper voice for {lang}")
            settings["voices"][lang] = name
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError) as exc:
        logging.getLogger(__name__).warning("Using Ultron defaults: %s", exc)
        fallback = tomllib.loads(DEFAULTS)
        fallback["freiheit"].update(modus="alles_bestaetigen", projekte=[])
        return fallback
    return settings


settings = load()
project_dir = Path(settings["project_dir"]).expanduser() if settings["project_dir"] else PROJECT_DIR
