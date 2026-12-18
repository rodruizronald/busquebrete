---
paths:
  - "src/job_discovery/**"
  - "tests/unit/test_layering.py"
  - "tests/unit/test_strategy_port.py"
---

# Discovery architecture

## Discovery components and the shared kernel

Three components sit over one shared kernel. `extraction/` owns the port and every strategy. `persistence/` owns the database. `batch/` owns concurrency and the per-company unit of work. The kernel — `domain/`, `catalog/`, `settings.py` — is the vocabulary all three speak.

All three exist today, alongside `cli/` and `reporting/`, and both subcommands are wired: `job-discovery integrate` drives one board at a time, `job-discovery scan` drives the corpus and is the only writer of the discovery URL snapshot.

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

Two rows are narrower than initially anticipated, and both for the same reason: a component that is *handed* what it needs does not import it. `persistence` does not reach `catalog` because `sync_catalog` receives the companies to write as an argument rather than importing `COMPANIES`. `batch` reaches neither `catalog` nor `settings` — the scheduler is given both the companies to run and the session factory to use, and its ceilings are policy living in `batch/policy.py`. `reporting` stays out of `batch` because rendering belongs to the scan CLI that invokes a batch, not to the batch itself.

One row came out *wider* instead, and for the same reason read backwards: `cli` reaches `persistence` because `cli/scan.py` is the **composition root** — it decides where the database lives, opens the engine, and hands the session factory down to the batch scheduler. That is exactly *why* `batch` needs no route to `settings` and never imports a global engine, so the edge is the inversion working rather than leaking. `docs/ARCHITECTURE.md` carries the argument.

`tests/unit/test_layering.py` parses every module's imports with `ast` and asserts each package imports only from its allowed set, so this is structural rather than a matter of discipline. A strategy cannot write to the database, cannot know a batch is running, and cannot behave differently under the scheduler than under the integration CLI. The allowlist is written from the real graph and may only ever shrink. Because each row is the real graph rather than an intention, widening one — say `extraction → catalog` — is a deliberate allowlist edit that surfaces in review, never something a new import does silently. That `extraction` may reach neither `persistence` nor `batch` is asserted by name as well as by table, so the invariant survives a future edit to the allowlist.

## Strategy port

Every run dispatches through `extraction.get_strategy(company.strategy).extract(company, ctx)`. The port is in `src/job_discovery/extraction/base.py`: the `ExtractionStrategy` Protocol, frozen `RunContext`, the `STRATEGIES` registry, and `build_report(...)` — the single author of the output shape.

- `strategy="dom"` (default) — `extraction/dom/strategy.py`. browser-use agent under `GOAL_PROMPT` + the deterministic matcher.
  The agent's `extract_job_links` tool refuses to run on a page whose own URL the matcher would collect as a posting (`rules.is_posting_url`): on Deloitte the agent wandered into a posting's detail page one run in three and the matcher truthfully returned that page's single link — a count of 1 that nothing downstream can tell from a small board, and that a scan would persist by deleting the previous URL set. The predicate mirrors the matcher's id-in-path rule and exempts both the id-in-query shape (28 corpus listings are filtered roots of that form) and the board's own listing path (Team Talent's sits under its prefix); `tests/unit/test_posting_guard.py` pins both exclusions against every catalog listing URL and every recorded pagination state, so a future entry that would trip it fails at test time. `pre_filter_urls` boards never reach the tool and are unaffected.
