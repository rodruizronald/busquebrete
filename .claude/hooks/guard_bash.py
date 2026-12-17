"""PreToolUse guard for Claude Code's Bash tool.

Claude Code pipes the pending tool call to stdin as JSON. A violation prints a
``permissionDecision: "deny"`` whose reason Claude reads and acts on; anything
else prints nothing and exits 0, leaving the normal permission flow in charge.

The guard adds no policy of its own. It enforces, before the command runs,
rules that already exist elsewhere in the repository:

- the commit subject rule from ``.github/workflows/pr-title.yml`` and
  CLAUDE.md: one line, a conventional-commit type, at most 100 characters,
  no body and no trailers (``tests/unit/test_claude_hooks.py`` asserts the
  pattern here is byte-identical to the workflow's);
- CLAUDE.md's "never bypass the pre-commit hooks", which ``--no-verify``,
  ``-n``, ``SKIP=`` and ``core.hooksPath`` each do;
- ``.env`` holds live provider keys, so a command naming it is refused.

This is a guard rail against mistakes, not a sandbox: a command that hides
what it runs (``eval``, ``python -c``, a script file) is not inspected.
Unparseable input fails open, because the shell would reject it anyway.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from collections.abc import Iterator, Sequence

COMMIT_TYPES = "build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test"
SUBJECT_PATTERN = re.compile(rf"^({COMMIT_TYPES})(\([a-z0-9-]+\))?!?: [^ ].*$")
MAX_SUBJECT_CHARS = 100

SEPARATORS = frozenset({"&&", "||", ";", ";;", "|", "|&", "&", "(", ")"})
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SECRET_FILES = frozenset({".env", ".env.local"})

# git's own options before the subcommand that consume the next token.
GIT_GLOBAL_WITH_VALUE = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)
# ``git commit`` short options that take a value (attached or next token),
# and those whose value is optional and only ever attached.
SHORT_WITH_VALUE = frozenset("mFCct")
SHORT_OPTIONAL_ATTACHED = frozenset("Su")
LONG_WITH_VALUE = frozenset(
    {
        "--message",
        "--file",
        "--reuse-message",
        "--reedit-message",
        "--template",
        "--author",
        "--date",
        "--cleanup",
        "--fixup",
        "--squash",
        "--trailer",
        "--pathspec-from-file",
    }
)
# Options that take the message from somewhere other than ``-m``.
REUSED_MESSAGE = frozenset(
    {"-C", "-c", "--reuse-message", "--reedit-message", "--fixup", "--squash"}
)

NO_VERIFY = "`--no-verify` (or `-n`) bypasses pre-commit hooks; never use it."
MESSAGE_FILE = "Pass the subject with `-m`, not a message file."


def tokenize(command: str) -> list[str]:
    """Split like a shell, keeping unquoted newlines as separator tokens.

    A backslash-newline is a line continuation, not a separator, so it is
    removed first, as the shell does outside single quotes.

    Two shlex defaults disagree with bash and are overridden. shlex starts a
    comment at ``#`` anywhere, but bash only at the start of a word, so
    ``x#; git commit --no-verify`` would hide the commit from the check:
    comments are disabled, and a real one simply shows up as extra tokens.
    And shlex splits words at characters bash keeps inside them, such as the
    ``:`` of a URL, so those are added to the word characters.
    """
    lexer = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars=True)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = False
    lexer.commenters = ""
    lexer.wordchars += ":@%+,#!^[]{}"
    return list(lexer)


def segments(tokens: Sequence[str]) -> Iterator[list[str]]:
    """Yield the simple commands between control operators and newlines."""
    current: list[str] = []
    for token in tokens:
        if token in SEPARATORS or (token and not token.strip("\n")):
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


def secret_file_violations(tokens: Sequence[str]) -> list[str]:
    for token in tokens:
        if token.rsplit("/", 1)[-1] in SECRET_FILES:
            return [
                f"`{token}` holds live provider keys and is never read in a "
                "session. Use `.env.example` for the variable names."
            ]
    return []


def subject_violations(message: str) -> list[str]:
    if "$(" in message or "`" in message:
        return [
            "Write the commit subject literally in one `-m`; command "
            "substitution (heredoc, `$(...)`) hides it from this check."
        ]
    if "\n" in message:
        return [
            "The commit message is a single line: subject only, no body and "
            "no trailers."
        ]
    problems = []
    if not SUBJECT_PATTERN.match(message):
        problems.append(
            "The commit subject must look like `feat: add Acme to company test "
            f"sample` (types: {COMMIT_TYPES.replace('|', ', ')})."
        )
    if len(message) > MAX_SUBJECT_CHARS:
        problems.append(
            f"The commit subject is {len(message)} characters; keep it to "
            f"{MAX_SUBJECT_CHARS}."
        )
    return problems


def commit_violations(
    env: Sequence[str], git_config: Sequence[str], args: Sequence[str]
) -> list[str]:
    problems: list[str] = []
    if any(assignment.startswith("SKIP=") for assignment in env):
        problems.append("`SKIP=` skips pre-commit hooks; never bypass them.")
    if any(item.split("=", 1)[0].lower() == "core.hookspath" for item in git_config):
        problems.append("Overriding `core.hooksPath` bypasses pre-commit hooks.")

    messages: list[str] = []
    no_edit = reused = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            break
        if arg.startswith("--"):
            name, has_value, attached = arg.partition("=")
            value: str | None = attached if has_value else None
            if value is None and name in LONG_WITH_VALUE and i < len(args):
                value = args[i]
                i += 1
            if name == "--no-verify":
                problems.append(NO_VERIFY)
            elif name == "--message" and value is not None:
                messages.append(value)
            elif name == "--file":
                problems.append(MESSAGE_FILE)
            elif name == "--trailer":
                problems.append("Commits carry no trailers; drop `--trailer`.")
            elif name == "--no-edit":
                no_edit = True
            elif name in REUSED_MESSAGE:
                reused = True
        elif arg.startswith("-") and len(arg) > 1:
            cluster = arg[1:]
            for position, flag in enumerate(cluster):
                rest = cluster[position + 1 :]
                if flag == "n":
                    problems.append(NO_VERIFY)
                elif flag in SHORT_WITH_VALUE:
                    if rest:
                        value = rest
                    elif i < len(args):
                        value = args[i]
                        i += 1
                    else:
                        value = None
                    if flag == "m" and value is not None:
                        messages.append(value)
                    elif flag == "F":
                        problems.append(MESSAGE_FILE)
                    elif f"-{flag}" in REUSED_MESSAGE:
                        reused = True
                    break
                elif flag in SHORT_OPTIONAL_ATTACHED:
                    break

    if len(messages) > 1:
        problems.append("Use one `-m`: the subject line only, no body.")
    elif messages:
        problems.extend(subject_violations(messages[0]))
    elif not (no_edit or reused or problems):
        problems.append(
            "Pass the subject with `-m`; Claude Code cannot drive an "
            "interactive editor."
        )
    return problems


def segment_violations(segment: Sequence[str]) -> list[str]:
    i = 0
    env: list[str] = []
    while i < len(segment) and (segment[i] == "env" or ASSIGNMENT.match(segment[i])):
        if segment[i] != "env":
            env.append(segment[i])
        i += 1
    if i >= len(segment) or segment[i].rsplit("/", 1)[-1] != "git":
        return []
    i += 1
    git_config: list[str] = []
    while i < len(segment) and segment[i].startswith("-"):
        option = segment[i]
        i += 1
        if option in GIT_GLOBAL_WITH_VALUE and i < len(segment):
            if option == "-c":
                git_config.append(segment[i])
            i += 1
    if i < len(segment) and segment[i] == "commit":
        return commit_violations(env, git_config, segment[i + 1 :])
    return []


def violations(command: str) -> list[str]:
    try:
        tokens = tokenize(command)
    except ValueError:
        return []
    problems = secret_file_violations(tokens)
    for segment in segments(tokens):
        problems.extend(segment_violations(segment))
    return list(dict.fromkeys(problems))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        return 0
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0
    problems = violations(command)
    if problems:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": " ".join(problems),
                }
            },
            sys.stdout,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
