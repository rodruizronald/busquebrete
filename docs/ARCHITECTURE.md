# Architecture

`job-discovery` answers one question a few times a week: what job postings are open
right now. It extracts job-posting URLs from company career sites. This
document is the big-picture map: the layers, the seams between them, and the
rules that keep the design from decaying as new sites arrive.

Per-feature semantics live in `CLAUDE.md` and `.claude/rules/`. The
classes of site behaviour that resist extraction (C1–C24) are in
`.claude/skills/integrate-company/references/blocker-classes.md`; the
per-board evidence behind them was removed in #33 and remains in git
history (`git show ee2f466^:blockers/INTEGRATION_BLOCKERS.md`).

## The central split

One decision shapes everything else:

> **Navigation is non-deterministic. Extraction is deterministic.**

A `browser-use` agent drives the page: it loads the board, finds and applies a
location filter, reveals lazily-mounted content, expands collapsed sections.
That work resists specification — every site does it differently — so an LLM
absorbs the variance. But the agent never decides *what counts as a job link*.
That judgement belongs to a JavaScript matcher that runs inside the page and
returns a URL list.

The two halves have opposite failure modes and opposite testing needs. Agent
behaviour is probabilistic and can only be validated against a live site.
Matcher behaviour is a pure function of a DOM, so it can be frozen, replayed,
and regression-tested offline across the whole corpus in seconds. Keeping them
apart means a wrong count is always attributable to one side. Collapsing them —
letting the model report the links it believes it saw — would make every count
unauditable, which is the failure this project exists to avoid.

## Posting processing architecture

Job processing adds three sibling packages to the existing discovery package.
Together they form four package roots with one-way dependencies.

| Package | Responsibility | Repository dependencies |
|---|---|---|
| `job_discovery` | Discover current posting URLs. | None of the three new packages. |
| `job_eligibility` | Render the one-shot eligibility prompt, define its strict verdict schema, and validate structure and evidence grounding. | None. |
| `job_extractor` | Render and validate structured job facts. | None. |
| `job_pipeline` | Own identity, content acquisition, model calls, persistence, lifecycle, and the CLI. | The two leaves and approved discovery units. |

The enforced root graph is:

```
job_pipeline    → job_eligibility, job_extractor,
                  job_discovery.domain, job_discovery.catalog,
                  job_discovery.persistence, job_discovery.settings
job_eligibility → nothing in this repository
job_extractor   → nothing in this repository
job_discovery   → neither leaf nor job_pipeline
```

The leaves are pure because prompts, schemas, and grounding must be testable
without network, browser, model, or database access. The eligibility model makes
the semantic decision in one call and returns exactly four fields: `decision`,
`reason`, `supporting_evidence`, and `conflicting_evidence`. Python never
re-derives geographic meaning; it enforces the schema, the two accepted response
shapes (canonical missing-information `unknown` with no evidence, or at least one
supporting excerpt), that no excerpt sits in both buckets, and word-level
grounding of every excerpt: its words must occur in the posting as one unbroken
run of whole words in the same order, ignoring case, punctuation, symbols, and
whitespace. The stored evidence is the posting's own text for the matched span.
`job_pipeline` persists the grounded verdict and runs extraction only after an
eligible decision over the same stored content.

This is a deliberate trade. One call keeps all geographic interpretation in a
single auditable place, at two costs: grounding verifies that a quote exists, not
that it was interpreted correctly, and a policy change cannot be replayed for free
over stored facts, because none are stored. Semantic quality therefore rests on
reviewed evidence obligations, five-replay evaluation, a blind corpus, and manual
reason review; a policy change means re-deciding jobs with the model.

The project is pre-production and runs on one machine. Its data is disposable, so
a design is replaced outright instead of kept compatible: there are no version
tags, legacy columns, or upgrade paths.

All pipeline tables share `job_discovery.persistence.models.Base`. One metadata
graph lets Alembic keep the whole schema in one squashed revision, resolves the foreign key to
`companies`, and keeps schema parity checks complete. Pipeline jobs reference
companies with `ON DELETE RESTRICT`, not cascade, because processing history
must survive catalog changes.

Logical identity starts with a company slug and a canonical URL key. The key
lowercases scheme and host, removes fragments, strips one trailing path slash,
drops the 17 measured non-identifying query names and every `utm_*` parameter,
and sorts the remainder. On the 2026-10-23 snapshot this produced 1,503 keys
from 1,504 URLs with one correct collapse. A path-only rule would have merged
ten groups of distinct jobs. After fetch, same-company requisition identifiers
and then content fingerprints provide conservative fallback merges.

Conservative because a merge cannot be undone from the CLI. A requisition id
is the JSON-LD `PropertyValue` `value` and never its `name`, which is
conventionally the organization; it merges only when exactly one other live
job of the company carries it and the two titles agree, so a board that stamps
every posting with one identifier stays many jobs. A fingerprint is a hash of
the whole normalized text plus title, not a prefix, so two roles behind a long
shared preamble stay distinct; it too merges only on a single match. The lower
id is always canonical, and a duplicate another worker is processing is left
for that worker rather than flipped under it.

| Status | Meaning | `eligibility` | `extraction` |
|---|---|---|---|
| `new` | Observed and never attempted. | Process in snapshot. | Skip. |
| `ready_for_extraction` | Eligible checkpoint; no active lease. | Skip. | Process in snapshot. |
| `in_progress` | Claimed by an active attempt. | Leave alone unless stale in own stage. | Leave alone unless stale in own stage. |
| `retry` | Retryable failure with a required due time. | Process due snapshot work at `fetch`/`eligibility`. | Process due snapshot work at `extraction`. |
| `completed_eligible` | Eligibility passed and extraction was accepted. | Skip. | Skip. |
| `completed_ineligible` | Eligibility definitively failed. | Skip. | Skip. |
| `unknown` | Evidence could not support a definitive decision. | Skip. | Skip. |
| `unavailable` | The posting is not obtainable as active work. | Skip. | Skip. |
| `failed` | Retry policy was exhausted or failure is permanent. | Skip. | Skip. |
| `merged` | Proven same-company duplicate of another logical job. | Skip. | Skip. |

