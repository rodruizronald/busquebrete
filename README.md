# Job Discovery

Answers one question a few times a week: **what job postings are open right
now**, across a corpus of real company career sites, and which of them a
Costa Rica-based candidate should follow up on.

The work splits into two halves that share one SQLite database:

1. **Discovery** (`job_discovery`) finds the current posting URLs on each
   career board.
2. **Posting processing** (`job_pipeline`) fetches each posting, decides with
   one model call whether it is eligible, and extracts structured facts from
   the eligible ones.

The project is pre-production and runs on one machine. Its data is
disposable, so a design is replaced outright instead of kept compatible.

## How it works

```
catalog/companies.py
        │
        ▼
job-discovery scan ─────────► job_urls             what is open now
        │
        ▼
job-pipeline eligibility ───► decision + evidence  fetch, then one model call
        │ (eligible only)
        ▼
job-pipeline extraction ────► structured facts
```

**Discovery** rests on one split: navigation is non-deterministic, extraction
is deterministic. Where a board needs clicking (a region filter, lazy-loaded
listings), a [`browser-use`](https://github.com/browser-use/browser-use) agent
does it. The agent never decides what counts as a job. A JavaScript matcher
running in the page collects the same-origin links whose path matches a prefix
derived from the company's `sample_job_url`. Every count is auditable, and the
matcher is regression-tested offline. Six of the seven strategies skip the
browser and query the ATS API behind the board.

**Eligibility** returns a decision, a reason, and quoted evidence. Every quote
must occur word for word in the posting, or the answer is rejected.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the design and why.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev                  # runtime + dev tooling
uv sync --group test                 # pytest, pytest-playwright, respx
uv run playwright install chromium   # agent runs and snapshot tests
cp .env.example .env                 # then add OPENAI_API_KEY
uv run alembic upgrade head          # create data/job-discovery.db
```

`OPENAI_API_KEY` is needed only for agent-driven discovery and live model
commands (`eligibility`, `extraction`, `reprocess`). Tests, dry runs,
`preview`, `show`, and API strategies need no key. Set `JOB_DISCOVERY_DB` to
move the database.

## Usage

### Discover jobs

```bash
uv run job-discovery integrate -c akurey        # one board, writes JSON to ./output/
uv run job-discovery integrate -c gap --headed  # watch the browser
uv run job-discovery scan --dry-run --all       # plan a scan, write nothing
uv run job-discovery scan --all                 # whole corpus into SQLite
```

`integrate` onboards and debugs one board at a time (`job-agent-lab` is an
alias). `scan` runs the corpus concurrently and stores the current URL set. A
scan needs an explicit selection, skips boards that succeeded in the last 20
hours (`--force` overrides), and exits 0 even when some boards fail. Board
health lives in the database:

```bash
sqlite3 data/job-discovery.db 'select company_slug, status, url_count, error_message from company_runs where batch_id = (select max(batch_id) from company_runs)'
```

A successful run with zero URLs is the line worth investigating.

### Process postings

```bash
uv run job-pipeline preview --all --by-company  # what each stage would do
uv run job-pipeline eligibility --all
uv run job-pipeline extraction --all
uv run job-pipeline show --job 42               # decision, evidence, attempts
uv run job-pipeline reprocess --job 42 --from-phase eligibility --reason "policy change"
```

Each stage claims work, retries failures with backoff, and resumes safely
after a crash or Ctrl-C. Changing the prompt or model never re-decides old
jobs on its own; use `reprocess`. Audit queries live in
`scripts/pipeline_queries.sql`.

### Back up

The discovery snapshot and the pipeline history share one file:

```bash
cp data/job-discovery.db "data/job-discovery-$(date +%Y%m%d).db"
```

A scan can rebuild the URL snapshot, but not the processing history.

## Adding a new company

Companies are onboarded through the `integrate-company` agent skill, not by
editing the catalog by hand. Append an entry to the tracked
`new-companies.json` queue (schema in `new-companies.example.json`):

```json
{
  "name": "<Company Name>",
  "aliases": [],
  "job_board_url": "https://<board-host>/<org>",
  "sample_job_url": "https://<board-host>/<org>/<some-posting-id>",
  "expected_jobs": null
}
```

`expected_jobs` is a count you take by hand from the board. The skill uses it
only to check the onboarding run and never copies it into the catalog or the
database. Then invoke the skill with the company name. It profiles the board,
runs it live, checks the count, freezes a regression fixture, runs the gates,
and commits the catalog entry with its fixture on a branch.

Posting content is validated separately by the `integrate-posting` skill,
which captures one posting with `job-pipeline integrate` and compares it with
what a browser shows.

## Development

```bash
uv run ruff format . && uv run ruff check . --fix
uv run mypy
uv run --group test pytest tests/          # full suite
uv run --group test pytest tests/unit/     # browser-free subset
uv run pre-commit install                  # optional git hooks
```

Changes reach `main` only through squash-merged pull requests. CI runs the
same gates as the hooks and needs no API keys. The `create-pr` skill opens a
PR: it recaps the change, updates the docs it affects, and runs the gates.

## Documentation

| Document | Covers |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | The design, its invariants, and the reasoning behind them |
| [docs/ELIGIBILITY_FLOW.md](docs/ELIGIBILITY_FLOW.md) | The eligibility policy, evaluation results, and known weaknesses |
| [docs/CVE_MITIGATION_LOG.md](docs/CVE_MITIGATION_LOG.md) | Dependency security findings |
| [`.claude/rules/`](.claude/rules/) | Detailed per-area contracts: CLI flags, lifecycle, acquisition, schema |
| [blocker-classes.md](.claude/skills/integrate-company/references/blocker-classes.md) | Site behaviours that resist extraction (C1–C24) |
