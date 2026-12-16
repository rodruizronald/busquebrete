"""Step 5 of integrate-company: check a saved live report against queue evidence.

Run from the repository root, with the exact path the integrate run printed on
its ``Output:`` line and the canonical queue ``name``:

    uv run python .claude/skills/integrate-company/scripts/check_live_report.py \
        --report 'output/<slug>_<timestamp>.json' --queue-name '<Company Name>'

The expected count comes only from the queue entry's ``expected_jobs``; there
is deliberately no flag or environment variable to supply it. ``type(x) is
int`` rejects booleans, nulls, strings, floats, and negative integers before
that raw queue value is compared with the report. Missing report keys fail
rather than defaulting, so a malformed report can never pass.

Exits 0 with one ``OK`` line when every check passes, 1 with one ``FAIL`` line
per problem, and 2 on bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED_METADATA = ("error", "total_jobs_found", "agent_completed", "strategy")


def queue_expected(queue: object, name: str) -> tuple[int | None, list[str]]:
    """The validated ``expected_jobs`` of the one queue entry named ``name``."""
    if not isinstance(queue, list):
        return None, ["the queue file must hold a JSON list of entries"]
    matches = [e for e in queue if isinstance(e, dict) and e.get("name") == name]
    if len(matches) != 1:
        return None, [
            f"--queue-name must select exactly one queue entry; {len(matches)} matched"
        ]
    expected = matches[0].get("expected_jobs")
    if type(expected) is not int or expected < 0:
        return None, [
            f"expected_jobs must be a nonnegative JSON integer, got {expected!r}"
        ]
    return expected, []


def report_problems(report: object, expected: int) -> list[str]:
    """Every way the saved live report disagrees with the queue evidence."""
    if not isinstance(report, dict):
        return ["the report must be a JSON object"]
    metadata = report.get("metadata")
    jobs = report.get("jobs")
    if not isinstance(metadata, dict) or not isinstance(jobs, list):
        return ["the report needs a `metadata` object and a `jobs` list"]
    missing = [key for key in REQUIRED_METADATA if key not in metadata]
    if missing:
        return [f"report metadata is missing {', '.join(missing)}"]

    problems: list[str] = []
    if metadata["error"] is not None:
        problems.append(f"metadata.error is {metadata['error']!r}; it must be null")
    total = metadata["total_jobs_found"]
    if not total == len(jobs) == expected:
        problems.append(
            f"total_jobs_found={total!r}, len(jobs)={len(jobs)}, queue "
            f"expected_jobs={expected}: all three must be equal"
        )
    completed = metadata["agent_completed"]
    if metadata["strategy"] == "dom" and "states_visited" not in metadata:
        if completed is not True:
            problems.append(
                f"a DOM-agent run must report agent_completed=true, got {completed!r}"
            )
    elif completed is not None:
        problems.append(
            f"API and agent-less runs report agent_completed=null, got {completed!r}"
        )
    return problems


def _load_json(path: Path, label: str) -> tuple[object, list[str]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), []
    except (OSError, ValueError) as exc:
        return None, [f"cannot read the {label} {path}: {exc}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--queue-name", required=True)
    parser.add_argument("--queue", type=Path, default=Path("new-companies.json"))
    args = parser.parse_args(argv)

    queue, problems = _load_json(args.queue, "queue")
    expected: int | None = None
    if not problems:
        expected, problems = queue_expected(queue, args.queue_name)
    if expected is not None:
        report, problems = _load_json(args.report, "report")
        if not problems:
            problems = report_problems(report, expected)

    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        return 1
    print(
        f"OK: {args.queue_name} — {args.report} reports exactly "
        f"expected_jobs={expected}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
