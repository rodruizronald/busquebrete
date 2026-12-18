# Architecture

This is the big-picture map of `job-discovery`: the pieces, the seams between
them, and the rules that keep the design from decaying as new sites arrive. It
explains *why*. The exact contracts (flags, thresholds, status transitions)
live in `.claude/rules/` and the code; the eligibility policy and its
evaluation are in [ELIGIBILITY_FLOW.md](ELIGIBILITY_FLOW.md); the site
behaviours that resist extraction (C1–C24) are in
`.claude/skills/integrate-company/references/blocker-classes.md`.

## System overview

Four package roots, with dependencies pointing one way:

| Package | Responsibility |
|---|---|
| `job_discovery` | Find the posting URLs open right now and store them. |
| `job_eligibility` | The eligibility prompt, its strict four-field schema, and evidence grounding. |
| `job_extractor` | The extraction prompt and validation of structured job facts. |
| `job_pipeline` | Job identity, content acquisition, model calls, lifecycle, persistence, and the `job-pipeline` CLI. |

```
job_pipeline    → job_eligibility, job_extractor,
                  job_discovery.domain, job_discovery.catalog,
                  job_discovery.persistence, job_discovery.settings
job_eligibility → nothing in this repository
job_extractor   → nothing in this repository
job_discovery   → neither leaf nor job_pipeline
```

The two leaves are pure so that prompts, schemas, and grounding can be tested
without a network, browser, model, or database. `tests/unit/test_layering.py`
enforces this graph and discovery's internal one (below). Its allowlists are
written from the real imports and may only shrink, so widening one is a
deliberate edit that shows up in review.

Both halves share one SQLite file and one SQLAlchemy metadata, so Alembic
keeps the whole schema in a single revision. Pipeline jobs reference
`companies` with `ON DELETE RESTRICT`, because processing history must survive
catalog edits.

## The central split

One decision shapes discovery:

> **Navigation is non-deterministic. Extraction is deterministic.**

A `browser-use` agent drives the page: it loads the board, applies a location
filter, reveals lazily loaded content. That work resists specification, since
every site does it differently, so an LLM absorbs the variance. But the agent
never decides *what counts as a job link*. A JavaScript matcher running inside
the page makes that call and returns the URL list.

The two halves fail differently and are tested differently. Agent behaviour is
probabilistic and can only be checked against a live site. The matcher is a
pure function of a DOM, so it can be frozen and regression-tested offline
across the whole corpus in seconds. Keeping them apart means a wrong count is
always attributable to one side. Letting the model report the links it
believes it saw would make every count unauditable, which is the failure this
project exists to avoid.

## Discovery

### Extraction strategies

Every run goes through one port in `extraction/base.py`: an
`ExtractionStrategy` with a single `extract(company, ctx)` method, a frozen
`RunContext`, and `build_report(...)`, the only author of the output shape.
Every strategy reports the same shape however it found the jobs.

The **DOM strategy** is the default and covers most of the corpus: agent plus
matcher. Seven **API adapters** (`extraction/ats/`) skip the browser and query
the ATS or search platform behind the board, filtering records by region. A
board earns an adapter when the DOM path cannot produce an honest regression
fixture or cannot reach the postings at all:

- The region filter lives in component state or a request body, so a filtered
  page cannot be replayed.
- The unfiltered board is far larger than the pagination cap, so any frozen
  count reflects where the walker stopped, not the board.
- There are no anchors: postings exist only as fields in a search response.
- The DOM path can apply the region only through a filter id frozen into the
  board URL, and the platform can replace that id without notice. Workday is
  the case: its adapter reads each tenant's facet list on every run and picks
  the Costa Rica values by name, so no id is stored.

### The deterministic matcher

The matcher is one file, `extraction/dom/assets/collect_links.js`. The runtime,
the snapshot capture script, the regression suite, and the board profiler all
run that same source, so there is no second copy to drift.

It scans the top document, open shadow roots, and reachable same-origin
frames, and counts only visible anchors. An anchor qualifies when it is
same-origin and matches one of two shapes relative to the path prefix: the id
in the path (`/jobs/12345-engineer`), or the id in the query on the prefix
itself (`/careers/requirements/?pId=180`). When both shapes appear, the path
bucket wins, because a query on a listing root is usually a filter facet. That
rule is why choosing the prefix matters more than any other per-company
setting.

Boards that need more discrimination get it through data, never through a
site-specific code branch. A company's link rule can override the prefix,
require a minimum path depth, or suppress anchors inside a named container
such as a "featured jobs" block. Every field defaults to unchanged behaviour.

