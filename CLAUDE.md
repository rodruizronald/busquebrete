# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`job-discovery` answers one question a few times a week: **what job postings are open right now.** It extracts job-posting URLs from a corpus of real career sites, built around one decision — a `browser-use` agent (OpenAI model via LiteLLM) handles the non-deterministic UI work on a career page (filtering by region, revealing dynamic content) while the actual link extraction is **deterministic**: a JS matcher runs in the page and collects same-origin `<a>` tags whose path matches a prefix derived from each company's `sample_job_url`. Never replace the deterministic matcher with LLM-guessed link lists.

Only one of the seven registered strategies drives an agent at all. The other six are plain HTTP against the ATS or search platform backing the board, so "agent" names a mechanism inside `extraction/dom/`, not the system.

Two purposes share one core. The `integrate` CLI onboards and debugs one board at a time and writes a JSON artifact a human reviews before a catalog entry is committed; the `batch` scheduler runs the corpus concurrently and persists the current URL set. Both call the same `extract` coroutine with the same `RunContext`, which is what keeps the integration workflow meaningful as a correctness signal for scheduled runs.

Matcher semantics and adapter wire contracts are documented in `docs/ARCHITECTURE.md`, which also holds the architecture rationale; the known site blocker classes (C1–C24) are in `.claude/skills/integrate-company/references/blocker-classes.md`.

Job processing uses four package roots. `job_discovery` supplies the current URL snapshot. The dependency-free `job_eligibility` leaf exposes the one-shot eligibility prompt (five sections, six synthetic examples whose text occurs in no corpus posting), a strict four-field verdict schema (`decision`, `reason`, `supporting_evidence`, `conflicting_evidence`), structural validation, and word-level evidence grounding. `job_extractor` validates grounded extraction responses. `job_pipeline` owns identity, content acquisition, model calls, durable decisions, lifecycle, persistence, the runner, and the six `integrate`, `preview`, `eligibility`, `extraction`, `reprocess`, and `show` commands. The project is pre-production and has only ever run on one machine, so its data is disposable and a design is replaced outright instead of kept compatible: there are no version tags, legacy columns, upgrade paths, or history kept for its own sake. Eligibility runs `gpt-5.4-mini-2026-03-17` at medium reasoning effort; `docs/ELIGIBILITY_FLOW.md` records how it was evaluated (24 development, 8 held-out, and 51 blind postings), its known weaknesses, and next steps. Implemented code and offline tests are not evidence of live quality.

## Where the detail lives

This file holds only what applies to every task. Area-specific contracts live in `.claude/rules/`: each file's `paths:` frontmatter loads it automatically when you work with matching files. When you plan a change before opening any file, read the matching rule first.

| Rule | Loads for | Covers |
|---|---|---|
| `discovery-architecture.md` | `src/job_discovery/**` | components and shared kernel, the discovery layering table, strategy port, package layout |
| `discovery-boards.md` | discovery `extraction/`, `domain/`, `catalog/`, board capture scripts, `integrate-company` | per-company escape hatches, capture browser launch, adding a company |
| `discovery-scan-batch.md` | `batch/`, `cli/scan.py` | `job-discovery scan` surface and decisions, batch policy, worker, and scheduler |
| `persistence.md` | `migrations/`, both `persistence/` packages | the single Alembic revision, database path, discovery schema rules, pragmas, naive UTC |
| `pipeline-lifecycle.md` | `src/job_pipeline/` outside `content/` | `preview`, dry runs, `reprocess`, `show`, statuses, leases, retries, reaping, merging, diagnostics |
| `posting-acquisition.md` | `src/job_pipeline/content/`, posting capture scripts, `integrate-posting` | `job-pipeline integrate`, secret masking, acquisition harness, frames, title and header recovery |
| `model-leaves.md` | `src/job_eligibility/`, `src/job_extractor/`, evaluation scripts | grounding, evaluation corpora and gates, prompt hashes, model defaults, technology normalization |
| `testing.md` | `tests/**` | the two regression corpora, real-SQLite persistence tests, batch tests, the asyncio harness |
| `ci-and-hooks.md` | `.github/`, `.pre-commit-config.yaml`, `pyproject.toml`, `uv.lock`, `.claude/settings.json`, `.claude/hooks/`, `.claude/agents/`, `.mcp.json`, the `create-pr` skill | pre-commit trigger rationale, CI jobs, the `ci-ok` ruleset, Claude Code settings and hooks, the browsing and review subagents, their hooks, and the Playwright pin, how `create-pr` decides tests and doc leads |

## Commands

```bash
uv sync --extra dev                  # runtime + dev deps
uv sync --group test                 # pytest, pytest-playwright, respx
uv run playwright install chromium   # needed by live agent AND snapshot tests

uv run job-agent-lab                 # run all companies in the catalog
uv run job-agent-lab -c akurey       # one company (alias > acronym > substring match)
uv run job-agent-lab -c gap --headed --model gpt-4o --max-steps 25

uv run job-discovery --help               # dispatcher: integrate | scan
uv run job-discovery integrate -c akurey  # identical to the job-agent-lab form above

uv run job-pipeline --help
uv run job-pipeline preview --all --by-company
uv run job-pipeline eligibility --all
uv run job-pipeline eligibility -c golabs -v
uv run job-pipeline eligibility --all -m gpt-4.1-mini   # override the default model (drops the default effort)
uv run job-pipeline extraction --all
uv run job-pipeline reprocess --job 42 --reason "policy review"
uv run job-pipeline show --job 42
uv run python scripts/verify_grounding.py
uv run python scripts/replay_eligibility.py run --run RUN_ID --label BASELINE
sqlite3 data/job-discovery.db < scripts/pipeline_queries.sql

uv run ruff format . && uv run ruff check . --fix
uv run mypy                          # src, scripts, tests, migrations
uv run --group test pytest tests/                # full suite
uv run --group test pytest tests/unit/           # browser-free (schema, adapters, prompt)
uv run --group test pytest tests/snapshots/      # needs Chromium (frozen-DOM regression)
uv run --group test pytest tests/unit/test_coveo.py -k pagination   # single test
```

