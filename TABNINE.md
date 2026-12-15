# TABNINE.md

Guidance file for the Tabnine CLI when working in this repository. Keep this file's project facts consistent with `CLAUDE.md`; both are guidance surfaces for different AI assistants and neither should drift from the other when the architecture changes.

## Project Overview

`job-discovery` answers one question a few times a week: **what job postings are open right now.** It extracts job-posting URLs from a corpus of real career sites, and it exists to stress-test one design decision — **navigation is non-deterministic, extraction is deterministic** — against a large, diverse corpus before the approach is trusted in a production pipeline.

For each configured company, a `browser-use` agent (OpenAI model routed via LiteLLM) drives the career page: loads the board, applies a location filter, reveals lazily-mounted content, and expands collapsed sections. The agent never decides what counts as a job link — that judgement belongs to a single JavaScript matcher (`collect_links.js`) which runs inside the page via `page.evaluate` and returns same-origin `<a>` tags matching a per-company path prefix. A regression harness replays the shipped matcher against frozen page snapshots so counting behaviour can be validated offline in seconds across the whole corpus.

Only one of the seven registered strategies drives an agent at all; the other six are plain HTTP against the ATS or search platform backing the board. "Agent" therefore names a mechanism inside `extraction/dom/`, not the system.

Read `docs/ARCHITECTURE.md` for the design rationale and invariants. Read `blockers/INTEGRATION_BLOCKERS.md` for the catalogue of site behaviours that resist extraction (referenced as C1–C24 throughout the codebase). Read `CLAUDE.md` for the equivalent guidance surface aimed at Claude Code.

Job processing adds three sibling packages. The dependency-free `job_eligibility` leaf exposes the one-shot eligibility prompt (five sections, six synthetic examples whose text occurs in no corpus posting), a strict four-field verdict schema (`decision`, `reason`, `supporting_evidence`, `conflicting_evidence`), structural validation, and word-level evidence grounding. `job_extractor` validates grounded extraction responses. `job_pipeline` owns identity, content acquisition, model calls, durable decisions, lifecycle, persistence, the runner, and the six `integrate`, `preview`, `eligibility`, `extraction`, `reprocess`, and `show` commands. The project is pre-production and has only ever run on one machine, so its data is disposable and a design is replaced outright instead of kept compatible: there are no version tags, legacy columns, upgrade paths, or history kept for its own sake. Eligibility runs `gpt-5.4-mini-2026-03-17` at medium reasoning effort; `docs/ELIGIBILITY_FLOW.md` records how it was evaluated (24 development, 8 held-out, and 51 blind postings), its known weaknesses, and next steps. Implemented code and offline tests are not evidence of live quality.

## Building and Running

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). All commands run through `uv`.

Setup the environment and Chromium (needed for both the live agent and the snapshot regression suite):

```bash
uv sync --extra dev                  # runtime + dev deps
uv sync --group test                 # pytest, pytest-playwright, respx
uv run playwright install chromium
cp .env.example .env                 # add OPENAI_API_KEY for live DOM runs
```

Three console scripts are registered. `job-discovery` dispatches `integrate` and `scan`; `job-agent-lab` is the frozen integrate alias. `job-pipeline` implements six subcommands: `integrate`, `preview`, `eligibility`, `extraction`, `reprocess`, and `show`.

`job-pipeline integrate` is separate from discovery integration: it captures one explicit posting without models, credentials, database work, or observation. Required flags are `-c/--company HANDLE`, `--url`, `--output`, and `--context {http-only,browser-fallback,forced-render}`; optional flags are `--timeout-seconds N` (positive integer, default 180), repeatable `-v/--verbose`, and `-h/--help`. HTTP-only has no browser; browser-fallback tries HTTP and retries only `empty_content` with forced rendering and another HTTP fetch; forced-render starts forced but still cannot bypass HTTP failure. Timeouts apply per invocation after slots, with a separate timed target preflight. Production parity requires equivalent browser availability and effective force state; `probe_posting.py` and `capture_posting.py` call the lower-level ladder, not the shared orchestration.

Exit 0 is captured/pending review, never approval. Exit 1 labels startup/acquisition failure, secret refusal, or publication error; invalid inputs and preflight destination conflicts exit 2. Terminal diagnostics contain no bodies or HTML. Artifact refusal is not acquisition failure; a failed acquisition may publish metadata-only evidence. Complete bundles publish without overwriting existing destinations, using a cooperative sibling `.<name>.lock`. Recovery after an uncatchable kill is manual only: ensure no running writer before removing an abandoned lock. Never auto-remove it; hostile parent-directory mutation is outside the guarantee. Ctrl-C prints `Interrupted.` and exits 130, with no durable integration work to reap.

The posting skill continues beyond the CLI's unchanged capture-only `pending_review` label to final automated success or failure. The acquisition harness supports either human-approved `review.json` or automated `validation.json` with `human_approval=false`, a complete independent browser `reference.json`, and required passages covering the full reference. All original headings, substantive text, title, and location (or confirmed source absence) must be preserved after Unicode NFKC/whitespace normalization; passage order, heading placement, and formatting are nonblocking. Validation binds the content hash and byte digests, including `meta.json` and `reference.json`; human review remains separate and is not mandatory. GAP was checked live automatically: all original text and headings were present, with order differences accepted. Its tracked snapshot is `tests/fixtures/acquisition/growth_acceleration_partners/senior_databricks_apps_full_stack_engineer/`. This is not human approval or company-wide coverage. Frozen selection replay uses parent HTML and an optional selected frame, freezing the date only when timezone-aware `retrieved_at` and `captured_at`, ordered in UTC, bound the capture interval within one UTC day. `retrieved_at` alone is not the actual evaluation date; cross-midnight captures must be recaptured. This replay constraint changes no production behavior and is not full network/browser replay. `docs/ELIGIBILITY_FLOW.md` defines both evidence formats.

`preview` reports eligibility work, extraction backlog, in-progress jobs, and terminal dispositions. Each stage's would-process count is capped by `--limit`; `--by-company` repeats the sections. `--no-observe` reads a transactionally consistent SQLite online backup, never separate database/WAL copies.

Both stage dry runs reuse preview without HTTP, browser, or model clients or provider credentials. `eligibility --dry-run` observes and may create jobs or update sources and last-seen timestamps. `extraction --dry-run` does not observe or write rows. Neither reaps attempts or creates pipeline runs.