### Reaching the full listing

Not every board shows its whole listing at once. Three opt-in mechanisms,
inert by default, sit between page load and the matcher:

- **Pagination.** A walker finds a next-page control through an ordered
  cascade of generic signals (semantic before cosmetic), clicks it, waits for
  the link set to change, and unions the results until nothing new appears or
  a page cap is reached.
- **Multi-URL union.** A board that expresses a region only as several URLs,
  one per city, declares them; the runner visits each and unions the results,
  with no agent.
- **Page hooks.** Narrow knobs that pin a board to the deterministic side when
  the agent fails it reproducibly: inject CSS to reveal hidden anchors, click
  an expand control, name the next-page selector, or tell the agent the filter
  is already applied (clicking it again can toggle it off).

All page interaction goes through a small `PageDriver` protocol over a
Playwright page, so the same collector serves the agent's tab and the capture
script. On the agent path Playwright launches the browser and browser-use 1.0
attaches to it over CDP; the agent's tools record the matcher's result, and
the model's final answer is never parsed.

### Region as data

The target region is one object with two surfaces: the filter labels the agent
may click, and a predicate that decides whether a location string belongs to
the region. The prompt renders the first; the API adapters apply the second.
The predicate also has a narrower form that accepts the preferred country but
not the broader fallback region. The Workday adapter uses it to choose facet
values, so a "Latin America" value is never taken in place of Costa Rica.
With one definition, the DOM and API paths cannot disagree about what the
region means.

### Components and layering

Inside `job_discovery`, three components sit over a shared kernel.
`extraction/` owns the port and every strategy, `persistence/` owns the
database, and `batch/` owns concurrency and one company's unit of work. The
kernel (`domain/`, `catalog/`, `settings.py`) is the vocabulary all three
speak. `cli/` and `reporting/` sit on top.

```
cli         → batch, catalog, domain, extraction, persistence, reporting, settings
batch       → domain, extraction, persistence
extraction  → domain, settings
persistence → domain, settings
reporting   → catalog
catalog     → domain
settings    → (nothing)
domain      → (nothing inside job_discovery)
```

The graph protects one property. Two entry points share one extraction core:
`integrate` drives one board and writes a JSON report a human reviews before a
catalog entry is committed, and `scan` runs the corpus through the batch
scheduler and persists the result. Both call the same `extract` coroutine with
the same `RunContext`, so onboarding is a correctness signal for scheduled
runs, but only while a strategy cannot tell which caller invoked it. That is
why `extraction` may import neither `persistence` nor `batch`.

Components are handed what they need rather than importing it. The scheduler
receives the companies and a session factory instead of importing the catalog
or a global engine. `cli/scan.py` is the composition root: it decides where
the database lives, opens the engine, and passes the factory inward. Its edge
to `persistence` is that inversion working, not a leak. Moving engine
construction inward is the change that would break the graph, because it is
what would let a strategy reach the database.

## Running a scan

The scan command invokes `batch/`, three modules that decide whether and how
expensively a company runs (`policy`), what one company's unit of work means
(`worker`), and when it runs (`scheduler`). Together they are a semaphore and
a gather, not a workflow framework, which is the right weight for one operator
on one machine.

**Concurrency is classified by cost, not strategy name.** A Coveo board that
reads its token from page state opens a real browser despite being an API
strategy, so the classifier takes a company. A test requires every strategy to
declare a class.

**Two independent ceilings.** A browser run (Chromium, usually with an LLM
agent) and an HTTP run (a JSON call) differ by an order of magnitude in cost,
so one shared ceiling would make cheap runs queue behind expensive ones. The
defaults, 4 browser and 20 HTTP, come from measurement. The first full run
(116 companies, 97 of them browser-class) finished in 16 minutes. Peak
Chromium memory held at about 8.4 GB with a ceiling of 4. A ceiling of 8 raised
it to about 12.6 GB with no gain in wall time, because per-board time is
dominated by page settle and third-party latency. No provider rate-limit
errors appeared, so memory, not the LLM provider, bounds the browser bucket.
Re-measure when the corpus grows or the machine changes.

**The worker is the failure-isolation boundary.** No single board aborts the
batch. Every board-level exception is recorded in the run history, while
Ctrl-C still propagates. Zero jobs is a successful run, not a failure;
treating it as one would retry honestly empty boards forever and hide real
breakage among them. The other side of that rule is that a strategy reports an
error whenever it could not read the board, because a failed run keeps the
board's last URL set and a zero replaces it: the API adapters raise on an HTTP
error, and the DOM path fails a run whose board page answers 4xx or 5xx, on the
agent path before the agent is built.

