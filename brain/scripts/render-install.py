"""Render machine-specific configuration without following old unit symlinks."""
import argparse
import json
import shutil
import tomllib
from pathlib import Path

from ultron.config import DEFAULTS, FREIHEIT, PATH, valid_wake_word
from ultron.tools_common import atomic_write, read_text_exact, save_edit

brain = Path(__file__).resolve().parents[1]
config = Path.home() / ".config"
uv = shutil.which("uv")
if not uv:
    raise SystemExit("uv is required")


def quote(value):
    # systemd expands specifiers and environment variables even inside quotes.
    return json.dumps(str(value).replace("%", "%%").replace("$", "$$"), ensure_ascii=False)


def first_run(interactive):
    def ask(prompt, default=""):
        if not interactive:
            return default
        return input(f"{prompt} [{default}]: ").strip() or default

    wake = ask("Wake word", "Ultron")
    while not valid_wake_word(wake):
        wake = ask("Use one short German or English word", "Ultron")
    languages = {"auto": ["German", "English"], "de": ["German"], "en": ["English"]}
    lang = ask("Language (auto/de/en)", "auto")
    while lang not in languages:
        lang = ask("Choose auto, de or en", "auto")
    answers = {
        "languages": languages[lang],
        "assistant_name": ask("Assistant name", "Ultron"),
        "address": ask("How should I address you?"),
        "vault_path": ask("Markdown vault path (optional, e.g. ~/Notes)"),
    }
    while answers["vault_path"] and not answers["vault_path"].startswith(("/", "~/")):
        answers["vault_path"] = ask("Use an absolute path, ~/… or leave blank")
    # JSON string quoting is valid TOML for these single-line answers.
    lines = [f'wake_word = {json.dumps(wake, ensure_ascii=False)}']
    for line in DEFAULTS.splitlines():
        key = line.partition(" = ")[0]
        if key in answers:
            line = f"{key} = {json.dumps(answers[key], ensure_ascii=False)}"
        lines.append(line)
    rendered = "\n".join(lines) + "\n"
    tomllib.loads(rendered)
    return rendered


parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--wizard", action="store_true")
mode.add_argument("--defaults", action="store_true")
args = parser.parse_args()
# The top-level installer never edits an existing config, even with --yes.
# Keep the original standalone renderer's policy migration for legacy users.
try:
    original = read_text_exact(PATH)
except FileNotFoundError:
    save_edit(PATH, None, first_run(args.wizard) if args.wizard or args.defaults else DEFAULTS)
else:
    if "freiheit" not in tomllib.loads(original) and not (args.wizard or args.defaults):
        save_edit(PATH, original, original + "\n" + FREIHEIT)

mcp = json.loads((brain / "mcp.json").read_text())
mcp["mcpServers"]["ultron"]["command"] = str(brain / ".venv/bin/python")
atomic_write(config / "ultron/mcp.json", json.dumps(mcp, indent=2) + "\n")

unit = (brain / "systemd/ultron.service").read_text()
unit = unit.replace("@UV@", quote(uv)).replace("@BRAIN@", quote(brain))
unit_path = config / "systemd/user/ultron.service"
if unit_path.is_symlink() or not unit_path.is_file() or read_text_exact(unit_path) != unit:
    atomic_write(unit_path, unit)