`reprocess` requires an audit reason and restarts explicit jobs, or one company's unknown jobs, from `fetch`, `eligibility`, or `extraction`, preserving history and invalidating downstream current records. From `fetch` or `eligibility` it stops ready; from `extraction` it only extracts. Explicit jobs may be outside the snapshot; completing their second stage then requires `reprocess --from-phase extraction`, not ordinary extraction. `--json-output DIR` is accepted by `extraction` and `reprocess`, not `eligibility`; extraction rejects HTTP/browser concurrency flags. `show` prints audit metadata and accepted results, labels attempts in the current stage, and shows each attempt's `run_stage` and `run_trigger`, never stored posting bodies.

Run the extractor end-to-end. The `-c` flag matches by alias, then acronym, then substring against `catalog.COMPANIES`:

```bash
uv run job-agent-lab                                        # every company
uv run job-agent-lab -c akurey                              # one company
uv run job-agent-lab -c gap --headed --model gpt-4o --max-steps 25
uv run job-discovery integrate -c akurey                         # identical, via the dispatcher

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
```

Results are written as timestamped JSON to `./output/` (gitignored) and a summary is printed to the console. Runtime reports observations and has no verdict field or `--strict` mode.

`OPENAI_API_KEY` in `.env` is required for live `strategy="dom"` discovery runs and for live pipeline `eligibility`, `extraction`, or `reprocess` with an OpenAI model. Anthropic models require `ANTHROPIC_API_KEY`. Pipeline model commands load `.env` and preflight recognized credentials before observing, preparing, or claiming work; missing credentials exit 2 without consuming work. `integrate`, both stage dry runs, `preview`, `show`, unit tests, snapshot tests, replay callers, API discovery strategies, and `pre_filter_urls` companies need no provider credential.

Format, lint, type-check, and test:

```bash
uv run ruff format . && uv run ruff check . --fix
uv run mypy                                      # src, scripts, tests, migrations
uv run --group test pytest tests/                # full suite
uv run --group test pytest tests/unit/           # browser-free
uv run --group test pytest tests/snapshots/      # needs Chromium
```

Pre-commit gates ruff, mypy, and the full test suite on any change under `src/`, `migrations/`, `scripts/`, `tests/`, or either `integrate-company` skill copy, and on any change to `pyproject.toml` or `uv.lock`. The trigger covers the whole package rather than a couple of subpackages because anything narrower silently exempts the rest: while it named only `extraction` and `domain`, a code-only change to `cli/`, `batch/`, or `persistence/` ran no tests at all. The ruff and mypy hooks run through `uv run`, so they use the versions pinned in `uv.lock` — the same ones the commands above and CI use — and the mypy hook checks the whole `files` set in `pyproject.toml` rather than only the staged files, so a green `uv run mypy` means the hook passes too.

CI (`.github/workflows/ci.yml`) runs on every pull request and on `main`: `static` (the pre-commit hooks other than the test hook, plus a `uv.lock` freshness check), `unit`, `snapshots` (Chromium on Linux), and `package`. That last job exists because every test imports the package from an editable install with the test group present: it installs the built wheel into a clean environment on Linux, loads both JS assets, checks that every module the package imports — including imports inside functions — is installed, runs all three console scripts (including target-free, credential-free `job-pipeline integrate --help` outside the checkout, asserting no database is created), migrates a fresh database up, down, and up again, requires a single Alembic head, plans a `scan --dry-run --all`, and exercises `preview` plus both pipeline stage dry runs against the migrated database. CI holds no secrets and must stay that way — the suite is designed to pass without `OPENAI_API_KEY`, and a live agent run is never a merge gate. The ruleset on `main` requires only the `ci-ok` aggregate (plus `pr-title`), so a job can be added or renamed without touching it. Never put `paths:` filters on that workflow: a required check whose workflow is skipped never reports, and the pull request waits forever. uv is pinned in the workflow to the version used locally; bump it there when upgrading uv.

Alembic owns the schema as one squashed revision (`0001`). The gitignored database defaults to `data/job-discovery.db` and is disposable: while the project is pre-production, change the schema by editing the models, regenerating that single revision, and recreating the database, not by adding an upgrade step.

```bash
uv run alembic upgrade head                        # create the database
rm migrations/versions/0001_*.py && uv run alembic revision --autogenerate -m "initial schema" --rev-id 0001   # regenerate after a model change (against an empty database)
sqlite3 data/job-discovery.db 'select * from job_urls'  # query it directly
```

The connection URL is built by `migrations/env.py` from `settings.DATABASE_PATH`; `sqlalchemy.url` in `alembic.ini` is deliberately empty so the path has one source of truth. The path defaults to `data/job-discovery.db` and is overridden by the `JOB_DISCOVERY_DB` shell variable (not a `.env` key: Alembic never loads `.env`). `job-discovery scan --database PATH` points one scan elsewhere, but Alembic has no such flag, so a non-default database is migrated with `JOB_DISCOVERY_DB=PATH uv run alembic upgrade head`; the schema preflight prints that exact command when it applies.

`job-discovery scan` is the only writer of the discovery URL snapshot; database-backed `job-pipeline` commands write processing and audit tables. These workflows preflight the migrated schema; `job-pipeline integrate` does neither and needs no database. A scan selection is mandatory — there is no bare invocation that means "the whole corpus" — because a full scan drives hundreds of boards, many of them paying for a browser and an LLM:

```bash
uv run job-discovery scan --dry-run --all                  # plan only, writes nothing
uv run job-discovery scan -c speechify -c cloudbeds        # two boards
uv run job-discovery scan --all --exclude accenture        # everything but one
uv run job-discovery scan --companies queue.txt --force    # a file of handles, ignore freshness
```

Handles resolve exactly as `integrate -c` resolves them, and unknown ones abort before any work starts. `--dry-run` is the first thing to reach for when a scan misbehaves: it prints which companies would run, which are skipped as fresh, and the concurrency ceilings, without writing even the catalog projection. A completed scan exits zero even when individual boards failed, matching `integrate`'s default; query `company_runs` for board health rather than reading the exit code.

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