Unknown is terminal in v1. Repeating an ambiguous model call without new source
content or policy would add cost without adding evidence. An operator can use
explicit reprocessing after a policy change, while ordinary runs remain
idempotent. Every repository call uses its own short-lived session, and no
session is held across network, browser, or model awaits.

There are no version tags. `ELIGIBILITY_PROMPT_HASH` is an automatic fingerprint
of the exact prompt, input wrapper, and response-schema bytes (the extractor has
its own `PROMPT_HASH`). Each decision stores it, a decision is reused only under
the same hash, and evaluation recordings are tied to it, so one prompt's answers
are never scored or reused as another's. Changing the prompt, the grounding rules,
or the model never blocks the pipeline and never reprocesses completed jobs on its
own, and the default model is configuration, not evidence of reviewed quality.

Decision rows store `supporting_evidence_json`, `conflicting_evidence_json`, and
`prompt_hash`, all required. Composite foreign keys tie each decision to an
attempt and a content checkpoint of the same job.

V1 deliberately omits URL-reuse detection and cross-company duplicate
reconciliation. Structured compensation, a dashboard read model, slow
completed-job rechecks, and version-selected bulk reprocessing are future work.

`job-pipeline` implements `preview`, `eligibility`, `extraction`, `reprocess`,
and `show`.

`preview` syncs the catalog and observes selected discovery URLs by default. It
reports eligibility work, extraction backlog, active jobs, and terminal
dispositions. `--no-observe` uses merge-aware membership from a
transactionally consistent SQLite online backup opened read-only; it never copies
the database and WAL as separate files. No preview constructs HTTP, browser, or
model clients.

`eligibility` observes, acquires content, reuses a current decision only when it
matches the content and prompt hash, and otherwise makes one
model call outside any database session. It then validates and grounds the
verdict and, in one transaction, writes the decision, transitions the job, releases
the lease, and finishes the attempt, stopping at the durable extraction boundary.
`extraction` reads snapshot membership without changing it:
it applies the same URL keys, follows `merged_into_id` chains, and omits URLs
without existing jobs. It never observes, syncs the catalog, fetches, decides
eligibility, or constructs HTTP/browser resources. Run, attempt, and result
writes still occur. Ready jobs outside the snapshot stay ready until reappearing;
merged aliases select the canonical job, not the merged row.

Both stage dry runs reuse preview without credentials or variable-cost clients.
`eligibility --dry-run` observes and may create jobs or update source/last-seen
records; `extraction --dry-run` writes no rows. Neither reaps or creates run rows.
Extraction rejects HTTP/browser concurrency flags. `--json-output DIR` belongs
to `extraction` and `reprocess`, not `eligibility`.

`reprocess` requires an audit reason and preserves history. From `fetch` or
`eligibility` it stops ready; from `extraction` it only extracts. Explicit jobs
can be outside the snapshot; completing that second stage then requires another
explicit `reprocess --from-phase extraction`, since ordinary extraction is
snapshot-scoped. `show` prints metadata and accepted results without posting
bodies, labels attempts in the current stage, and adds `run_stage`/`run_trigger`
to each attempt. It redacts and truncates the decision reason and every
supporting and conflicting excerpt.

Runs require stage `eligibility` or `extraction` and trigger `scheduled` or
`reprocess`; these values are CHECK-constrained. Per-stage usage joins attempts
to runs by stage, trigger, and model.

The tracked `opportunity-screening-v2` corpus holds 32 posting texts with
reviewed eligibility labels and provenance, and operator-reviewed
supporting/conflicting evidence
obligations for the 24 development cases; the other 8 are held out, and a
separate 51-posting blind corpus carries reviewed obligations too. The prompt
examples are synthetic, so no corpus case backs one. Held-out and blind
evaluation require a freeze record from a passing development run.
`docs/ELIGIBILITY_FLOW.md` records the results, the gates, and the known
weaknesses of the current eligibility model, `gpt-5.4-mini-2026-03-17` at `medium`
reasoning effort; extraction keeps `gpt-4.1-mini`. `pipeline_runs` and
`job_attempts` record the effort in a nullable `reasoning_effort` column (null
means `temperature=0`). Implementation and offline tests do not imply live
quality.

The runner treats `jobs.current_attempt_id` as an ownership lease. Claiming a
job and creating its attempt happen atomically; every phase advance, checkpoint,
merge, and release verifies that attempt before mutating accepted state. A stale
worker that lost ownership resolves as skipped rather than overwriting newer
work. Content is a durable fetch checkpoint. The eligibility hand-off stores
or re-verifies the eligible decision, sets `ready_for_extraction` at `extraction`,
releases the lease, resets `attempt_count` to 0, and finishes the attempt with
outcome `ready_for_extraction`, all in one transaction. A CHECK forbids a ready
job with a lease or a different next phase.

Every production stage-ending transition commits the job change, lease release,
and attempt finish in one transaction: the hand-off, an ineligible or unknown
decision, an accepted extraction, a failure release, and a merge. Consequently,
every unfinished attempt is the current lease of an `in_progress` job. A failed
finalization rolls back completely; failure handling follows the existing retry
policy, and uncommitted model work may be repeated. Token spend lost before a
commit is not reconstructed. Historical inconsistencies are not repaired.

Extraction requires current content and a current eligible decision on that
same content. A missing or mismatched prerequisite fails immediately with
`missing_checkpoint`, without a model call or retry. An accepted extraction
result completes the job. Retries resume from `next_phase`; explicit reprocessing
invalidates downstream current records without deleting history.

`attempt_count` measures attempts in the current stage. Each stage defaults to
three attempts, capped at two for `internal` failures. Backoff is the current
stage attempt count times one day, giving one-day then two-day delays. Hand-off
starts a fresh extraction budget. Attempt rows remain the lifetime audit trail.

At startup, each stage reaps only stale unfinished attempts still leasing
`in_progress` jobs whose `next_phase` it owns: `fetch`/`eligibility` versus
`extraction`. This is not limited by company selection or the original run's
stage. Reaping records
`interrupted`, releases the lease, and makes retry work immediately due.
The stage-ending invariant keeps every abandoned production attempt visible to
the owning stage's reaper. Recovery uses database state, not an external
checkpoint file.

