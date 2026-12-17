"""Report job-discovery scan health from the ``company_runs`` table.

A completed ``job-discovery scan`` exits 0 even when boards failed, so board
health lives in ``company_runs``, not in the exit code. This report takes the
newest run of every board and sorts the ones that need a look into buckets:

- failed: the newest run failed.
- zero: the newest run succeeded but stored no URLs. A success replaces the
  board's URL set, so a wrong zero silently deletes its previous URLs.
- drop: the newest success stored under half of the previous success, and at
  least three fewer URLs.
- stuck: in progress for longer than the per-company timeout, which is also
  the staleness bound the next scan reaps against.
- running: in progress within the timeout, so a scan may still be live.
- never scanned: catalog boards with no run at all.

The database is opened read-only (``mode=ro``) and its bytes never change.
Like any reader of a WAL database, it may leave SQLite's ``-shm`` index and an
empty ``-wal`` beside it; ``immutable=1`` would avoid them but ignore the WAL,
hiding the newest runs. The SQLAlchemy engine is deliberately not used: it
applies pragmas on connect, and ``journal_mode=WAL`` is a write. Every
expected outcome, including a missing database or an empty table, prints a
report and exits 0, so the
``scan-health`` skill can inject the output into its prompt. Run it from the
repo root::

    uv run python scripts/scan_health.py
    uv run python scripts/scan_health.py --database PATH --timeout-seconds 900

The default database is ``settings.DATABASE_PATH`` (``JOB_DISCOVERY_DB``
overrides it); a relative default resolves against the repository root, so
the report reads the same file wherever it is started from.
"""

from __future__ import annotations

import argparse
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from job_discovery.batch.policy import DEFAULT_TIMEOUT
from job_discovery.catalog import COMPANIES, find_company
from job_discovery.domain.company import Company
from job_discovery.persistence.timestamps import as_naive_utc, utc_now
from job_discovery.settings import DATABASE_PATH

REPO_ROOT = Path(__file__).resolve().parents[1]

DROP_RATIO = 0.5
DROP_MIN_URLS = 3
ERROR_CHARS = 160
NEVER_SCANNED_SHOWN = 25

RUNS_QUERY = """
SELECT id, company_slug, batch_id, status, started_at, finished_at,
       url_count, error_message
FROM company_runs
"""

Resolver = Callable[[str], Company | None]


@dataclass(frozen=True)
class Run:
    """One ``company_runs`` row, timestamps parsed to naive UTC."""

    id: int
    slug: str
    batch_id: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    url_count: int | None
    error_message: str | None

    @property
    def order(self) -> tuple[datetime, int]:
        return (self.started_at, self.id)


@dataclass(frozen=True)
class Board:
    """A board's newest run and its newest success before that run."""

    slug: str
    latest: Run
    previous_success: Run | None


@dataclass
class Health:
    """Boards sorted into buckets by their newest run."""

    failed: list[Board] = field(default_factory=list)
    zero: list[Board] = field(default_factory=list)
    drop: list[Board] = field(default_factory=list)
    stuck: list[Board] = field(default_factory=list)
    running: list[Board] = field(default_factory=list)
    healthy: list[Board] = field(default_factory=list)


def _timestamp(value: object) -> datetime | None:
    if value is None:
        return None
    return as_naive_utc(datetime.fromisoformat(str(value)))


def load_runs(connection: sqlite3.Connection) -> list[Run]:
    runs = []
    for row in connection.execute(RUNS_QUERY):
        started_at = _timestamp(row[4])
        assert started_at is not None  # NOT NULL in the schema
        runs.append(
            Run(
                id=row[0],
                slug=row[1],
                batch_id=row[2],
                status=row[3],
                started_at=started_at,
                finished_at=_timestamp(row[5]),
                url_count=row[6],
                error_message=row[7],
            )
        )
    return runs