The leaves are pure: text in, prompt/schema/grounding out. They never call a model, open a browser, or touch persistence. The eligibility model authors the decision in one call; Python never re-derives geographic meaning. Only the canonical missing-information `unknown` may cite no evidence, every other verdict needs a supporting excerpt, an excerpt cited in both buckets is rejected, and repeats inside one bucket are merged. An excerpt is grounded when its words occur in the posting as one unbroken run of whole words in the same order: case, punctuation, symbols, and whitespace are ignored, while paraphrase, reordering, partial words, and text stitched from separate passages fail. The stored evidence is the posting's own text for the matched span, not the model's copy. Grounding proves quotes exist, not that they were read correctly. `job_pipeline` persists the decision, reason, supporting and conflicting evidence, and the automatic prompt hash atomically, reuses a decision only for the same content and prompt hash, and runs extraction for jobs whose current decision is eligible on the same stored content.

Pipeline models share discovery's `Base` and one Alembic chain. Their company foreign key uses `RESTRICT` so durable processing history cannot disappear with a catalog edit. Statuses are `new`, `ready_for_extraction`, `in_progress`, `retry`, `completed_eligible`, `completed_ineligible`, `unknown`, `unavailable`, `failed`, and `merged`. Ordinary commands skip terminal statuses; unknown stays terminal unless explicitly reprocessed.

Eligibility syncs the catalog, observes discovery URLs into logical jobs, and claims current-snapshot `new` jobs or due retries at `fetch`/`eligibility`. Its atomic hand-off stores or re-verifies the eligible decision, finishes the attempt as `ready_for_extraction`, releases the lease, and resets `attempt_count` to 0. Extraction claims current-snapshot ready jobs or due retries at `extraction`; it never fetches, decides eligibility, observes, syncs the catalog, or constructs HTTP/browser resources.

Extraction reads snapshot membership without writing it, resolving merged aliases through their canonical chains and omitting unobserved URLs. Out-of-snapshot ready jobs remain ready. Missing current content, a missing or non-eligible current decision, or a decision on different content immediately makes extraction `failed` with `missing_checkpoint`, without a model call or retry.

`attempt_count` counts attempts in the current stage, not lifetime history. Each stage defaults to three attempts (`internal` failures at most two), with one-day then two-day retry delays, resuming from `next_phase`. Hand-off gives extraction a fresh budget. Runs use `eligibility|extraction` with `scheduled|reprocess`.

`current_attempt_id` is the ownership lease: phase advances, checkpoints, merges, and releases verify the active attempt so stale workers cannot overwrite newer state. Every production stage-ending transition commits the job change, lease release, and attempt finish together, so every unfinished attempt is the current lease of an `in_progress` job. Content, accepted eligibility, and accepted extraction are durable checkpoints; recovery needs no external file. Startup reaping closes only stale unfinished attempts still leasing `in_progress` jobs, marks them `interrupted`, and makes the jobs due for retry. Reaping is scoped by `next_phase`, not selection or the original run stage: eligibility owns `fetch`/`eligibility`, extraction owns `extraction`.

`--timeout-seconds` bounds each active network or model step after acquiring its slot, never slot wait time. Eligibility claims at most `http_concurrency + model_concurrency` jobs; extraction at most `model_concurrency`. Both stages reap after four timeouts (`STALE_ATTEMPT_PHASES`); eligibility holds at most three timed steps and extraction one. Ctrl-C unwinds resources and exits 130; a later invocation of the owning stage recovers stale work. Individual job failures exit 0.

Different stages can overlap, but snapshot reads and observation are not one cross-company transaction, so concurrent scans or observation can change a planner's view. Claims guard against duplicate ownership. Ceilings are per invocation, not global; avoid same-stage overlap with different timeouts because a shorter stale bound can reap a live attempt.

Duplicate merging is conservative because a merge cannot be undone from the CLI. A JSON-LD requisition id counts only when it is the `PropertyValue` `value` (never the organization `name`), exactly one other live job carries it, and the two titles agree, so a board that stamps every posting with one identifier never collapses into one job. The content fingerprint hashes the whole normalized text, not a prefix, so two roles behind a long shared preamble stay distinct. A duplicate another worker is processing is left for that worker. A redirect may land on a sibling subdomain or a known ATS host; anything else is off-site. Date and frame closure precedence are specified below.

Each pipeline repository call gets its own short-lived session. Never hold a session across network, browser, or model awaits, and do not reuse a session between repositories that own their transactions.

`opportunity-screening-v2` holds 32 reviewed postings: 24 development cases with operator-reviewed `expected_evidence.json` obligations (supporting, conflicting, or either-bucket excerpts plus conflict pairs) and 8 held-out `exposed_regression` cases. `opportunity-screening-blind-v1` holds 51 blind cases with reviewed obligations. An obligation is met when a cited excerpt contains one of its alternatives as a run of whole words. Draft obligations credential-free with `scripts/draft_expectations.py`, require operator review, record or replay at least five times with `scripts/evaluate_leaf.py`, and never treat an unreviewed draft as truth. The gates require at least 99% grounded calls and measure critical evidence recall over grounded calls; gate results fail while any obligation is pending, any divergent reason lacks an accepted operator disposition, or held-out or blind evaluation lacks a freeze record written by a passing development run. Live model comparison is manual and must not become a secret-bearing CI gate. `LiteLLMCaller` pins `temperature=0` unless a `reasoning_effort` is given, because reasoning models reject it; `scripts/evaluate_leaf.py --reasoning-effort` binds recordings, reason reviews, and freeze records to that effort. Offline `ReplayCaller` and evaluator replay need no provider credential. `scripts/evaluate_leaf.py --record` and `scripts/replay_eligibility.py run` need one only when a required artifact is missing and a live provider call must be made; neither runs in CI.

There are no version tags to bump. `ELIGIBILITY_PROMPT_HASH` and the extractor's `PROMPT_HASH` are automatic fingerprints that change whenever prompt, input-wrapper, or schema bytes change: each decision stores the eligibility hash, a decision is reused only under the same hash, and evaluation recordings are tied to it so one prompt's answers are never scored as another's. Changing the prompt, the grounding rules, or the model never blocks the pipeline and never reprocesses jobs on its own; `reprocess --from-phase eligibility` re-decides a job. Eligibility defaults to `gpt-5.4-mini-2026-03-17` at `medium` effort (`settings.ELIGIBILITY_MODEL` and `ELIGIBILITY_REASONING_EFFORT`); extraction keeps `gpt-4.1-mini` (`DEFAULT_MODEL`), which was never compared against another model. `eligibility`, `extraction`, and `reprocess` accept `--reasoning-effort {minimal,low,medium,high}`, which sends that effort to a reasoning model instead of `temperature=0`; each pipeline run and attempt records it in a nullable `reasoning_effort` column (null means temperature 0). Unset, eligibility uses the default model's `medium` effort; an explicit `--model` drops that default effort, and extraction uses none.

