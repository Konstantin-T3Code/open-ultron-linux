# Contributing to Open Ultron for Linux

Thanks for helping. Ultron is a desktop assistant that can touch files, mail
and passwords, so most of the rules below exist to keep it safe. Please read
the security rules before changing anything in `brain/src/ultron/guard*.py`.

## Repository layout

| Path | What lives there |
| --- | --- |
| `brain/` | Python service: wake word, speech, Claude Code bridge, tools, guard, board. |
| `brain/src/ultron/` | Source. `tools_*.py` hold the MCP tools; `tools_server.py` registers them. |
| `brain/tests/` | pytest suite. Runs without a microphone, speakers, Claude or Thunderbird. |
| `orb/` | Quickshell plugin for the Omarchy shell (the orb, the confirmation card). |
| `brain/README.md` | German user guide for the brain. Keep it in sync with behaviour changes. |

## Development setup

You need Python 3.12+ and [`uv`](https://docs.astral.sh/uv/). Hardware and
desktop services are only needed to run the assistant itself.

```sh
cd brain
uv sync                                   # creates .venv with the runtime dependencies
uv run ultron setup                       # optional: downloads speech models (large)
```

Do not run `./install.sh` for development. It enables and restarts the user
service on your real desktop.

## Tests

```sh
cd brain
uv run --with pytest python -m pytest -q
```

Pytest is not declared as a dependency yet, so `--with pytest` adds it for the
run. Tests must pass before a pull request is ready. If you touch the orb,
also describe what you checked by hand on Omarchy.

Please add or update tests for:

- every change to `guard.py` or `guard_rules.py` (see below),
- every new tool, including its failure paths,
- any change to the config parser in `config.py`,
- any change to wake detection (`wake.py`), which has its own replay test data.

## Code style

- Keep modules small and focused. Match the style of the file you edit.
- Type hints and docstrings where they help, as in `tools_server.py` and `guard_rules.py`.
- CI runs the tests and shellcheck; keep them green.
- Comments and docstrings are in English or German; both appear today. Use the language of the surrounding file.
- Never log secrets, raw mail bodies, note contents or full commands. The guard log stores only short summaries.

## How to add a tool

Tools are plain functions that return a string. The `mcp` server exposes them to
Claude as `mcp__ultron__<function_name>`, and the docstring becomes the tool
description Claude reads, so write it carefully.

Example: a read-only tool in a new module, `brain/src/ultron/tools_example.py`:

```python
"""Example tool: report how many open board cards exist."""


def example_status(column: str = "Aufgaben") -> str:
    """Nenne die Anzahl offener Karten in einer Spalte. Nur lesend."""
    try:
        count = 3  # replace with the real lookup
    except OSError:
        return "Das Board ist gerade nicht lesbar."
    return f"In „{column}“ liegen {count} Karten."
```

Register it in `brain/src/ultron/tools_server.py`:

```python
from ultron.tools_example import example_status

TOOLS: list[Callable[..., str]] = [
    # ...existing tools...
    example_status,
]
```

Rules for tools:

1. **Return a string.** `tools_server.py` wraps every tool in `_safe`, so an
   unexpected exception becomes a short error message. Still catch the errors
   you expect and say what went wrong, in the user's language.
2. **Keep the answer speakable.** Replies are read aloud. Avoid long lists and
   markdown in tool output.
3. **Do not rely on the guard for side effects.** `mcp__ultron__*` calls are
   allowed without a card by `guard_rules.classify`, except mail reads, which
   taint the session. If your tool changes something or reveals private data,
   ask on screen inside the tool with `confirm.ask(title, detail)`, as
   `tools_bitwarden.py` and `agents.py` do. Return an explicit refusal when the
   answer is no.
4. **Never return secrets.** Passwords go to the clipboard, not to the reply.
5. **Test it** in `brain/tests/`, including the refusal and error paths.
6. **Update the docs:** the tool list in `brain/README.md` (German) and, if the
   feature is user-visible, the features list in `README.md` and `CHANGELOG.md`.

## Security rules for contributors

- **Never weaken the guard without tests.** Any change to `guard.py`,
  `guard_rules.py`, `confirm.py` or the tool confirmations needs a test that
  shows the old behaviour was intentional and the new one is still safe.
- **Fail closed.** Errors, timeouts and unclear answers mean *no*. New code
  must not default to allow.
- **Do not add bypass paths.** Do not add a voice or tool path that changes
  `[freiheit]`, edits the guard, disables hooks or reads secret locations
  without a card.
- **Treat mail, web pages, notes and job output as untrusted.** Anything that
  reads them must mark the session as tainted, as `mail_*`, `WebFetch` and
  `WebSearch` already do.
- **Do not commit personal data.** No real names, addresses, company names,
  home paths, mail or message IDs, or tokens, in code, tests, fixtures or docs.
  Use `example.com`, `you` and `~/.config/ultron`. The export script scans for these.
- **Do not leak sensitive output.** Do not add logging of arguments, file
  contents or notebook text.
- **Report vulnerabilities privately.** See [SECURITY.md](SECURITY.md). Do not open a public issue for them.

## Commits and pull requests

- Keep each pull request focused. Describe the user-visible change and the risk.
- Fill in the pull request template, including the test command you ran.
- Update `CHANGELOG.md` under “Unreleased” for user-visible changes.
- Do not change `LICENSE` or copyright lines in a feature pull request.

## Questions

Open an issue on GitHub.
