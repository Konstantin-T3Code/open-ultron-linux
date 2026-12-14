# Changelog

All notable changes to Open Ultron for Linux are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project uses [semantic versioning](https://semver.org/) once it reaches 1.0.

## [0.1.0] - unreleased

First public release, under the working name “Open Ultron for Linux” (repository `open-ultron-linux`).

### Added

- **Voice pipeline.** Wake word “Ultron” with local detection (WebRTC VAD and Faster-Whisper Base, Vosk as fallback), speech recognition with Faster-Whisper small, and speech output with Piper. German and English, detected per question.
- **Follow-up window.** Ask a follow-up without repeating the wake word; “stop” and “be quiet” end the conversation. Speaking the wake word again interrupts a reply.
- **Plasma orb.** A Quickshell plugin for the Omarchy shell. It shows listening, thinking and speaking states, follows the microphone and playback levels, can be dragged, and moves or wanders on command. Visibility can be toggled by voice.
- **Confirmation cards.** Yes/No cards on screen for actions that need a human decision. Silence, timeouts and missing cards mean no.
- **Local guard.** A `PreToolUse` hook for all Claude Code tools Ultron uses. It classifies each call as free, judged, Yes/No card or hard block. It tracks session taint after mail, web and download reads. Three modes: `opus_wacht`, `frei`, `alles_bestaetigen`. Decisions are logged in redacted form.
- **Kanban board.** A Markdown-backed board with the columns Aufgaben, In Bearbeitung and Fertig. Card editing, drag and drop, due dates, and a local web interface at `127.0.0.1:7655`.
- **Reminders and briefing.** Desktop reminders, listing and clearing, and an optional morning briefing.
- **Time and token reports.** Working-time reports from local project tracking, and estimated Claude Code and Codex token use from local transcript files. Estimates are rough.
- **Mail.** Read, search and check local Thunderbird mailboxes (mbox and Maildir). Drafts open in Thunderbird for you to send; Ultron never sends mail.
- **Bitwarden.** Status, search, one-time codes and password copy through the Bitwarden CLI, each after an on-screen confirmation. Passwords go only to the clipboard.
- **Markdown vault.** Search, read, overview and append for a local folder such as an Obsidian vault. Disabled until `vault_path` is set.
- **Background coding agents.** Start up to two coding jobs in a named folder with `agent_auftrag`. Each start needs a click. `agent_status` reports progress.
- **Notebook.** `notiz_merken` and job lessons go to a local notebook that is passed to later sessions. `ultron notizbuch-aufraeumen` condenses it with Opus.
- **Installers.** `orb/install.sh` and `brain/install.sh` install the orb plugin and the user service, and render the MCP and systemd configuration into `~/.config`.
- **Board CLI.** `ultron board` opens the board as a web app or in the browser.
- **Tests.** A pytest suite (604 tests at the time of writing) covering the guard, wake detection, configuration, tools, mail, Bitwarden and the board. It runs without audio hardware.
- **Documentation.** English README, contributing guide and security policy. The brain guide remains in German.

### Security

- Board server bound to loopback only, with `Host` header checks and a restrictive Content Security Policy.
- Hard blocks for disk-wiping commands, recursive deletes of home or root, fork bombs, password dumps through the shell, mail sending through the shell, and changes to the guard or to `[freiheit]`.
- Private directories and files (mode 700 or 600) for session markers, confirmation results and the guard log.

### Known limitations

- Developed and tested on Omarchy with Hyprland. Other desktops are untested.
- The wake word is fixed to “Ultron”. See the trademark notice in the README.
- The guard checks tool calls, not the behaviour of programs they start.
- Wake detection can miss quiet speech or trigger on similar words. Measured figures are in the brain guide.
- Token prices in reports are estimates and may differ from billing.