Technology normalization belongs in `job_extractor/normalize.py` and its packaged alias table, never in the prompt. Preserve source mentions and evidence.

### Posting frames, diagnostics, and remaining work

`docs/ARCHITECTURE.md`'s posting acquisition sections specify the full selection and safety contract. HTTP tries qualifying JobPosting JSON-LD then main text before rendering; forced rendering still fetches but skips HTTP content selection. The worker normally retries HTTP `empty_content` with forced rendering, and a prior `empty_content` attempt forces rendering when a browser is available. Extraction only reuses stored text.

`render_page()` captures top-level HTML plus child documents; `render()` keeps its string API. Frames are fallback-only: the ladder skips frame inspection when the rendered parent already supplies qualifying content or a decisive closure, counting elements in `frames_found` but leaving `frames` empty. A stale parent date with short main text and no closure phrase in either main text or its JSON-LD description still permits capture for frame corroboration. Standalone `render_page()` captures by default; `render()` only counts frames. Captured documents are discarded if their document identity, URL, or sandbox changes during serialization; final cross-origin or opaque-sandbox documents are excluded. Parent content or closure wins over captured frames. Enumerate top-document `iframe, frame` elements in document order, including open shadow roots but not nested frame documents or closed roots. Inspect only the first `MAX_CAPTURED_FRAMES = 10` elements (rejected elements consume slots; the rest are `over_limit`). Require a frame handle, Playwright visibility, a box at least `MIN_FRAME_WIDTH_PX = 100` by `MIN_FRAME_HEIGHT_PX = 100` CSS px, and no sandbox lacking `allow-same-origin`. Accept exact `about:blank`/`about:srcdoc` or the page's scheme/host/effective port. Sibling subdomains are cross-origin. `FRAME_READ_TIMEOUT` bounds each document read to five seconds, not all inspection operations; detached/unreadable/timed-out reads are isolated. Never navigate or separately fetch a frame.

A frame must independently supply at least `MIN_CONTENT_CHARS = 400` characters of its chosen JobPosting description or main text; parent chrome never qualifies it. Choose the longest JobPosting description within a document. Qualifying JSON-LD uses description then own main text with normalized paragraph deduplication. Rank open frames by qualifying JSON-LD over main text, then resulting text length, then lower zero-based element index. Select exactly one, without a semantic widget classifier or site allowlist.

A parseable `validThrough` strictly before today's UTC date closes a document if its own main text or corroborating body has a closure phrase, or that body is shorter than 400 characters. Frames corroborate with their own main text; the rendered parent uses the best open frame's text when available, otherwise its own main text. This prevents a stale parent date plus short chrome from closing an open framed description. Qualifying text containing a closure phrase closes; short frames with closure phrases also count as closed. Page content or closure wins; otherwise an open qualifying frame beats closed siblings, then the first closed frame wins if no frame qualifies, else `empty_content`. Short parent closure text alone is not an independent page decision without the date rule, but composed text is checked again for closure.

Frame fallback stores parent main text first, then selected frame content, deduplicating normalized whitespace-equivalent paragraphs case-sensitively in first-occurrence order. Title precedence is frame JSON-LD title → parent JSON-LD title → parent `<title>` → frame `<title>`. Requisition id/raw JSON-LD use the frame's posting if present, otherwise the parent's posting, not per-field fallback. Provenance is `rendered_frame_jsonld` or `rendered_frame_main`; `job_contents.method` needs no migration and existing `show` displays it. `acquisition_html` remains parent HTML; `frame_html` holds only the selected frame HTML. Neither HTML field nor the acquisition trace is stored in the database; traces on successes/failures have `compare=False`.

`capture_posting.py` writes `page.html`, `content.txt`, and `meta.json`, plus `frame.html` when `frame_html` is non-empty; metadata always has a boolean `frame` flag. It scans parent HTML, frame HTML, composed text, and metadata for possible secrets before writing fixture files and atomically publishing the temporary directory. This is pattern-based refusal, not HTML sanitization. `probe_posting.py` prints method/text length or failure category, status, redacted resolved/source-key URLs, and available trace page characters, found/inspected/qualifying totals, selected index, and per-frame index/origin/outcome/characters. It does not print bodies, titles, requisition ids, or raw failure messages. The probe creates no fixture files and neither script calls a model or writes the database; capture writes only the explicitly requested fixture directory.

`integrate`, `eligibility`, `extraction`, and `reprocess` accept repeatable `-v/--verbose`; `preview` and `show` do not. Integration's `-v` logs status/category/method/HTTP status/effective force/elapsed time per completed invocation; `-vv` adds safe attempt step/frame metadata, not worker identities or bodies. The following worker diagnostics apply to stage commands. Quiet configuration is a no-op, preserving default output, not resetting prior in-process logging. `-v` enables INFO worker outcomes plus one acquisition line per completed `acquire()` call (HTTP then render can mean two; checkpoint-only extraction means none). Fields include run/job/slug, last step/status/URL, method or failure, text/page characters, `frames=found/inspected/qualifying`, selected index, elapsed time, and safe reason. Inspected counts non-`over_limit` entries; qualifying counts `selected` plus `qualifying`. `-vv` adds per-step status/page characters/JSON-LD/timing and per-frame index/origin/outcome/characters, with sanitized element id/title capped at 60 characters.

Helpers are in `job_pipeline.runner.diagnostics`, not root `job_pipeline.diagnostics`, to preserve the unchanged layering graph. Configure only `job_pipeline`, with one named `job_pipeline.cli` handler resolving stderr at emit time and propagation enabled; do not touch root or third-party logger settings. Diagnostics create no files and do not change stdout. URLs retain HTTP(S) scheme/host/optional port/path only; strip userinfo/query/fragment and replace invalid URLs with `<unparseable-url>`. Messages retain the first line, redact embedded URLs and recognized credential patterns, collapse whitespace, and truncate (200 by default, 4096 in the handler); exception/stack payloads are removed. Acquisition reasons use fixed known messages or category-only fallback. Never log posting bodies, HTML, model I/O, or credentials. Visible paths/labels and independently configured propagated handlers mean this is not arbitrary-secret detection.

