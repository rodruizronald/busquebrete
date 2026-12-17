"""Keep the discovery-only ``integrate-company`` skill free of posting work.

``integrate-company`` is the original discovery-only workflow; the separate
``integrate-posting`` skill owns posting acquisition. The discovery skill
must neither run nor require it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / ".claude" / "skills"
SKILL_FILE = "SKILL.md"
TEXT_SUFFIXES = {".md", ".py"}


def _skill_files(skill: str) -> dict[str, str]:
    """Every text file the skill ships: SKILL.md, references/, and scripts/."""
    root = SKILLS / skill
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in TEXT_SUFFIXES
    }


def test_skill_directories_are_discoverable() -> None:
    """Guard against a silently-empty comparison after a move."""
    assert (SKILLS / "integrate-company" / SKILL_FILE).is_file()
    assert (SKILLS / "integrate-posting" / SKILL_FILE).is_file()
    company = _skill_files("integrate-company")
    assert any(name.startswith("references/") for name in company)
    assert any(name.startswith("scripts/") for name in company)


def test_discovery_skill_does_not_require_posting_acquisition() -> None:
    """The boundary covers every file Claude may read, not only SKILL.md."""
    for name, text in _skill_files("integrate-company").items():
        assert "job-pipeline integrate" not in text, name
        assert "integrate-posting" not in text, name
        assert "posting-acquisition checkpoint" not in text, name


@pytest.mark.parametrize("skill", ["integrate-company", "integrate-posting"])
def test_skill_references_resolve_both_ways(skill: str) -> None:
    """Every reference SKILL.md names exists, and none sits unreachable."""
    files = _skill_files(skill)
    linked = set(re.findall(r"references/[a-z0-9-]+\.md", files[SKILL_FILE]))
    shipped = {name for name in files if name.startswith("references/")}
    assert linked == shipped
