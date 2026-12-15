"""Keep the discovery-only ``integrate-company`` skill free of posting work.

``integrate-company`` is the original discovery-only workflow; the separate
``integrate-posting`` skill owns posting acquisition. The discovery skill
must neither run nor require it.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / ".claude" / "skills"
SKILL_FILE = "SKILL.md"


def test_skill_directories_are_discoverable() -> None:
    """Guard against a silently-empty comparison after a move."""
    assert (SKILLS / "integrate-company" / SKILL_FILE).is_file()
    assert (SKILLS / "integrate-posting" / SKILL_FILE).is_file()


def test_discovery_skill_does_not_require_posting_acquisition() -> None:
    text = (SKILLS / "integrate-company" / SKILL_FILE).read_text(encoding="utf-8")
    assert "job-pipeline integrate" not in text
    assert "integrate-posting" not in text
    assert "posting-acquisition checkpoint" not in text
