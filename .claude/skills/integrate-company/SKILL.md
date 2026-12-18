---
name: integrate-company
description: Integrate one company into job-discovery's COMPANIES catalog and verify the saved live report against onboarding-only expected_jobs queue evidence. Use when the user names a company to integrate, when debugging an integration count, or when troubleshooting zero, short, or over-count extraction. Read name, aliases, job_board_url, sample_job_url, and expected_jobs from new-companies.json; never copy expected_jobs into Company or runtime data.
---

# Integrate One Company into the Job Discovery Corpus

Integrate **one** company into the `job-discovery` corpus, then externally
verify that the saved live report contains the exact number of job listings
recorded as queue evidence. Iterate — add the company, run it, debug failures —
until the observed report count matches the evidence. On success, remove the
company's entry from the tracked `new-companies.json` queue and commit the
integration (config + snapshot + queue workflow change) in a single commit; on
a blocker, stop and report without committing.

## Objective

Append **one** company to `COMPANIES` in
`src/job_discovery/catalog/companies.py`. Keep the queue's `expected_jobs` only
in working context, run the live integration, and verify its saved JSON report
externally. "Done" means the live report has no error and reports exactly the
queue count, the unfiltered regression snapshot is captured, the corpus passes,
the integrated queue entry is removed, and one `feat:` commit on an
`integrate/<slug>` branch passes hooks. Then notify and wait for instructions.
Never push.

One invocation = one company. Do not batch.

## Inputs

Expect to be invoked with a **single company name** — the canonical `name`,
an alias, or any substring. The integration target lives in the tracked
`new-companies.json` queue at the repo root (schema documented by
`new-companies.example.json`; see `README.md` → "Adding a new company"). Resolve
the supplied name against the queue by case-insensitive substring match on
`name`, or exact match against any entry in `aliases`. After resolving exactly
one entry, use its canonical `name` verbatim as `QUEUE_NAME` in the final check.

Each entry has five fields:

```json
{
  "name": "<Company Name>",
  "aliases": [],
  "job_board_url": "https://<board-host>/<org>",
  "sample_job_url": "https://<board-host>/<org>/<some-posting-id>",
  "expected_jobs": null
}
```

**Refuse to start, and tell the user what is wrong**, in any of the following
cases:

- `new-companies.json` does not exist at the repo root. Tell the user that the
  tracked queue is missing and to restore it with `git restore new-companies.json`.
- No entry in the queue matches the supplied name.
- More than one entry matches (ambiguous name — ask the user to pick).
- The matched entry has placeholder values: `name` or either URL contains a
  `<` or `>` character.
- `expected_jobs` is not a nonnegative JSON integer. Reject `null`, booleans,
  strings, floats, and negative integers, and name the invalid field.

Treat the four `Company`-shaped fields (`name`, `aliases`, `job_board_url`,
`sample_job_url`) as a **starting proposal**, not gospel. Part of the job is
to discover whether `job_board_url` points at the real board and whether
`sample_job_url` yields a correct path prefix (see below). When the evidence
shows they're wrong — for example, the queue supplies a marketing-site URL but
the actual board is on a different host — **fix the value only in
`catalog/companies.py`**, and call the correction out in the commit body.
Never write the correction back to `new-companies.json`; that file is removed
wholesale at step 8 anyway, and `catalog/companies.py` plus git history are
the durable record.

`expected_jobs` is immutable onboarding-only queue evidence. Keep the validated
integer in working context for the final external report check. Never add it to
a `Company(...)` entry, runtime report, database row, prompt, or snapshot
metadata. Never adjust it to match observed reality; disagreement is a blocker
or requires the user to update the queue evidence.

## Bundled resources

- `scripts/extractor_ground_truth.py` — Appendix B in script form. Runs the real
  extractor against the rendered DOM, no LLM. Invoke it from the repo root so
  `job_discovery` is importable:
  ```bash
  uv run python <skill-root>/scripts/extractor_ground_truth.py
      --job-board-url <url> --sample-job-url <url> [--wait 10] [--scroll 3]
  ```
  Replace `<skill-root>` with the directory containing this `SKILL.md`.
- `scripts/check_live_report.py` — the step 5 machine check of a saved live
  report against the queue's `expected_jobs`. Run it from the repo root; it
  reads the expected count from `new-companies.json` itself.

Read a reference when the step that needs it comes up, not up front:

| Reference | Read it when |
|---|---|
| `references/playwright-recipes.md` | A question about the live page needs a real browser: the tool table and five investigation recipes |
| `references/debugging-playbook.md` | A count is wrong (step 4): symptom → cause → fix, tools in order of reach, capture-time flags, slow-hydrating boards |
| `references/blocker-classes.md` | Reading the probe report (step 0) or deciding a board is blocked: classes C1–C24 and which are still open |
| `references/worked-examples.md` | Choosing `sample_job_url` and `job_board_url`: three shipped entries showing path vs query shape and an ATS host |

## Required reading (do this first)

Before touching anything, read:

- `CLAUDE.md` — project overview and conventions.
- `.claude/rules/discovery-boards.md` and `.claude/rules/discovery-architecture.md`
  — escape hatches, onboarding rules, the strategy port, and the package layout.
- `src/job_discovery/catalog/companies.py` — the `COMPANIES` list; the
  `Company` / `LinkRule` pydantic models live in `src/job_discovery/domain/company.py`.
- `src/job_discovery/extraction/dom/agent/prompt.py` — the shared `GOAL_PROMPT` the
  live agent runs under.
- `src/job_discovery/extraction/dom/rules.py` — `derive_path_prefix()`, and
  `src/job_discovery/extraction/dom/assets/collect_links.js` — the matcher JS
  body (registered as the `extract_job_links` tool in
  `src/job_discovery/extraction/dom/agent/tools.py`). **Understand these two
  before debugging.**

## How the system works (mechanics to understand)

**Run a single company:**
```bash
uv run job-agent-lab -c <handle>     # handle = an alias, the name acronym, or a name substring
```
Requires `OPENAI_API_KEY` in `.env`. Output is written to
`output/<slug>_<timestamp>.json` (gitignored) and a summary is printed. The
number that matters is `metadata.total_jobs_found` (shown as `Jobs:` in the
summary).

**The extraction is deterministic, the navigation is not.** A `browser-use`
agent (`DEFAULT_MODEL` in `settings.py`) drives the browser — it navigates, optionally applies a
location filter, and scrolls. That part is **non-deterministic** and can wander
or hit step limits. The actual link collection is a **deterministic** JS tool
(`extract_job_links`) that runs in the page. Keep this distinction front of
mind: **a wrong count can come from either the extractor config OR a flaky
agent run.** Isolate which (see Debugging).

**How valid job links are identified.** `extract_job_links`:

1. Derives a **path prefix** from `sample_job_url` via `derive_path_prefix()` =
   `posixpath.dirname(<url path, trailing slash stripped>)`.
2. Derives an **origin** from `job_board_url` (`scheme://host`).
3. Collects every `<a>` on the rendered page that is **same-origin** AND matches
   the prefix in one of two shapes:
   - **id in the path** — `linkPath.startsWith(prefix + "/")`
     (e.g. prefix `/jobs` matches `/jobs/7540236-senior-eng`).
   - **id in the query string** — `linkPath === prefix && link has a query`
     (e.g. prefix `/careers/requirements` matches
     `/careers/requirements/?pId=180`).
4. Deduplicates by full `href`.

**Consequences to respect:**

- The **path prefix is everything.** Verify it before anything else:
  ```bash
  uv run python -c "from job_discovery.extraction.dom.rules import derive_path_prefix; print(derive_path_prefix('<sample_job_url>'))"
  ```
  Choose `sample_job_url` so this prints the prefix shared by all real job
  links. For query-string sites, give the **path form** that yields the right
  prefix — e.g. Akurey's `/careers/requirements/271/` → `/careers/requirements`.
  The query form `/careers/requirements/?pId=271` would derive `/careers` (too
  broad) and over-match.
- **Same-origin only.** If the real jobs live on a different host (an embedded
  Greenhouse/Lever/recruitcrm board), `job_board_url` must point at **that
  host**, not the company's marketing page. (See the Golabs row in
  `references/worked-examples.md`.)
