---
paths:
  - "migrations/**"
  - "alembic.ini"
  - "src/job_discovery/persistence/**"
  - "src/job_pipeline/persistence/**"
  - "scripts/pipeline_queries.sql"
  - "tests/unit/test_persistence.py"
  - "tests/unit/test_pipeline_persistence.py"
---

# Schema, migrations, and the database

## Alembic and the database file

Alembic owns the schema as one squashed revision (`0001`). The gitignored database defaults to `data/job-discovery.db` and is disposable: while the project is pre-production, change the schema by editing the models, regenerating that single revision, and recreating the database, not by adding an upgrade step.

```bash
uv run alembic upgrade head                        # create the database
rm migrations/versions/0001_*.py && uv run alembic revision --autogenerate -m "initial schema" --rev-id 0001   # regenerate after a model change (against an empty database)
sqlite3 data/job-discovery.db 'select * from job_urls'  # query it directly
```

`migrations/env.py` builds the connection URL from `settings.DATABASE_PATH`; `sqlalchemy.url` in `alembic.ini` is deliberately empty so the path has one source of truth. That path defaults to `data/job-discovery.db` and is overridden by the `JOB_DISCOVERY_DB` **shell** variable (not a `.env` key, because Alembic never loads `.env`). `job-discovery scan --database PATH` points one scan elsewhere, but Alembic has no such flag, so a non-default database is migrated with `JOB_DISCOVERY_DB=PATH uv run alembic upgrade head`; the schema preflight prints exactly that command when it applies.

## Discovery tables (`job_discovery/persistence/`)

`persistence/` holds `engine.py` (the connection URL built from `settings.DATABASE_PATH`, the four SQLite pragmas, `create_session_factory`, a `database()` context manager, and `missing_tables` for the schema preflight), `models.py` (the three tables), `timestamps.py`, and three repository modules: `catalog_repo` (`sync_catalog`), `jobs_repo` (`replace_company_urls`, `list_company_urls`), and `runs_repo` (`start_run`, `finish_run`, `fail_run`, `has_fresh_success`, `reap_stale_runs`). Discovery's SQL statements live in those repositories and `engine.py`, so transaction boundaries and error translation have exactly one home.

Four schema rules are load-bearing; `docs/ARCHITECTURE.md` carries the reasoning behind them. `job_urls` answers *what is open* and `company_runs` answers *did we successfully look, and when*, so they are separate tables and must stay separate. `companies` is a projection of `catalog.COMPANIES` that never prunes an entry which left the catalog, because deleting a row cascades into its URLs and runs. Freshness keys on successes only, which keeps failures eligible for retry and makes scan recovery a consequence of the rule rather than a mechanism of its own. A successful extraction replaces a company's URL set by delete-and-insert inside one transaction, so a crash leaves either the previous snapshot or the new one.

Two of the four pragmas are correctness rather than tuning. Without `busy_timeout`, concurrent workers produce intermittent `database is locked` errors; without `foreign_keys=ON`, SQLite ignores every `REFERENCES` clause and the `ON DELETE CASCADE` declarations become documentation.

Every timestamp crossing the persistence boundary is **naive UTC**, normalized at the repository boundary by `timestamps.py`. SQLite stores a `DateTime` as an ISO-8601 string and compares it lexicographically, so an aware value's `+00:00` suffix would order incorrectly against a naive one and misjudge the freshness predicate with nothing failing loudly.

`slugify` lives in `domain/company.py` and is re-exported from `catalog` for its existing callers — persistence needs it and has no route to `catalog`. Prefer `Company.slug` when holding an entity: it is a derived property, so the `companies` primary key, the output filename, and the snapshot directory are the same string by construction.
