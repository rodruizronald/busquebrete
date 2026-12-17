---
paths:
  - ".github/**"
  - ".pre-commit-config.yaml"
  - "pyproject.toml"
  - "uv.lock"
  - ".claude/settings.json"
  - ".claude/hooks/**"
  - ".claude/skills/create-pr/**"
  - "tests/unit/test_pr_context.py"
  - ".claude/agents/**"
  - ".mcp.json"
---

# Pre-commit hooks, CI, and the Claude Code harness

Pre-commit gates: ruff, mypy, and the full test suite runs on any change under `src/`, `migrations/`, `scripts/`, `tests/`, `.claude/skills/`, `.claude/hooks/`, or `.claude/agents/`, and on any change to `.claude/settings.json`, `.mcp.json`, `pyproject.toml`, or `uv.lock`. The trigger covers the whole package rather than a couple of subpackages because anything narrower silently exempts the rest: while it named only `extraction` and `domain`, a code-only change to `cli/`, `batch/`, or `persistence/` ran no tests at all. The ruff and mypy hooks run through `uv run`, so they use the versions pinned in `uv.lock` — the same ones the commands above and CI use — and the mypy hook checks the whole `files` set in `pyproject.toml` rather than only the staged files, so a green `uv run mypy` means the hook passes too.

CI (`.github/workflows/ci.yml`) runs on every pull request and on `main`: `static` (the pre-commit hooks other than the test hook, plus a `uv.lock` freshness check), `unit`, `snapshots` (Chromium on Linux), and `package`. That last job exists because every test imports the package from an editable install with the test group present: it installs the built wheel into a clean environment on Linux, loads both JS assets, checks that every module the package imports — including imports inside functions — is installed, runs all three console scripts (including target-free, credential-free `job-pipeline integrate --help` outside the checkout, asserting no database is created), migrates a fresh database up, down, and up again, requires a single Alembic head, plans a `scan --dry-run --all`, and exercises `preview` plus both pipeline stage dry runs against the migrated database. CI holds no secrets and must stay that way — the suite is designed to pass without `OPENAI_API_KEY`, and a live agent run is never a merge gate. The ruleset on `main` requires only the `ci-ok` aggregate (plus `pr-title`), so a job can be added or renamed without touching it. Never put `paths:` filters on that workflow: a required check whose workflow is skipped never reports, and the pull request waits forever. uv is pinned in the workflow to the version used locally; bump it there when upgrading uv.

## Opening a pull request (`create-pr`)

The `create-pr` skill is the pull-request workflow: recap, docs sync, gates, push, `gh pr create`. Its `scripts/pr_context.py` is read-only and diffs the branch, uncommitted and untracked work included, against the merge base with `origin/main`. Tests are required when a changed path matches the `files:` pattern of the `snapshot-regression` hook, read from `.pre-commit-config.yaml` so the two cannot drift, or when any changed file is not Markdown; a deletion counts, although pre-commit skips it. Doc leads are the rule files whose `paths:` match a change, new `src/`, `scripts/`, or `migrations/` files no rule covers, and tracked Markdown outside `tests/fixtures/` that mentions a changed non-Markdown path or any deleted or renamed path (flagged `STALE`). "Pushed" means `origin` has a branch of the same name; a configured upstream proves nothing, since `git worktree add -b X origin/main` tracks `main`. Because the full suite takes minutes, a commit whose pre-commit run passed the test hook counts as the test run when nothing changed afterward. `tests/unit/test_pr_context.py` pins the script to the real config and rules.

## Claude Code harness (`.claude/settings.json`)

`.claude/settings.json` is the shared Claude Code configuration; personal overrides go in the gitignored `.claude/settings.local.json`. It moves into the harness the rules above that need no commit to enforce:

- `attribution.commit` is empty, so Claude Code adds no `Co-Authored-By` trailer to the subject-only commit rule.
- `permissions.deny` refuses reading `.env` and `.env.local`, and any `git commit` naming `--no-verify`; deny rules win in every permission mode. Force-pushes are `ask`, not deny: a rebased feature branch needs one, and the `main` ruleset already refuses them server-side.
- `permissions.allow` pre-approves the test, lint, type-check, and read-only commands, so they never prompt in any mode.
- `.claude/hooks/guard_bash.py` (PreToolUse, `Bash`) denies a commit whose message breaks the `pr-title` convention or that bypasses the hooks (`--no-verify`, `-n`, `SKIP=`, `core.hooksPath`), and any command naming `.env`. Its denial reason reaches Claude, which corrects the command and retries. It is a guard rail against mistakes, not a sandbox: `python -c`, `eval`, or a script can still read `.env`.
- `.claude/hooks/ruff_after_edit.py` (PostToolUse, `Edit|Write`) runs the pre-commit ruff entries on the edited Python file, leaving F401 and F841 unfixed so a multi-step edit keeps an import it is about to use. It never blocks.

`tests/unit/test_claude_hooks.py` pins the subject regex to `pr-title.yml`, the ruff commands to `.pre-commit-config.yaml`, and the settings wiring to the hook files, so changing one side alone fails. Both hooks run under the machine's `python3 -I` rather than `uv run`, to keep the cost of every tool call low, so they use only the standard library.

## Subagents

Browser work runs only in two subagents; the main session has no browser server, and `.mcp.json` must not define one. `board-investigator` (`.claude/agents/board-investigator.md`) investigates a board's live page for company integration. `posting-observer` (`.claude/agents/posting-observer.md`) selects a posting and records the browser reference for posting validation: it extracts title, location, and description with JavaScript in the page and saves the result through `browser_evaluate`'s `filename`, so the reference is never retyped by a model. Each defines Playwright MCP inline, so the server connects only while that agent runs and its snapshots stay in the agent's context. Both pin the same `@playwright/mcp` version, never `@latest`, with `--isolated` (an in-memory browser profile) and no extra capabilities. Bump them together.

They read untrusted pages, and the server also offers `browser_run_code_unsafe` (arbitrary JavaScript in the server process, which nothing gates), local-file upload and drop, and file saves anywhere in the workspace, which is this repository. So each agent lists its browser tools explicitly, never `mcp__playwright__*`, and `.claude/hooks/browser_guard.py` denies any other browser tool, any `filename` outside `.playwright-mcp/`, and any non-http(s) URL, failing closed. `board-investigator`'s Bash is also an allowlist, enforced by `.claude/hooks/investigator_bash.py` (probe, ground-truth script, `curl` GETs of one URL, text filters). `posting-observer` has no Bash.

`invariant-reviewer` (`.claude/agents/invariant-reviewer.md`) reviews a diff against the cross-cutting invariants no test fully enforces; `create-pr` runs it before opening a pull request. Each invariant it checks names the doc that owns the contract. It cannot change what it reviews: no edit tools, and Bash limited by `.claude/hooks/reviewer_bash.py` to read-only git (no `--output`, `--ext-diff`, pager, or option before the subcommand other than `--no-pager`).

Every allowlist hook reuses `guard_bash.py`'s tokenizer. `tests/unit/test_browsing_agents.py`, `test_browser_guard.py`, `test_board_investigator.py`, and `test_invariant_reviewer.py` pin the tool lists, the shared MCP pin, the absence of a main-session browser server, each hook's allow and deny cases, and that every command an agent's prompt gives passes that agent's own hook.
