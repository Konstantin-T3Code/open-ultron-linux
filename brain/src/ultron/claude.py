"""One Claude Code launch policy for voice, workers and tool-less reviews."""

import json
import os
import subprocess
import sys

TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch")
BASE = [
    "claude",
    "-p",
    "--strict-mcp-config",
    "--setting-sources",
    "",
    "--disable-slash-commands",
    "--no-chrome",
    "--permission-mode",
    "dontAsk",
    "--permission-prompts",
    "none",
]


def environment(session):
    env = os.environ.copy()
    # These options silently disable settings hooks. Nested CLI calls also
    # must not inherit the parent's session or a Bitwarden session key.
    for name in (
        "CLAUDE_CODE_SIMPLE",
        "CLAUDE_CODE_SAFE_MODE",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "BW_SESSION",
        "BASH_ENV",
        "ENV",
    ):
        env.pop(name, None)
    env.update(
        ULTRON_SESSION=session,
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CLAUDE_CODE_DISABLE_CLAUDE_MDS="1",
    )
    return env


def guarded(model, session):
    # Exec form is independent of the project shell. -I prevents a project's
    # ultron.py / PYTHONPATH from replacing the guard. Match MCP too for taint.
    hook = {
        "type": "command",
        "command": sys.executable,
        "args": ["-I", "-m", "ultron.guard"],
        "onFailure": "block",
        "timeout": 100,
    }
    settings = {"hooks": {"PreToolUse": [{"hooks": [hook]}]}}
    return [
        *BASE,
        "--model",
        model,
        "--session-id",
        session,
        "--tools",
        ",".join(TOOLS),
        "--settings",
        json.dumps(settings),
    ]


def no_tools(model, prompt, data, timeout):
    result = subprocess.run(
        [
            *BASE,
            "--model",
            model,
            "--tools",
            "",
            "--no-session-persistence",
            "--system-prompt",
            prompt,
        ],
        input=data,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=True,
        cwd="/",
        env=environment(""),
    )
    return result.stdout.strip()