Request interception remains unchanged: public HTTPS validation and the existing host policy guard all navigation requests, including child frames. An unrelated third-party iframe navigation can still reject the whole render as terminal `off_site_redirect`; excluding its content does not bypass that earlier guard. This suspected behavior remains to be reproduced in capability-map follow-up O4, including iCIMS `in_iframe` wrappers. A long unrelated same-origin frame can still win structural ranking; provenance and diagnostics expose, not eliminate, that risk. O5 tracks talent-pool policy before the next full RecruitCRM eligibility run; O6 tracks the real ticket number. The operator-reported five-posting live review returned `rendered_frame_main` with correct titles and locations for all five. Pre-existing trafilatura omissions remain: Recruiting Coordinator loses one sentence and headings; Account Manager loses a 436-character introduction and headings. This is not verbatim visible-text parity; the text extractor remains unchanged. Live evidence is separate from offline tests. Existing dependency-security findings and compatible-upgrade follow-ups remain in `docs/CVE_MITIGATION_LOG.md`, unchanged by documentation work.

### Discovery components and the shared kernel

Three components sit over one shared kernel. `extraction/` owns the port and every strategy. `persistence/` owns the database. `batch/` owns concurrency and the per-company unit of work. The kernel — `domain/`, `catalog/`, `settings.py` — is the vocabulary all three speak.

All three components exist today, alongside `cli/` and `reporting/`, and both subcommands are wired: `job-discovery integrate` drives one board at a time and `job-discovery scan` drives the corpus.

Discovery's SQL statements live in `persistence/`'s three repository modules (`catalog_repo`, `jobs_repo`, `runs_repo`) and `engine.py`, so transaction boundaries and error translation have exactly one home. `engine.py` owns the connection URL and the four SQLite pragmas; `models.py` owns the three tables.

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

Two rows are narrower than initially anticipated, and both for the same reason: a component that is *handed* what it needs does not import it. `persistence` does not reach `catalog` because `sync_catalog` receives the companies to write as an argument rather than importing `COMPANIES`. `batch` does not reach `catalog` or `settings` either — the scheduler is given both the companies to run and the session factory to use, and its ceilings are policy that lives in `batch/policy.py`. `reporting` stays out of `batch` because rendering belongs to the scan CLI that invokes a batch, not to the batch itself.

The `cli → persistence` edge is that same principle seen from the other end. Something has to decide where the database lives and open the engine, and that job belongs to the outermost layer: `cli/scan.py` is the composition root, which is *why* `batch` can be handed a session factory instead of importing one.

`tests/unit/test_layering.py` parses every module's imports with `ast` and asserts each package imports only from its allowed set, which makes this structural rather than a matter of discipline. A strategy cannot write to the database, cannot know a batch is running, and cannot behave differently under the scheduler than under the integration CLI. The allowlist is written from the real graph, covers the packages actually present, and may only ever shrink. Because each row is the real graph rather than an intention, widening one — say `extraction → catalog` — is a deliberate allowlist edit that surfaces in review, never something a new import does silently. That `extraction` may reach neither `persistence` nor `batch` is asserted by name as well as by table, so the invariant survives a future edit to the allowlist.

The reason this matters is that two entry points share one core. The `integrate` CLI iterates sequentially and writes a JSON artifact a human reviews before committing a catalog entry; the batch scheduler runs the corpus concurrently and persists the current URL set. Both call the same `extract` coroutine with the same `RunContext`. If they could diverge, the integration workflow would stop being a correctness signal for scheduled runs.

### The central split

Every run dispatches through one port: `extraction.get_strategy(company.strategy).extract(company, ctx)`. The port is defined in `src/job_discovery/extraction/base.py` and consists of the `ExtractionStrategy` Protocol, the frozen `RunContext` (model, headless flag, step cap, target region), the `STRATEGIES` registry, and `build_report(...)` — the single author of the output shape.

Two families implement the port. `strategy="dom"` (the default) runs the browser-use agent under `GOAL_PROMPT` alongside the deterministic matcher. The six API adapters — `greenhouse`, `phenom`, `talentbrew`, `coveo`, `peopleforce`, `bamboohr` — live under `extraction/ats/` and bypass the browser entirely, querying the ATS or search platform that backs the board and filtering the returned records by region. Each API strategy earns its module when the DOM path cannot yield an honest regression artifact or cannot reach the postings at all. The one exception to "no browser" is `coveo` with `browser_token_key` set, which opens a browser session purely to read a search token out of page state.

Adding a new strategy requires extending the `StrategyName` literal in `domain/company.py` **and** registering the implementation in `extraction/__init__.py`. A unit test asserts the two sets are equal, so shipping half the change fails loudly.

### Package layout

The `src/job_discovery/` tree is organized so each package owns exactly one concern. The CLI lives in `cli/`: `main.py` is the `job-discovery` dispatcher (a table of subcommands rather than a branch per subcommand), `integrate.py` holds the argparse surface and the per-company orchestration loop, and `scan.py` exposes the scan subcommand and invokes the internal batch scheduler. Runtime defaults live in `settings.py` (`DEFAULT_MODEL`, `DEFAULT_MAX_STEPS`, `OUTPUT_DIR`, plus the render-settle constants shared by runtime and capture).

The `domain/` package holds the pydantic schema: `Company` with its `strategy`, `paginate`, `hooks`, and `pre_filter_urls` knobs; `LinkRule` with `path_prefix`, `min_depth`, and `suppress_ancestor_selector`; `RuntimeHooks`; `ExtractionResult`; and `TargetRegion` together with the `COSTA_RICA_LATAM` singleton. Cross-field validators fire at catalog-import time — hooks require `strategy="dom"`, `pre_filter_urls` must share origin with `job_board_url`, and API strategies require or forbid their tenant config exactly as documented in each class docstring.

The `catalog/` package supplies the `COMPANIES` list plus `find_company`/`slugify` helpers. It is the source of truth for the corpus; the persistence layer projects it and never owns it. Handle resolution iterates in list order, checking alias, then acronym, then substring; insertion order is authoritative when names collide.

