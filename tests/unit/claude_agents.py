"""Shared loaders for the tests that pin ``.claude/agents`` and ``.claude/hooks``.

Agent definitions are Markdown with YAML frontmatter, and hooks are scripts
Claude Code runs with JSON on stdin; these helpers read both the way Claude
Code does, so each test file states only what it pins.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / ".claude" / "agents"
HOOKS = ROOT / ".claude" / "hooks"
PLAYWRIGHT_PREFIX = "mcp__playwright__"


def load_hook(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def agent(name: str) -> tuple[dict[str, Any], str]:
    """The agent's frontmatter as a mapping, and its prompt body."""
    text = (AGENTS / f"{name}.md").read_text(encoding="utf-8")
    _, frontmatter, body = text.split("---\n", 2)
    meta = yaml.safe_load(frontmatter)
    assert isinstance(meta, dict)
    return meta, body


def tools(meta: dict[str, Any]) -> list[str]:
    raw = meta["tools"]
    if isinstance(raw, str):
        return [tool.strip() for tool in raw.split(",")]
    assert isinstance(raw, list)
    return [str(tool) for tool in raw]


def pre_tool_hooks(meta: dict[str, Any]) -> dict[str, str]:
    """Matcher to command for every PreToolUse hook the agent declares."""
    wired: dict[str, str] = {}
    for group in meta.get("hooks", {}).get("PreToolUse", []):
        (entry,) = group["hooks"]
        wired[group["matcher"]] = entry["command"]
    return wired


def hook_command(name: str) -> str:
    return f'python3 -I "$CLAUDE_PROJECT_DIR/.claude/hooks/{name}.py"'


def named_paths(body: str) -> set[str]:
    """Repository paths, with a directory, that a prompt names in backticks.

    Bare file names are left out: in a prompt they are usually runtime
    outputs such as ``read-1.json``, not files in the repository.
    """
    pattern = r"`((?:\.claude|scripts|src|tests|migrations)/[^`\s\"<>]+)`"
    return set(re.findall(pattern, body))


def run_hook(name: str, payload: object, *, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        [sys.executable, "-I", str(HOOKS / f"{name}.py")],
        input=payload if isinstance(payload, str) else json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={**os.environ, **(env or {})},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def decision(output: str) -> str | None:
    """``"deny"`` when the hook printed a denial, ``None`` when it stayed silent."""
    if not output:
        return None
    verdict = json.loads(output)["hookSpecificOutput"]
    assert verdict["hookEventName"] == "PreToolUse"
    return str(verdict["permissionDecision"])
