"""Pin integrate-company's step 5 checker to the inline check it replaced.

``check_live_report.py`` is the skill's Definition-of-Done gate for a live
report, so every rule of the original inline assertion block is asserted
here: a unique queue entry, a strictly-typed nonnegative ``expected_jobs``,
no error, three equal counts, and the per-strategy ``agent_completed`` rule.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (
    ROOT
    / ".claude"
    / "skills"
    / "integrate-company"
    / "scripts"
    / "check_live_report.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_live_report", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_live_report"] = module
    spec.loader.exec_module(module)
    return module


checker = _load()

NAME = "Acme Corp"


def _report(**metadata: Any) -> dict[str, Any]:
    jobs = metadata.pop("jobs", [{"url": "a"}, {"url": "b"}])
    base = {
        "error": None,
        "total_jobs_found": len(jobs),
        "agent_completed": True,
        "strategy": "dom",
    }
    base.update(metadata)
    return {"metadata": base, "jobs": jobs}


def _run(tmp_path: Path, queue: object, report: object) -> tuple[int, str]:
    queue_path = tmp_path / "new-companies.json"
    report_path = tmp_path / "report.json"
    queue_path.write_text(json.dumps(queue))
    report_path.write_text(json.dumps(report))
    argv = [
        "--report",
        str(report_path),
        "--queue-name",
        NAME,
        "--queue",
        str(queue_path),
    ]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = checker.main(argv)
    return code, out.getvalue()


@pytest.mark.parametrize(
    "report",
    [
        _report(),
        _report(strategy="greenhouse", agent_completed=None),
        _report(strategy="dom", states_visited=3, agent_completed=None),
        _report(jobs=[], total_jobs_found=0),
    ],
    ids=["dom agent", "api adapter", "agent-less dom", "zero is valid"],
)
def test_matching_reports_pass(tmp_path: Path, report: dict[str, Any]) -> None:
    expected = len(report["jobs"])
    queue = [{"name": NAME, "expected_jobs": expected}, {"name": "Other"}]
    code, out = _run(tmp_path, queue, report)
    assert code == 0, out
    assert out.startswith("OK:")


@pytest.mark.parametrize("value", [None, True, False, "2", 2.0, -1], ids=repr)
def test_expected_jobs_must_be_a_strict_nonnegative_int(
    tmp_path: Path, value: object
) -> None:
    code, out = _run(tmp_path, [{"name": NAME, "expected_jobs": value}], _report())
    assert code == 1
    assert "expected_jobs must be a nonnegative JSON integer" in out


@pytest.mark.parametrize(
    "queue",
    [
        [],
        [{"name": "Other", "expected_jobs": 2}],
        [{"name": NAME, "expected_jobs": 2}] * 2,
    ],
    ids=["empty", "no match", "duplicate"],
)
def test_queue_name_must_select_exactly_one_entry(
    tmp_path: Path, queue: list[dict[str, Any]]
) -> None:
    code, out = _run(tmp_path, queue, _report())
    assert code == 1
    assert "exactly one queue entry" in out


@pytest.mark.parametrize(
    ("report", "message"),
    [
        (_report(error="Timeout"), "metadata.error"),
        (_report(total_jobs_found=3), "all three must be equal"),
        (_report(jobs=[{"url": "a"}], total_jobs_found=2), "all three must be equal"),
        (_report(agent_completed=False), "agent_completed=true"),
        (_report(agent_completed=None), "agent_completed=true"),
        (_report(strategy="greenhouse"), "agent_completed=null"),
        ({"metadata": {"error": None}, "jobs": []}, "missing"),
        ({"jobs": []}, "`metadata` object"),
        ([], "JSON object"),
    ],
    ids=[
        "error set",
        "total disagrees",
        "jobs list disagrees",
        "dom agent incomplete",
        "dom agent null",
        "api reports completion",
        "missing keys",
        "no metadata",
        "not an object",
    ],
)
def test_disagreeing_reports_fail(tmp_path: Path, report: object, message: str) -> None:
    queue = [{"name": NAME, "expected_jobs": 2}]
    code, out = _run(tmp_path, queue, report)
    assert code == 1
    assert message in out


def test_every_problem_is_reported_at_once(tmp_path: Path) -> None:
    report = _report(error="boom", total_jobs_found=9, agent_completed=False)
    code, out = _run(tmp_path, [{"name": NAME, "expected_jobs": 2}], report)
    assert code == 1
    assert out.count("FAIL:") == 3


def test_there_is_no_way_to_supply_the_expected_count() -> None:
    """The count comes from the queue only, as the skill requires."""
    with pytest.raises(SystemExit):
        checker.main(["--report", "r.json", "--queue-name", NAME, "--expected", "2"])