- **Only `<a>` tags are collected.** Sites that render listings as `<button>` /
  `<div onclick=...>` won't be matched — that's a structural limitation, not a
  config error (flag it; don't hack).
- **The tool refuses on a posting page.** If the agent has clicked into a
  single job and calls `extract_job_links` there, the tool returns an error
  telling it to return to the listing instead of the page's one self-link
  (`rules.is_posting_url`; see Deloitte, where that produced a plausible 1).
  A live run showing that refusal in its log is the agent wandering, not a
  config problem — `pre_filter_urls` removes the agent and the risk together.
- Already handled (do not re-add): Chromium launches with
  `--password-store=basic --use-mock-keychain` (no macOS keychain prompt), and
  the built-in LLM judge is disabled (`judge=False`). Ignore any
  `Page readiness timeout` / `bubus` / watchdog warnings — they're noise.

## Playwright MCP: live investigation

Delegate live-page questions to the `board-investigator` subagent (the Agent
tool with `subagent_type: board-investigator`). Give it the `job_board_url`,
the `sample_job_url`, the symptom with any counts so far, and the question. It
runs the probe, the Playwright browser, and the ground-truth script in its own
context and returns a short verdict with evidence, so page snapshots never
fill this session. Its verdict is evidence, not the gate: the bundled
ground-truth script and a live run still decide whether the config is correct.

Reach for it whenever a question about the live page cannot be answered from
static HTML: what host the job links sit on, whether listings are `<a>` or
buttons/divs, whether a hidden XHR returns the job list as JSON, whether a
filter or pagination control changes the count, whether the board is served
from an iframe on a different origin, or whether there is an anti-bot wall or
login gate.

The tool table and five recipes (count jobs the way a human would, find a
hidden jobs API, detect cross-origin or iframe-hosted boards, confirm listings
are `<a>`, test a filter or load-more) are in `references/playwright-recipes.md`.
The subagent works from them. This session has no browser of its own: browser
work always goes through the subagent.

## Gotchas

Failure points from shipped integrations. Each one has looked like a config
problem, or like success, when it was not.

- **A confident zero can be timing, not config (C24).** A board that hydrates
  slower than the settle returns 0 at every `--wait` below its real hydration
  time. Edwards Lifesciences showed its first anchor at 46–50 s. Poll once per
  second for anchors instead of bisecting `--wait`.
- **A plausible count of 1 means the agent is on a posting page.** On Deloitte
  the agent wandered into a detail page one run in three. The tool now refuses
  there (`rules.is_posting_url`), so a refusal in the log is agent wander, not
  config; `pre_filter_urls` removes the agent and the risk together.
- **`filter_already_applied` is unreliable.** Measured over three runs each, it
  held on six boards and silently failed on six, including Progress, the
  board that motivated it, and board platform did not predict which. When the
  URL carries the filter and the page also renders filter chrome, reach for
  `pre_filter_urls` first; keep the hook only where three runs prove it holds.
- **Not every accordion is C4.** If opening one section closes another, the
  accordion is exclusive (C20): no DOM state holds the full listing, and
  click-all expansion oscillates instead of converging. That is an open
  blocker, not a selector problem. Deel was first diagnosed as C4 and is now
  blocked as C20; the shipped C4 exemplar is Jobsity.
- **Naive expand selectors over-match.** On Deel, `button[aria-expanded="false"]`
  also caught nine cookie, filter, and language buttons. Histogram a candidate
  selector with `browser_evaluate` before any capture.
- **A query-form `sample_job_url` derives a too-broad prefix.** Akurey's
  `/careers/requirements/?pId=271` derives `/careers` and over-matches; the path
  form `/careers/requirements/271/` derives `/careers/requirements`.
- **The company's own site is often not the board.** The matcher is
  same-origin only, and Golabs Tech's postings live on `recruitcrm.io`. Fix
  `job_board_url` in `catalog/companies.py`, never in the queue.
- **A capture refusal on a board that extracts fine is C23, not a blocker.**
  Edwards Lifesciences detects the automation surface and McKinsey rejects the
  bundled Chromium with `ERR_HTTP2_PROTOCOL_ERROR`; the capture tools prefer a
  real Chrome channel for exactly this. Without Chrome, only McKinsey is
  uncapturable.
- **A hash-routed board is C22 and open.** When the job id lives only in the
  fragment (`#/jobs/5050`), the matcher strips it by design and every posting
  collapses to the board root. Report it; do not add a fragment rule.
- **A Workday board takes `strategy="workday"`, never a facet id.** Set
  `job_board_url` to `https://<tenant>.<wdN>.myworkdayjobs.com/<locale>/<site>`
  with no query (the probe's snippet normalises it). The adapter reads the
  tenant's facet list on every run and picks the Costa Rica values by name.
  Facet ids in URLs were the old path, and they failed silently: a tenant
  ignores an id it does not offer (World Kinect and TOMIA returned the whole
  board), and it can replace one (Amex GBT's emptied). Record the tenant's
  exchanges under `tests/fixtures/api/workday/<slug>.json` and extend
  `tests/unit/test_workday.py`; there is no DOM snapshot. If a live run is 0
  although the board shows Costa Rica jobs, the run log lists the location
  values offered, so you can see which one the region patterns miss.
- **Never add `San José` to `COSTA_RICA_LATAM`.** It is also Zscaler's
  California headquarters, worth 58 phantom postings in that fixture, and
  `tests/unit/test_region.py` pins the exclusion. When a facet-less ATS board
  comes up short by postings labelled only `San José`, that is the documented
  exclusion: report it so the user can update the queue evidence.
- **Check `blocked-companies.json` before investigating.** Luflox and
  Instacredit (C1), Deel (C20), and HNM Systems (C22) are already blocked on
  open classes; re-investigate one only when the user asks.

## Workflow

0. **Probe the board first** (reconnaissance, one browser render, no LLM,
   no cost). Run the board profiler before touching config:

   ```bash
   uv run python scripts/probe_board.py \
       -u "<job_board_url>" \
       -s "<sample_job_url>"
   ```

   Read the seven-section report against the blocker classes in
   `references/blocker-classes.md`. Section 1 (anchor census per
   candidate prefix) shows whether the derived prefix reaches the
   expected count and whether a wider ancestor's depth histogram points
   at a `min_depth` fix (C9). Section 2 (frame map) shows same-origin
   frames the runtime matcher will reach in-page and cross-origin
   frames it cannot (C5). Sections 4 through 6 surface pagination
   affordances (C7), filter controls the agent will need to drive (C2,
   C3), and platform fingerprints — a Greenhouse fingerprint routes the
   integration through `strategy="greenhouse"` and the API-payload path
   instead of a DOM snapshot. Section 7 assembles a suggested
   `Company(...)` snippet.

   The probe renders the board once and drives nothing — filters are
   inventoried, not applied, and accordions are not expanded, so C3 and
   C4 boards surface as filter-census findings rather than post-filter
   counts. Every subsequent step in this workflow (prefix check, ground-
   truth extraction, live run, snapshot capture, quality gates, commit)
   remains mandatory. The section-7 snippet is a starting point that
   Step 3's ground-truth script and Step 5's live run verify — never
   copy it into `catalog/companies.py` without running those checks.

1. **Verify the prefix** with the `derive_path_prefix` one-liner above. If it
   doesn't look like the common stem of the site's job URLs — or the site
   hasn't been seen yet — ask the `board-investigator` subagent first to count
   the job links under the candidate prefix (the *count jobs the way a human
   would* recipe in `references/playwright-recipes.md`). That is faster than guessing. Gather evidence in step 3 before
   settling it.

2. **Add the company** to the `COMPANIES` list in `catalog/companies.py`
   (append; do not duplicate an existing entry). Keep `aliases` lowercase
   and short. Add only `Company` fields supported by the domain model.
   `expected_jobs` stays in working context as queue evidence and must not
   appear in the `Company(...)` entry.

3. **Measure unfiltered ground truth first (no LLM, no cost).** Run the bundled
   script against the real rendered listing:
   ```bash
   uv run python <skill-root>/scripts/extractor_ground_truth.py
       --job-board-url <url> --sample-job-url <url>
   ```
   Use this result only as the expected count for the unfiltered snapshot in
   step 6. Do not use it to validate queue `expected_jobs`, even when the two
   values happen to coincide.
   If the result is structurally wrong, debug in step 4. For lazy-loaded sites,
   retry with `--wait 12 --scroll 4` or measured higher values.

4. **Debug** until the deterministic result accurately measures the unfiltered
   listing that will be frozen.
   Hand any failure to the `board-investigator` subagent first — it is faster
   than writing throwaway scripts and answers most "what does the page
   actually do" questions without filling this session. Work from
   `references/debugging-playbook.md`.

5. **Confirm end-to-end** with one live integration:
   ```bash
   uv run job-discovery integrate -c <handle>
   ```
   Capture the exact path printed on the `Output:` line; do not select an
   `output/*.json` file by glob or modification time. Machine-check that report
   against the queue evidence with the bundled checker, from the repo root.
   `--queue-name` must be the exact canonical `name` from the uniquely resolved
   queue entry. The checker reads the expected count from `new-companies.json`
   itself and has no flag for supplying one: never accept or derive it from an
   `EXPECTED_JOBS` environment variable or any manually supplied value:
   ```bash
   uv run python <skill-root>/scripts/check_live_report.py \
       --report '<exact Output path>' --queue-name '<exact queue company name>'
   ```
   It exits 0 only when the queue entry is unique, `expected_jobs` is a
   nonnegative JSON integer (booleans, nulls, strings, floats, and negative
   integers are rejected before the same raw queue value is used in the report
   comparison), `metadata.error` is null, and `metadata.total_jobs_found ==
   len(jobs) ==` queue `expected_jobs`. API and agent-less runs legitimately use
   `agent_completed: null`; an actual DOM-agent run must report `true`. If
   deterministic ground truth is accurate
   but the live report is short or zero, re-run up to three times. Persistent
   disagreement is a blocker.

6. **Capture a regression snapshot.** Freeze the rendered HTML so the matcher's
   current behaviour on this site is locked in and any future change to the
   matcher JS or the extraction/navigation subpackages is bisectable against
   the whole corpus:
   ```bash
   uv run python scripts/capture_snapshot.py -c <handle> --expected <N>
   ```
   `<N>` is only the **unfiltered** ground-truth count from step 3. Never use
   queue `expected_jobs` merely because the values happen to coincide. The
   snapshot test runs the matcher against the unfiltered listing, while queue
   evidence validates the saved live report externally. The snapshot is written
   to `tests/fixtures/snapshots/<slug>/` (`page.html` + `metadata.json`).

7. **Run quality gates.** All must pass:
   ```bash
   uv run ruff format . && uv run ruff check .
   uv run mypy
   uv run --group test pytest tests/
   ```
   `pytest` exercises the entire snapshot corpus — the one you just added and
   every previously-integrated company. If a matcher-touching change (anywhere
   under `extraction/`, which now covers the agent wiring too) regressed an
   older company, this is where you find out.

8. **Remove the company from the queue.** The repo root carries the tracked
   `new-companies.json` file that lists the remaining integration backlog.
   Delete the entry for the company you just integrated so the queue stays in
   sync with what is actually in `catalog/companies.py`. This is part of the
   integration change and enters git.

9. **Commit the integration.** `main` accepts changes only through a pull
   request, so if `HEAD` is on `main`, first create a branch with
   `git switch -c integrate/<slug>`. Stage the `catalog/companies.py` edit, the
   new `tests/fixtures/snapshots/<slug>/` directory, and the tracked
   `new-companies.json` queue removal. Leave unrelated changes unstaged. Use a
   lowercase `feat:` subject (`feat: add <Name> to company test sample`) —
   subject line only, 100 characters max, no body and no trailers, per
   `CLAUDE.md`. The ATS, any cross-origin / prefix gotchas, the live agent run
   numbers, and the snapshot path belong in the report below, not in the commit
   message. The pre-commit hooks (run `pre-commit install` once per clone if not
   yet installed) will fire ruff, mypy, end-of-file-fixer, and the
   snapshot-regression pytest hook. If `end-of-file-fixer` or any other
   auto-fixer modifies a file, re-stage and retry — do **not** bypass with
   `--no-verify`. After the commit, run `git status` to confirm the working tree
   is clean, then report (format below). Never push: the human pushes the
   branch and opens the pull request, titled with the same `feat:` subject,
   which becomes the squash-merge commit on `main`.

## Debugging

When a count is wrong, open `references/debugging-playbook.md`: the symptom →
likely cause → first MCP probe → fix table, the tools in rough order of reach,
the capture-time flags for stateful boards (`--paginate`, `--expand-selector`),
slow-hydrating boards, and the C3 native-`<select>` clause. Classify a
suspected blocker against `references/blocker-classes.md` before reporting it.

## Constraints & guardrails

- **Commit exactly once, only on success, on a branch, never push.** When all
  quality gates and the live agent run pass (steps 5–7), step 9 commits the
  integration in a single `feat:` commit covering `catalog/companies.py`, the
  new `tests/fixtures/snapshots/<slug>/` directory, and the tracked queue-entry
  removal from `new-companies.json`, subject line only, no body. Do not stage
  unrelated changes. On a blocker, do **not** commit at all; leave changes in
  the working tree for human review. Never `git push`, never commit directly
  to `main`, never bypass pre-commit with `--no-verify`.
- **Prefer config-level fixes** (`sample_job_url`, `job_board_url`, `aliases`,
  `link_rule.path_prefix`) over code changes. They solve the vast majority of
  cases.
- **Only edit the matcher JS (`extraction/dom/assets/collect_links.js`) if a
  genuinely new, general link-shape pattern** is found — and make it
  **generic**. Never hardcode a company name, a fixed job-id list, or a
  site-specific branch into the extractor. (Per `CLAUDE.md`: the link
  extraction is deterministic; do not replace it with LLM-guessed lists.)
- **Playwright MCP is for investigation only.** Do not import MCP-driven logic
  into any production module (`extraction/`, `catalog/`, or `domain/`). Do not
  declare the task Done based on MCP
  findings alone — the bundled script and a real `uv run job-agent-lab -c
  <handle>` remain the gates. Do not commit MCP artefacts (`.playwright-mcp/`,
  screenshots, console-message dumps); keep them outside the repo.
- **Snapshots capture the unfiltered listing only.** Do not modify
  `scripts/capture_snapshot.py` to apply a location filter (or any other
  filter) before capture — mixing filtered and unfiltered snapshots in the
  corpus makes regression failures impossible to localise. The location-filter
  behaviour is the live agent's responsibility and is exercised by step 5, not
  by the snapshot test. Unlike `.playwright-mcp/` artefacts, the snapshot
  directory under `tests/fixtures/snapshots/<slug>/` **is** meant to be
  committed alongside the company's `catalog/companies.py` entry.
- **Never fake the result.** The count must come from the real extractor on
  the real site, not a hand-written list.
- Delete any throwaway diagnostic scripts / debug prints added before
  reporting. (Put temp scripts outside the repo or in a path that won't be
  committed.)
- Follow repo conventions: Python 3.12+, Ruff (line-length 88, double quotes),
  Mypy; imports as `from job_discovery.X`.

## Definition of Done

All of the following hold:

1. The company is appended to `COMPANIES` in `catalog/companies.py` without
   `expected_jobs`; the validated nonnegative queue integer remains only in
   working context.
2. The bundled `extractor_ground_truth.py` result is used only as the unfiltered
   snapshot expected count.
3. A live `uv run job-discovery integrate -c <handle>` run's exact `Output:` report path
   is captured and machine-checked: `metadata.error is None` and
   `metadata.total_jobs_found == len(jobs) ==` queue `expected_jobs`. API and
   agent-less `agent_completed: null` is valid; a DOM-agent run requires `true`.
4. A regression snapshot exists at `tests/fixtures/snapshots/<slug>/`
   (`page.html` + `metadata.json`), and
   `uv run --group test pytest tests/` passes against the whole corpus.
5. If any code was changed: `ruff format`, `ruff check`, and
   `mypy` all pass, and the change is generic (no
   site-specific hacks).
6. The integrated company's entry has been removed from the tracked
   `new-companies.json` queue file at the repo root.
7. A single `feat: add <Name> to company test sample` commit has been created
   on a branch other than `main`, staging `catalog/companies.py`, the new
   `tests/fixtures/snapshots/<slug>/` directory, and the queue-entry removal,
   subject line only with no body or trailers; all pre-commit hooks passed
   (ruff, mypy, end-of-file-fixer, snapshot regression). Nothing was pushed.
8. Temporary debug artifacts (throwaway scripts, `print`s, MCP dumps)
   removed.

If the target cannot be reached after a genuine effort (e.g. jobs are
cross-origin in a way the current design can't express, non-`<a>` listings, a
login wall, or anti-bot blocking), **stop and report the blocker** with
evidence and a recommendation — do not force a number.

## Reporting format

When done (or blocked), output a concise report.

**On success:**
```
✅ Integrated: <name>
   handle used:     -c <handle>
   job_board_url:   <final value>
   sample_job_url:  <final value>
   derived prefix:  <prefix>
   queue evidence:  expected_jobs=<N> (external only)
   extracted jobs:  <N>   (live report: <exact Output path>)
   snapshot:        tests/fixtures/snapshots/<slug>/  (unfiltered: <M>)
   corpus tests:    all passed
   code changed:    none | <file + 1-line why, generic>
   commit:          <short-hash> <subject>
   queue:           new-companies.json now has <K> entries (was <K+1>)
Awaiting further instructions.
```

**On blocker:**
```
⚠️ Blocked: <name> — got <actual> / <expected>
   root cause:   <what was found, with evidence>
   tried:        <briefly>
   why blocked:  <why config alone can't fix it>
   recommendation: <smallest generic change, or info needed>
Awaiting further instructions.
```
