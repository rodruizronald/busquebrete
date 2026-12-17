"""PreToolUse allowlist for the ``invariant-reviewer`` subagent's Bash tool.

The reviewer only reads: it needs the branch's diff, history, and status.
Anything else is denied before it runs:

- read-only git subcommands (``diff``, ``log``, ``show``, ``status``,
  ``merge-base``, ``rev-parse``, ``blame``, ``ls-files``, ``grep``, and
  ``branch`` with listing flags only);
- ``head``, ``tail``, ``wc``, ``grep`` filters (not ``sort`` or ``uniq``, which
  write files: ``sort -o FILE``, ``uniq IN OUT``).

Git options that write or run programs are refused even on those
subcommands: ``--output`` writes a file, ``--ext-diff`` runs an external diff
driver, ``-O``/``--open-files-in-pager`` runs a pager, and any option before the
subcommand other than ``--no-pager`` (``-c core.pager=...``, ``-C dir``) can
change what git executes. No redirection, background jobs, substitution, or
variables. Fails closed, and shares ``guard_bash.py``'s tokenizer.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "guard_bash", Path(__file__).with_name("guard_bash.py")
)
assert _spec is not None and _spec.loader is not None
_guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_guard)

GIT_READ = frozenset(
    {
        "diff",
        "log",
        "show",
        "status",
        "merge-base",
        "rev-parse",
        "blame",
        "ls-files",
        "grep",
    }
)
BRANCH_LISTING = frozenset({"--show-current", "--list", "-a", "-r", "-v", "-vv"})
FORBIDDEN_GIT_OPTIONS = ("--output", "--ext-diff", "-O", "--open-files-in-pager")
FILTERS = frozenset({"head", "tail", "wc", "grep"})
FORBIDDEN_TOKENS = frozenset({"<", ">", ">>", "<<", "<<<", "&", ">&", "&>", "|&"})
EXPANSION = re.compile(r"`|\$\(|\$\{|\$[A-Za-z_]")

DENIAL = (
    "invariant-reviewer may only run read-only git (diff, log, show, status, "
    "merge-base, rev-parse, blame, ls-files, grep, branch --show-current) and "
    "head/tail/wc/grep filters, with no redirection or shell "
    "expansion. Read files with the Read tool."
)


def _git_read(segment: Sequence[str]) -> bool:
    if not segment or segment[0] != "git":
        return False
    rest = list(segment[1:])
    while rest and rest[0] == "--no-pager":
        rest = rest[1:]
    if not rest:
        return False
    subcommand, args = rest[0], rest[1:]
    if any(arg.startswith(FORBIDDEN_GIT_OPTIONS) for arg in args):
        return False
    if subcommand == "branch":
        return all(arg in BRANCH_LISTING for arg in args)
    return subcommand in GIT_READ


def allowed(command: str) -> bool:
    if EXPANSION.search(command):
        return False
    try:
        tokens: list[str] = _guard.tokenize(command)
    except ValueError:
        return False
    if any(token in FORBIDDEN_TOKENS for token in tokens):
        return False
    segments: list[list[str]] = list(_guard.segments(tokens))
    if not segments:
        return False
    return all(_git_read(s) or s[0] in FILTERS for s in segments)


def main() -> int:
    """Fail closed: an unreadable payload is denied."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {"tool_name": "Bash", "tool_input": {}}
    if isinstance(payload, dict) and payload.get("tool_name") not in (None, "Bash"):
        return 0
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(command, str) and allowed(command):
        return 0
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": DENIAL,
            }
        },
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