**The exit code reports whether the scan ran, not whether every board
succeeded.** Board failures are data in `company_runs`. A non-zero exit means
the scan could not start: an unknown handle, an empty selection, or an
unmigrated database.

**Concurrency changes no board's count.** After the first full scan, every
deterministic count mismatch and every empty agent board was rerun alone
through `integrate` and reproduced the scan's number exactly.

## Persisting the result

Discovery writes three tables: `companies`, `company_runs`, and `job_urls`.

- **What is open and whether we looked are separate tables.** `job_urls` is
  replaced on every success; `company_runs` accumulates. A shared
  `updated_at` would make a board that failed this morning look done this
  afternoon. `companies` is a projection of the catalog, never an owner.
- **Freshness keys on successes.** A scan skips a company only if it
  *succeeded* recently. Failures stay eligible for retry, and crash recovery
  falls out of the same rule: an interrupted run is not a success, so the
  company runs again next time. No checkpoint file is needed; the reaper only
  closes orphaned rows.
- **A success replaces the URL set wholesale**, delete and insert in one
  transaction. A crash leaves either the old snapshot or the new one, never a
  mix, and no stale posting survives.
- **Workers write directly, without a queue.** Each company writes one small
  transaction after minutes of extraction, so the database is idle almost all
  the time. Every statement lives in a repository module, so a queue could be
  added behind them later without touching strategies or the scheduler.

## Posting processing

### One call, grounded evidence

Eligibility is one model call per posting. The model reads the whole posting
and returns exactly four fields: `decision`, `reason`, `supporting_evidence`,
and `conflicting_evidence`. Python never re-derives geography. It checks the
schema and structure, then *grounds* every excerpt: its words must occur in
the posting as one unbroken run of whole words in order, ignoring case,
punctuation, and whitespace. The stored evidence is the posting's own text for
the matched span, not the model's copy.

This is a deliberate trade. One call keeps all geographic interpretation in
one auditable place. The costs: grounding proves a quote exists, not that it
was read correctly, and a policy change means re-deciding jobs with the model,
because no intermediate facts are stored. Semantic quality therefore rests on
evaluation, described in [ELIGIBILITY_FLOW.md](ELIGIBILITY_FLOW.md).

There are no version tags. Each prompt has an automatic hash of its text,
input wrapper, and schema. A decision stores the hash and is reused only for
the same hash and the same content. Changing the prompt or model never blocks
the pipeline or re-decides jobs on its own; `reprocess` does that explicitly.

Extraction runs only on jobs whose current decision is eligible for the same
stored content, and it reuses that content rather than fetching again.

### Job identity

A job is a company plus a canonical URL key: lowercased scheme and host, no
fragment or trailing slash, and a sorted query with tracking and other
measured non-identifying parameters removed. On the first full snapshot this
produced 1,503 keys from 1,504 URLs; a path-only key would have merged ten
groups of distinct jobs. After fetching, a shared requisition id or an
identical content fingerprint can merge duplicates, but only on a single
unambiguous match, because a merge cannot be undone from the CLI.
Cross-company duplicates and reused URLs are not detected.

### Lifecycle

| Status | Meaning |
|---|---|
| `new` | Observed, never attempted. Eligibility picks it up. |
| `ready_for_extraction` | Eligible decision stored. Extraction picks it up. |
| `in_progress` | Claimed by an active attempt. |
| `retry` | Failed; due again at a set time. |
| `completed_eligible` | Eligible and extracted. |
| `completed_ineligible` | Decided ineligible. |
| `unknown` | The posting cannot support a decision. Terminal until reprocessed. |
| `unavailable` | The posting cannot be obtained. |
| `failed` | Retries exhausted, or the failure is permanent. |
| `merged` | A proven duplicate of another job. |

Three mechanisms keep this safe under crashes and concurrent runs:

- **Leases.** A job's current attempt is an ownership lease. Claiming a job
  and creating its attempt are atomic, and every write checks the lease, so a
  stale worker cannot overwrite newer work.
- **Atomic stage endings.** Every stage-ending transition commits the job
  change, the lease release, and the attempt finish in one transaction. Every
  unfinished attempt therefore belongs to an `in_progress` job, and a crash
  leaves nothing half-done.
- **Reaping.** At startup each stage closes its own stale attempts as
  `interrupted` and makes their jobs due again. Recovery reads database state,
  not a checkpoint file.