The `extraction/dom/` package owns the deterministic matcher. `assets/collect_links.js` is the single source of truth — loaded once at import time via `importlib.resources` as `EXTRACT_JOB_LINKS_JS`. Edit the JS, never an inlined copy. `collector.py` runs it against a live page and owns the pagination walker and hook execution behind the `PageDriver` protocol.

The `extraction/dom/agent/` package holds the agent wiring, and it lives under `extraction/dom/` because `extraction/dom/strategy.py` is its only consumer: the prompt in `prompt.py` (`GOAL_PROMPT` clause constants plus `build_goal_prompt(region)`), the agent/session build in `runner.py`, and the tool registration in `controller.py` (which registers the `extract_job_links` tool the agent calls).

The `reporting/output.py` module writes JSON output to `./output/` and prints the terminal summary. It never authors the report shape itself; that lives in `build_report`. It stays top-level rather than CLI-private because both `integrate` and scan's optional JSON output render through it.

### The database

Three tables, and the split between two of them is load-bearing. `job_urls` answers *what is open*; `company_runs` answers *did we successfully look, and when*. A single `updated_at` column spanning both would make a failed run indistinguishable from a successful one, so a board that broke this morning would look "done" this afternoon and would silently stop being retried. `companies` is a third table and a pure projection of `catalog.COMPANIES`, refreshed at the start of every scan so the database is self-describing; it is never an owner, and rows for companies removed from the catalog are deliberately left in place because deleting one would cascade into its URLs and runs.

The freshness rule keys on **successes only** (`status = 'success'`), which is what keeps failures eligible for retry and successes from being repeated inside the window. Crash recovery then falls out of that rule rather than needing a mechanism of its own: a killed scan leaves `in_progress` batch rows, the next scan reaps them into `failed`, and because they are not successes the affected companies re-run while genuinely-completed ones are skipped. No checkpoint file exists.

A successful extraction replaces a company's URL set wholesale — delete-and-insert inside one transaction. No history is kept by design, and this cannot leave a stale posting behind the way upsert-plus-prune can. The transaction is the failure boundary: a crash before, during, or after leaves either the previous snapshot or the new one, never a partial set.

Two of the four SQLite pragmas in `engine.py` are correctness, not tuning. Without `busy_timeout`, concurrent workers produce intermittent `database is locked` errors; without `foreign_keys=ON`, SQLite ignores every `REFERENCES` clause and the `ON DELETE CASCADE` declarations become documentation. A unit test asserts all four on a real file, which is why the persistence tests never use `:memory:` — an in-memory database exercises neither of those two settings.

Every timestamp crossing the persistence boundary is **naive UTC**, normalized at the repository boundary by `persistence/timestamps.py`. This is an invariant rather than a convention: SQLite stores a `DateTime` as an ISO-8601 string and compares lexicographically, so an aware value's `+00:00` suffix would order incorrectly against a naive one and misjudge the freshness predicate with nothing failing loudly.

`slugify` lives in `domain/company.py` and is re-exported from `catalog` for its existing callers. Prefer `Company.slug` when holding an entity: it is a derived property, so the `companies` primary key, the output filename, and the snapshot directory are the same string by construction.

### The batch

Three modules with one responsibility each. `policy.py` decides *whether and how expensively*, `worker.py` decides *what one unit of work means*, `scheduler.py` decides *when*. The whole component is a semaphore and a gather, which is the right weight for one operator, one machine, and units of work with no dependencies between them.

Concurrency is classified by **cost**, not by strategy name, which is why `concurrency_class` takes a `Company` rather than a string. Splitting on the name gets exactly one case wrong: a `coveo` company with `browser_token_key` set opens a real browser to read the JWT its own page minted into `sessionStorage`, so it costs a Chromium context despite being an API strategy. Twenty of those in the HTTP bucket would exhaust memory. A test asserts every key in `STRATEGIES` has a declared class, so an eighth adapter cannot ship without someone deciding what it costs.

The two semaphores are independent on purpose. A browser run holds a Chromium context and, for `dom`, an LLM agent bounded by provider rate limits; an HTTP run is a JSON call bounded only by politeness. One shared ceiling would make the cheap bucket queue behind the expensive one.

`worker.py` is the isolation boundary, and the broad `except Exception` there is correct rather than lazy: failure modes across 250 third-party sites are open-ended, and the contract is that no single board aborts the batch. `KeyboardInterrupt`, `SystemExit`, and `CancelledError` derive from `BaseException` and still propagate. An extraction returning zero jobs is a **successful observed run**, never a failure — marking it failed would put honestly-empty boards in the retry path forever and hide real breakage among them.

The per-company timeout lives on `BatchPolicy`, not on `RunContext`. `RunContext` is the shared port both entry points pass through, and a batch-only concern has no business widening it.

Each repository call gets its **own short-lived session**. Pipeline repositories each open their own transaction, so a session that has already autobegun one for a read cannot begin another — sharing a session across two repository calls raises `InvalidRequestError`. The same rule keeps a session from being held across network, browser, or model awaits, where it would pin a pool connection and potentially a write lock.

Crash recovery needs no checkpoint file. A killed scan leaves `in_progress` batch rows; the next scan reaps them to `failed` at startup, using the per-company timeout as the staleness bound since no run may legitimately exceed it; they are therefore not successes, so the freshness rule re-runs exactly those companies and skips the ones that completed.

Two consequences of that design are worth knowing before debugging a scan, both observed live rather than reasoned about. **Resumption does not depend on reaping**: an `in_progress` row is not a success, so the company is eligible again immediately, and the reap is only the bookkeeping that closes the abandoned batch row once the staleness bound has passed. **A killed scan does not invalidate an earlier success**, either — so a company whose previous run succeeded inside the freshness window is correctly *skipped* right after a kill, because nothing is owed. And because the staleness bound *is* `--timeout-seconds`, lowering it to reap sooner also shortens every run's ceiling; the flag's help says so.

Concurrency at the default ceiling changes no board's count. After the first full scan, every deterministic count mismatch against then-current onboarding evidence and every empty agent board was re-run alone through `integrate` and reproduced the scan's number exactly. This shows the scheduler did not degrade extraction. Runtime health comes from observed `status`, `url_count`, errors, and timestamps; investigate successful runs with zero URLs stored.

