"""Local PreToolUse policy. A command string is not a sandbox."""

import fnmatch
import os
import re
import shlex
import stat
import time
import tomllib
from pathlib import Path
from typing import NamedTuple

from . import config

HOME = Path.home()
STATE = HOME / ".local/state/ultron"
DOWNLOADS = HOME / "Downloads"
SOURCE = Path(__file__).resolve().parent
SECRET = re.compile(
    r"(?:^|/)(?:\.ssh|\.gnupg|\.aws|\.netrc|\.npmrc|\.git-credentials|\.password-store|"
    r"\.env(?:rc|[._-][^/]*)?|[^/]+\.env|\.credentials\.json|bw_session|keyrings?|kwalletd?|"
    r"[^/]*bitwarden[^/]*|\.mozilla|\.thunderbird|\.librewolf|\.zen|"
    r"chromium[^/]*|google-chrome[^/]*|bravesoftware|vivaldi[^/]*|microsoft-edge[^/]*|"
    r"opera|firefox|\.config/(?:chrome|brave|zen)|cookies(?:\.sqlite)?|"
    r"login data|logins\.json|id_(?:rsa|ed25519)|"
    r"ultron-confirm-[^/]+)(?:/|$)|^/proc/(?:self|\d+)/(?:environ|fd|root|mem)|^/etc/shadow",
    re.IGNORECASE,
)
READ_COMMANDS = {
    "ls", "cat", "df", "du", "free", "uptime", "date", "ps", "uname", "which", "pwd", "git",
    "lsblk", "findmnt", "lscpu", "nproc", "whoami", "id", "head", "tail", "wc", "grep", "stat",
}
# Commands allowed after a pipe. They only read stdin or named files and write stdout.
FILTERS = {"head", "tail", "grep", "wc", "sort", "uniq", "cut", "column", "tr"}
SHELL_META = re.compile(r"[;&|<>\\$`\n\r(){}*?\[\]#!]")
GIT_FLAGS = re.compile(
    r"(?:--(?:short|branch|porcelain(?:=v[12])?|oneline|stat|name-only|name-status|"
    r"no-patch|no-color|no-ext-diff|cached|staged|graph|all|decorate|relative|"
    r"max-count=\d+)|-[sbp]+|-n?\d+|-n|--)"
)
PROTECTED = (
    HOME / ".config/ultron",
    HOME / ".config/systemd/user/ultron.service",
    HOME / ".config/systemd/user/ultron.service.d",
    HOME / ".claude",
    HOME / ".claude.json",
    Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude"),
    HOME / ".local/share/ultron",
    STATE,
    config.PROJECT_DIR,
)
GUARD = (
    SOURCE / "guard.py",
    SOURCE / "guard_rules.py",
    SOURCE / "claude.py",
    SOURCE / "config.py",
    STATE / "sessions",
    STATE / "guard.log",
)
DISABLE = re.compile(
    r"disableallhooks|claude_code_(?:simple|safe_mode)|ultron_session|pretooluse|"
    r"ultron-confirm-|ultron\.guard|--(?:safe-mode|bare|dangerously-skip-permissions)",
    re.IGNORECASE,
)


class Rule(NamedTuple):
    action: str
    reason: str = ""
    taints: bool = False


BLOCK = Rule("deny", "Das würde Daten oder den Schutz gefährden.")
PRIVATE = Rule("confirm", "Zugriff auf vertrauliche Daten")
OWN = Rule("confirm", "Änderung an Ultron oder Claude")


def inside_project(path):
    resolved = path.resolve()
    return any(
        resolved.is_relative_to(Path(p).expanduser().resolve())
        for p in config.settings["freiheit"]["projekte"]
    )


def paths(value, cwd):
    # Check both spellings. Resolving alone misses writes replacing a symlink.
    value = value.replace("${HOME}", str(HOME)).replace("$HOME", str(HOME))
    lexical = cwd / Path(value).expanduser()
    return {Path(os.path.normpath(lexical)), lexical.resolve()}


def touches(paths, roots):
    return any(p.is_relative_to(r) for p in paths for r in roots)


def secret(paths):
    return any(SECRET.search(str(p)) or p.is_relative_to(STATE / "agents") for p in paths)


def protected(paths):
    return (
        config.PATH in paths
        or touches(paths, PROTECTED)
        or any({".git", ".claude", "hooks"} & set(p.parts) for p in paths)
    )


def readonly(command):
    # A plain pipeline of read-only parts, optionally with stderr discarded.
    # Every other operator ("||", "&&", ";", redirects to files) falls through.
    command = re.sub(r"(?<=\s)2>\s*/dev/null(?=\s|$)", "", command).strip()
    parts = command.split("|")
    if len(parts) > 1:
        return all(p.strip() for p in parts) and single(parts[0].strip()) and all(
            pipe_filter(p.strip()) for p in parts[1:]
        )
    return single(command)


