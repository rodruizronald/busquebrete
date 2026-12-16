---
paths:
  - "src/job_pipeline/*.py"
  - "src/job_pipeline/cli/**"
  - "src/job_pipeline/runner/**"
  - "src/job_pipeline/persistence/**"
  - "tests/unit/test_pipeline_*.py"
---

# Pipeline lifecycle, stage commands, and diagnostics

## Stage commands

`preview` reports eligibility work, extraction backlog, in-progress jobs, and terminal dispositions. Each stage's would-process count is capped by `--limit`; `--by-company` repeats the sections. `--no-observe` reads a transactionally consistent SQLite online backup, never separate database/WAL copies.

Both stage dry runs reuse preview without HTTP, browser, or model clients or provider credentials. `eligibility --dry-run` observes and may create jobs or update sources and last-seen timestamps. `extraction --dry-run` does not observe or write rows. Neither reaps attempts or creates pipeline runs.

`reprocess` requires an audit reason and restarts explicit jobs, or one company's unknown jobs, from `fetch`, `eligibility`, or `extraction`, preserving history and invalidating downstream current records. From `fetch` or `eligibility` it stops ready; from `extraction` it only extracts. Explicit jobs may be outside the snapshot; completing their second stage then requires `reprocess --from-phase extraction`, not ordinary extraction. `--json-output DIR` is accepted by `extraction` and `reprocess`, not `eligibility`; extraction rejects HTTP/browser concurrency flags. `show` prints audit metadata and accepted results, labels attempts in the current stage, and shows each attempt's `run_stage` and `run_trigger`, never stored posting bodies.

## Job lifecycle

Pipeline models share discovery's `Base` and one Alembic chain. Their company foreign key uses `RESTRICT` so durable processing history cannot disappear with a catalog edit. Statuses are `new`, `ready_for_extraction`, `in_progress`, `retry`, `completed_eligible`, `completed_ineligible`, `unknown`, `unavailable`, `failed`, and `merged`. Ordinary commands skip terminal statuses; unknown stays terminal unless explicitly reprocessed.

Eligibility syncs the catalog, observes discovery URLs into logical jobs, and claims current-snapshot `new` jobs or due retries at `fetch`/`eligibility`. Its atomic hand-off stores or re-verifies the eligible decision, finishes the attempt as `ready_for_extraction`, releases the lease, and resets `attempt_count` to 0. Extraction claims current-snapshot ready jobs or due retries at `extraction`; it never fetches, decides eligibility, observes, syncs the catalog, or constructs HTTP/browser resources.

Extraction reads snapshot membership without writing it, resolving merged aliases through their canonical chains and omitting unobserved URLs. Out-of-snapshot ready jobs remain ready. Missing current content, a missing or non-eligible current decision, or a decision on different content immediately makes extraction `failed` with `missing_checkpoint`, without a model call or retry.

`attempt_count` counts attempts in the current stage, not lifetime history. Each stage defaults to three attempts (`internal` failures at most two), with one-day then two-day retry delays, resuming from `next_phase`. Hand-off gives extraction a fresh budget. Runs use `eligibility|extraction` with `scheduled|reprocess`.

`current_attempt_id` is the ownership lease: phase advances, checkpoints, merges, and releases verify the active attempt so stale workers cannot overwrite newer state. Every production stage-ending transition commits the job change, lease release, and attempt finish together, so every unfinished attempt is the current lease of an `in_progress` job. Content, accepted eligibility, and accepted extraction are durable checkpoints; recovery needs no external file. Startup reaping closes only stale unfinished attempts still leasing `in_progress` jobs, marks them `interrupted`, and makes the jobs due for retry. Reaping is scoped by `next_phase`, not selection or the original run stage: eligibility owns `fetch`/`eligibility`, extraction owns `extraction`.

`--timeout-seconds` bounds each active network or model step after acquiring its slot, never slot wait time. Eligibility claims at most `http_concurrency + model_concurrency` jobs; extraction at most `model_concurrency`. Both stages reap after four timeouts (`STALE_ATTEMPT_PHASES`); eligibility holds at most three timed steps and extraction one. Ctrl-C unwinds resources and exits 130; a later invocation of the owning stage recovers stale work. Individual job failures exit 0.

Different stages can overlap, but snapshot reads and observation are not one cross-company transaction, so concurrent scans or observation can change a planner's view. Claims guard against duplicate ownership. Ceilings are per invocation, not global; avoid same-stage overlap with different timeouts because a shorter stale bound can reap a live attempt.

Duplicate merging is conservative because a merge cannot be undone from the CLI. A JSON-LD requisition id counts only when it is the `PropertyValue` `value` (never the organization `name`), exactly one other live job carries it, and the two titles agree, so a board that stamps every posting with one identifier never collapses into one job. The content fingerprint hashes the whole normalized text, not a prefix, so two roles behind a long shared preamble stay distinct. A duplicate another worker is processing is left for that worker. A redirect may land on a sibling subdomain or a known ATS host; anything else is off-site. Date and frame closure precedence are specified in `posting-acquisition.md`.

Each pipeline repository call gets its own short-lived session. Never hold a session across content acquisition or model calls, and never share one session between repository calls that own their transactions.

## Worker diagnostics and verbose output

`integrate`, `eligibility`, `extraction`, and `reprocess` accept repeatable `-v/--verbose`; `preview` and `show` do not. Integration's `-v` logs status/category/method/HTTP status/effective force/elapsed time per completed invocation; `-vv` adds safe attempt step/frame metadata, not worker identities or bodies. The following worker diagnostics apply to stage commands. Quiet configuration is a no-op, preserving default output, not resetting prior in-process logging. `-v` enables INFO worker outcomes plus one acquisition line per completed `acquire()` call (HTTP then render can mean two; checkpoint-only extraction means none). Fields include run/job/slug, last step/status/URL, method or failure, text/page characters, `frames=found/inspected/qualifying`, selected index, elapsed time, and safe reason. Inspected counts non-`over_limit` entries; qualifying counts `selected` plus `qualifying`. `-vv` adds per-step status/page characters/JSON-LD/timing and per-frame index/origin/outcome/characters, with sanitized element id/title capped at 60 characters.

Helpers are in `job_pipeline.runner.diagnostics`, not root `job_pipeline.diagnostics`, to preserve the unchanged layering graph. Configure only `job_pipeline`, with one named `job_pipeline.cli` handler resolving stderr at emit time and propagation enabled; do not touch root or third-party logger settings. Diagnostics create no files and do not change stdout. URLs retain HTTP(S) scheme/host/optional port/path only; strip userinfo/query/fragment and replace invalid URLs with `<unparseable-url>`. Messages retain the first line, redact embedded URLs and recognized credential patterns, collapse whitespace, and truncate (200 by default, 4096 in the handler); exception/stack payloads are removed. Acquisition reasons use fixed known messages or category-only fallback. Never log posting bodies, HTML, model I/O, or credentials. Visible paths/labels and independently configured propagated handlers mean this is not arbitrary-secret detection.
