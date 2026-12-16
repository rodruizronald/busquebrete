# Job Discovery

`job-discovery` answers one question: **what job postings are open right now.** It
extracts job-posting URLs from a corpus of real career sites. Instead of brittle
CSS/XPath selectors per site, it drives a
[`browser-use`](https://github.com/browser-use/browser-use) agent (backed by an
OpenAI model via LiteLLM) to navigate a career page, apply location/region
filters, reveal all listings, and extract job posting URLs.

The design rests on one split: **navigation is non-deterministic, extraction is
deterministic.** The agent absorbs the variance in how sites present their
listings; a single JavaScript matcher decides what counts as a job link. That
keeps every count auditable, and it means matcher behaviour can be frozen and
regression-tested offline across the whole corpus in seconds.

Only one of the seven discovery strategies drives an agent. The other six talk
plain HTTP to the ATS or search platform backing the board.

Three sibling packages process discovered postings. `job_eligibility` exposes the
one-shot eligibility prompt, a strict four-field response (`decision`, `reason`,
`supporting_evidence`, `conflicting_evidence`), structural validation, and
word-level evidence grounding. `job_extractor` validates structured job facts,
while `job_pipeline` owns content acquisition, model calls, durable decisions,
history, and orchestration. Extraction runs only for jobs whose current decision
is eligible.

The project is pre-production and runs on one machine. Its data is disposable, so
a design is replaced outright instead of kept compatible: there are no version
tags, legacy columns, or upgrade paths.

> Origin: extracted from the `tw-data` pipeline's `tools/agent_poc/` PoC (HNT-5).

## How it works

Each company in the catalog supplies two URLs. The `job_board_url` is the listing
page the agent navigates to. The `sample_job_url` is any single job posting; its
path prefix (for example `/jobs` or `/apply`) is derived to identify which links
on the board are real jobs.

The agent does the messy UI work of filtering, scrolling, and revealing dynamic
content. A deterministic custom tool, `extract_job_links`, then runs in the
browser via `page.evaluate` and collects same-origin `<a>` tags matching the path
prefix, so the actual link extraction is exact rather than LLM-guessed.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev                  # install deps (incl. dev tooling)
uv sync --group test                 # pytest, pytest-playwright, respx
uv run playwright install chromium   # browser for browser-use and snapshot tests
cp .env.example .env                 # then add your OPENAI_API_KEY
```

`OPENAI_API_KEY` is required for live discovery agent runs and for pipeline
`eligibility`, `extraction`, or `reprocess` commands that select an OpenAI model.
Anthropic pipeline models require `ANTHROPIC_API_KEY`. Both stage dry runs,
`integrate`, `preview`, `show`, tests, offline `ReplayCaller` and evaluator replay, API
discovery strategies, and `pre_filter_urls` companies need no provider key.
`scripts/evaluate_leaf.py --record` and `scripts/replay_eligibility.py run` need a
provider key only when a required artifact is missing and a live call is needed.
`scripts/evaluate_leaf.py --reasoning-effort LEVEL` evaluates a reasoning model:
the caller sends that effort instead of `temperature=0`, and recordings, reason
reviews, and freeze records are bound to the effort as a separate candidate.
The pipeline's `eligibility`, `extraction`, and `reprocess` commands accept the same
option, for example `job-pipeline eligibility --all -m gpt-5.4-mini-2026-03-17
--reasoning-effort medium`, and record it on the run and each attempt (null means
`temperature=0`). Eligibility defaults to `gpt-5.4-mini-2026-03-17` at `medium`
effort; an explicit `--model` drops that default effort. Extraction defaults to
`gpt-4.1-mini` with no effort.

## Usage

Three console scripts are installed. `job-discovery` is the discovery dispatcher,
`job-agent-lab` is its permanent integrate alias, and `job-pipeline` is the
posting-processing dispatcher.

```bash
# Run every company in src/job_discovery/catalog/companies.py
uv run job-agent-lab

# Single company (matched by alias, then acronym, then substring)
uv run job-agent-lab --company akurey

# Watch the browser, pick a model, cap steps
uv run job-agent-lab --company gap --headed --model gpt-4o --max-steps 25

