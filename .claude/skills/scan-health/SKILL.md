---
name: scan-health
description: Triage job-discovery scan results from the company_runs table - boards whose newest run failed, succeeded but stored zero URLs, dropped sharply, or is stuck in progress, plus boards never scanned. Use after a `job-discovery scan`, or when the user asks how a scan went, which boards broke or need re-running, or why a board's URLs disappeared. A scan exits 0 even when boards fail, so its exit code says nothing about board health.
allowed-tools: Bash(uv run --quiet --project * python */scripts/scan_health.py*)
---

# Scan health

!`uv run --quiet --project "${CLAUDE_PROJECT_DIR}" python "${CLAUDE_PROJECT_DIR}/scripts/scan_health.py"`

The report above is the newest run of every board in `company_runs`, read
from the database without writing it. If it reads
`[shell command execution disabled by policy]`, run
`uv run python scripts/scan_health.py` yourself. For a scan that used
`--database PATH` or a non-default `--timeout-seconds`, run the script again
with the same flags, because the report above uses the defaults.

## Triage, worst first

1. **Succeeded with zero URLs stored.** A success replaces the board's URL
   set, so a wrong zero has already deleted the previous URLs. Zero after an
   earlier nonzero success is a regression until proven otherwise. Zero with
   no earlier success can be a board with no postings in the target region:
   confirm it once before trusting it.
2. **Sharp drop.** The same replacement made the smaller set current. Usual
   causes: pagination stopped early (C7), the URL filter was undone by the
   agent (C11), or the agent wandered onto a posting page (Deloitte's
   plausible count of 1).
3. **Failed.** The error line says why. The board keeps its previous URLs,
   and because freshness counts successes only, the next scan retries it.
4. **Stuck in progress.** A scan was killed mid-run. The board is eligible
   again on the next scan, and the reaper closes the abandoned row once the
   timeout has passed. Never edit rows by hand.
5. **Running now.** A scan may still be live. Check before starting another
   scan of the same boards.

To investigate one board, reproduce it alone with the handle the report
gives: `uv run job-discovery integrate -c "<handle>"`. For a question about
what the board's live page renders, hand it to the `board-investigator`
subagent, which keeps browser output out of this session. When the report says no
handle resolves, give the user the board's slug and ask how to select it.
Diagnose with the `integrate-company` skill's `references/debugging-playbook.md`,
and classify a suspected blocker against its `references/blocker-classes.md`.

## Report to the user

Lead with what needs action, worst bucket first: each board, its bucket, the
evidence from the report (error line, before and after counts), the likely
cause, and the next command. Then one line with the healthy count and how many
catalog boards were never scanned. Skip empty buckets.

## Guardrails

- Read-only. Never edit `company_runs`, `job_urls`, or the database file, and
  never adjust a count to match an expectation.
- Ask before running any scan or integration. DOM boards open Chromium and
  call a paid model; propose the command instead.
  `uv run job-discovery scan --dry-run ...` is free and writes nothing.
- Prefer `integrate` for diagnosis: it reproduces one board without writing
  the database, while a re-scan replaces the board's stored URLs.