def pipe_filter(command):
    if SHELL_META.search(command) or not command.isprintable():
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words or words[0] not in FILTERS:
        return False
    exe, *args = words
    if exe == "sort":  # -o writes a file.
        return not any(a.startswith(("-o", "--output")) for a in args)
    if exe == "uniq":  # A second operand is an output file.
        return all(a.startswith("-") for a in args)
    return True


def single(command):
    # Positive grammar, independent of the pattern matching for hard stops.
    if SHELL_META.search(command) or not command.isprintable():
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words or words[0] not in READ_COMMANDS:
        return False
    exe, *args = words
    if exe == "date":  # -s, --set, abbreviations and bare numeric dates set the clock.
        return all(
            a in ("-u", "--utc", "-R", "-I", "--iso-8601") or a.startswith("+") for a in args
        )
    if exe == "ps":  # Don't dump process environments.
        return all(a in ("aux", "-ef", "-e", "ax", "-A", "-f", "-aux") for a in args)
    if exe == "git":
        if not args or args[0] not in ("status", "log", "diff", "show"):
            return False
        return all(
            GIT_FLAGS.fullmatch(a)
            if a.startswith("-")
            else re.fullmatch(r"[a-zA-Z0-9_./~:@+-]+", a)
            for a in args[1:]
        )
    if exe == "grep" and any(
        a.startswith(("--recursive", "--dereference-recursive", "--directories", "-d"))
        or a.startswith("-") and not a.startswith("--") and ("r" in a or "R" in a)
        for a in args
    ):
        return False  # Recursive grep would read secret files below a directory.
    return not (
        exe == "ls" and any(a == "--recursive" or a.startswith("-") and "R" in a for a in args)
    )


