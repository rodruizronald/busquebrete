"""PreToolUse allowlist for the ``board-investigator`` subagent's Bash tool.

The investigator reads untrusted career pages, and page text can try to steer
an agent ("run this command"). Its Bash is therefore limited to the read-only
diagnostics it needs; anything else is denied before it runs:

- ``uv run [--quiet] python scripts/probe_board.py ...``
- ``uv run [--quiet] python
  .claude/skills/integrate-company/scripts/extractor_ground_truth.py ...``
- ``curl`` GETs of exactly one http(s) URL, with flags from a read-only set
- ``head``, ``tail``, ``wc``, ``grep``, ``jq`` filters (not ``sort`` or ``uniq``,
  which write files: ``sort -o FILE``, ``uniq IN OUT``)

No redirection (except ``2>&1``, which merges stderr into stdout and writes
no file), background jobs, command substitution, variables, or
environment prefixes. This is ``guard_bash.py`` in reverse: that hook denies a
few things in every session; this one allows a few things for one agent. It
reuses that hook's tokenizer, so both parse commands the same way.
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

SCRIPTS = frozenset(
    {
        "scripts/probe_board.py",
        ".claude/skills/integrate-company/scripts/extractor_ground_truth.py",
    }
)
CURL_FLAGS = frozenset({"-s", "-S", "-L", "-sL", "-Ls", "-sS", "-sSL", "-I", "-i"})
CURL_FLAGS_WITH_VALUE = frozenset({"--max-time", "-m"})
FILTERS = frozenset({"head", "tail", "wc", "grep", "jq"})
FORBIDDEN_TOKENS = frozenset({"<", ">", ">>", "<<", "<<<", "&", ">&", "&>", "|&"})
EXPANSION = re.compile(r"`|\$\(|\$\{|\$[A-Za-z_]")
# The diagnostics print progress on stderr; merging it into a pipe is safe.
STDERR_TO_STDOUT = re.compile(r"(?<=\s)2>&1(?=\s|$)")

DENIAL = (
    "board-investigator may only run scripts/probe_board.py, the "
    "integrate-company extractor_ground_truth.py script, curl GETs of one "
    "URL, and head/tail/wc/grep/jq filters, with no redirection or "
    "shell expansion. Recommend any other command to the parent instead."
)


def _uv_script(segment: Sequence[str]) -> bool:
    rest = list(segment)
    if rest[:2] != ["uv", "run"]:
        return False
    rest = rest[2:]
    if rest[:1] == ["--quiet"]:
        rest = rest[1:]
    return len(rest) >= 2 and rest[0] == "python" and rest[1] in SCRIPTS


def _curl_get(segment: Sequence[str]) -> bool:
    if not segment or segment[0] != "curl":
        return False
    urls = 0
    args = iter(segment[1:])
    for arg in args:
        if arg in CURL_FLAGS:
            continue
        if arg in CURL_FLAGS_WITH_VALUE:
            if not next(args, "").isdigit():
                return False
            continue
        if re.match(r"^https?://", arg):
            urls += 1
            continue
        return False
    return urls == 1


def allowed(command: str) -> bool:
    if EXPANSION.search(command):
        return False
    command = STDERR_TO_STDOUT.sub("", command)
    try:
        tokens: list[str] = _guard.tokenize(command)
    except ValueError:
        return False
    if any(token in FORBIDDEN_TOKENS for token in tokens):
        return False
    segments: list[list[str]] = list(_guard.segments(tokens))
    if not segments:
        return False
    return all(_uv_script(s) or _curl_get(s) or (s[0] in FILTERS) for s in segments)


def main() -> int:
    """Fail closed: an unreadable payload is denied, unlike ``guard_bash.py``.

    That hook runs in every session, where failing open avoids blocking all
    work on a protocol change; this one guards an agent reading untrusted
    pages, where an unknown command must not run.
    """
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