`--timeout-seconds` bounds each network or model step after it acquires its
slot; waiting for a slot does not consume that timeout. The scheduler caps
claimed jobs at `http_concurrency + model_concurrency` for eligibility and
`model_concurrency` for extraction. Both stages use four timeouts as the stale
bound (`STALE_ATTEMPT_PHASES`), although eligibility holds at most three timed
steps and extraction one. These ceilings are per invocation, not process-global.

Stages can overlap, but snapshot membership is not frozen across companies or
across observation and planning. A concurrent scan or eligibility observation
can change the planner's view. Atomic claims prevent duplicate ownership;
same-stage runs still multiply resource ceilings, and a shorter timeout can
reap another same-stage run's live attempt. Avoid such overlap with different
timeouts; leases prevent stale writes, not wasted work.

Ctrl-C cancels the run's task and waits for it to unwind, so the run row is
closed, the engine disposed, and the browser shut before the process exits
130; jobs left `in_progress` are released by a later invocation of the owning
stage after the stale bound passes. Individual job failures still exit 0. The loop
runs on a worker thread, and completion is tracked with an event rather than
`Thread.join`, because on Python 3.12 a join interrupted by `KeyboardInterrupt`
marks the still-running thread as stopped.

### Posting acquisition and frame fallback

HTTP acquisition tries JobPosting JSON-LD, then extracted main text, before
rendering. `force_rendered=True` still fetches but bypasses HTTP content
selection. The worker normally tries HTTP without a browser, then retries with
forced rendering for `empty_content`; a previous `empty_content` attempt also
forces rendering when a browser is available. An HTTP success whose page text
is shorter than `MIN_CONTENT_CHARS` is rendered too: its posting came from
JSON-LD alone (`AcquiredContent.structured_only`), because the HTTP HTML is a
script shell, as on Workday, Ashby, and Recruiterflow boards. Those boards draw
the location and job details under the title (Workday's work mode, time type,
and requisition id) only in the browser, so the structured-data text would
lack them. A render that fails, for example on a bot challenge, keeps the HTTP
success, so this retry can add detail but never cost a posting its content.
Measured on 2026-12-15 over 48 HTTP-captured boards, the shells had at most 46
characters of page text and every other page over 2,500. Extraction reuses the
stored checkpoint and never acquires content again.

`content/render.py:render_page` returns a `RenderedPage` containing top-level
HTML and captured child documents. `render()` remains a string-returning wrapper.
Frames are a **content fallback**, not an extra source appended to a successful
page. The ladder's `capture_frames_if` predicate skips inspection when the rendered
parent already supplies qualifying content or a decisive closure. It still counts
frame elements in `frames_found`, with an empty `frames` tuple. A stale parent date
with short main text and no closure phrase in either main text or its JSON-LD
description permits capture so an open frame can corroborate the date. Standalone
`render_page()` captures by default; `render()` only counts frames. HTTP success
or closure normally avoids rendering entirely.

Capture enumerates `iframe, frame` elements in top-document order, piercing open
shadow roots but not descending into frame documents or closed shadow roots.
Only indices 0–9 are inspected (`MAX_CAPTURED_FRAMES = 10`); rejected elements
consume that budget, and later elements are traced as `over_limit`. Inspection
requires a readable frame handle, Playwright visibility, and a bounding box of
at least `MIN_FRAME_WIDTH_PX = 100` by `MIN_FRAME_HEIGHT_PX = 100` CSS pixels.
A present `sandbox` must contain the `allow-same-origin` token. The frame URL
must be exactly `about:blank` or `about:srcdoc`, or share the rendered page's
scheme, hostname, and effective port. A sibling subdomain is cross-origin even
when the navigation guard allows it. Each `frame.content()` read has a
`FRAME_READ_TIMEOUT` of five seconds; Playwright errors and read timeouts become
`unreadable` without preventing other reads. This is not a five-second bound on
every inspection operation. Serialization is bound to a document handle; changed
document identity, URL, or sandbox attributes discard the capture. A final
cross-origin URL or opaque sandbox is excluded. Explicit port zero is distinct
from the default port. No frame is navigated or separately fetched.

The ladder evaluates each candidate independently. Within a document it chooses
the JobPosting with the longest description; a description of at least
`MIN_CONTENT_CHARS = 400` qualifies as JSON-LD content, otherwise at least 400
characters of extracted main text qualify. Merely having JSON-LD is insufficient,
and parent chrome cannot bring a short frame over the threshold. Qualifying
JSON-LD content consists of description first, then that frame's main text,
with duplicate normalized paragraphs removed. Among open qualifying frames,
JSON-LD content beats main text, then longer resulting text wins, then the lower
zero-based element index breaks ties. Exactly one frame is selected; there is
no semantic description-versus-widget classifier or company allowlist.

Closure precedence is deliberate. A parseable `validThrough` date strictly
before today's UTC date closes a document when its own main text or its
corroborating body has a known closure phrase, or the corroborating body is
shorter than 400 characters. A frame uses its own main text as corroboration.
The rendered page uses the highest-ranked open frame's qualifying text when
available, otherwise its own main text. Thus a long open frame can prevent a
stale page date plus a short page body from falsely closing the posting, but
cannot override a corroborated closure. Qualifying content containing a closure
phrase also closes. A short frame with an explicit closure phrase is marked
closed even if it does not qualify as content.

After frame evaluation, any page content or page closure returned by the normal
decision rules wins over every frame, including closed frames. If the page has
neither, an open qualifying frame beats closed siblings. Without a qualifying
frame, the first closed frame supplies the closure; absent either, acquisition
remains `empty_content`. A short parent closure phrase alone is not a separate
page decision without the date rule, but it is caught if included in the final
composed text, which is checked again for closure.

For frame fallback, stored text is parent **main text first**, then selected
frame content, with normalized, whitespace-equivalent paragraphs deduplicated
case-sensitively in first-occurrence order. It is not parent JSON-LD description
plus every frame. Title precedence is frame JSON-LD title, parent JSON-LD title,
parent `<h1>`, frame `<h1>`, parent `og:title`, frame `og:title`, parent
`<title>`, then frame `<title>` (see "Role title and visible header" below).
Requisition id and raw JSON-LD come from
the frame's chosen posting if present, otherwise the parent's chosen posting;
these are selected as a record, not filled field by field.