Failures retry after one day, then two, up to three attempts per stage.
`unknown` is terminal because repeating an ambiguous call without new content
or policy adds cost, not evidence. Each repository call opens its own
short-lived session, and none is held across a fetch or a model call.

### Content acquisition

Acquisition takes the cheapest source that yields the complete posting:

1. Over HTTP, the JobPosting JSON-LD, then the page's main text.
2. A rendered page, when HTTP yields nothing or only structured data from a
   script-shell page (Workday, Ashby) whose visible details appear only after
   rendering.
3. A same-origin iframe, only when the rendered page itself has no posting.

Two recoveries keep the stored text faithful to what a reader sees. The title
is the visible role, never a page-title wrapper such as "Job Application for
Role at Company". And the short block under the title (location, work mode) is
recovered from the page structure, because text extraction drops it and the
model reads only stored text. Both are generic: there are no site allowlists,
and Python never judges which lines name a place.

Captured snapshots are published into this public repository, and career
pages carry values in their markup that look like secrets (keys every
visitor's browser receives, minified flags named like passwords). Those values
are masked, and a capture is refused if masking would change the posting or a
match appears in the posting text itself.

The full selection, closure, frame, and masking contract is in
`.claude/rules/posting-acquisition.md`.

## The regression model

Two corpora, deliberately separate:

- **Frozen DOM fixtures.** Each DOM company contributes a captured copy of its
  rendered listing. The suite loads it into real Chromium, runs the production
  matcher, and asserts the recorded count. Capture bakes visibility and open
  shadow roots into the HTML, so an offline replay sees what the live matcher
  saw.
- **Recorded API payloads.** Each API company contributes a captured
  response, replayed through a mocked HTTP layer. It has no page fixture on
  purpose: no honest one exists, which is why it took the API path.

Fixtures freeze the **unfiltered** listing, not the onboarding count. The
fixture validates the matcher's counting; the live report records what the
agent saw after filtering. Mixing the two would produce failures that point to
neither. Where a URL rule is mirrored in Python, a parity test runs both over
the same input.

Pre-commit and CI run the whole suite. Neither needs an API key, and no live
agent or model run is ever a merge gate.

## Integrating a board

Each new company follows a fixed sequence, and every step is a gate:

1. **Profile** the board read-only: anchors per candidate prefix, frames and
   shadow roots, pagination, filter controls, platform fingerprints.
2. **Settle the prefix** and confirm the count with no agent in the loop.
3. **Run live** and check the saved report against the queue's
   `expected_jobs`.
4. **Freeze** the fixture: a page snapshot or a recorded payload.
5. **Run the gates**: format, lint, types, and the full corpus.
6. **Commit once**, configuration and fixture together.

`expected_jobs` is onboarding evidence only. It is never adjusted to match
the observed output and never shown to the agent, so the model cannot
curve-fit toward it. When the two disagree, either the configuration is wrong
or the board moved, and both deserve a human decision.

## Invariants

Breaking one of these is how the design would decay.

- The matcher alone decides what a job link is. The model never supplies
  URLs.
- Per-board differences live in configuration, not code branches. No company
  name, host, or posting id appears in the matcher.
- The matcher JavaScript has exactly one copy on disk.
- Every opt-in knob defaults to inert, so adding one cannot change an existing
  board.
- Every emitted URL is read from the page or payload, not reconstructed,
  unless a platform publishes no posting URL and the synthesis was verified
  against live responses.
- Dependencies point inward. `extraction` never imports `persistence` or
  `batch`, so a strategy behaves the same under the scheduler and under
  `integrate`.
- No single board aborts a batch, and an empty board is a success.
- Fixtures capture the unfiltered board. `expected_jobs` never enters
  `Company`, runtime reports, or the database.
- The model makes the eligibility judgment. Python validates and grounds it
  but never re-derives geography.
- Posting bodies, HTML, model input and output, and credentials are never
  logged.

## Alternatives considered

- **The regression harness came first**, before any restructuring of the
  matcher. With the corpus in place, every later change could be validated
  across every working board in seconds, which made the rest safe to attempt.
- **A per-ATS adapter registry keyed on hostname** was deferred until enough
  integrations showed which platforms recur. It arrived generalised: dispatch
  is per data source rather than per hostname, which also covers platforms
  that answer over HTTP and keeps the DOM path the default rather than a
  fallback.
- **A per-company URL regex** was rejected. It taxes every integration even
  where the default derivation works, and it moves extraction logic into data
  no test can meaningfully constrain. The narrow link-rule fields cover the
  cases that genuinely need more.