def boards(runs: Sequence[Run]) -> list[Board]:
    """The newest run per board, with the newest success before it."""
    by_slug: dict[str, list[Run]] = defaultdict(list)
    for run in runs:
        by_slug[run.slug].append(run)
    result = []
    for slug, board_runs in sorted(by_slug.items()):
        ordered = sorted(board_runs, key=lambda r: r.order, reverse=True)
        previous = next((r for r in ordered[1:] if r.status == "success"), None)
        result.append(Board(slug, ordered[0], previous))
    return result


def _is_drop(board: Board) -> bool:
    now, before = board.latest.url_count, board.previous_success
    if now is None or before is None or not before.url_count:
        return False
    return (
        now < before.url_count * DROP_RATIO and before.url_count - now >= DROP_MIN_URLS
    )


def classify(all_boards: Sequence[Board], now: datetime, timeout: timedelta) -> Health:
    health = Health()
    for board in all_boards:
        latest = board.latest
        if latest.status == "failed":
            health.failed.append(board)
        elif latest.status == "in_progress":
            stale = now - latest.started_at > timeout
            (health.stuck if stale else health.running).append(board)
        elif latest.url_count == 0:
            health.zero.append(board)
        elif _is_drop(board):
            health.drop.append(board)
        else:
            health.healthy.append(board)
    return health


def handle_for(
    slug: str, companies: Sequence[Company], resolve: Resolver
) -> str | None:
    """A ``-c`` handle that resolves back to this board, if one exists.

    ``find_company`` returns the first company any rule matches, so a name
    substring on an earlier entry can capture a later board's alias; only a
    handle that round-trips to the same company is offered.
    """
    company = next((c for c in companies if c.slug == slug), None)
    if company is None:
        return None
    for query in (*company.aliases, company.name):
        if resolve(query) is company:
            return query
    return None


def _boards(count: int) -> str:
    return f"{count} board" + ("" if count == 1 else "s")


