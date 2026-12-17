"""Pin what the two browsing subagents share, and that the main session has none.

``board-investigator`` and ``posting-observer`` are the only places Playwright
MCP runs. Each defines the server inline, lists its browser tools explicitly,
and routes every browser call through ``browser_guard.py``; the main session
has no browser server at all.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.unit.claude_agents import (
    PLAYWRIGHT_PREFIX,
    ROOT,
    agent,
    hook_command,
    load_hook,
    named_paths,
    pre_tool_hooks,
    tools,
)

BROWSING = ["board-investigator", "posting-observer"]
guard = load_hook("browser_guard")


@pytest.mark.parametrize("name", BROWSING)
def test_browser_tools_are_explicit_and_guarded(name: str) -> None:
    meta, _ = agent(name)
    browser = [t for t in tools(meta) if t.startswith(PLAYWRIGHT_PREFIX)]
    assert browser, "a browsing agent needs browser tools"
    assert not any("*" in t for t in tools(meta)), "no wildcard tool grants"
    assert {t.removeprefix(PLAYWRIGHT_PREFIX) for t in browser} <= guard.ALLOWED_TOOLS
    assert pre_tool_hooks(meta)["mcp__playwright__.*"] == hook_command("browser_guard")


@pytest.mark.parametrize("name", BROWSING)
def test_agents_never_get_the_dangerous_tools(name: str) -> None:
    meta, _ = agent(name)
    listed = {t.removeprefix(PLAYWRIGHT_PREFIX) for t in tools(meta)}
    assert not listed & {
        "browser_run_code_unsafe",
        "browser_file_upload",
        "browser_drop",
        "Edit",
        "Write",
        "NotebookEdit",
    }


def test_both_agents_run_the_same_pinned_isolated_server() -> None:
    servers = []
    for name in BROWSING:
        meta, _ = agent(name)
        (entry,) = meta["mcpServers"]
        servers.append(entry["playwright"])
    first, second = servers
    assert first == second, "bump the Playwright MCP pin in both agents together"
    package = next(a for a in first["args"] if a.startswith("@playwright/mcp"))
    assert re.fullmatch(r"@playwright/mcp@\d+\.\d+\.\d+", package), package
    assert "--isolated" in first["args"]
    assert not any(a.startswith("--caps") for a in first["args"])


def test_the_main_session_has_no_browser_server() -> None:
    mcp = ROOT / ".mcp.json"
    if mcp.exists():
        assert "playwright" not in json.loads(mcp.read_text()).get("mcpServers", {})
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    assert "playwright" not in settings.get("enabledMcpjsonServers", [])


@pytest.mark.parametrize("name", BROWSING)
def test_every_path_the_prompt_names_exists(name: str) -> None:
    _, body = agent(name)
    for path in named_paths(body):
        assert (ROOT / path).exists(), path


def test_posting_observer_cannot_run_shell_commands_or_write() -> None:
    meta, _ = agent("posting-observer")
    listed = set(tools(meta))
    assert "Bash" not in listed
    assert listed - {t for t in listed if t.startswith(PLAYWRIGHT_PREFIX)} == {"Read"}


def test_posting_observer_saves_reads_instead_of_retyping_them() -> None:
    """The reference must come from the page, not from a model's copy."""
    _, body = agent("posting-observer")
    for required in ('format: "json"', "read-1.json", "read-2.json", "extract.js"):
        assert required in body, required
    skill = (ROOT / ".claude" / "skills" / "integrate-posting" / "SKILL.md").read_text()
    assert "posting-observer" in skill
    assert 'json.dumps(read["content"], sort_keys=True, ensure_ascii=False)' in skill
