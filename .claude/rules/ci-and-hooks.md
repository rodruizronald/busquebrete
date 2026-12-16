---
paths:
  - ".github/**"
  - ".pre-commit-config.yaml"
  - "pyproject.toml"
  - "uv.lock"
---

# Pre-commit hooks and CI

Pre-commit gates: ruff, mypy, and the full test suite runs on any change under `src/`, `migrations/`, `scripts/`, `tests/`, or either `integrate-company` skill copy, and on any change to `pyproject.toml` or `uv.lock`. The trigger covers the whole package rather than a couple of subpackages because anything narrower silently exempts the rest: while it named only `extraction` and `domain`, a code-only change to `cli/`, `batch/`, or `persistence/` ran no tests at all. The ruff and mypy hooks run through `uv run`, so they use the versions pinned in `uv.lock` — the same ones the commands above and CI use — and the mypy hook checks the whole `files` set in `pyproject.toml` rather than only the staged files, so a green `uv run mypy` means the hook passes too.

CI (`.github/workflows/ci.yml`) runs on every pull request and on `main`: `static` (the pre-commit hooks other than the test hook, plus a `uv.lock` freshness check), `unit`, `snapshots` (Chromium on Linux), and `package`. That last job exists because every test imports the package from an editable install with the test group present: it installs the built wheel into a clean environment on Linux, loads both JS assets, checks that every module the package imports — including imports inside functions — is installed, runs all three console scripts (including target-free, credential-free `job-pipeline integrate --help` outside the checkout, asserting no database is created), migrates a fresh database up, down, and up again, requires a single Alembic head, plans a `scan --dry-run --all`, and exercises `preview` plus both pipeline stage dry runs against the migrated database. CI holds no secrets and must stay that way — the suite is designed to pass without `OPENAI_API_KEY`, and a live agent run is never a merge gate. The ruleset on `main` requires only the `ci-ok` aggregate (plus `pr-title`), so a job can be added or renamed without touching it. Never put `paths:` filters on that workflow: a required check whose workflow is skipped never reports, and the pull request waits forever. uv is pinned in the workflow to the version used locally; bump it there when upgrading uv.
