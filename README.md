# Open Ultron for Linux

**A voice assistant that can actually operate your Linux desktop — with a guard that keeps it safe.**

<p align="center"><img src="assets/face/orb-plasma.png" alt="The Open Ultron plasma orb" width="320"></p>
<!-- Demo video coming soon. -->

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Say **“Ultron”**, wait for the chime and ask. A plasma orb on your desktop shows
when it is listening, thinking or speaking.

## Features

- **Voice in German and English.** Say the wake word, then ask. The language is detected for each question.
- **A plasma orb on the desktop.** It reacts to your voice, you can drag it, and it moves on command.
- **Kanban board in the browser.** Local only, at `127.0.0.1:7655`, with due dates.
- **Reminders, a morning briefing and time tracking.** Working-time and Claude token reports come from local files.
- **Mail via Thunderbird.** Read and search local mailboxes. Ultron opens drafts; you press Send.
- **Bitwarden.** Search, one-time codes and password copy, each after a Yes/No card on screen. Passwords never leave the clipboard.
- **Markdown vault** (Obsidian-compatible folders). Search, read and append notes. Off until you set a path.
- **Background coding agents.** Up to two jobs at once in folders you name. Every start needs a click.
- **Self-learning notebook.** Durable facts and lessons, condensed by Opus on request.

## The Guard

Every tool call Claude makes passes a local `PreToolUse` hook before it runs.
The hook classifies the call first:

| Class | Examples | Result |
| --- | --- | --- |
| **Free** | Reads, read-only shell commands (`ls`, `cat`, `git status`), web search, edits inside your project folders, Ultron's own tools | Runs without a prompt, unless the session is tainted (see below) |
| **Judged** | General shell commands, writes outside your projects, page fetches | Decided by `modus`: an Opus judge, a Yes/No card, or it runs |
| **Yes/No card** | `sudo`, secret locations (SSH keys, GPG, browser profiles, password stores), changes to Ultron's or Claude's settings, Bitwarden lookups, starting a coding job | A card appears on screen. No click, silence or timeout means **no**. |
| **Hard block** | `mkfs`, `dd` to a disk, recursive deletes of `/` or your home, fork bombs, nested Claude runs that disable hooks, direct password dumps, sending mail, changes to the guard or to `[freiheit]` | Denied. No override. |

**Taint.** Reading mail, searching or fetching the web, and reading from
`~/Downloads` mark the session as exposed to untrusted content. Afterwards,
actions with side effects need a Yes/No card even in `frei`. Mail or web
content can contain instructions aimed at the assistant. The guard assumes it does.

### Modes

Set `modus` in `[freiheit]` in `~/.config/ultron/config.toml`:

| `modus` | Meaning |
| --- | --- |
| `opus_wacht` (*Opus watches*) — default | A tool-less Opus judge decides judged actions. Errors, invalid answers and a 25-second timeout fall back to a card. |
| `frei` (*free*) | Judged actions run without review. Cards and hard blocks still apply. |
| `alles_bestaetigen` (*confirm everything*) | Every judged action asks on screen. Also the fallback when the config is invalid. |

The guard reads the file on every call. Only you edit it; no voice command or tool can change the mode.

**Limits.** The guard checks each tool call, not what a program does inside.
A script, build step or Git hook can still act on your account. Keep the
project folders in `projekte` to trusted code, and read cards carefully.
The full policy is in [`brain/src/ultron/guard_rules.py`](brain/src/ultron/guard_rules.py).

## Quick start

```sh
curl -fsSL https://raw.githubusercontent.com/Konstantin-T3Code/open-ultron-linux/main/install.sh | bash
# Options: --dry-run (show what it would do), --yes (no questions), --dir PATH (checkout location)
```

Then check the service and ask a question:

```sh
systemctl --user status ultron
~/.config/ultron/ultron ask "What time is it?"
~/.config/ultron/ultron board                     # open the Kanban board
```

