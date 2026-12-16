"""Pin the Claude Code hooks in ``.claude/hooks/`` and their wiring.

The hooks enforce rules owned elsewhere — the PR-title workflow, the
pre-commit ruff entries, CLAUDE.md's "never bypass the hooks" — so the
parity tests here fail when either side changes alone.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / ".claude" / "hooks"
SETTINGS = ROOT / ".claude" / "settings.json"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("guard_bash")
ruff_hook = _load("ruff_after_edit")


def _run_hook(name: str, payload: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(HOOKS / f"{name}.py")],
        input=payload if isinstance(payload, str) else json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


# ---------------------------------------------------------------- guard_bash

ALLOWED = [
    'git commit -m "docs: split CLAUDE.md into path-scoped .claude/rules files"',
    "git add CLAUDE.md && git commit -m 'fix: keep posting titles'",
    'git -C /tmp/repo commit -m "chore: bump uv"',
    'git commit -am "refactor(batch): name the ceilings"',
    'git commit -m "feat(cli)!: drop the bare scan invocation"',
    "git commit --amend --no-edit",
    "git commit --fixup HEAD",
    'git commit -m "docs: explain why .env stays unread"',
    "git status && git log --oneline -5",
    "uv run --group test pytest tests/unit/ -q",
    "cat .env.example",
    "ls -la",
    "git push -u origin chore/claude-harness-settings",
    'git commit \\\n  -m "fix: keep titles across a line continuation"',
]

DENIED = {
    "no-verify": 'git commit --no-verify -m "fix: x"',
    "short -n cluster": "git commit -nm 'fix: x'",
    "trailing -n": 'git commit -m "fix: x" -n',
    "SKIP env": 'SKIP=mypy git commit -m "fix: x"',
    "env SKIP": 'env SKIP=snapshot-regression git commit -m "fix: x"',
    "hooksPath": 'git -c core.hooksPath=/dev/null commit -m "fix: x"',
    "no type": 'git commit -m "Fix stuff"',
    "space after colon": 'git commit -m "fix:  two spaces"',
    "body via second -m": 'git commit -m "fix: x" -m "because reasons"',
    "body via newline": 'git commit -m "fix: x\n\nmore detail"',
    "trailer via newline": 'git commit -m "fix: x\n\nCo-Authored-By: A <a@b.c>"',
    "trailer flag": 'git commit --trailer "Co-authored-by: A" -m "fix: x"',
    "heredoc": "git commit -m \"$(cat <<'EOF'\nfix: x\nEOF\n)\"",
    "message file": "git commit -F msg.txt",
    "editor": "git commit",
    "too long": 'git commit -m "fix: ' + "x" * 100 + '"',
    "second line of script": 'git add x\ngit commit --no-verify -m "fix: x"',
    "after operator": 'uv run ruff check . ; git commit -n -m "fix: x"',
    "continued no-verify": 'git commit \\\n  --no-verify -m "fix: x"',
    "hidden after glued hash": 'echo x#; git commit --no-verify -m "fix: x"',
    "cat env": "cat .env",
    "grep env": "grep OPENAI .env",
    "source env": "source ./.env",
    "redirect env": "uv run python scripts/x.py < .env",
    "env local": "head -1 .env.local",
}


@pytest.mark.parametrize("command", ALLOWED)
def test_guard_allows(command: str) -> None:
    assert guard.violations(command) == []


@pytest.mark.parametrize("command", DENIED.values(), ids=DENIED.keys())
def test_guard_denies(command: str) -> None:
    assert guard.violations(command)


def test_guard_reports_each_problem_once() -> None:
    problems = guard.violations('git commit -n -n -m "Fix stuff"')
    assert len(problems) == len(set(problems)) == 2


def test_subject_pattern_matches_pr_title_workflow() -> None:
    """One commit convention: the hook's regex is the workflow's, verbatim."""
    workflow = (ROOT / ".github" / "workflows" / "pr-title.yml").read_text()
    types = re.search(r'types="([^"]+)"', workflow)
    pattern = re.search(r'pattern="([^"]+)"', workflow)
    assert types is not None and pattern is not None
    assert types.group(1) == guard.COMMIT_TYPES
    expanded = pattern.group(1).replace("${types}", types.group(1))
    assert guard.SUBJECT_PATTERN.pattern == expanded


def test_guard_hook_denies_through_the_json_protocol() -> None:
    result = _run_hook(
        "guard_bash",
        {"tool_name": "Bash", "tool_input": {"command": "git commit -n -m 'x'"}},
    )
    assert result.returncode == 0
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny"
    assert "--no-verify" in output["permissionDecisionReason"]


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Bash", "tool_input": {"command": "git status"}},
        {"tool_name": "Read", "tool_input": {"file_path": ".env"}},
        {"tool_name": "Bash", "tool_input": {"command": "echo 'unbalanced"}},
        "not json",
    ],
    ids=["allowed", "other tool", "unparseable command", "bad stdin"],
)
def test_guard_hook_stays_silent(payload: object) -> None:
    result = _run_hook("guard_bash", payload)
    assert result.returncode == 0
    assert result.stdout == ""


# ----------------------------------------------------------- ruff_after_edit


def test_ruff_hook_targets_edited_python_files(tmp_path: Path) -> None:
    module = tmp_path / "pkg" / "mod.py"
    module.parent.mkdir()
    module.write_text("x = 1\n")
    absolute = {"tool_input": {"file_path": str(module)}}
    relative = {"tool_input": {"file_path": "pkg/mod.py"}}
    assert ruff_hook.target_file(absolute, tmp_path) == module.resolve()
    assert ruff_hook.target_file(relative, tmp_path) == module.resolve()


def test_ruff_hook_ignores_everything_else(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("# notes\n")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.py"
    outside.write_text("x = 1\n")
    payloads: list[object] = [
        {"tool_input": {"file_path": str(tmp_path / "notes.md")}},
        {"tool_input": {"file_path": str(tmp_path / "missing.py")}},
        {"tool_input": {"file_path": str(outside)}},
        {"tool_input": {}},
        {},
        [],
    ]
    try:
        for payload in payloads:
            assert ruff_hook.target_file(payload, tmp_path) is None
    finally:
        outside.unlink()


def test_ruff_hook_runs_the_pre_commit_entries() -> None:
    """Same tool invocation as the commit gate, plus only the transient opt-out."""
    config = (ROOT / ".pre-commit-config.yaml").read_text()
    entries = re.findall(r"entry: (uv run --extra dev ruff [^\n]+)", config)
    assert sorted(entries) == [
        "uv run --extra dev ruff check --fix --force-exclude",
        "uv run --extra dev ruff format --force-exclude",
    ]
    lint, fmt = (" ".join(c[:-1]) for c in ruff_hook.commands(Path("m.py")))
    gate = "uv run --extra dev ruff check --fix --force-exclude"
    assert lint == f"{gate} --unfixable F401,F841"
    assert fmt == "uv run --extra dev ruff format --force-exclude"


def test_ruff_hook_is_silent_without_a_target() -> None:
    result = _run_hook("ruff_after_edit", {"tool_input": {"file_path": "README.md"}})
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""


# ------------------------------------------------------------------ settings


def test_settings_wire_each_hook_to_its_event() -> None:
    settings = json.loads(SETTINGS.read_text())
    wired = {
        (event, group["matcher"], hook["command"])
        for event, groups in settings["hooks"].items()
        for group in groups
        for hook in group["hooks"]
    }
    project = '"$CLAUDE_PROJECT_DIR/.claude/hooks/'
    assert wired == {
        ("PreToolUse", "Bash", f'python3 -I {project}guard_bash.py"'),
        ("PostToolUse", "Edit|Write", f'python3 -I {project}ruff_after_edit.py"'),
    }


def test_settings_keep_env_files_and_hook_bypass_denied() -> None:
    deny = json.loads(SETTINGS.read_text())["permissions"]["deny"]
    required = {
        "Read(/.env)",
        "Read(/.env.local)",
        "Bash(git commit *--no-verify*)",
    }
    assert required <= set(deny)