# The same run through the dispatcher
uv run job-discovery integrate -c akurey
```

Results are written as timestamped JSON to `./output/` and a summary is printed
to the console reporting jobs found, elapsed time, agent steps, completion, and
errors. There is no verdict field or `--strict` mode. Onboarding compares the
saved report with queue evidence externally.

### Running a scan

The commands above onboard and debug one board at a time. `job-discovery scan` is
the operational counterpart: it invokes the internal batch scheduler to run the
corpus concurrently and writes the current job-URL set to a SQLite database,
which is the artifact that answers the question at the top of this file.

Apply the migrations before the first scan. Pointing at a path that does not
exist creates an empty database quite happily, so the scan checks the schema
first and names the tables it is missing rather than failing part-way through.
The database defaults to `data/job-discovery.db`; set the `JOB_DISCOVERY_DB` shell variable
to move it, and both the scan and Alembic will follow. `--database PATH` moves a
single scan instead, in which case migrate that file with
`JOB_DISCOVERY_DB=PATH uv run alembic upgrade head`.

```bash
uv run alembic upgrade head                     # once, and after any schema change
uv run job-discovery scan --dry-run --all        # plan only, writes nothing
uv run job-discovery scan -c speechify -c cloudbeds  # two named boards
uv run job-discovery scan --all                  # the whole corpus
```

A selection is always required. There is no bare `job-discovery scan` meaning
"everything", because a full scan drives hundreds of boards and most of them
cost a real browser and a paid model, so the whole corpus has to be asked for
by name. Handles resolve exactly as they do for `integrate`, and an unknown one
aborts before any work starts.

Start with `--dry-run` whenever a scan behaves unexpectedly. It prints which
companies would run, which are skipped because they already succeeded recently,
and the concurrency ceilings, without writing anything at all.

Companies that succeeded inside the freshness window are skipped, so re-running
after a partial failure retries only what is owed, and `--force` ignores the
window. A board that failed is recorded as a failure in the database rather
than signalled through the exit code, so a scan that ran to completion exits
zero even when some of its boards did not succeed.

One query answers the product question, and the run history beside it is where
to look when a count seems wrong:

```bash
sqlite3 data/job-discovery.db 'select company_slug, url from job_urls order by company_slug'
sqlite3 data/job-discovery.db 'select company_slug, status, url_count, error_message, started_at, finished_at from company_runs'
```

### Reviewing posting acquisition

`job-discovery integrate` validates listing-URL discovery; `job-pipeline integrate`
captures one explicit posting through eligibility's shared acquisition service.
It performs no model calls, credential loading, database work, or observation.
The six pipeline subcommands are `integrate`, `preview`, `eligibility`,
`extraction`, `reprocess`, and `show`.

The separate `integrate-posting` skill accepts an existing catalog company name,
uses Playwright to select a current posting from its board, and compares captured
content with an independent browser-visible reference. No operator URL, context,
or mandatory human approval is required; explicit overrides are honored and the
skill defaults to `browser-fallback`. Complete discovery onboarding separately if
needed; do not blindly use `sample_job_url` or consume `new-companies.json`.

The skill lives in `.claude/skills/integrate-posting/`, with a test protecting
its separation from discovery onboarding.

***Example: capture a selected posting.*** The skill supplies these CLI arguments
from its Playwright selection; the target must be a public HTTP(S) URL and the
output directory must not already exist.

```bash
uv run job-pipeline integrate -c "<handle>" --url "<public-http(s)-posting-url>" \
  --output "output/acquisition/<new-case>" --context browser-fallback
