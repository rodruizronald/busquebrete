"""Pin the ``invariant-reviewer`` subagent and its read-only Bash allowlist.

The reviewer must not be able to change what it reviews: no edit tools, and a
Bash allowlist of read-only git. Each invariant it checks cites the doc that
owns the contract, and every cited doc must exist so the reviewer can read it.
"""

from __future__ import annotations

import re

import pytest

from tests.unit.claude_agents import (
    ROOT,
    agent,
    decision,
    hook_command,
    load_hook,
    named_paths,
    pre_tool_hooks,
    run_hook,
    tools,
)

hook = load_hook("reviewer_bash")


def test_reviewer_is_read_only() -> None:
    meta, _ = agent("invariant-reviewer")
    assert set(tools(meta)) == {"Read", "Grep", "Glob", "Bash"}
    assert pre_tool_hooks(meta) == {"Bash": hook_command("reviewer_bash")}


def test_every_invariant_cites_an_existing_owner_doc() -> None:
    _, body = agent("invariant-reviewer")
    section = body.split("## The invariants", 1)[1].split("## What not to report")[0]
    entries = re.split(r"\n(?=\d+\. )", section.strip())[1:]
    assert len(entries) >= 10
    for entry in entries:
        owners = re.findall(r"\(`[^)]+`\)", entry.replace("\n", " "))
        assert owners, f"invariant without an owning doc: {entry[:60]}"
    for path in named_paths(body):
        assert (ROOT / path).exists(), path


def test_every_command_the_prompt_gives_passes_the_allowlist() -> None:
    _, body = agent("invariant-reviewer")
    (block,) = re.findall(r"```bash\n(.*?)```", body, flags=re.DOTALL)
    for command in block.strip().splitlines():
        assert hook.allowed(command), command


def test_create_pr_runs_the_reviewer() -> None:
    skill = (ROOT / ".claude" / "skills" / "create-pr" / "SKILL.md").read_text()
    assert "subagent_type: invariant-reviewer" in skill
    assert "## Invariant review" in skill


ALLOWED = [
    "git diff origin/main...HEAD",
    "git diff HEAD",
    "git --no-pager diff --stat origin/main...HEAD",
    "git status --porcelain",
    "git log --oneline -20",
    "git show HEAD:src/job_discovery/settings.py",
    "git merge-base origin/main HEAD",
    "git blame -L 10,20 src/job_pipeline/llm.py",
    "git ls-files migrations/versions",
    "git grep -n datetime.now -- src",
    "git branch --show-current",
    "git diff origin/main...HEAD -- src | grep -n session | head -40",
]

DENIED = {
    "write a file": "git diff --output=diff.txt origin/main",
    "external diff": "git diff --ext-diff",
    "pager program": "git grep -O vim datetime",
    "config override": "git -c core.pager=sh diff",
    "other repo": "git -C /tmp diff",
    "commit": "git commit -m 'fix: x'",
    "checkout": "git checkout main",
    "fetch": "git fetch origin",
    "delete branch": "git branch -D feature",
    "redirect": "git diff > d.txt",
    "substitution": "git diff $(git merge-base origin/main HEAD)",
    "chained shell": "git status && rm -rf src",
    "python": "uv run python -c 'print(1)'",
    "glued hash": "git status #; rm -rf src",
    "empty": "",
    "sort writes a file": "git status | sort -o status.txt",
    "uniq writes a file": "git log --oneline | uniq - log.txt",
}


@pytest.mark.parametrize("command", ALLOWED)
def test_allowlist_permits_read_only_git(command: str) -> None:
    assert hook.allowed(command)


@pytest.mark.parametrize("command", DENIED.values(), ids=DENIED.keys())
def test_allowlist_denies_everything_else(command: str) -> None:
    assert not hook.allowed(command)


def test_hook_denies_through_the_json_protocol() -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": "git push"}}
    assert decision(run_hook("reviewer_bash", payload)) == "deny"


def test_hook_fails_closed_on_an_unreadable_payload() -> None:
    assert decision(run_hook("reviewer_bash", "not json")) == "deny"
