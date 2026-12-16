"""Pin the create-pr skill's context script to the repository it reads.

``pr_context.py`` decides whether a pull request must run the test suite and
which docs to review, from pre-commit's test trigger and the ``paths:`` of
``.claude/rules/``. These tests read the real files, so a format change on
either side fails here instead of silently skipping tests or docs.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".claude" / "skills" / "create-pr"
SCRIPT = SKILL_DIR / "scripts" / "pr_context.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("pr_context", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["pr_context"] = module
    spec.loader.exec_module(module)
    return module


pr = _load()


@pytest.mark.parametrize(
    ("glob", "path", "expected"),
    [
        ("src/job_pipeline/*.py", "src/job_pipeline/identity.py", True),
        ("src/job_pipeline/*.py", "src/job_pipeline/cli/main.py", False),
        ("migrations/**", "migrations/versions/0001_initial.py", True),
        ("src/job_discovery/**", "src/job_discovery_other/x.py", False),
        ("tests/unit/test_acquisition_*.py", "tests/unit/test_acquisition_x.py", True),
        ("new-companies*.json", "new-companies.example.json", True),
        ("alembic.ini", "sub/alembic.ini", False),
        ("docs/**/*.md", "docs/ARCHITECTURE.md", True),
    ],
)
def test_glob_matches_like_rule_paths(glob: str, path: str, expected: bool) -> None:
    assert bool(pr.glob_to_regex(glob).match(path)) is expected


def test_every_rule_file_declares_paths() -> None:
    """A rule whose frontmatter stops parsing would drop out of the doc leads."""
    rules = sorted((ROOT / ".claude" / "rules").glob("*.md"))
    assert rules
    for rule in rules:
        assert pr.rule_globs(rule.read_text(encoding="utf-8")), rule.name


def test_rule_globs_stop_at_the_frontmatter() -> None:
    text = '---\npaths:\n  - "src/**"\n  - tests/x.py\nother: 1\n---\n  - "no.md"\n'
    assert pr.rule_globs(text) == ["src/**", "tests/x.py"]


def test_test_trigger_is_read_from_the_real_pre_commit_config() -> None:
    trigger = pr.hook_trigger((ROOT / ".pre-commit-config.yaml").read_text())
    for path in ("src/job_discovery/cli/scan.py", ".claude/skills/x/SKILL.md"):
        assert trigger.search(path), path
    for path in ("uv.lock", ".claude/settings.json", "migrations/env.py"):
        assert trigger.search(path), path
    for path in ("README.md", "docs/ARCHITECTURE.md", ".claude/rules/testing.md"):
        assert not trigger.search(path), path


def test_missing_test_hook_is_an_error() -> None:
    with pytest.raises(pr.ContextError):
        pr.hook_trigger("repos:\n  - repo: local\n    hooks:\n      - id: ruff\n")


def test_only_markdown_outside_the_trigger_skips_tests() -> None:
    trigger = re.compile(r"^(src/.*|\.claude/skills/.*)$")
    docs = [pr.Change("M", "README.md"), pr.Change("A", "docs/NEW.md")]
    assert pr.tests_required_by(docs, trigger) == []
    skill = pr.Change("M", ".claude/skills/x/SKILL.md")
    workflow = pr.Change("M", ".github/workflows/ci.yml")
    assert pr.tests_required_by([*docs, skill, workflow], trigger) == [
        ".claude/skills/x/SKILL.md",
        ".github/workflows/ci.yml",
    ]


def test_mentions_respect_path_boundaries() -> None:
    text = "see src/job_pipeline/content/header.py\nnot my_header.py\n"
    assert pr.find_mentions(text, "content/header.py") == [1]
    assert pr.find_mentions(text, "header.py") == [1]
    assert pr.find_mentions("not my_header.py or header.pyc\n", "header.py") == []


def test_name_status_parses_renames_and_copies() -> None:
    output = "M\ta.py\nR087\told.py\tnew.py\nC100\tsrc.py\tcopy.py\nD\tgone.py\n"
    changes = pr.parse_name_status(output)
    assert [c.stale_path for c in changes] == [None, "old.py", None, "gone.py"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository on a feature branch off ``main``, isolated from user config.

    Pre-commit runs this suite with ``GIT_DIR`` and ``GIT_INDEX_FILE`` exported,
    which would point the temporary repository's git at the real one.
    """
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key, value in {"NAME": "Test", "EMAIL": "test@example.com"}.items():
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "repos:\n  - repo: local\n    hooks:\n"
        "      - id: snapshot-regression\n        files: '^(src/.*)$'\n"
    )
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (rules / "core.md").write_text('---\npaths:\n  - "src/core/**"\n---\n# Core\n')
    (tmp_path / "src" / "core").mkdir(parents=True)
    (tmp_path / "src" / "core" / "engine.py").write_text("X = 1\n")
    (tmp_path / "README.md").write_text("Run src/core/engine.py.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "feat/x")
    return tmp_path


def test_render_reports_a_rename_and_new_work(repo: Path) -> None:
    _git(repo, "mv", "src/core/engine.py", "src/core/motor.py")
    _git(repo, "commit", "-q", "-m", "refactor: rename engine")
    (repo / "src" / "extra.py").write_text("Y = 2\n")

    report = pr.render(repo, "main")

    assert "- Pushed: no" in report
    assert "branch is 1 ahead, 0 behind" in report
    assert "- R src/core/motor.py (from src/core/engine.py)" in report
    assert "- ? src/extra.py" in report
    assert "- REQUIRED: code or config changed:" in report
    assert "- .claude/rules/core.md <- src/core/engine.py, src/core/motor.py" in report
    assert "## New files no rule's paths cover\n- src/extra.py" in report
    assert "- README.md: STALE (path removed) src/core/engine.py at L1" in report


def test_render_skips_tests_for_a_docs_only_change(repo: Path) -> None:
    (repo / "README.md").write_text("Run the engine.\n")

    report = pr.render(repo, "main")

    assert "- Not required:" in report
    assert "## Docs that mention a changed path\n- none" in report


def test_render_warns_on_the_base_branch(repo: Path) -> None:
    _git(repo, "switch", "-q", "main")
    assert "WARNING: not on a feature branch" in pr.render(repo, "main")


def test_missing_base_exits_2(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    assert pr.main(["--base", "origin/main"]) == 2


def test_skill_command_matches_its_allowed_tools() -> None:
    """The documented command must exist and run without a permission prompt."""
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    command = re.search(r"^uv run python (\S+pr_context\.py)$", skill, re.MULTILINE)
    assert command is not None
    assert ROOT / command.group(1) == SCRIPT
    allowed = re.search(r"^allowed-tools: Bash\((.+)\)$", skill, re.MULTILINE)
    assert allowed is not None
    as_regex = ".*".join(re.escape(part) for part in allowed.group(1).split("*"))
    assert re.fullmatch(as_regex, command.group(0))