Provenance is `rendered_frame_jsonld` or `rendered_frame_main`; the ordinary
`jsonld`, `main_content`, `rendered_jsonld`, and `rendered_main` paths remain.
`job_contents.method` is an unconstrained string, so these values require no
migration and `show` displays them through its existing method field. Stored
content contains the composed text, not the HTML or acquisition trace.
`AcquiredContent.acquisition_html` remains the top-level HTML; `frame_html`
contains only the selected frame's HTML. Traces are attached to successes and
failures with `compare=False` and do not affect result equality.

### Role title and visible header

The stored title is the role a reader sees, never a board's page-title wrapper.
Precedence within one document is the JobPosting JSON-LD `title` (HTML entities
decoded, because Workday double-encodes `&amp;`), then the first non-empty
`<h1>`, then `og:title`, then `<title>`. A decorated `og:title` or `<title>`
("Role | Board") is trimmed to the longest visible line it starts with when a
separator follows. Live captures on 2026-12-15 motivated the order: Greenhouse
`<title>` reads "Job Application for Role at Company" and is localized per
board (one came back in Japanese), SuccessFactors appends "Job Details | Company",
and `og:title` is often suffixed, while the first `<h1>` was the role on every
sampled posting that had one. `<title>` stays the last resort.

Text extraction keeps a posting's description but drops the short block under
the title: its location, work mode, and similar details. Because eligibility and
extraction read only the stored text, a posting whose location appeared only
there was judged with no location at all. `content/header.py` recovers that
block structurally, with no site allowlist and only the standard-library HTML
parser. It splits visible text into block-level lines, skipping invisible
content (`script`, `style`, `hidden`, `aria-hidden`, live regions and status
roles, conventional hiding classes) and controls (links, buttons, forms,
navigation, footers), so "Apply" and breadcrumbs never become text. The anchor
is the resolved title found as a whole line; the header is the lines after it,
skipping repeats of the title, until the next heading, a line longer than
`MAX_HEADER_LINE_CHARS = 120`, or `MAX_HEADER_LINES = 12` lines. Two shapes
continue past those stops. Detail blocks that mark labels as headings
("Location", then "City", then "Job reference") would otherwise end at the
first label, so a heading followed by one short value and then another heading
is a label, not a section, and once such a run starts its last label is kept
too; a section heading followed by prose or a list, outside a run, still ends
the header. The line cap allows six label/value pairs. A line longer than the limit whose parts, split on `|`, `·`,
`•`, or `;`, are all short is a list such as several locations, not prose, and
is kept. All header lines
are kept, not only locations, because choosing which lines name a place would
be Python judging geography. Acquisition never clicks, so a collapsed "2
Locations" control contributes only what it displays. CSS-hidden content cannot
be detected over HTTP; the caps bound what it can add.

