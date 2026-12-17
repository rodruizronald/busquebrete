---
paths:
  - "src/job_discovery/batch/**"
  - "src/job_discovery/cli/scan.py"
  - "tests/unit/test_batch.py"
  - "tests/unit/test_cli_scan.py"
---

# `job-discovery scan` and the batch

## The scan command

`job-discovery scan` is the only writer of the discovery URL snapshot; database-backed `job-pipeline` commands write processing and audit tables. These workflows need migrations applied and preflight the schema; `job-pipeline integrate` does neither and needs no database. A scan selection is mandatory: there is no bare invocation meaning "the whole corpus", because most of the corpus costs a Chromium context and a paid model.

```bash
uv run job-discovery scan --dry-run --all                  # plan only, writes nothing
uv run job-discovery scan -c speechify -c cloudbeds        # two boards
uv run job-discovery scan --all --exclude accenture        # everything but one
uv run job-discovery scan --companies queue.txt --force    # a file of handles, ignore freshness
```

The full surface is `(--all | -c HANDLE ... | --companies FILE)` plus `--exclude`, `--browser-concurrency`, `--http-concurrency`, `--freshness-hours`, `--force`, `--timeout-seconds`, `--dry-run`, `--json-output`, `--database`, `-m/--model`, and `--max-steps`. Handles resolve exactly as `integrate -c` resolves them, and an unknown one aborts before any work starts.

Four things there are decisions rather than accidents. The mandatory selection is one, for the cost reason above. A completed scan **exits zero even when individual boards failed**, matching `integrate`'s default — so query `company_runs` for board health instead of reading the exit code, and read exit 2 as "the scan could not run at all" (unknown handle, empty selection, unmigrated database). The aggregate summary is rendered by `cli/scan.py` while per-company JSON still goes through `reporting.output.save_result`, so there is still exactly one JSON renderer. And there is deliberately no `--headed`, because several concurrent headed browsers is not a debugging mode; debug a board through `integrate`.

Reach for `--dry-run` first when a scan misbehaves: it prints what would run, what is skipped as fresh, and the ceilings, without writing even the catalog projection. Note that `--timeout-seconds` doubles as the reaper's staleness bound, so lowering it to reap sooner also shortens every run's ceiling.

`uv run python scripts/scan_health.py` (or the `scan-health` skill) reads that board health without writing: the newest run of every board, sorted into failed, zero URLs stored, sharp drop, stuck, and running, plus catalog boards never scanned.

## The batch

`batch/` is three modules with one responsibility each. `policy.py` decides *whether and how expensively*: `concurrency_class(company)`, the frozen `BatchPolicy` (the two ceilings, the freshness window, the per-company timeout, and `force`), and `should_skip`. `worker.py` decides *what one unit of work means*: `run_company` and the frozen `CompanyOutcome` it resolves to. `scheduler.py` decides *when*: `new_batch_id`, `run_batch`, and the frozen `BatchResult` that aggregates the outcomes. The whole component is a semaphore and a gather, not a workflow framework.

Four decisions in that shape are structural; `docs/ARCHITECTURE.md` carries the reasoning behind them. Concurrency is classified by **cost** rather than strategy name, which is why `concurrency_class` takes a `Company` — a `coveo` entry with `browser_token_key` set opens a real browser and belongs in the browser bucket despite being an API strategy, and a test asserts every key in `STRATEGIES` has a declared class so an eighth adapter cannot ship unclassified. The two ceilings are independent semaphores rather than one shared one. `worker.py` is the failure-isolation boundary, where a broad `except Exception` keeps one board from aborting the batch while `KeyboardInterrupt`, `SystemExit`, and `CancelledError` still propagate, and where an extraction returning zero jobs is a successful observed run rather than a failure. Scan recovery needs no checkpoint file because it falls out of the freshness rule, with the per-company timeout doubling as the staleness bound the scheduler reaps against at startup.

Two rules are this file's to state. Each repository call gets its **own short-lived session**: the repositories each open their own transaction, so a session that has already autobegun one for a read cannot begin another, and sharing one across two calls raises `InvalidRequestError`. The same rule keeps a session from being held across the minutes-long `extract` await, where it would pin a pool connection and potentially a SQLite write lock. Separately, the per-company timeout lives on `BatchPolicy` and not on `RunContext` — `RunContext` is the shared port both entry points pass through, and a batch-only concern has no business widening it.

Two facts to have before debugging a scan, both settled by killing a live one rather than by reasoning. Recovery does not *depend* on the reap: an `in_progress` row is not a success, so the company is eligible again the moment the next scan looks, and the reap only closes the abandoned batch row once the staleness bound has passed. And a kill does not invalidate an earlier success — a company that succeeded inside the freshness window is correctly skipped right after a crash, because nothing is owed for it.

`CompanyOutcome.url_count` carries what `replace_company_urls` actually stored rather than re-deriving the number from the report, so the printed total is the one `select count(*) from job_urls` reproduces; a board that emits the same posting twice would otherwise be over-counted. `worker.py` also logs one line per company at INFO — a skip, a success with its stored count, or a failure with its message — because a full-corpus run takes hours and an operator needs to watch boards resolve as they go.

Concurrency at the default ceiling changes no board's count. After the first full scan, every deterministic count mismatch against then-current onboarding evidence and every empty agent board was re-run alone through `integrate` and reproduced the scan's number exactly. This shows the scheduler did not degrade extraction. Runtime health comes from observed `status`, `url_count`, errors, and timestamps; investigate successful runs with zero URLs stored.

`cli/scan.py` preflights the schema through `persistence/engine.missing_tables`, which lives in `persistence/` because nothing outside that package may build a query, and in `engine.py` specifically because it asks about the database as an artifact rather than about any table's rows. Without it the first `job-discovery scan` on a fresh checkout would die with an `OperationalError` from inside a repository instead of naming the `alembic upgrade head` the operator actually owes. It compares against `models.Base.metadata`, so Alembic's own `alembic_version` is not counted.
