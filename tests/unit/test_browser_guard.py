"""Pin ``.claude/hooks/browser_guard.py``, the browsing agents' second line.

The Playwright MCP server offers an RCE-equivalent tool, local-file upload,
and file saves anywhere in the workspace. Each attack below is one a page
could try to steer an agent into; the guard must deny all of them even if an
agent's ``tools:`` list were widened.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.claude_agents import decision, load_hook, run_hook

guard = load_hook("browser_guard")
PROJECT = Path("/repo")


def _problems(tool: str, **tool_input: object) -> list[str]:
    result: list[str] = guard.problems(f"mcp__playwright__{tool}", tool_input, PROJECT)
    return result


ALLOWED = {
    "navigate https": ("browser_navigate", {"url": "https://careers.example.com/jobs"}),
    "navigate http": ("browser_navigate", {"url": "http://example.com"}),
    "snapshot": ("browser_snapshot", {}),
    "evaluate inline": ("browser_evaluate", {"function": "() => document.title"}),
    "evaluate to scratch (relative)": (
        "browser_evaluate",
        {"function": "() => 1", "filename": ".playwright-mcp/obs/read-1.json"},
    ),
    "evaluate to scratch (absolute)": (
        "browser_evaluate",
        {"function": "() => 1", "filename": "/repo/.playwright-mcp/obs/read-1.json"},
    ),
    "screenshot to scratch": (
        "browser_take_screenshot",
        {"filename": ".playwright-mcp/wall.png"},
    ),
    "click": ("browser_click", {"element": "Next", "ref": "e12"}),
    "network requests": ("browser_network_requests", {}),
}

DENIED = {
    "RCE tool": ("browser_run_code_unsafe", {"code": "async () => 1"}),
    "upload .env": ("browser_file_upload", {"paths": ["/repo/.env"]}),
    "drop file": ("browser_drop", {"paths": ["/repo/.env"], "target": "e1"}),
    "fill form": ("browser_fill_form", {"fields": []}),
    "save storage": ("browser_storage_state", {"filename": "/repo/x.json"}),
    "unknown tool": ("browser_something_new", {}),
    "overwrite settings": (
        "browser_evaluate",
        {"function": "() => '{}'", "filename": "/repo/.claude/settings.json"},
    ),
    "overwrite a hook": (
        "browser_evaluate",
        {"function": "() => ''", "filename": ".claude/hooks/guard_bash.py"},
    ),
    "escape scratch with ..": (
        "browser_snapshot",
        {"filename": ".playwright-mcp/../.claude/settings.json"},
    ),
    "scratch directory itself": ("browser_snapshot", {"filename": ".playwright-mcp"}),
    "outside the repo": ("browser_take_screenshot", {"filename": "/tmp/x.png"}),
    "file url": ("browser_navigate", {"url": "file:///repo/.env"}),
    "javascript url": ("browser_navigate", {"url": "javascript:alert(1)"}),
    "data url": ("browser_navigate", {"url": "data:text/html,<p>x</p>"}),
    "non-string filename": ("browser_snapshot", {"filename": 7}),
}


@pytest.mark.parametrize(("tool", "tool_input"), ALLOWED.values(), ids=ALLOWED.keys())
def test_guard_allows_reading_a_page(tool: str, tool_input: dict[str, object]) -> None:
    assert _problems(tool, **tool_input) == []


@pytest.mark.parametrize(("tool", "tool_input"), DENIED.values(), ids=DENIED.keys())
def test_guard_denies_the_attacks(tool: str, tool_input: dict[str, object]) -> None:
    assert _problems(tool, **tool_input)


def test_guard_denies_through_the_json_protocol() -> None:
    payload = {
        "tool_name": "mcp__playwright__browser_run_code_unsafe",
        "tool_input": {"code": "async () => require('fs')"},
    }
    assert decision(run_hook("browser_guard", payload)) == "deny"


def test_guard_resolves_scratch_against_the_project_dir(tmp_path: Path) -> None:
    filename = f"{tmp_path}/.playwright-mcp/a.json"
    inside = {
        "tool_name": "mcp__playwright__browser_evaluate",
        "tool_input": {"function": "() => 1", "filename": filename},
    }
    env = {"CLAUDE_PROJECT_DIR": str(tmp_path)}
    assert decision(run_hook("browser_guard", inside, env=env)) is None


def test_guard_ignores_other_tools() -> None:
    payload = {"tool_name": "Read", "tool_input": {"file_path": "/repo/.env"}}
    assert decision(run_hook("browser_guard", payload)) is None


@pytest.mark.parametrize(
    "payload",
    ["not json", [], {"tool_input": {}}, {"tool_name": 3}],
    ids=["bad json", "list", "no tool name", "non-string name"],
)
def test_guard_fails_closed(payload: object) -> None:
    assert decision(run_hook("browser_guard", payload)) == "deny"