Augmentation runs once per successful result, after qualification, closure,
method, and frame selection were decided on the extracted text. Added lines can
therefore neither make boilerplate reach `MIN_CONTENT_CHARS` nor change a
closure outcome, and a closure phrase appearing only in the header is not a
closure signal. The title (when visible as a line or taken from JSON-LD) and
each header line the text does not already contain as a whole line are
prepended; the extracted text follows byte-identically, and the content hash is
recomputed. Frame results search the selected frame's document, then the
parent's. Only when no searched document shows the title, as on a script-shell
page that could not be rendered (no browser, or a failed render), is one
`Location: A; B` line built from
JSON-LD `jobLocation` added. Its wording follows the structured data, not the
rendered page ("CRI - Belen, Heredia, Costa Rica" rather than "Costa Rica, San
Jose"). A visible page that shows no location gets none from JSON-LD, whose
addresses are often an office or a site code rather than the role location.

`scripts/capture_posting.py` writes `page.html`, `content.txt`, and `meta.json`,
plus `frame.html` when `frame_html` is non-empty. Metadata always records a
boolean `frame` flag. The temporary fixture directory is published atomically.

Possible secrets are masked in markup and refused everywhere else. Both
`job-pipeline integrate` and `capture_posting.py` publish snapshots into a
public repository, yet career pages ship values the scanner's six rules flag in
their hidden markup: minified flags such as `password:!0`, `cookie:` object
keys, template URLs, CSS selectors, translated "password" labels, and the
Google Maps or widget keys every visitor's browser receives. A live check of 31
refused companies found every match in `<script>`, `<style>`, or attribute
markup and none in posting text. So `mask_secrets` replaces each matched value
in parent and frame HTML with `REDACTED` (a `cookie:` header's value runs to the
end of its line, never past its `</script>`/`</style>` or attribute quote) and
leaves every other byte alone. Masking must not change the posting: the capture
selects the posting again from the masked markup with `ladder.reselect`, the
function snapshot replay also uses, and refuses unless text, title, method,
status, requisition id, and hash are identical. `meta.json` records the masked
files, rule names, and counts in `masked_secrets`, never a value. A match in
composed text, metadata, or the review file still refuses with
`secret_refusal`, and a final scan of every file refuses anything masking
missed. Detection is unchanged except that a value of exactly `REDACTED` is
safe; this is pattern-based masking, not general HTML sanitization.
`scripts/probe_posting.py` prints method/text length on success or failure
category, then status, redacted resolved/source-key URLs, and available trace
page characters, found/inspected/qualifying totals, selected index, and per-frame
index/origin/outcome/characters. It no longer prints the posting body, title,
requisition id, or raw failure message. The probe does not write fixtures, call
a model, or write the database; capture writes only the explicitly requested
fixture directory.

### Pipeline diagnostics and safety boundaries

`eligibility`, `extraction`, and `reprocess` accept `-v`/`--verbose` (repeatable);
`preview` and `show` do not. Default verbosity adds no logging configuration
and preserves ordinary stdout/stderr behavior; it does not reset configuration
left by an earlier invocation in the same process. `-v` enables INFO: a worker
outcome line and an acquisition line for each completed `acquire()` call.
HTTP followed by forced render produces two acquisition lines, not one per job;
checkpoint-only extraction has no acquisition line. Acquisition fields include
run/job/slug, last step, status, redacted URL, method or failure, content and page
character counts, frame totals, selected index, elapsed time, and a safe reason.
`frames=found/inspected/qualifying` counts inspected as all non-`over_limit`
entries and qualifying as `selected` plus `qualifying` entries.

`-vv` (or more) adds DEBUG lines per HTTP/render step and frame: step status,
page characters, JSON-LD presence, timing, and frame index/origin/outcome/characters
with element id/title sanitized and capped at 60 characters. The helper lives
at **`job_pipeline.runner.diagnostics`**, not a new root component, preserving
the unchanged dependency graph. Configuration touches only the `job_pipeline`
logger, replaces only its named `job_pipeline.cli` handler, resolves stderr at
emit time, and keeps propagation enabled. Root and third-party logger settings
are untouched. No diagnostic files or extra stdout summaries are created.

Diagnostic URLs retain only HTTP(S) scheme, host, optional port, and path;
userinfo, query, and fragment are removed, and invalid inputs become
`<unparseable-url>`. Messages keep only the first line, redact embedded HTTP(S)
URLs and recognized credential patterns, collapse whitespace, and truncate
(default 200 characters; handler output 4096). The handler removes exception and
stack payloads. Acquisition reasons expose only known fixed messages or a
category-only fallback. Worker diagnostics do not log posting bodies, HTML,
model input/output, or credentials. Paths and element labels remain visible,
and pattern redaction is not a guarantee against arbitrary secrets in those
fields or independently configured propagated handlers.

Frame reads remain inside the existing guarded render; no request interception
rules are relaxed. Targets still require public HTTPS resolution. A redirect may
land on the same host, a sibling under the same registrable domain, or a known
ATS host. The navigation check still applies to **all** navigation requests,
not just the main frame: an unrelated third-party iframe navigation can reject
the whole render as terminal `off_site_redirect`. That suspected behavior remains
unchanged and to be reproduced in capability-map follow-up O4, including iCIMS
`in_iframe` wrapper handling; excluding cross-origin content does not prevent
its earlier navigation from being rejected.

The operator-reported five-posting live review returned `rendered_frame_main`
for all five, with correct posting titles and locations. Visible-text comparison
found pre-existing trafilatura omissions: Recruiting Coordinator loses one
sentence and headings; Account Manager loses a 436-character introduction and
headings. Frame capture success is not a promise of verbatim visible-text parity.
The text extractor is unchanged; those omissions are a separate limitation.

Residual risk: a long unrelated same-origin frame can win the structural ranking;
fallback-only selection, one-frame composition, provenance, and diagnostics make
it inspectable, not semantically verified. O5 tracks talent-pool policy before
the next full RecruitCRM eligibility run; O6 tracks replacing the placeholder
with a filed ticket number. Task 10's five-posting live validation and reviewed
rollout evidence remain separate from offline regression coverage. Dependency
security findings and compatible-upgrade follow-ups remain recorded in
`CVE_MITIGATION_LOG.md`; this documentation change does not mitigate them.

Live `eligibility`, `extraction`, and `reprocess` load `.env` and validate
recognized OpenAI and Anthropic credentials before observing, preparing, or
claiming work. A missing key exits 2 without consuming the queue. Both stage
dry runs, `preview`, `show`, tests, and replay callers need no provider
credential. Unknown LiteLLM provider prefixes are left to LiteLLM instead of
guessing a credential name.

## Discovery components and layering

Within `job_discovery`, the second structural decision is where code is allowed
to point. Three components sit over one shared kernel: `extraction/` owns the
port and every strategy, `persistence/` owns the database, and `batch/` owns
concurrency and the definition of one company's unit of work. The kernel —
`domain/`, `catalog/`, `settings.py` — is the vocabulary all three speak. All
three exist today, alongside `cli/` and `reporting/`, and both discovery entry
points are wired: one command onboards a single board, the other drives the
corpus and is the only discovery component that writes to the database.

Dependencies point inward and never cycle:

```
Enforced today by tests/unit/test_layering.py:

  cli         → batch, catalog, domain, extraction, persistence, reporting,
                settings
  batch       → domain, extraction, persistence
  extraction  → domain, settings
  persistence → domain, settings
  reporting   → catalog
  catalog     → domain
  settings    → (nothing)
  domain      → (nothing inside job_discovery)
```

Two of those rows came out narrower than the design anticipated, and
both for one reason: a component that is *handed* what it needs does not
import it. `persistence` reaches neither `catalog` nor anything above
it, because the catalog is the source of truth for the corpus and the
database only ever projects it, so the projection is handed the
companies to write. `batch` reaches neither `catalog` nor `settings`,
because the scheduler is handed both the companies to run and the
factory that opens database sessions, and its ceilings are policy rather
than shared runtime configuration. `reporting` stays out of `batch`
because rendering belongs to the scan command that invokes a batch, not to the
batch itself.

One row came out *wider* than the design anticipated, and it is the same
principle viewed from the opposite end. The scan command reaches
`persistence` as well as `batch`, because something has to decide where
the database lives, open the engine, and hand the session factory
inward — and that job belongs to the outermost layer. The command is the
composition root, and its two edges are precisely *why* the scheduler
below it needs no route to shared configuration and never imports a
global engine. The inversion shows up as an extra edge here and as a
missing one there; the two observations are one fact. Reading it instead
as a leak would invite the opposite fix — moving engine construction
inward, down to whatever needs a session — which is the change that
would actually break the graph, because it is what would let a strategy
reach the database.

This graph is not housekeeping. Two entry points share one extraction core:
the integration CLI drives one board at a time and produces the JSON artifact a
human reviews before a catalog entry is committed, while the scan command
invokes the batch scheduler to run the corpus concurrently and persist the
result. Both call the same
`extract` coroutine with the same `RunContext`. The integration workflow is
therefore a correctness signal for scheduled runs — but only for as long as a
strategy cannot tell which caller invoked it. A strategy that could reach the
database, or detect that a batch was in progress, could behave differently
under the scan's scheduler than under the integration CLI, and the onboarding
evidence would stop
meaning anything.

`tests/unit/test_layering.py` parses the imports of every module under all four
package roots in `src/` and asserts each package imports only from its allowed
set, which makes the constraint structural rather than a matter of review
discipline. The allowlist is written from the real import graph rather than
from intent, and it may only ever shrink. Widening a row — say
`extraction → catalog` — is therefore a deliberate allowlist edit that
surfaces in review, never something a new import does silently. That
`extraction` may reach neither `persistence` nor `batch` is asserted by
name as well as by table, so the invariant survives a future edit to the
allowlist.

## Extraction strategies

Every run dispatches through one port in `extraction/base.py`: an
`ExtractionStrategy` protocol with a single `extract(company, ctx)` method, a
frozen `RunContext` (model, headless, step cap, target region), and
`build_report(...)` — the sole author of the output shape. Because every
strategy reports through `build_report`, the JSON and terminal summary are
identical in shape no matter how the jobs were found; strategies that never
run an agent emit `None` for the four agent-only fields, rendered as `n/a`.

Two families implement the port.

The **DOM strategy** is the default and covers most of the corpus: agent plus
in-page matcher, as described above.

**API adapters** bypass the browser entirely, querying the ATS or search
platform that backs the board and filtering the returned records by region.
Each is one module under `extraction/ats/` with a per-tenant config block on
the company entry. A board earns an adapter when the DOM path cannot yield an
honest regression artifact or cannot reach the postings at all — three
recurring reasons:

- **Filter state is not URL-addressable.** The region filter lives in
  component state or a request body, so a captured page cannot be replayed in
  its filtered form.
- **The unfiltered board dwarfs the pagination cap.** Any frozen count would
  be an artifact of where the walker stopped rather than a property of the
  board, and would break on every posting turnover.
- **There are no anchors.** A client-rendered board may expose postings only
  as fields in a search response, in which case no matcher extension reaches
  them.

Adding a strategy means extending the name literal in `domain/company.py`
*and* registering the implementation in `extraction/__init__.py`. A unit test
asserts the two sets are equal, so shipping half the change fails loudly. A
registered strategy may legitimately have no corpus entry — the code can be
ready before any board using it is reachable.

## The deterministic matcher

The matcher lives in one file, `extraction/dom/assets/collect_links.js`,
loaded once at import time. The runtime collector, the snapshot capture
script, the regression suite, and the board profiler all execute that same
source. There is no second copy to drift.

**What it scans.** From the top document it descends into every open shadow
root and every same-origin frame it can reach, guarded so that inaccessible
frames are skipped rather than fatal. Closed shadow roots and cross-origin
frames are structurally opaque and stay that way. Each surviving anchor is
gated on CSS visibility, so content the user cannot see does not count.

**How it decides.** An anchor must be same-origin and match one of two URL
shapes relative to a path prefix: the id sits in the path
(`/jobs/12345-engineer`), or the id sits in the query on the prefix itself
(`/careers/requirements/?pId=180`). Fragments are stripped before
deduplication. When both shapes appear on one page the path bucket wins and
the query bucket is discarded, because a query on a listing root is usually a
filter facet rather than a posting; the query bucket is consulted only when
the path bucket comes out empty. That single rule is why choosing the prefix
correctly matters more than any other piece of per-company configuration.

**Declarative narrowing.** Boards that need more discrimination get it through
data, never through a site-specific code branch. A company's link rule can
override the derived path prefix, require a minimum path depth (separating
real postings from shallower marketing chrome under a shared root), and
suppress anchors inside a named container (excluding a "featured" or
"recommended" block whose anchors are indistinguishable from real results at
the URL layer). Each field defaults to a value that leaves matcher behaviour
byte-identical, so adding one is additive rather than a behaviour change.

## Reaching the full listing

Not every board presents its whole listing in one DOM state, so three
mechanisms sit between page load and matcher invocation. All are opt-in per
company and inert by default.

**Pagination.** A walker collects the first state, discovers a next-page
control through a priority-ordered cascade of generic signals (link
relationship, accessible label, visible text, numeric successor, class token,
load-more affordance), clicks it, waits for the collected URL set to change,
then re-collects — unioning across states. It terminates when no control is
found, when a click yields nothing new, when settling times out, or at a hard
page cap. The cascade is deliberately ordered so that semantic signals
outrank cosmetic ones.

**Multi-URL union.** Some boards express a region only as several distinct
URLs — one per city or office — with no single URL covering the target. Such a
company declares those URLs and the runner visits each in turn, unioning the
results. This path runs no agent at all and consumes no API key.

**Page preparation hooks.** Four narrow knobs pin a board to the
deterministic side when the agent fails it reproducibly: inject a stylesheet
before extraction (to reveal anchors hidden by a layout-class rule), click a
repeated expand affordance in bounded rounds, override next-control discovery
with an explicit selector, or — the only prompt-side hook — tell the agent the
filter is already applied via the URL and it must not touch any filter
control. That last one exists because re-applying an already-applied filter
can toggle it *off*, silently converting a filtered board into the full one.

Everything that touches the live page does so through a small `PageDriver`
protocol (evaluate, click, and friends), which is what lets the same collector
code serve the runtime's browser-use session and the capture script's raw
Playwright page without either knowing about the other.

## Region as data

The target region is a single object holding two surfaces: the filter labels
an agent may click, and a predicate that decides whether a structured location
string belongs to the region. The prompt renders the first; the API adapters
apply the second. One definition, so the DOM and API paths cannot disagree
about what the region means.

## Verifying a run

`expected_jobs` is onboarding-only evidence from the queue. It is validated as
a nonnegative JSON integer, kept outside the domain model, and never copied into
`Company`, runtime reports, or the database. The live integration writes only
observations; the onboarding workflow then machine-checks the saved report's
`metadata.error`, `metadata.total_jobs_found`, and `jobs` length against the
queue value.

Two properties matter. The evidence is **never** adjusted to match observed
output; if the two disagree, either the configuration is wrong or the board
moved, and both deserve a human decision. The evidence is also never
interpolated into agent-visible text, so the model cannot curve-fit toward the
number checked after the run. Runtime has no verdict field or strict exit mode.

## Persisting the result

A scan's output is a database rather than a pile of JSON artifacts:
SQLite behind SQLAlchemy's async layer, with three tables — `companies`,
`company_runs`, and `job_urls`. Four decisions in that shape are
structural rather than incidental.

**What is open and whether we looked are separate tables.** `job_urls`
answers the first question and `company_runs` the second. Their
lifetimes differ — the URL set is replaced wholesale on every success
while the run history accumulates — and a single `updated_at` spanning
both would make a failed run indistinguishable from a successful one. A
board that broke this morning would look done this afternoon and would
silently stop being retried. `companies` is the third table and a pure
projection of the catalog, refreshed at the start of every scan so the
database is self-describing; it is never an owner.

**Freshness keys on successes, and crash recovery falls out of that
rule.** The skip decision asks whether a company *succeeded* recently,
not whether it was attempted, which keeps failures eligible for retry
and successes from being repeated inside the window. A scan killed
mid-run leaves batch rows still marked in progress; the next scan reaps them
to failed, and because they are not successes the affected companies
re-run while genuinely-completed ones are skipped. Resumption is
therefore not a separate mechanism, and there is no checkpoint file to
keep correct. The staleness bound the reap measures against is the
per-company timeout, on the grounds that no run may legitimately
outlive its own ceiling.

Two consequences of that rule are worth separating out, because both
were settled by killing a live scan rather than by reasoning. Recovery
does not actually *depend* on the reap: an abandoned row is not a
success, so the company is eligible again the moment the next scan
looks at it, and the reap is only the bookkeeping that closes the
orphaned row once the bound has passed. A run can therefore be retried
before it has been reaped at all. And a kill does not invalidate work
that had already finished — a company whose previous run succeeded
inside the window is correctly skipped immediately after a crash,
because nothing is owed for it. Both follow from asking only about
successes, which is the property that makes the rule worth keeping
narrow.

**A successful extraction replaces the URL set wholesale** — delete and
insert inside one transaction, with no history kept by design. That is
simpler than upsert-plus-prune and, unlike it, cannot leave a stale
posting behind, because there is no "which rows did I not see this
time" bookkeeping to get wrong. The transaction is the failure
boundary: a crash before, during, or after leaves either the previous
snapshot or the new one and never a partial set, so the database stays
safe to query while a scan is writing.

**Workers write directly, with no queue between them and the
database.** A queue plus a single writer earns its complexity when
write throughput saturates the database, when writes need batching, or
when several processes need coordinated ordering, and none of those
holds here: each company produces one transaction of a few dozen rows
after minutes of extraction, so the database is idle almost all of the
time. Every statement lives in one of three repository modules, which
is what makes the decision reversible — if contention ever appeared, a
queue would slot in behind the unchanged repository interface rather
than rippling out into the strategies or the scheduler.

## Running a scan

The scan command invokes the internal batch component, whose three modules have
one responsibility each: one decides whether and how expensively a company
runs, one defines what a single company's unit of work means, and one decides
when. Together they are a semaphore and a gather rather than a workflow
framework, which is the right weight for one operator, one machine, and units
of work with no dependencies between them. Four decisions in that shape are
structural.

**Concurrency is classified by cost, not by strategy name.** The
classifier takes a company rather than a strategy identifier, because
splitting on the name gets exactly one case wrong: a Coveo board
configured to read its search token out of page state opens a real
browser to do so, and therefore costs a Chromium context despite being
an API strategy. Twenty of those in the cheap bucket would exhaust
memory. A test asserts every registered strategy has a declared class,
so a new adapter cannot ship without someone deciding what it costs.
Classification deliberately does not live on the strategy protocol:
widening that protocol would make every existing strategy
non-conforming, and it would hand a strategy knowledge of the scheduler
that the layering rules exist to deny it.

**The two ceilings are independent semaphores.** A browser run holds a
Chromium context and, on the DOM path, an LLM agent bounded by provider
rate limits; an HTTP run is a JSON call bounded only by politeness. One
shared ceiling would make the cheap bucket queue behind the expensive
one, which is the opposite of what a ceiling is for.

**The defaults of 4 and 20 were confirmed by measurement, not chosen by
feel.** The first full-corpus run — 116 companies, 97 of them
browser-class and 80 of those driving an agent — completed in 16 minutes
with every board succeeding and 1504 postings stored. Peak Chromium
residency was almost perfectly reproducible across three independent
runs at a ceiling of 4: 8214 MB, 8425 MB, and 8406 MB, the last of those
during the full run itself. Memory is therefore a function of the
ceiling rather than of what any particular board does, which is what
makes the number worth writing down. (Summed RSS double-counts pages
shared between Chromium processes, so treat it as an upper bound.)

Doubling the ceiling to 8 raised peak residency to 12615 MB — about 50%
more — while wall time landed inside the run-to-run noise of the ceiling
of 4, whose own repeats spanned 123s and 141s on the same 16 boards. The
extra slots bought nothing measurable because per-board time is
dominated by page settle and third-party latency rather than by waiting
for a slot. Raising the ceiling therefore costs memory and returns
throughput only once the corpus is large enough that boards genuinely
queue.

The more useful finding is which resource actually binds. Across 80
agent-driven boards at a ceiling of 4 the run produced **no provider
rate-limit errors at all**, so on a 32 GB machine the browser bucket is
bounded by memory long before it is bounded by the LLM provider. The
HTTP ceiling, meanwhile, has never yet bound anything: the corpus holds
only 19 HTTP-class boards against a ceiling of 20, and all 19 completed
in 5 seconds with no failures. Both numbers are worth re-measuring when
the corpus grows, and the browser one is worth re-measuring on a machine
with different memory.

**Concurrency changes no board's count.** Cost is not the only thing a
first full run has to establish. The shared-core constraint says a board
must extract the same set under the scheduler as under the integration
command, and that is a claim about quality rather than throughput. The
run's count comparisons against then-current onboarding evidence looked
alarming on their own: of 60 measured boards, 20 were equal, 25 lower, and 15
higher, and the
deterministic API adapters matched only 2 of 14. Re-running every
deterministic mismatch and every empty agent board sequentially through
the integration command, one board at a time with no concurrency,
reproduced the scan's number exactly on all 23. The disagreement was
between the boards and onboarding counts that were days to weeks old, not the
batch scheduler degrading extraction under load. Those measured reruns remain
useful scheduler evidence, but queue counts do not become runtime health data.
Inspect observed status, stored URL count, errors, and timestamps after a scan.

**The worker is the failure-isolation boundary.** Failure modes across a
corpus of third-party sites are open-ended — a crashed browser, a
provider rate limit, DNS, a redesign that breaks a selector — so the
contract is that no single board aborts the batch. Every board-level
exception is caught there and written to the run history for an operator
to read, while interrupt and cancellation still propagate so Ctrl-C
behaves normally. An extraction returning zero jobs is a **successful
run**, never a failure: marking it failed would put honestly empty boards in
the retry path forever and hide real breakage among them. Crash recovery needs nothing of its own here — the
scheduler reaps abandoned runs before any company starts, and the rest
follows from the freshness rule above.

**The scheduler is handed its inputs.** It receives the companies to run
and the factory that opens database sessions rather than importing the
catalog or a global engine. That is what holds its layering row to three
entries, and it is what makes the component testable: a fake strategy
and a temporary database exercise the real scheduler, worker, and
repositories with no browser and no network in the loop.

Two further decisions belong to the scan command that invokes a batch rather
than to the batch itself, and both fall out of the isolation boundary
above.

**The exit code reports whether the scan ran, not whether every board
succeeded.** A board-level failure is already data, recorded in the run
history with its error text, so a scan that reached the end exits zero
even when boards inside it failed. A non-zero exit is reserved for the
scan being unable to start at all: a handle that resolves to nothing,
a selection that empties out, a database with no schema. Folding board
health into the exit code would contradict the contract that a
third-party failure is an ordinary event, and the signal would stop
carrying information the first week a site went down. The single-board
command also reports extraction failure through its observed error data rather
than through a count-comparison mode; no strict verdict mode exists.

**The aggregate summary is rendered by the scan command, not by the
reporting layer.** Per-company JSON still routes through the one module
that authors that artifact, so the output format keeps exactly one
writer. But an aggregate summary reads the batch's own result object,
and teaching the reporting layer to understand the batch package would
invert a dependency to buy a symmetry that nothing needs.

## The regression model

Two corpora, deliberately separate.

**Frozen DOM fixtures.** Every DOM-strategy company contributes a captured
copy of its rendered listing page plus metadata recording the observed
unfiltered count.
Multi-state boards store one file per state. The suite loads each document
into a real Chromium page under its original base href, runs the production
matcher, and asserts the union matches the recorded count. Capture bakes
visibility decisions and open shadow roots into the serialized HTML so a
JavaScript-disabled replay reaches the same measured count the live matcher did.

**Recorded API payloads.** Every API-strategy company contributes a captured
response, replayed through a mocked HTTP layer. An API-strategy company
deliberately has no page fixture — substituting the payload *is* the point,
since the reason it took the API path was that no honest page fixture exists.

Fixtures freeze the **unfiltered** listing, not the queue's onboarding
expectation. This is the same separation of concerns as the central split: the
fixture validates the matcher's counting, while the live report records what
the integration observed after filtering. Conflating them would produce failures that localise to neither. A
board whose configuration suppresses a container is the one case that must be
captured *with* suppression active — the suppressed sections are typically
personalized and drift independently of the real results, so freezing one
would guarantee a flaky count.

Where a URL rule is mirrored outside the JavaScript matcher — an API adapter
that must filter anchors the same way — a parity test runs both engines over
the same input and asserts identical output, so the mirror cannot silently
diverge. Pre-commit gates the whole suite on any change to the package,
migrations, scripts, tests, or dependencies, and CI runs it on every pull
request before anything reaches `main`.

## Integrating a board

Each new company follows a fixed pipeline, and every stage is a gate:

1. **Profile** the board read-only — anchor census per candidate prefix, frame
   and shadow map, pagination affordances, filter controls, platform
   fingerprints. Nothing is driven and nothing is written.
2. **Settle the prefix**, then confirm the count deterministically with no
   agent in the loop.
3. **Run live**, capture the exact `Output:` report path, and externally require `metadata.error is None` plus `metadata.total_jobs_found == len(jobs) ==` the queue's `expected_jobs`.
4. **Freeze** the fixture — page snapshot or recorded payload.
5. **Run the gates**: format, lint, types, and the full corpus.
6. **Commit once**, config plus fixture together.

The profiler's suggested configuration is a starting point, never applied
without the later stages confirming it. Failure at any stage is reported as a
blocker with evidence rather than worked around by loosening the queue evidence.

## Invariants

These are the rules that keep the above coherent. Breaking one is how this
design would decay.

- The matcher is the only thing that decides what a job link is. The model
  never supplies URLs.
- Per-board differences live in configuration, not in code branches. No
  company name, host, or posting id appears in the matcher.
- Dependencies point inward. `extraction` never imports `persistence` or
  `batch`, so a strategy cannot tell which caller invoked it and cannot behave
  differently under the scheduler than under the integration CLI.
- No single board aborts a batch. A third-party failure becomes a
  recorded outcome, and an empty board is a success rather than a failure to
  retry. Runtime retains observed status, URL count, errors, and timestamps.
  The scan exit code reports whether the scan ran, not whether every board in
  it succeeded.
- The matcher JavaScript has exactly one copy on disk.
- Every opt-in knob defaults to inert, so adding one cannot change any
  existing board's behaviour.
- Every emitted URL is read from the page or payload, not reconstructed —
  except where a platform genuinely publishes no posting URL, in which case
  the synthesis must be verified against live responses before it ships.
- Fixtures capture the unfiltered board; only onboarding compares a live report with queue evidence.
- `expected_jobs` remains immutable onboarding-only queue evidence and never enters `Company`, runtime reports, or the database.

## Alternatives considered

The regression harness came first, deliberately, before any restructuring of
the matcher. It was the enabling investment: with the corpus in place, every
later change to extraction could be validated across every previously working
board in seconds, which is what made the rest safe to attempt.

A **per-ATS adapter registry** keyed on hostname was the original plan for
handling recurring platforms. It was deferred until enough integrations had
accumulated to show which families actually recur, then generalised on
arrival: dispatch is per *data source* rather than per hostname, which is
strictly more expressive — it covers platforms that answer over HTTP as well
as those that merely share a URL convention, and it leaves the DOM path as the
default rather than a fallback.

A **per-company URL regex** was rejected as the primary mechanism. It taxes
every integration with authoring and maintaining a pattern even where the
default derivation works, and it moves the extraction logic into data that no
test can meaningfully constrain. The declarative link-rule fields are its
replacement for the cases that genuinely need more expressiveness: they are
narrow, individually testable, and inert unless set.
