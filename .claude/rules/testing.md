---
paths:
  - "tests/**"
---

# Testing model

Two independent regression corpora, don't conflate them:

- **DOM companies**: frozen page copies under `tests/fixtures/snapshots/<slug>/` (`page.html` + `metadata.json`, optionally `frames/`, `pages/`, `states/`). `tests/snapshots/test_extractor_snapshots.py` replays the production matcher JS in real Chromium and asserts the recorded **unfiltered** count — this validates the matcher, not the agent's filtering or queue evidence. Replays run offline: `tests/snapshots/conftest.py` disables page JavaScript and answers every network request with `204`, so a replay never waits on the live site or follows a navigation the captured page starts itself. Supply only the unfiltered ground-truth result to `scripts/capture_snapshot.py -c <handle> --expected N` (pass `--paginate` iff the entry has `paginate=True`).
- **API companies**: recorded payloads under `tests/fixtures/api/<ats>/` with respx-mocked tests in `tests/unit/`. Greenhouse filenames are the board *token*, not the company slug.

`tests/snapshots/test_linkrule_parity.py` pins the Talentbrew Python URL-bucketing mirror to the shipped JS matcher — matcher edits must keep both in sync.

Persistence tests (`tests/unit/test_persistence.py`) run against a **real SQLite file** under `tmp_path`, never `:memory:` — an in-memory database exercises neither WAL nor `busy_timeout`, which would make the pragma assertions vacuous. Repository tests build the schema from `Base.metadata` so they fail for their own reason; `TestMigrationParity` in the same file closes the resulting gap by applying `alembic upgrade head` to a temporary database and asserting Alembic's own `compare_metadata` finds no difference against `models.Base.metadata`. That is what catches a model field added without a migration.

Batch tests (`tests/unit/test_batch.py`) use no browser and no network. A fake strategy is registered over an entry in `STRATEGIES` with `monkeypatch.setitem`, and the real scheduler, worker, and repositories then run against a real SQLite file. The fake records its own per-class high-water mark, so a concurrency ceiling is *observed* rather than assumed, and it gates on an explicit target — each extraction blocks until the expected number are simultaneously live — because simply sleeping made the assertion a race against however long the workers spent in the database and under-counted on a fast machine.

`tests/unit/test_cli_scan.py` covers the subcommand on the same terms, driving the real command against a temporary database with a fake strategy. Every argument namespace in it comes out of `cli.main.build_parser` rather than being hand-built, so an unregistered subcommand or a renamed flag fails there rather than in a manual run.

The repo does not use `pytest-asyncio`. Async tests are driven on a background thread with a fresh event loop by `tests/unit/asyncio_harness.py`, which exposes `run_async`, `run_in_thread`, and `track_engine`. The harness exists because the snapshot suite drives Chromium through Playwright's sync API and leaves a running-loop registration on the main thread's `asyncio.events` state that makes both `asyncio.run` and a main-thread `run_until_complete` raise for the rest of the session; `tests/unit/test_prefiltered.py` carries the original diagnosis. It also owns engine disposal: an async engine outliving its loop leaves aiosqlite holding a closed one and the error surfaces in whichever test runs next, so `run_async` disposes every engine passed to `track_engine` on the loop that created it.