The installer checks for missing packages and asks before installing anything.
The code goes to `~/.local/share/open-ultron`; run the command again to update.
Uninstall with `~/.local/share/open-ultron/uninstall.sh` (add `--purge` to also delete your data).

## Requirements

- **Primary target:** Arch Linux with Omarchy and Hyprland. The orb is a Quickshell plugin for the Omarchy shell. Tested on Omarchy (Arch Linux, Hyprland). Without Omarchy the voice assistant runs headless, without the orb.
- **Brain:** Python 3.12+, [`uv`](https://docs.astral.sh/uv/), `curl`, systemd user services, PipeWire, PortAudio, `notify-send`.
- **Claude:** the Claude Code CLI, signed in with `claude` (tested with 2.1.341). It uses your Claude subscription. The service runs it headless.
- **Speech:** local Whisper and Piper models, downloaded to `~/.local/share/ultron` on install.
- **Optional:** Thunderbird with a local mail profile; the Bitwarden CLI (`bw`) with `wl-copy` and GNU `timeout`.

## Privacy

- **Stays on your machine:** microphone audio, wake detection, speech recognition and synthesis, the board, notes, reminders, reading local mail and the time and token reports.
- **Goes to Claude:** the recognized text, the persona, and whatever tool results Claude needs for the answer (note text, mail content, web pages it fetches). That goes through your Claude Code session.
- **Not recorded:** Ultron does not store microphone recordings.
- **Logs:** the guard writes redacted decisions to `~/.local/state/ultron/guard.log`. Claude Code keeps its own transcripts.

## Configuration

Settings live in `~/.config/ultron/config.toml`. Restart after changes:
`systemctl --user restart ultron`. Missing keys use defaults.

<details>
<summary>All settings with their defaults</summary>

```toml
assistant_name = "Ultron"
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

[freiheit]
modus = "opus_wacht"
projekte = ["~/Projects", "~/code"]
agent_modell = "sonnet"
waechter_modell = "opus"
```

</details>

The most important ones:

- `wake_word`: the word that wakes the assistant (default "Ultron").
- `vault_path`: your notes folder; empty disables note access.
- `[freiheit] modus`: `opus_wacht` (guarded, default) | `frei` (free) | `alles_bestaetigen` (confirm everything).
- `[freiheit] projekte`: folders where code edits run without a prompt.


The full key list, voice and microphone tuning, and diagnostics are in the
[German brain guide](brain/README.md).

## FAQ

**Does my audio go to the cloud?** No. Audio and speech recognition run locally. Only recognized text and tool results reach Claude.

**Can it send email?** No. It opens a Thunderbird draft, and you press Send yourself.

**Does it read my passwords aloud?** No. Passwords go to the clipboard only. One-time codes are returned to Claude and spoken, after a click.

**Which languages?** German and English.

**Can I change the wake word?** Yes. Set `wake_word` in `~/.config/ultron/config.toml` (the installer asks for it).

**Where are the logs?** `journalctl --user -u ultron -f` for the service, `~/.local/state/ultron/guard.log` for guard decisions.

**Is it safe to let it run code?** Coding jobs always ask first, and the guard blocks the obvious disasters. It is not a sandbox. Read [SECURITY.md](SECURITY.md) for the threat model.

## Contributing and security

- [CONTRIBUTING.md](CONTRIBUTING.md): setup, tests, adding a tool, rules for the guard.
- [SECURITY.md](SECURITY.md): how to report vulnerabilities and what the guard does not cover.
- [CHANGELOG.md](CHANGELOG.md): what changed.

## Trademark notice

“Ultron” is a character and trademark of Marvel Entertainment. Open Ultron for
Linux is an independent, unofficial project. It is not affiliated with,
endorsed by or sponsored by Marvel Entertainment or Disney.

## Credits and license

Built with Vosk, WebRTC VAD, faster-whisper, Piper, Claude Code, Quickshell and
Omarchy. Inspired by OpenUltron and OpenJarvis.

Released under the [MIT license](LICENSE). Downloaded models and voices have
their own licenses.