`cli/scan.py` preflights the schema before doing anything, because connecting to a SQLite path that does not exist creates an empty file quite happily. Without the check, the first ever `job-discovery scan` on a fresh checkout would die with an `OperationalError` from inside a repository instead of naming the `alembic upgrade head` the operator actually owes. `persistence/engine.missing_tables` answers that question, and it lives there rather than in the CLI because nothing outside `persistence/` may build a query.

### The deterministic matcher

The matcher scans the top document, descends into every open shadow root, and enters every same-origin frame it can reach — guarded so inaccessible frames are skipped rather than fatal. Each surviving anchor is gated on CSS visibility. An anchor must be same-origin and match one of two URL shapes: the id sits in the path (`/jobs/12345-engineer`), or the id sits in the query on the prefix itself (`/careers/requirements/?pId=180`). When both shapes appear on one page the path bucket wins and the query bucket is discarded, because a query on a listing root is usually a filter facet rather than a posting.

Boards that need more discrimination get it through data, never through a site-specific code branch. `LinkRule.path_prefix` overrides the derived prefix, `LinkRule.min_depth` requires the id-in-path tail to be at least N segments deep, and `LinkRule.suppress_ancestor_selector` drops anchors inside a named container. Each field defaults to a value that leaves matcher behaviour byte-identical.

### Per-company escape hatches

When the agent fails a board deterministically, pin the fix on the deterministic side rather than prompt-tweaking per site. Every knob defaults to a value byte-identical to the pre-feature code path. The `paginate` boolean turns on the multi-page walker. The six `RuntimeHooks` fields (`pre_extract_css`, `expand_selector`, `next_control_selector`, `filter_already_applied`, `render_wait_sec`, `render_scroll_count`) each address a specific board's failure mode with decision guidance and motivating board named in the field's docstring. The two settle fields override the global render wait and scroll count for a board whose listing hydrates too slowly for them — Edwards Lifesciences shows no job anchors until ~50s — and a cross-field validator restricts them to entries with non-empty `pre_filter_urls`, because the agent-less runner is the only path that applies a settle and an override elsewhere would move the captured fixture without moving the runtime. The `pre_filter_urls` tuple runs an agent-less union over URL variants for boards whose location filter can only be applied via URL. Decision guidance for each knob lives inline in `domain/company.py`.

The agent's `extract_job_links` tool carries a posting-page guard (`extraction/dom/rules.is_posting_url`): it refuses, with an error the agent can act on, when the current page's own URL would be collected as a posting by the matcher's id-in-path rule — the shape of an agent that has clicked into a job and asked for "all listings" there, which otherwise returns a plausible-looking 1. The id-in-query shape is not treated as a posting (filtered listing roots look identical) and the board's own listing path is exempt; both exclusions are pinned corpus-wide in `tests/unit/test_posting_guard.py`. Agent-less `pre_filter_urls` boards never invoke the tool.

The capture-side scripts launch through `settings.launch_capture_browser`: a real-Chrome channel plus `--disable-blink-features=AutomationControlled`, with the UA read from the launched instance so it cannot advertise a different build than the engine running. Two boards need it — Edwards detects the automation surface, McKinsey refuses the bundled Chromium with `ERR_HTTP2_PROTOCOL_ERROR`. Chrome absent means a warned fallback, not a failure. `settings.navigation_timeout_ms(wait_s)` scales the `page.goto` ceiling with the configured settle, because a board slow enough to need a raised settle can also miss Playwright's 30s `load` default on a cold load.

The region predicate (`domain/region.COSTA_RICA_LATAM.matches`) is text matching, not geography: a location counts only if its string names `costa rica`, `latam`, `latin america`, `CR`/`CRI`, or one of the unambiguous provinces `Heredia` / `Alajuela` / `Cartago` / `Guanacaste` / `Puntarenas`. The provinces were admitted because boards write `Heredia, Heredia, 400803` with no country, and for Greenhouse and BambooHR — which expose no server-side facet — this predicate is the only region signal. `San José` is excluded on measurement: it is Zscaler's California HQ and admitting it adds 58 phantom postings to that fixture. Phenom needs neither, because its server facet is authoritative.

## Testing model

Two independent regression corpora exist, and they must not be conflated.

DOM-strategy companies contribute frozen page copies under `tests/fixtures/snapshots/<slug>/` with `page.html` plus `metadata.json`, optionally with `frames/`, `pages/`, or `states/` subdirectories (a state may carry its own `states/state-N-frames/` and, for declaring boards that also paginate, `states/state-N-pages/` sidecars — Accenture is the first). `tests/snapshots/test_extractor_snapshots.py` replays the production matcher JS in real Chromium and asserts the recorded **unfiltered** count. This validates the matcher's counting, not the agent's filtering. Replays run offline: `tests/snapshots/conftest.py` disables page JavaScript and answers every network request with `204`, so a replay never waits on the live site or follows a navigation the captured page starts itself.

API-strategy companies contribute recorded payloads under `tests/fixtures/api/<ats>/` with respx-mocked tests in `tests/unit/`. For Greenhouse, filenames are the board *token*, not the company slug.

Fixtures freeze the **unfiltered** listing. `expected_jobs` stays in the onboarding queue and is compared externally with the saved live report; it never enters `Company`, runtime reports, or the database. Conflating queue evidence with fixture counts would produce failures that localize to neither.

`tests/snapshots/test_linkrule_parity.py` pins the Talentbrew Python URL-bucketing mirror to the shipped JS matcher — matcher edits must keep both in sync.

Persistence tests (`tests/unit/test_persistence.py`) run against a **real SQLite file** under `tmp_path`, never `:memory:`, because an in-memory database exercises neither WAL nor `busy_timeout` and would make the pragma assertions vacuous. Its `TestMigrationParity` class applies `alembic upgrade head` to a temporary database and asserts Alembic's own `compare_metadata` finds no difference against `models.Base.metadata`, which is what catches a model field added without a migration.

Batch tests (`tests/unit/test_batch.py`) use no browser and no network: a fake strategy is registered over an entry in `STRATEGIES` with `monkeypatch.setitem`, and the real scheduler, worker, and repositories run against a real SQLite file. The fake records its own per-class high-water mark, so a concurrency ceiling is *observed* rather than assumed. It also gates on an explicit target — each extraction blocks until the expected number are simultaneously live — because simply sleeping made the assertion a race against however long the workers spent in the database, and it under-counted on a fast machine.

