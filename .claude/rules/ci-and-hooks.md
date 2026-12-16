---
paths:
  - ".github/**"
  - ".pre-commit-config.yaml"
  - "pyproject.toml"
  - "uv.lock"
  - ".claude/settings.json"
  - ".claude/hooks/**"
---

# Pre-commit hooks, CI, and the Claude Code harness

Pre-commit gates: ruff, mypy, and the full test suite runs on any change under `src/`, `migrations/`, `scripts/`, `tests/`, `.claude/skills/`, or `.claude/hooks/`, and on any change to `.claude/settings.json`, `pyproject.toml`, or `uv.lock`. The trigger covers the whole package rather than a couple of subpackages because anything narrower silently exempts the rest: while it named only `extraction` and `domain`, a code-only change to `cli/`, `batch/`, or `persistence/` ran no tests at all. The ruff and mypy hooks run through `uv run`, so they use the versions pinned in `uv.lock` — the same ones the commands above and CI use — and the mypy hook checks the whole `files` set in `pyproject.toml` rather than only the staged files, so a green `uv run mypy` means the hook passes too.

CI (`.github/workflows/ci.yml`) runs on every pull request and on `main`: `static` (the pre-commit hooks other than the test hook, plus a `uv.lock` freshness check), `unit`, `snapshots` (Chromium on Linux), and `package`. That last job exists because every test imports the package from an editable install with the test group present: it installs the built wheel into a clean environment on Linux, loads both JS assets, checks that every module the package imports — including imports inside functions — is installed, runs all three console scripts (including target-free, credential-free `job-pipeline integrate --help` outside the checkout, asserting no database is created), migrates a fresh database up, down, and up again, requires a single Alembic head, plans a `scan --dry-run --all`, and exercises `preview` plus both pipeline stage dry runs against the migrated database. CI holds no secrets and must stay that way — the suite is designed to pass without `OPENAI_API_KEY`, and a live agent run is never a merge gate. The ruleset on `main` requires only the `ci-ok` aggregate (plus `pr-title`), so a job can be added or renamed without touching it. Never put `paths:` filters on that workflow: a required check whose workflow is skipped never reports, and the pull request waits forever. uv is pinned in the workflow to the version used locally; bump it there when upgrading uv.

## Claude Code harness (`.claude/settings.json`)

`.claude/settings.json` is the shared Claude Code configuration; personal overrides go in the gitignored `.claude/settings.local.json`. It moves into the harness the rules above that need no commit to enforce:

- `attribution.commit` is empty, so Claude Code adds no `Co-Authored-By` trailer to the subject-only commit rule.
- `permissions.deny` refuses reading `.env` and `.env.local`, and any `git commit` naming `--no-verify`; deny rules win in every permission mode. Force-pushes are `ask`, not deny: a rebased feature branch needs one, and the `main` ruleset already refuses them server-side.
- `permissions.allow` pre-approves the test, lint, type-check, and read-only commands, so they never prompt in any mode.
- `.claude/hooks/guard_bash.py` (PreToolUse, `Bash`) denies a commit whose message breaks the `pr-title` convention or that bypasses the hooks (`--no-verify`, `-n`, `SKIP=`, `core.hooksPath`), and any command naming `.env`. Its denial reason reaches Claude, which corrects the command and retries. It is a guard rail against mistakes, not a sandbox: `python -c`, `eval`, or a script can still read `.env`.
- `.claude/hooks/ruff_after_edit.py` (PostToolUse, `Edit|Write`) runs the pre-commit ruff entries on the edited Python file, leaving F401 and F841 unfixed so a multi-step edit keeps an import it is about to use. It never blocks.

`tests/unit/test_claude_hooks.py` pins the subject regex to `pr-title.yml`, the ruff commands to `.pre-commit-config.yaml`, and the settings wiring to the hook files, so changing one side alone fails. Both hooks run under the machine's `python3 -I` rather than `uv run`, to keep the cost of every tool call low, so they use only the standard library.