def _when(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else "unfinished"


def _count(run: Run | None) -> str:
    if run is None:
        return "no earlier success"
    return f"{run.url_count} URLs on {_when(run.finished_at or run.started_at)}"


def _label(slug: str, companies: Sequence[Company], resolve: Resolver) -> str:
    if not any(c.slug == slug for c in companies):
        return f"**{slug}** (not in the catalog)"
    handle = handle_for(slug, companies, resolve)
    if handle is None:
        return f"**{slug}** (no `-c` handle resolves to it)"
    return f'**{slug}** `-c "{handle}"`'


def _error(message: str | None) -> str:
    text = (message or "").strip()
    if not text:
        return "no error message"
    first = text.splitlines()[0]
    return first if len(first) <= ERROR_CHARS else first[: ERROR_CHARS - 1] + "…"


def render(
    path: Path,
    runs: Sequence[Run],
    now: datetime,
    timeout: timedelta,
    companies: Sequence[Company],
    resolve: Resolver,
) -> str:
    all_boards = boards(runs)
    health = classify(all_boards, now, timeout)

    def label(slug: str) -> str:
        return _label(slug, companies, resolve)

    newest = max(runs, key=lambda r: r.order)
    batch = [r for r in runs if r.batch_id == newest.batch_id]
    statuses: defaultdict[str, int] = defaultdict(int)
    for run in batch:
        statuses[run.status] += 1
    stored = sum(r.url_count or 0 for r in batch if r.status == "success")
    status_text = ", ".join(f"{n} {s}" for s, n in sorted(statuses.items()))
    minutes = int(timeout.total_seconds() // 60)

    lines = [
        f"# Scan health: `{path}`",
        "",
        f"Checked {_when(now)} UTC. Newest run of each of "
        f"{_boards(len(all_boards))}; in-progress runs older than {minutes} "
        "min count as stuck.",
        "",
        f"Latest batch `{newest.batch_id}` started "
        f"{_when(min(r.started_at for r in batch))} UTC: {_boards(len(batch))} "
        f"({status_text}), {stored} URLs stored.",
    ]

    def section(title: str, items: Sequence[str]) -> None:
        lines.extend(["", f"## {title} ({len(items)})", ""])
        lines.extend(items or ["None."])

    section(
        "Failed",
        [
            f"- {label(b.slug)}: finished {_when(b.latest.finished_at)}, "
            f"{_error(b.latest.error_message)}; last success: "
            f"{_count(b.previous_success)}"
            for b in health.failed
        ],
    )
    section(
        "Succeeded with zero URLs stored",
        [
            f"- {label(b.slug)}: {_when(b.latest.finished_at)}; before that: "
            f"{_count(b.previous_success)}"
            for b in health.zero
        ],
    )
    section(
        "Sharp drop",
        [
            f"- {label(b.slug)}: {b.latest.url_count} URLs on "
            f"{_when(b.latest.finished_at)}, down from {_count(b.previous_success)}"
            for b in health.drop
        ],
    )
    section(
        "Stuck in progress",
        [
            f"- {label(b.slug)}: started {_when(b.latest.started_at)} "
            f"in batch `{b.latest.batch_id}`"
            for b in health.stuck
        ],
    )
    section(
        "Running now",
        [
            f"- {label(b.slug)}: started {_when(b.latest.started_at)}"
            for b in health.running
        ],
    )

    scanned = {b.slug for b in all_boards}
    never = [c.name for c in companies if c.slug not in scanned]
    shown = ", ".join(never[:NEVER_SCANNED_SHOWN])
    more = len(never) - NEVER_SCANNED_SHOWN
    never_text = shown + (f", and {more} more." if more > 0 else ".")
    lines.extend(
        [
            "",
            f"## Never scanned ({len(never)} of {len(companies)} catalog boards)",
            "",
            never_text if never else "None.",
            "",
            f"## Healthy ({len(health.healthy)})",
            "",
            "Newest run succeeded with URLs stored and no sharp drop.",
        ]
    )
    return "\n".join(lines)


def report(
    path: Path,
    now: datetime,
    timeout: timedelta,
    companies: Sequence[Company] = COMPANIES,
    resolve: Resolver = find_company,
) -> str:
    """The full report text; never raises for an absent or unreadable database."""
    header = f"# Scan health: `{path}`\n\n"
    migrate = (
        "uv run alembic upgrade head"
        if path.resolve() == (REPO_ROOT / DATABASE_PATH).resolve()
        else f"JOB_DISCOVERY_DB={path} uv run alembic upgrade head"
    )
    if not path.is_file():
        return header + (
            f"No database at `{path}`. Create it with `{migrate}`, then plan "
            "a scan with `uv run job-discovery scan --dry-run --all`."
        )
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            has_table = connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'company_runs'"
            ).fetchone()
            runs = load_runs(connection) if has_table else []
        finally:
            connection.close()
    except sqlite3.Error as exc:
        return header + f"Could not read `{path}`: {exc}."
    if not has_table:
        return header + (
            f"`{path}` has no `company_runs` table. Migrate it with `{migrate}`."
        )
    if not runs:
        return header + (
            f"No scan has run against `{path}` yet: `company_runs` is empty. "
            "Plan one with `uv run job-discovery scan --dry-run --all`."
        )
    return render(path, runs, now, timeout, companies, resolve)


def _default_database() -> Path:
    return DATABASE_PATH if DATABASE_PATH.is_absolute() else REPO_ROOT / DATABASE_PATH


def _positive_seconds(raw: str) -> timedelta:
    seconds = int(raw)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("must be a positive number of seconds")
    return timedelta(seconds=seconds)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--database",
        type=Path,
        default=None,
        help="SQLite file to read (default: settings.DATABASE_PATH)",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=_positive_seconds,
        default=DEFAULT_TIMEOUT,
        help="the scan's per-company timeout, which bounds 'stuck' "
        f"(default: {int(DEFAULT_TIMEOUT.total_seconds())})",
    )
    args = parser.parse_args(argv)
    path = args.database or _default_database()
    print(report(path, utc_now(), args.timeout_seconds))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