def shell_words(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def catastrophic(text, cwd):
    if re.search(r"\b(?:mkfs(?:\.\w+)?|wipefs|blkdiscard|shred\s+/dev/\w+|mkswap)\b", text):
        return True
    if re.search(r"\bdd\b.*?(?:of\s*=|>+)\s*/dev/(?!null\b|zero\b)", text):
        return True
    if re.search(r"([:\w]+)\(\)\{\1\|\1&\};?\1", re.sub(r"\s+", "", text)):
        return True
    if DISABLE.search(text) or re.search(r"\bclaude\s+.*(?:-p\b|--print\b)", text):
        return True
    for part in re.split(r"[;|&\n()]", text):
        match = re.search(r"\brm\s+(.+)", part)
        if not match:
            continue
        args = match[1].split()
        if not any(a.startswith("--rec") or re.fullmatch("-[a-z]*r[a-z]*", a) for a in args):
            continue
        for arg in args:
            if arg.startswith("-"):
                continue
            arg = arg.rstrip("/*") or "/"
            if arg in ("~", "$home", "${home}", "/home", "/root", str(HOME).lower()):
                return True
            if arg.startswith("$") or paths(arg, cwd) & {
                Path("/"),
                HOME,
                Path("/home"),
                Path("/root"),
            }:
                return True
    return False


def bash(command, cwd):
    # Also inspect nested shell strings, joined quoted fragments and paths after
    # redirects. Never use the normalized text to grant a read-only exception.
    text = re.sub(r"""['"\\]""", "", command.replace("\\\n", "")).lower()
    text = text.replace("${ifs}", " ").replace("$ifs", " ")
    if len(command) > 16000:
        return BLOCK
    if catastrophic(text, cwd):
        return BLOCK
    # Keep secrets out of the model and retain Thunderbird's human Send step.
    if re.search(r"\bbw\s+(?:get|list|export|unlock|serve)\b|\bwl-paste\b", text):
        return Rule("deny", "Für Passwörter nutze ich nur die Bitwarden-Werkzeuge.")
    if re.search(r"\b(?:sendmail|msmtp|mailx|smtplib|smtp[s]?://)\b", text):
        return Rule("deny", "Ich darf nur einen Mailentwurf öffnen.")
    try:
        words = shell_words(command)
    except ValueError:
        return Rule("confirm", "Unklare Shell-Syntax")
    if len(words) > 512:
        return Rule("confirm", "Langer Shell-Befehl")
    reading = readonly(command)
    targets = set()
    for index, word in enumerate(words):
        if not word or word[0] in ";&|<>()" or word.startswith("-") and "=" not in word:
            continue
        if index == 0 and "/" not in word:
            continue
        for value in {word, word.partition("=")[2]} - {""}:
            targets.update(paths(value, cwd))
    if not targets or words[0] == "git":
        targets.add(cwd)
    if re.search(r"\bdd\b", text) and any(
        p.is_relative_to("/dev") and p.name not in ("zero", "null", "random", "urandom")
        for p in targets
    ):
        return BLOCK
    dirty = (
        touches(targets, (DOWNLOADS,))
        or "downloads/" in text
        or bool(re.search(r"\b(?:curl|wget)\b", text))
    )
    if not reading and re.search(r"\b(?:guard(?:_rules)?\.py|ultron-confirm-)", text):
        return BLOCK
    if re.search(r"\b(?:rm|mv|rmdir|unlink)\s", text) and touches(GUARD + (config.PATH,), targets):
        return BLOCK
    if not reading and (
        touches(targets, GUARD + (config.PATH,))
        or re.search(
            r"\.config/+ultron/+config\.toml|\bfreiheit\b|\bmodus\s*=|"
            r"(?:^|/)ultron/sessions/|\.local/state/ultron/guard\.log",
            text,
        )
    ):
        return BLOCK
    if re.search(r"\b(?:sudo|sudoedit|doas|pkexec|su)\b", text):
        return Rule("confirm", "Erhöhte Rechte", dirty)
    if re.search(r"(?:^|[\s/])\.[^/\s]*[*?[\{]", text):
        return Rule("confirm", "Versteckte Dateien per Platzhalter", dirty)
    if (
        secret(targets)
        or SECRET.search(re.sub(r"[\s:]", "/", text))
        or re.search(
            r"\b(?:bw|secret-tool|gpg|ssh-add|printenv)\b|"
            r"(?:^|[\s/])\.(?:ssh|env|gnupg|mozilla|thunderbird)\b|"
            r"\b(?:bw_session|bitwarden|keyrings?)\b",
            text,
        )
    ):
        return PRIVATE._replace(taints=dirty)
    if not reading and (
        protected(targets)
        or re.search(
            r"\.config/ultron|\.claude(?:/|\b)|ultron\.service|systemctl\b.*\bultron\b", text
        )
    ):
        return OWN._replace(taints=dirty)
    return Rule("read" if reading else "review", taints=dirty)


def same_policy(tool, data):
    # A card may authorize an unrelated config edit, never a mode change.
    try:
        original = config.PATH.read_text()
        if tool == "Write":
            updated = data["content"]
        else:
            old = data["old_string"]
            if not old or old not in original:
                return False
            updated = original.replace(
                old, data["new_string"], -1 if data.get("replace_all") else 1
            )
        return tomllib.loads(original).get("freiheit") == tomllib.loads(updated).get("freiheit")
    except (OSError, KeyError, TypeError, ValueError):
        return False


def sensitive_search(root, pattern):
    # Grep and Glob may visit a secret below an otherwise ordinary project.
    # Bound the preflight on very large trees and ask if coverage is uncertain.
    if not root.is_dir():
        return False
    if HOME.is_relative_to(root) or root in (HOME / ".config", HOME / ".local"):
        return True
    deadline = time.monotonic() + 0.045
    for _, dirs, files in os.walk(root):
        if time.monotonic() > deadline:
            return True
        for name in dirs + files:
            if SECRET.search(name) and (
                name in dirs
                or not pattern
                or fnmatch.fnmatch(name, Path(pattern).name)
                or any(c in pattern for c in "{![")
            ):
                return True
    return False


def classify(tool, data, cwd):
    if tool.startswith("mcp__ultron__"):
        return Rule("mcp", taints=tool.startswith("mcp__ultron__mail_"))
    if tool in ("WebSearch", "WebFetch"):
        return Rule("read" if tool == "WebSearch" else "review", taints=True)
    if tool == "Bash":
        return bash(data["command"], cwd)
    if tool not in ("Read", "Glob", "Grep", "Write", "Edit"):
        return BLOCK
    search = tool in ("Glob", "Grep")
    value = (data.get("path") or ".") if search else data["file_path"]
    targets = paths(value, cwd)
    if search:
        pattern = data.get("pattern" if tool == "Glob" else "glob", "")
        for root in list(targets):
            targets.update(paths(pattern, root))
        if secret(targets) or sensitive_search((cwd / Path(value).expanduser()).resolve(), pattern):
            return PRIVATE._replace(taints=touches(targets, (DOWNLOADS,)))
    writing = tool in ("Write", "Edit")
    if writing and any("ultron-confirm-" in str(p) for p in targets):
        return BLOCK
    if writing and (
        touches(targets, GUARD) or (config.PATH in targets and not same_policy(tool, data))
    ):
        return BLOCK
    if writing and any(
        p.is_block_device()
        or re.match(r"^/dev/(?:sd[a-z]|nvme\d|mmcblk|vd[a-z]|mapper/|disk/)", str(p))
        for p in targets
    ):
        return BLOCK
    if (
        writing
        and protected(targets)
        and any(
            DISABLE.search(data.get(key, "")) for key in ("content", "old_string", "new_string")
        )
    ):
        return BLOCK
    if secret(targets):
        return PRIVATE._replace(taints=not writing and touches(targets, (DOWNLOADS,)))
    if not writing:
        return Rule("read", taints=touches(targets, (DOWNLOADS,)))
    if protected(targets):
        return OWN
    # Writes through hard links must not qualify as ordinary project edits.
    for path in targets:
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return Rule("confirm", "Besonderes Dateiziel")
    if all(inside_project(p) for p in targets):
        return Rule("project")
    return Rule("review")
