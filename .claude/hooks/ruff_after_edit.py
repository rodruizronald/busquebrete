"""PostToolUse hook: apply the pre-commit ruff fixes to the file Claude edited.

The commands are the pre-commit hooks' own entries (``uv run --extra dev ruff``
with ``--force-exclude``), so the version comes from ``uv.lock`` and an edited
file ends up the way the commit gate would leave it;
``tests/unit/test_claude_hooks.py`` asserts the two stay in step.

One deliberate difference: F401 (unused import) and F841 (unused variable)
are left unfixed here. A multi-step edit often adds an import or assignment
one edit before the line that uses it, and autofixing between the two would
delete it. The pre-commit hook still fixes or flags both at commit time.

Never blocks: formatting is a convenience and the commit gate owns
correctness, so any failure (no ``uv``, a syntax error mid-refactor, a
timeout) exits 0 silently.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
RUFF = ("uv", "run", "--extra", "dev", "ruff")
TRANSIENT_UNFIXABLE = "F401,F841"
TIMEOUT_SECONDS = 60


def target_file(payload: object, project_dir: Path) -> Path | None:
    """The edited Python file inside the project, or None to do nothing."""
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    path = Path(file_path)
    if not path.is_absolute():
        path = project_dir / path
    path = path.resolve()
    if path.suffix not in PYTHON_SUFFIXES or not path.is_file():
        return None
    if not path.is_relative_to(project_dir.resolve()):
        return None
    return path


def commands(path: Path) -> list[list[str]]:
    """Same order as the pre-commit hooks: lint fixes, then formatting."""
    return [
        [
            *RUFF,
            "check",
            "--fix",
            "--force-exclude",
            "--unfixable",
            TRANSIENT_UNFIXABLE,
            str(path),
        ],
        [*RUFF, "format", "--force-exclude", str(path)],
    ]


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    project_dir = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd())
    path = target_file(payload, project_dir)
    if path is None:
        return 0
    for command in commands(path):
        try:
            subprocess.run(
                command,
                cwd=project_dir,
                capture_output=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
