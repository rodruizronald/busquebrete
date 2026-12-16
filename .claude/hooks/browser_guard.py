"""PreToolUse guard for the browsing subagents' Playwright MCP tools.

``board-investigator`` and ``posting-observer`` read untrusted pages through a
Playwright MCP server that also offers tools no page should be able to steer
an agent into. ``browser_run_code_unsafe`` runs arbitrary JavaScript in the
server process; its own description calls it RCE-equivalent, and nothing
gates it. ``browser_file_upload`` and ``browser_drop`` read local files into a
page, and the server's file access covers the whole workspace, which is this
repository, ``.env`` included. About a dozen tools save a file under any name
inside the workspace, hook scripts and settings included.

Each agent's ``tools:`` list is the first line of defence. This hook is the
second, so a later edit to a list cannot reopen the hole:

- only the tools in ``ALLOWED_TOOLS`` run;
- every ``filename`` must resolve inside ``.playwright-mcp/``, the server's
  gitignored scratch directory;
- any ``url`` must be http(s).

Fails closed: a payload it cannot read is denied.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

PREFIX = "mcp__playwright__"
ALLOWED_TOOLS = frozenset(
    {
        "browser_navigate",
        "browser_navigate_back",
        "browser_snapshot",
        "browser_evaluate",
        "browser_click",
        "browser_hover",
        "browser_type",
        "browser_press_key",
        "browser_select_option",
        "browser_wait_for",
        "browser_resize",
        "browser_tabs",
        "browser_close",
        "browser_handle_dialog",
        "browser_network_requests",
        "browser_network_request",
        "browser_console_messages",
        "browser_take_screenshot",
        "browser_find",
    }
)
SCRATCH = ".playwright-mcp"


def _inside_scratch(value: str, project: Path) -> bool:
    path = Path(value)
    if not path.is_absolute():
        path = project / path
    resolved = Path(os.path.normpath(path))
    scratch = Path(os.path.normpath(project / SCRATCH))
    return scratch in resolved.parents


def problems(tool_name: str, tool_input: object, project: Path) -> list[str]:
    """Every reason to deny this call; empty means allow."""
    name = tool_name.removeprefix(PREFIX)
    if name not in ALLOWED_TOOLS:
        return [
            f"`{name}` is not available to browsing subagents: it can run code "
            "on this machine, read local files, or is not needed to read a page."
        ]
    if not isinstance(tool_input, dict):
        return ["the tool input could not be read"]
    found = []
    filename = tool_input.get("filename")
    if filename is not None and not (
        isinstance(filename, str) and _inside_scratch(filename, project)
    ):
        found.append(f"save files only under `{SCRATCH}/`, not `{filename}`.")
    url = tool_input.get("url")
    if url is not None and not (
        isinstance(url, str) and urlsplit(url).scheme in ("http", "https")
    ):
        found.append(f"navigate only to http(s) URLs, not `{url}`.")
    if "paths" in tool_input:
        found.append("local file paths are never passed to the browser.")
    return found


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = None
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd())
    if isinstance(payload, dict):
        tool_name = payload.get("tool_name")
        if isinstance(tool_name, str) and not tool_name.startswith(PREFIX):
            return 0
        found = (
            problems(tool_name, payload.get("tool_input"), project)
            if isinstance(tool_name, str)
            else ["the tool name could not be read"]
        )
    else:
        found = ["the hook payload could not be read"]
    if found:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "browser guard: " + " ".join(found),
                }
            },
            sys.stdout,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