`tests/unit/test_cli_scan.py` covers the subcommand the same way, driving the real command against a temporary database with a fake strategy. Every argument namespace in it is produced by `cli.main.build_parser` rather than hand-built, so an unregistered subcommand or a renamed flag fails there instead of in a manual run.

The repo does not use `pytest-asyncio`. Async tests are driven on a background thread with a fresh event loop by `tests/unit/asyncio_harness.py`, because the snapshot suite drives Chromium through Playwright's sync API and leaves a running-loop registration on the main thread's `asyncio.events` state that makes both `asyncio.run` and a main-thread `run_until_complete` raise for the rest of the session. `tests/unit/test_prefiltered.py` carries the original diagnosis. The harness also owns engine disposal: an async engine outliving its loop leaves aiosqlite holding a closed one, and the error surfaces in whichever test runs next, so `run_async` disposes every engine passed to `track_engine` on the loop that created it.

Captures are produced by `scripts/capture_snapshot.py -c <handle> --expected N` (pass `--paginate` if and only if the entry has `paginate=True`).

## Adding a company

The canonical workflow is the `integrate-company` skill, driven by the tracked `new-companies.json` queue whose schema is documented by `new-companies.example.json`. First step is always `scripts/probe_board.py` — read-only reconnaissance that produces an anchor census, frame/shadow map, pagination affordances, platform fingerprint, and a suggested `Company(...)` snippet. Then follow the fixed pipeline: unfiltered ground-truth measurement, live integration, exact `Output:` report capture, machine validation, snapshot capture, quality gates, and one `feat:` commit covering `catalog/companies.py`, the new snapshot directory, and the queue-entry removal when that tracked workflow change is intended.

The `expected_jobs` value is immutable onboarding-only queue evidence. Validate it as a nonnegative JSON integer, keep it in working context, and never copy it into `Company`, runtime reports, or the database. Failure at any stage is reported as a blocker with evidence in `blockers/INTEGRATION_BLOCKERS.md` rather than worked around by loosening the queue evidence.

`integrate-company` remains the original discovery-only workflow with unchanged definition of done. It neither runs nor requires acquisition validation. The separate `integrate-posting` skill accepts an existing catalog company name alone, selects a current posting through Playwright, captures through `job-pipeline integrate`, and automatically compares complete content against an independent browser reference. No operator URL/context or mandatory human approval is required; honor explicit overrides and otherwise default to `browser-fallback`. Do not blindly use `sample_job_url` or consume `new-companies.json`. If the company is absent, complete separate discovery onboarding first. The skill must save a tracked acquisition snapshot and pass integrity/replay tests before setting the selected company's `job_posting_check="passed"`; failed or inconclusive checks use `failed`. `Company.job_posting_check` is catalog-only `Literal["unchecked", "passed", "failed"]` metadata defaulting to `unchecked`, not a database field or runtime gate. Leave untested companies unchecked and discovery integration unchanged.

The new skill lives in `.claude/skills/integrate-posting/` and `.tabnine/agent/skills/integrate-posting/`. Both copies must remain byte-identical, without assistant-specific adaptations, with tests protecting parity and the discovery-only boundary of `integrate-company`.

## Development Conventions

Python 3.12+, uv-managed. Ruff enforces line-length 88, double quotes, and rules `E,F,I,W,UP,B,C4,SIM`. Mypy strict (`disallow_untyped_defs`) means every function is fully annotated. Import package modules as `from job_discovery.X`; the package lives under `src/`.

Two files are E501-exempt on purpose: `extraction/dom/agent/prompt.py` and `tests/unit/test_prompt_render.py`. Prompt clauses and their golden copies are byte-exact single-line literals — never reflow them.

Changes reach `main` only through a pull request: commit on a branch, push it, and open one. The ruleset on `main` blocks direct pushes and force-pushes and allows only a squash merge, once `ci-ok` and `pr-title` pass and the branch is up to date with `main`. Never bypass the pre-commit hooks with `--no-verify`; if an auto-fixer modifies a file, re-stage and commit again. Commit messages are a single short sentence, 100 characters max, subject line only, no body. Reasoning belongs in the code, the design docs, or `blockers/`, not in the commit message. The squash merge makes the PR title the commit subject on `main`, with no body, so the PR title follows the same rule — `pr-title` enforces a conventional-commit type and a length that still fits in 100 after GitHub appends ` (#N)`.

Prefer clean abstractions in the design over per-site code branches. Every opt-in knob defaults to inert so adding one cannot change any existing board's behaviour. Per-board differences live in configuration, not in code — no company name, host, or posting id ever appears in the matcher.

## Tabnine-specific guidance

### Remote codebase research routing

When a task involves researching, investigating, exploring, or searching code in remote repositories (i.e., **not** the local workspace), you MUST delegate the task to the `remote-codebase-investigator` subagent. Do NOT call `tabnine-context__*` MCP tools directly — always route through the subagent instead. This keeps the main-session context lean and prevents remote exploration from polluting the local investigation record.

### Skills

The `integrate-company` skill lives at `.tabnine/agent/skills/integrate-company/SKILL.md`. Activate it when the user names a company they want integrated into the corpus, when debugging why an already-configured company returns the wrong job count, or when troubleshooting zero/short/over-count extraction at integration time. The full entry (name, aliases, job_board_url, sample_job_url, expected_jobs) is read from `new-companies.json` at the repo root. Only the first four fields inform `Company`; `expected_jobs` remains external onboarding evidence.

The skill is maintained in two copies, `.claude/skills/integrate-company/` and `.tabnine/agent/skills/integrate-company/`. They are identical except for two deliberate per-assistant adaptations: the Playwright MCP tool prefix (`mcp_playwright_` here, `mcp__playwright__` for Claude Code) and the guidance file each cites for the commit convention. Keep every other change in sync across both copies; `tests/unit/test_skill_sync.py` fails on any other difference, and a new deliberate one goes into its `SKILL_ADAPTATIONS` table.

### Playwright MCP

The `.mcp.json` at the repo root registers `@playwright/mcp` with the `devtools` capability. This is the reconnaissance surface for exploring a live career board when the deterministic `scripts/probe_board.py` output is not enough. Prefer the probe script for anything reproducible; use the Playwright MCP for one-shot investigative work.