```

Required flags are `-c/--company HANDLE`, `--url`, `--output`, and
`--context {http-only,browser-fallback,forced-render}`. Optional flags are
`--timeout-seconds N` (positive integer, default 180), repeatable `-v/--verbose`,
and `-h/--help`. There are no model, database, approval, or overwrite flags.
`-v` reports each completed acquisition invocation; `-vv` adds safe step/frame
metadata. Terminal output never includes posting bodies or HTML.

`http-only` has no browser. `browser-fallback` provisions a browser but first
tries HTTP; only `empty_content` triggers a second, forced-rendered invocation,
including another HTTP fetch. `forced-render` starts with that forced invocation;
it still fetches HTTP and cannot bypass HTTP failures. Each invocation has its
own timeout after acquiring slots; target-validation preflight is also timed.
Parity requires equivalent browser availability and effective force state, not
just the same company. `scripts/probe_posting.py` and `scripts/capture_posting.py`
call the lower-level ladder directly, so they are diagnostics, not proof of
production orchestration parity.

Exit 0 means `pending_review`, not approval. Exit 1 distinguishes
`startup_failed`, `acquisition_failed`, `secret_refusal`, and `publication_error`;
invalid inputs and preflight destination conflicts exit 2. Ctrl-C prints
`Interrupted.` and exits 130 without durable work to reap. An acquisition failure
can publish metadata-only diagnostics when publication succeeds. Artifact refusal
is not acquisition failure: secret-pattern detection or filesystem publication
can refuse an otherwise successful acquisition.

Successful bundles contain `page.html`, `content.txt`, `meta.json`, `review.json`,
and `frame.html` only when selected. Publication scans all payloads for recognized
secrets; this is refusal, not sanitization or a guarantee of secret-free HTML.
It stages a complete bundle and uses a cooperative sibling `.<name>.lock`,
refusing existing destinations (including empty directories and symlinks) rather
than overwriting. After an uncatchable kill, recovery is manual: ensure no writer
is running before removing an abandoned lock. Never auto-remove locks; hostile
parent-directory mutation is outside this guarantee.

The CLI's `pending_review` label remains capture-only; the skill continues to a
final automated success or failure without requiring human review. It checks the
title, location (or confirmed source absence), all original headings, and complete
description passages against the browser reference. Order, heading placement, and
formatting differences are nonblocking when all original content is present.

Success requires a tracked snapshot under `tests/fixtures/acquisition/<slug>/<case>/`
and passing integrity/replay tests. The harness accepts human-approved records or
explicit automated validation with `human_approval=false`, a full `reference.json`,
and required passages covering that reference in any order. GAP's live automated
check preserved all original text and headings; accepted order differences and its
snapshot are recorded at
`tests/fixtures/acquisition/growth_acceleration_partners/senior_databricks_apps_full_stack_engineer/`.
This is not human approval or company-wide coverage.

`Company.job_posting_check` is catalog-only metadata with type
`Literal["unchecked", "passed", "failed"]`, defaulting to `unchecked`. The skill
sets `passed` only after complete comparison, snapshot, and tests, or `failed` for
failed/inconclusive checks. It adds no database field or runtime gate and does not
change `integrate-company`. Record schemas, digests, and frozen selection replay
are documented in
[ELIGIBILITY_FLOW.md](docs/ELIGIBILITY_FLOW.md#manual-acquisition-review).

### Daily processing workflow

Run the stages separately, inspecting the extraction backlog between them:

```bash
uv run alembic upgrade head
uv run job-discovery scan --all
uv run job-pipeline preview --all --by-company
uv run job-pipeline eligibility --all
uv run job-pipeline preview --all --by-company
uv run job-pipeline extraction --all
uv run python scripts/verify_grounding.py
uv run python scripts/replay_eligibility.py run --run RUN_ID --label BASELINE
```

`eligibility` observes selected discovery URLs, acquires content, and makes one
model call (`gpt-5.4-mini-2026-03-17` at medium reasoning effort by default) that
reads the complete posting and returns the decision, a one-line reason,
supporting evidence, and conflicting evidence. Only the canonical
missing-information `unknown` may cite no evidence; every other response needs at
least one supporting excerpt. An excerpt is accepted when its words occur in the
posting as one unbroken run of whole words in the same order. Case, punctuation,
symbols, and whitespace are ignored, so an added period or a dropped list dash
does not reject a correct quote; paraphrases, reordered text, partial words, and
text stitched from separate passages are rejected. An excerpt cited in both
buckets is rejected, and repeats inside one bucket are merged. The stored evidence
is the posting's own text for the matched span. The decision, reason, both
evidence buckets, and the automatic prompt hash persist atomically with the
attempt finish and job transition; an eligible decision finishes as
`ready_for_extraction`, releases the lease, and gives extraction a fresh attempt
budget. A decision is reused instead of calling the model only when it is current
for the same content and prompt hash.

Grounding proves that each quote exists, not that the model read it correctly.
The model authors the semantic judgment; semantic quality is established by
reviewed evidence obligations, five-replay evaluation, and manual reason review,
not by runtime checks.

`extraction` processes current-snapshot `ready_for_extraction` jobs and due
`retry` jobs at `extraction`. Snapshot membership is read-only and follows merged
aliases to their canonical jobs; it neither observes URLs nor syncs the catalog.
The command still writes run, attempt, and result history. It constructs no HTTP
client or browser and rejects their concurrency flags. `--json-output DIR` is
available on `extraction` and `reprocess`, not `eligibility`.

A ready job outside the snapshot stays ready until it reappears. Unobserved URLs
are omitted by extraction. Missing current content, a missing or non-eligible
current decision, or a decision on different content fails immediately with
`missing_checkpoint`, without a model call or retry.

`preview` reports eligibility work, extraction backlog, in-progress jobs, and
terminal dispositions, with separate would-process counts capped by `--limit`. `--no-observe` reads a transactionally consistent SQLite online-backup
snapshot without copying database or WAL files separately.

```bash
uv run job-pipeline eligibility --dry-run --all
uv run job-pipeline extraction --dry-run --all
```

`eligibility --dry-run` observes and may create jobs or update sources and
last-seen timestamps. `extraction --dry-run` does not observe or write rows.
Neither dry run reaps attempts or creates pipeline runs.

`attempt_count` counts attempts in the current stage, not lifetime attempts.
Each stage has three attempts by default; `internal` failures are capped at two.
Retry delays are one then two days by default, resuming from `next_phase`.
The eligibility hand-off gives extraction a fresh budget; historical attempts
remain intact, and migration does not reset existing extraction retries.

The active attempt is an ownership lease, so stale workers cannot overwrite a
newer owner. Startup reaping closes stale leased attempts as `interrupted` and
makes their jobs due for retry, scoped by `next_phase`: eligibility reaps only
`fetch`/`eligibility`, extraction only `extraction`, even outside the selection.
Both use `4 × --timeout-seconds` as the stale bound. A timeout bounds each active
network or model step, not waiting for its slot. Claimed jobs are capped at
`http_concurrency + model_concurrency` for eligibility and `model_concurrency`
for extraction. These ceilings are per invocation, not shared across processes.

Different stages can overlap, but there is no cross-company snapshot transaction:
a concurrent scan or eligibility observation can change what a planner sees.
Claims prevent duplicate ownership; avoid overlapping same-stage runs with
different timeouts, since the shorter stale bound can reap a live attempt.
Individual job failures still exit 0. Ctrl-C exits 130; recovery requires a later
invocation of the owning stage after its stale bound has passed.

`reprocess` requires an audit reason and preserves history. Starting from `fetch`
or `eligibility` stops at `ready_for_extraction`; then run `extraction`. Starting
from `extraction` uses stored checkpoints only. Explicit reprocessing can target
jobs outside the snapshot, but a subsequent ordinary extraction cannot; use
`reprocess --from-phase extraction` for that case. `show` prints audit metadata
and accepted results, including attempts in the current stage and each attempt's
`run_stage`/`run_trigger`, never stored posting bodies. Decision reasons and every
supporting and conflicting excerpt are redacted and truncated for display.

Live stage commands and `reprocess` load `.env` and preflight recognized provider
credentials before observing, preparing, or claiming work. Missing credentials
exit 2 without consuming work. Every run records `stage=eligibility|extraction`
and `trigger=scheduled|reprocess`. Audit and per-stage usage queries live in
`scripts/pipeline_queries.sql`.

There are no version tags. The eligibility prompt hash is an automatic
fingerprint of the prompt, input wrapper, and response schema: each decision
stores it, a decision is reused only under the same hash, and evaluation
recordings are tied to it. Changing the prompt, the grounding rules, or the model
never blocks the pipeline or re-decides jobs on its own; use
`reprocess --from-phase eligibility` for that. The prompt carries six synthetic
examples whose text occurs in no evaluation posting, which
`tests/unit/test_eligibility_prompt.py` enforces.

The eligibility model was chosen by evaluation on 24 development postings, 8
held-out postings, and a 51-posting blind set, five replays each.
`docs/ELIGIBILITY_FLOW.md` has the results, the gates, the known weaknesses, and
the next steps. It did not pass every blind gate and is used as a starting point.

### Operating discovery

The dataset answers what is open *right now*, so it is worth refreshing two or
three times a week rather than continuously. The default freshness window is 20
hours, which means a re-run on the same day costs nothing for boards that
already succeeded and retries only the ones that did not.

Expect the board count in `job_urls` to be lower than the number of companies in
the corpus. A board that stores no rows disappears from that table while still
having run successfully: the first full run covered 116 companies and 9 of them
stored nothing, leaving 1504 URLs across 107 boards. An empty result is a
successful run, not a failure, and `company_runs` is where to confirm which
reading applies.

Runtime health is observed state, not a comparison with onboarding evidence.
Inspect status, stored URL count, errors, and timestamps for the latest batch:

```bash
sqlite3 data/job-discovery.db 'select company_slug, status, url_count, error_message, started_at, finished_at from company_runs where batch_id = (select max(batch_id) from company_runs)'
```

A successful run with zero stored URLs is the line worth investigating. It may
mean the board emptied or that navigation never reached extraction; only a look
at the site tells which.

A full run of the current 116-company corpus takes about 16 minutes and peaks
around 8 GB of Chromium residency at the default ceiling of 4 concurrent
browser runs. Raising that ceiling costs proportionally more memory without
returning measurable throughput at this corpus size, so leave it alone unless
the corpus grows enough that boards genuinely queue for a slot. `docs/ARCHITECTURE.md`
records the measurements behind both ceilings.

Back up the database by copying the file. There is no export step because the
discovery snapshot and pipeline audit history share one SQLite file:

```bash
cp data/job-discovery.db "data/job-discovery-$(date +%Y%m%d).db"
```

A scan can rebuild the current discovery URL snapshot. It cannot recreate prior
pipeline content checkpoints, attempts, decisions, accepted results, or their
audit timestamps, so preserve backups when that history matters.

### Adding a new company

Companies are integrated through the tracked `new-companies.json` queue plus an
agent skill, not by editing the catalog directly. The skill reads from the queue,
measures unfiltered ground truth, runs the live integration, captures the exact
saved report path, machine-checks that report, captures a regression snapshot,
gates the quality checks, and commits the result. `integrate-company` remains the
original discovery-only workflow with unchanged completion criteria: it neither
runs nor requires posting acquisition. The separate `integrate-posting` skill
owns the acquisition review described above; listing counts and matcher snapshots
do not establish that posting text is complete.

`new-companies.json` is tracked in this repository;
`new-companies.example.json` documents its schema. If the queue file is missing,
restore it from git rather than creating an untracked personal copy:

```bash
git restore new-companies.json
```

Append one entry per company you want to integrate. Each entry has five fields.
Use `null` or angle-bracket placeholders for any value you cannot fill yet; the
skill refuses to start until they are all real. A blank entry looks like this:

```json
{
  "name": "<Company Name>",
  "aliases": [],
  "job_board_url": "https://<board-host>/<org>",
  "sample_job_url": "https://<board-host>/<org>/<some-posting-id>",
  "expected_jobs": null
}
```

The `expected_jobs` value is onboarding-only queue evidence: a nonnegative JSON
integer counted by a human. The skill keeps it in working context and compares
it externally with the saved live report, but never copies it into `Company`,
runtime reports, or the database. It is never adjusted to match observed
reality. The `aliases` list may stay empty unless the auto-derived handle is
awkward to type as `-c <handle>`.

Once at least one entry is filled in, invoke the `integrate-company` skill with
the company name or any alias. The skill handles ground-truth verification,
snapshot capture, the live agent run, the quality gates, and a single `feat:`
commit on its own branch covering `catalog/companies.py` plus the new snapshot
directory, ready to push as a pull request. On
success, it removes the entry from `new-companies.json`. That removal is a
tracked workflow change and should be staged with the integration when removing
the completed entry is the intended workflow.

## Development

```bash
uv run ruff format .                       # format
uv run ruff check . --fix                  # lint
uv run mypy                                # type-check
uv run --group test pytest tests/          # full suite
uv run --group test pytest tests/unit/     # browser-free subset
uv run pre-commit install                  # optional: git hooks
```

Changes reach `main` only through pull requests, which are squash-merged with
the PR title as the commit subject. CI (`.github/workflows/ci.yml`) runs the
same gates as the hooks, plus a check that the built wheel installs and runs,
and it must pass — along with a check that the PR title follows the commit
convention — before a pull request can merge.

Design documents live in `docs/`. `docs/ARCHITECTURE.md` holds the
big-picture map and the invariants. `CLAUDE.md` and the path-scoped
`.claude/rules/` files are the guidance for the AI assistant used on this repo. The site behaviours that resist extraction, referenced
as C1–C24 throughout the codebase, are classified in
`.claude/skills/integrate-company/references/blocker-classes.md`.