- `strategy="greenhouse" | "phenom" | "talentbrew" | "coveo" | "peopleforce" | "bamboohr" | "workday"` — `extraction/ats/*.py`. API adapters for boards the DOM path cannot reach or cannot regression-test honestly. No browser and no API key, except `coveo` with `browser_token_key` set, which opens a browser session purely to read a token out of page state. The four agent-only report fields emit `None`.
  `workday` covers every `myworkdayjobs.com` board (a corpus test keeps the DOM path off the platform). Its `job_board_url` is exactly `https://<tenant>.<wdN>.myworkdayjobs.com/<locale>/<site>` with no query, and `link_rule` and `paginate` are rejected at schema time. Each run reads the tenant's facet list, selects location-facet values that `TargetRegion.matches_preferred` accepts (Costa Rica only, never a LATAM value), queries each such facet on its own, and unions the postings as clean `/<locale>/<site>/job/...` URLs. No Costa Rica value is an honest 0, logged with the values offered. Postings without a location facet, a malformed body, or an HTTP error after one retry (429, 5xx, transport) fail the run. Requests carry a browser User-Agent, because Workday's Cloudflare edge throttles the default `python-httpx` one.

Adding a strategy requires extending the `StrategyName` literal in `domain/company.py` **and** registering it in `extraction/__init__.py` — a unit test asserts the registry matches the literal, so either half missing fails.

## Package layout (`src/job_discovery/`)

- `cli/` — `main.py` is the `job-discovery` dispatcher (a table of subcommands, not a branch per subcommand); `integrate.py` holds the argparse surface and the per-company orchestration loop; `scan.py` exposes the scan subcommand and is the composition root, invoking the internal batch scheduler. `settings.py` — defaults (model, max steps, render-settle constants shared by runtime and capture).
- `domain/` — pydantic schema: `Company` (with `strategy`, `paginate`, `hooks`, `pre_filter_urls`), `LinkRule` (`path_prefix`, `min_depth`, `suppress_ancestor_selector`), `RuntimeHooks`, `TargetRegion` (+ the `COSTA_RICA_LATAM` singleton). `COSTA_RICA_LATAM.matches` (and `matches_preferred`, the same test without the `fallback_ci_patterns` `latam` / `latin america`, i.e. Costa Rica only) is pure text matching over a location string — it has no geography — so it recognises a place only when the text names it. It therefore also admits the unambiguous Costa Rican provinces (`Heredia`, `Alajuela`, `Cartago`, `Guanacaste`, `Puntarenas`), because boards write `Heredia, Heredia, 400803` with no country and the predicate is the *only* region signal for facet-less ATSs (Greenhouse, BambooHR). `San José` is deliberately excluded and must stay so: it is Zscaler's California headquarters, worth 58 phantom postings in that fixture, and no text rule separates it from the Costa Rican one. `tests/unit/test_region.py` pins both the admissions and the exclusion against every recorded payload. Cross-field validators fire at catalog-import time (e.g. hooks require `strategy="dom"`; `pre_filter_urls` must share origin with `job_board_url`).
- `catalog/` — the `COMPANIES` list plus `find_company`/`slugify`. The source of truth for the corpus; persistence projects it and never owns it. Handle resolution iterates in list order, checking alias > acronym > substring — insertion order is authoritative when names collide.
- `extraction/dom/` — `assets/collect_links.js` is the matcher's **single source of truth** (loaded via `importlib.resources` as `EXTRACT_JOB_LINKS_JS`; edit the JS, never an inlined copy). `collector.py` runs it against a live page and owns the pagination walker and hook execution behind the `PageDriver` protocol.
- `extraction/dom/agent/` — the agent wiring, which lives here because `extraction/dom/strategy.py` is its only consumer: `prompt.py` (`GOAL_PROMPT` clause constants + `build_goal_prompt(region)`), `runner.py` (builds the browser-use 1.0 `Agent` + `Browser(cdp_url=...)` in `mode="ultrafast"`, with `settings.DEFAULT_MODEL` and `DEFAULT_REASONING_EFFORT`), `tools.py` (registers `extract_job_links` / `report_no_matching_location_filter` and the `ExtractionCapture` they record into — the run's only job list, never the model's final answer; a run that records neither is a failed run, not an empty board), `tab.py` (maps browser-use's current tab to a Playwright page).
- `reporting/output.py` — JSON output to `./output/` (gitignored) + terminal summary. Kept top-level rather than CLI-private because both `integrate` and scan's optional JSON output render through it.
