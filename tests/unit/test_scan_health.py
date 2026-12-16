"""Pin ``scripts/scan_health.py``: buckets, handles, empty states, read-only.

Runs against a real SQLite file under ``tmp_path`` whose schema comes from
``models.Base.metadata``, so a renamed ``company_runs`` column fails here
rather than silently emptying the report.
"""

from __future__ import annotations

import importlib.util
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import create_engine, insert

from job_discovery.catalog import COMPANIES, find_company
from job_discovery.persistence import models

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    path = ROOT / "scripts" / "scan_health.py"
    spec = importlib.util.spec_from_file_location("scan_health", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_health"] = module
    spec.loader.exec_module(module)
    return module


health = _load()

NOW = datetime(2026, 12, 16, 12, 0)
TIMEOUT = timedelta(minutes=10)
A, B, C, D, E, F, G, H = COMPANIES[:8]


def _database(path: Path, *, wal: bool = False) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    models.Base.metadata.create_all(engine)
    engine.dispose()
    if wal:
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
    return path


def _insert(path: Path, *runs: dict[str, Any]) -> None:
    engine = create_engine(f"sqlite:///{path}")
    slugs = {run["company_slug"] for run in runs}
    with engine.begin() as connection:
        for slug in sorted(slugs):
            connection.execute(
                insert(models.Company).values(
                    slug=slug,
                    name=slug,
                    job_board_url="https://example.com/jobs",
                    strategy="dom",
                    synced_at=NOW,
                )
            )
        connection.execute(insert(models.CompanyRun), list(runs))
    engine.dispose()


def _run(
    slug: str,
    status: str,
    url_count: int | None,
    *,
    minutes_ago: int,
    batch: str = "b2",
    error: str | None = None,
) -> dict[str, Any]:
    started = NOW - timedelta(minutes=minutes_ago)
    return {
        "company_slug": slug,
        "batch_id": batch,
        "status": status,
        "started_at": started,
        "finished_at": None
        if status == "in_progress"
        else started + timedelta(minutes=1),
        "url_count": url_count,
        "error_message": error,
    }


@pytest.fixture
def scanned(tmp_path: Path) -> Path:
    """Two batches covering every bucket, on real catalog slugs."""
    path = _database(tmp_path / "scan.db")
    _insert(
        path,
        # batch b1, a day earlier: the "previous success" of each board
        _run(A.slug, "success", 14, minutes_ago=1440, batch="b1"),
        _run(B.slug, "success", 10, minutes_ago=1440, batch="b1"),
        _run(C.slug, "success", 14, minutes_ago=1440, batch="b1"),
        _run(D.slug, "success", 10, minutes_ago=1440, batch="b1"),
        _run(E.slug, "success", 3, minutes_ago=1440, batch="b1"),
        # batch b2, the newest
        _run(
            A.slug,
            "failed",
            None,
            minutes_ago=60,
            error="TimeoutError: board took too long\nTraceback ...",
        ),
        _run(B.slug, "success", 0, minutes_ago=60),
        _run(C.slug, "success", 4, minutes_ago=60),
        _run(D.slug, "success", 9, minutes_ago=60),
        _run(E.slug, "success", 1, minutes_ago=60),
        _run(F.slug, "in_progress", None, minutes_ago=30),
        _run(G.slug, "in_progress", None, minutes_ago=2),
        _run(H.slug, "success", 0, minutes_ago=60),
        _run("removed-board", "failed", None, minutes_ago=60, error="boom"),
    )
    return path


def _buckets(path: Path) -> Any:
    connection = sqlite3.connect(path)
    try:
        runs = health.load_runs(connection)
    finally:
        connection.close()
    return health.classify(health.boards(runs), NOW, TIMEOUT)


def _slugs(bucket: list[Any]) -> set[str]:
    return {board.slug for board in bucket}


def test_each_board_lands_in_its_bucket(scanned: Path) -> None:
    buckets = _buckets(scanned)
    assert _slugs(buckets.failed) == {A.slug, "removed-board"}
    assert _slugs(buckets.zero) == {B.slug, H.slug}
    assert _slugs(buckets.drop) == {C.slug}
    assert _slugs(buckets.stuck) == {F.slug}
    assert _slugs(buckets.running) == {G.slug}
    # D lost one URL; E lost two (over half, but under the three-URL floor).
    assert _slugs(buckets.healthy) == {D.slug, E.slug}


def test_previous_success_is_the_newest_success_before_the_latest_run(
    scanned: Path,
) -> None:
    by_slug = {b.slug: b for b in health.boards(sqlite_runs(scanned))}
    assert by_slug[A.slug].previous_success.url_count == 14
    assert by_slug[B.slug].previous_success.url_count == 10
    assert by_slug[H.slug].previous_success is None


def sqlite_runs(path: Path) -> list[Any]:
    connection = sqlite3.connect(path)
    try:
        return list(health.load_runs(connection))
    finally:
        connection.close()


def test_report_names_every_problem_with_its_evidence(scanned: Path) -> None:
    text = health.report(scanned, NOW, TIMEOUT)
    assert "## Failed (2)" in text
    assert "TimeoutError: board took too long" in text
    assert "Traceback" not in text  # first line of the error only
    assert "last success: 14 URLs" in text
    assert "## Succeeded with zero URLs stored (2)" in text
    assert "before that: 10 URLs" in text
    assert "no earlier success" in text
    assert "## Sharp drop (1)" in text
    assert "4 URLs on" in text and "down from 14 URLs" in text
    assert "## Stuck in progress (1)" in text
    assert "## Running now (1)" in text
    assert "## Healthy (2)" in text
    assert "**removed-board** (not in the catalog)" in text
    assert f"{len(COMPANIES) - 8} of {len(COMPANIES)} catalog boards" in text


def test_report_summarizes_the_newest_batch(scanned: Path) -> None:
    text = health.report(scanned, NOW, TIMEOUT)
    # b2: A, removed-board failed; B, C, D, E, H success; F, G in progress.
    assert "Latest batch `b2`" in text
    assert "9 boards (2 failed, 2 in_progress, 5 success)" in text
    assert "14 URLs stored" in text  # 0 + 4 + 9 + 1 + 0


def test_offered_handles_round_trip_through_find_company() -> None:
    """A suggested ``-c`` value must resolve back to the same board."""
    for company in COMPANIES:
        handle = health.handle_for(company.slug, COMPANIES, find_company)
        assert handle is None or find_company(handle) is company


def test_handle_falls_back_when_aliases_resolve_elsewhere() -> None:
    def resolve_to_other(query: str) -> Any:
        return B

    assert health.handle_for(A.slug, COMPANIES, resolve_to_other) is None
    assert health.handle_for("not-a-board", COMPANIES, find_company) is None


@pytest.mark.parametrize("wal", [False, True], ids=["rollback journal", "wal"])
def test_report_never_writes_the_database(scanned: Path, wal: bool) -> None:
    """The database bytes never change; WAL readers add only SQLite's sidecars.

    Any reader of a WAL database, the application's own included, maps the
    ``-shm`` index and may create an empty ``-wal``. ``immutable=1`` would
    avoid both but ignore the WAL, so the newest runs could go missing.
    """
    if wal:
        with sqlite3.connect(scanned) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
    before = {p.name: p.read_bytes() for p in scanned.parent.iterdir()}
    assert "## Failed (2)" in health.report(scanned, NOW, TIMEOUT)
    after = {p.name: p.read_bytes() for p in scanned.parent.iterdir()}
    assert after[scanned.name] == before[scanned.name]
    added = set(after) - set(before)
    sidecars = {f"{scanned.name}-shm", f"{scanned.name}-wal"}
    assert added <= (sidecars if wal else set())
    assert after.get(f"{scanned.name}-wal", b"") == b""


def test_missing_database_is_reported_not_created(tmp_path: Path) -> None:
    path = tmp_path / "absent.db"
    text = health.report(path, NOW, TIMEOUT)
    assert "No database at" in text
    assert not path.exists()


def test_unmigrated_database_names_the_migration(tmp_path: Path) -> None:
    path = tmp_path / "bare.db"
    sqlite3.connect(path).close()
    text = health.report(path, NOW, TIMEOUT)
    assert "has no `company_runs` table" in text
    assert f"JOB_DISCOVERY_DB={path} uv run alembic upgrade head" in text


def test_empty_table_says_no_scan_has_run(tmp_path: Path) -> None:
    path = _database(tmp_path / "empty.db", wal=True)
    assert "No scan has run against" in health.report(path, NOW, TIMEOUT)


def test_unreadable_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "garbage.db"
    path.write_bytes(b"this is not a database" * 100)
    assert "Could not read" in health.report(path, NOW, TIMEOUT)


def test_main_prints_and_exits_zero(
    scanned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert health.main(["--database", str(scanned)]) == 0
    assert "# Scan health:" in capsys.readouterr().out


def test_main_rejects_a_nonpositive_timeout() -> None:
    with pytest.raises(SystemExit):
        health.main(["--timeout-seconds", "0"])


def test_skill_injects_this_script_and_preapproves_the_command() -> None:
    """The skill's ``!`` command must exist and match its own ``allowed-tools``.

    An injected command that is missing, exits non-zero, or is not allowed
    aborts the whole skill invocation outside auto mode.
    """
    skill = (ROOT / ".claude" / "skills" / "scan-health" / "SKILL.md").read_text()
    commands = re.findall(r"^!`([^`]+)`$", skill, flags=re.MULTILINE)
    assert len(commands) == 1
    command = commands[0].replace("${CLAUDE_PROJECT_DIR}", str(ROOT))
    script = re.search(r'"([^"]+scan_health\.py)"', command)
    assert script is not None and Path(script.group(1)) == ROOT / "scripts" / (
        "scan_health.py"
    )
    pattern = re.search(r"^allowed-tools: Bash\((.+)\)$", skill, flags=re.MULTILINE)
    assert pattern is not None
    as_regex = ".*".join(re.escape(part) for part in pattern.group(1).split("*"))
    assert re.fullmatch(as_regex, command)