```bash
uv run alembic upgrade head                  # create or migrate data/job-discovery.db
uv run job-discovery scan --dry-run --all    # plan a scan; writes nothing
uv run python scripts/scan_health.py         # board health after a scan; read-only
```

Three console scripts are registered. `job-discovery` dispatches `integrate` and `scan`; `job-agent-lab` is the frozen integrate alias. `job-pipeline` implements six subcommands: `integrate`, `preview`, `eligibility`, `extraction`, `reprocess`, and `show`.

`OPENAI_API_KEY` in `.env` is required for live `strategy="dom"` discovery runs and for live pipeline `eligibility`, `extraction`, or `reprocess` with an OpenAI model. Anthropic models require `ANTHROPIC_API_KEY`. Pipeline model commands load `.env` and preflight recognized credentials before observing, preparing, or claiming work; missing credentials exit 2 without consuming work. `integrate`, both stage dry runs, `preview`, `show`, unit tests, snapshot tests, replay callers, API discovery strategies, and `pre_filter_urls` companies need no provider credential.

## Always-on rules

Changes reach `main` only through a pull request: commit on a branch, push it, and open one. The `create-pr` skill does this end to end: it recaps the change, brings the docs up to date with it, runs the gates when code changed, and opens the PR. The ruleset on `main` blocks direct pushes and force-pushes and allows only a squash merge, once `ci-ok` and `pr-title` pass and the branch is up to date with `main`. Never bypass the pre-commit hooks with `--no-verify`; if an auto-fixer modifies a file, re-stage and commit again.

Commit messages are a **single short sentence, 100 characters max** — subject line only, no body. Reasoning belongs in the code or the design docs, not in the commit message. The squash merge makes the PR title the commit subject on `main`, with no body, so the PR title follows the same rule — `pr-title` enforces a conventional-commit type and a length that still fits in 100 after GitHub appends ` (#N)`.

Pre-commit runs ruff, ruff format, mypy, and the full test suite; `ci-and-hooks.md` says exactly which changes trigger the tests. CI holds no secrets and must stay that way: the suite passes without `OPENAI_API_KEY`, and a live agent or model run is never a merge gate.

`.claude/settings.json` enforces part of this before a command runs: a PreToolUse hook denies commits that break the subject rule or bypass the hooks, and commands that read `.env`; a PostToolUse hook applies the ruff fixes after each Python edit. A denial's reason says what to fix: fix it and retry, never work around the hook.

Invariants that cut across areas, each specified in full in the rule named:

- Never log posting bodies, HTML, model I/O, or credentials (`pipeline-lifecycle.md`, `posting-acquisition.md`).
- Each repository call gets its own short-lived session; never hold one across content acquisition, a model call, or an `extract` await (`discovery-scan-batch.md`, `pipeline-lifecycle.md`).
- Every timestamp crossing the persistence boundary is naive UTC (`persistence.md`).
- Change the schema by editing the models and regenerating the single `0001` revision, never by adding an upgrade step (`persistence.md`).
- Layering allowlists in `tests/unit/test_layering.py` may only shrink; widening one is a deliberate edit that surfaces in review (`discovery-architecture.md`).

The `invariant-reviewer` subagent checks a diff against these and the other invariants no test fully enforces; `create-pr` runs it before opening a pull request.

## Architecture

### Four package roots

The root dependency table is enforced by `tests/unit/test_layering.py`:

```
job_pipeline    → job_eligibility, job_extractor,
                  job_discovery.domain, job_discovery.catalog,
                  job_discovery.persistence, job_discovery.settings
job_eligibility → nothing in the repository
job_extractor   → nothing in the repository
job_discovery   → neither leaf nor job_pipeline
```

`job_discovery` has its own internal layering table, enforced by the same test; see `discovery-architecture.md`.

## Adding a company or a posting

Discovery onboarding is the `integrate-company` skill, driven by the tracked `new-companies.json` queue; posting-content validation is the separate `integrate-posting` skill. Their boundaries and definitions of done are in `discovery-boards.md` and `posting-acquisition.md`. Browser work goes to subagents, never the main session, which has no browser server: `board-investigator` for a board's live page and `posting-observer` for posting selection and the browser reference.

## Conventions

- Python 3.12+, uv-managed. Ruff (line-length 88, double quotes, rules `E,F,I,W,UP,B,C4,SIM`); mypy strict (`disallow_untyped_defs`) — every function fully annotated.
- Import as `from job_discovery.X`; the package lives under `src/`.
- `extraction/dom/agent/prompt.py` and `tests/unit/test_prompt_render.py` are E501-exempt on purpose: prompt clauses and their golden copies are byte-exact single-line literals — never reflow them.
