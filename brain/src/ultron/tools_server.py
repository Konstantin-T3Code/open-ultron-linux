"""Ultrons Werkzeug-Server (MCP, stdio). Wird von `claude -p` als Gehirn benutzt.

Start: uv run --directory <brain> python -m ultron.tools_server
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

try:  # mcp 2.x: FastMCP heißt jetzt MCPServer
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from ultron.agents import agent_auftrag, agent_status
from ultron.notebook import notiz_merken
from ultron.tools_bitwarden import (
    bitwarden_copy_password,
    bitwarden_search,
    bitwarden_status,
    bitwarden_totp,
)
from ultron.tools_kanban import (
    kanban_add,
    kanban_done,
    kanban_list,
    kanban_move,
    kanban_next,
    kanban_open,
    kanban_remove,
)
from ultron.tools_mail import mail_check, mail_draft, mail_read, mail_search
from ultron.tools_orb import orb_move, orb_visibility, orb_wander
from ultron.tools_reminders import reminder_clear, reminder_list, reminder_set
from ultron.tools_time import now, time_report
from ultron.tools_tokens import token_report
from ultron.tools_vault import vault_append, vault_overview, vault_read, vault_search

SERVER_NAME = "ultron"

mcp = _Server(SERVER_NAME)


def _safe(fn: Callable[..., str]) -> Callable[..., str]:
    """Ein unerwarteter Fehler wird zur kurzen Meldung, nie zum Absturz der Sitzung."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - Tools dürfen den Server nicht beenden
            return f"Fehler in {fn.__name__}: {type(exc).__name__}."

    return wrapper


TOOLS: list[Callable[..., str]] = [
    agent_auftrag,
    agent_status,
    notiz_merken,
    mail_check,
    mail_read,
    mail_search,
    mail_draft,
    bitwarden_status,
    bitwarden_search,
    bitwarden_totp,
    bitwarden_copy_password,
    vault_search,
    vault_read,
    vault_overview,
    vault_append,
    kanban_list,
    kanban_add,
    kanban_move,
    kanban_done,
    kanban_remove,
    kanban_next,
    kanban_open,
    reminder_set,
    reminder_list,
    reminder_clear,
    time_report,
    now,
    token_report,
    orb_move,
    orb_wander,
    orb_visibility,
]

for _tool in TOOLS:
    mcp.tool()(_safe(_tool))


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
