# Debugging playbook (symptom → likely cause → fix)

| Symptom | Likely cause | First MCP probe | Fix |
|---|---|---|---|
| **0 jobs**, anchors exist on page | Wrong path prefix, or job links are on a **different origin** than `job_board_url` | `browser_evaluate` the host-histogram recipe; if a non-company host dominates, the board is cross-origin | Fix `sample_job_url` (to correct the prefix) and/or `job_board_url` (to the real board host). |
| **0 jobs**, page shows listings | Links are **query-string style** but prefix derived too deep, OR jobs aren't `<a>` tags | `browser_snapshot` — if listing rows are `button`/`generic` with no link, they aren't `<a>`; otherwise `browser_evaluate` to inspect pathnames and search strings | If query-style, pick a `sample_job_url` whose path equals the listing prefix. If they're buttons/divs, report as a structural limitation. |
| **0 jobs**, MCP shows few/no anchors | Jobs are **JS-rendered or lazy-loaded** and hadn't loaded | `browser_wait_for` then `browser_evaluate` to scroll; check `browser_network_requests` for the XHR fetching the listings | If an XHR returns the job JSON, point `job_board_url` at the host serving that XHR. Otherwise re-run the script with higher `--wait` and `--scroll`. |
| **Fewer than expected** | Pagination, lazy-load needing more scroll, or a location filter narrowed results | `browser_snapshot` for a "next page" / "load more" control; `browser_click` it and re-run the count recipe | Re-run the script with more `--scroll`. If a location filter is being applied by the browser-use agent and shrinking the set, note it (`GOAL_PROMPT` filtering is optional). |
| **More than expected** | Prefix too broad (catches category/nav/"apply" links), or **tracking-param duplicates** of the same job counted twice | `browser_evaluate` to compare distinct pathnames against distinct full hrefs — duplicates show up as different `?utm_*` but identical path | Narrow the prefix. If duplicates differ only by tracking params, that is a real dedup gap — report it. |
| Count correct from script but **wrong in full run** | Non-deterministic browser-use agent (didn't extract, didn't scroll, hit step limit) | Watch with `uv run job-agent-lab -c <handle> --headed`; MCP does not help here (the issue is in the in-process agent, not the page) | Re-run a few times. Report if it stays flaky. |

**Tools at your disposal, in rough order of reach.** **Playwright MCP** is the
primary live-investigation surface — see `playwright-recipes.md`. The bundled
**`scripts/extractor_ground_truth.py`** is the deterministic ground truth: it
runs the real extractor over the real rendered DOM with no LLM cost.
**`curl -sL <url>`** returns raw HTML only and will not surface JS-rendered
listings, but it is useful for static boards and for comparing what MCP
renders against the raw server response. **`uv run job-agent-lab -c <handle>
--headed`** shows the full agent run in a visible browser when end-to-end is
flaky despite a correct script result. Temporary `logger`/`print` statements
in the extraction (`extraction/dom/`) or navigation (`extraction/dom/agent/`) modules
are fine while debugging — remove them before finishing.

**Capture-time flags for stateful boards.** Two `scripts/capture_snapshot.py`
flags exist for boards whose full anchor set is not present in a single
post-render, post-scroll DOM state; each has a runtime counterpart in the
matcher / `GOAL_PROMPT` that must be in sync with it.

Reach for `--paginate` (SYS-5) when the board renders one page of listings
at a time behind a `Next` control (anchor, ARIA-labelled button, text-labelled
button, or numeric cursor). The flag walks the pager on the capture side and
freezes each state as `pages/page-N.html` under the snapshot directory, and
the harness unions per-state matcher runs. It is only meaningful when the
`Company` entry has `Company.paginate=True`, which routes the runtime
matcher through the same walker in `extraction/dom/collector.py`. The two
must match: `paginate=True` catalog entry pairs with `--paginate` at capture,
`paginate=False` (the default) pairs with the unflagged capture. Techwarely
and BCG are the two shipped precedents.

Reach for `--expand-selector CSS` (SYS-6) when the filtered listings are
grouped into collapsed accordions whose per-anchor DOM is only mounted once
the section header is clicked (Jobsity is the shipped exemplar; Deel's
role-count headers looked like this shape but proved to be the exclusive
C20 variant, see `blocker-classes.md`). The flag clicks every visible match in ≤5 bounded rounds after the
render+scroll settle and before the SYS-2 bake, so the frozen `page.html`
contains the mounted anchors. The runtime counterpart is the `GOAL_PROMPT`
C4 clause (STEP 2 preamble: "click each such header first to reveal its
listings" for headers labelled `N open roles`/`N positions`/`N jobs`/`Expand`/
`Show` under Cases A and B, excluding FAQ/cookie/footer accordions) — the
agent expands the same headers itself at runtime; the flag only exists so
the frozen fixture reflects the post-expansion DOM. `--paginate` and
`--expand-selector` are mutually exclusive at the argparse layer (no
corpus board today needs both, and the interaction is untested).
Verify a candidate selector with a `browser_evaluate` count-histogram
before running the capture — on Deel the naive `button[aria-expanded="false"]`
also catches nine cookie/filter/language buttons, whereas the refined
`button[aria-expanded="false"][class*="hover:bg-neutral-50"]` isolates the
fifteen role-count accordions cleanly (selector re-validated 2026-07-17,
before Deel was reclassified as C20).

**Slow-hydrating boards need a settle, not more retries.** `--wait` /
`--scroll` are for *dialling in* a value; a board that permanently needs
more than the 8s global records it in the catalog as
`hooks.render_wait_sec` / `hooks.render_scroll_count`, so the runtime and
every future capture use it automatically and the two cannot drift. The
schema restricts those fields to entries with non-empty `pre_filter_urls`
— the agent-less runner is the only path that applies a settle, so an
override on an agent-driven board would move the frozen fixture without
moving the runtime. Measure before guessing: poll the page once per second
for anchors rather than bisecting `--wait`, because the failure looks
identical (a confident zero) at every value below the real hydration time.
Edwards Lifesciences is the motivating board — zero anchors at 8s, 12s,
20s and 30s, first anchor at 46-50s across three trials, so it ships
`render_wait_sec=60`. A capture at a raised settle records it in
`metadata.render_wait_sec` for provenance, because such a fixture cannot
be re-derived by re-running at the default.

SYS-6 also shipped a C3 prompt clause that lets the agent discover bare
native `<select>` filter elements (by `name`/`id`/associated-label matching
tokens like `country`/`location`/`region`/`office`/`city`/`pais`/`país`),
recognise Costa Rica by two-letter or three-letter ISO code (`CR`, `CRI`)
in Case B, and click a `Search`/`Apply`/`Submit` button when the filter sits
inside a `<form>`. This retires the URL-pre-filter workaround pattern
(previously used for Sequoia Connect's `?countryDD=CR` and still used for
Confiz's `?country=CR` where a Select2-overlay apply-semantics gap keeps the
workaround in place) as a default for freshly-integrated `<select>`-filter
boards. The clause itself lives in `extraction/dom/agent/prompt.py`; class
status is in `blocker-classes.md`, and the Sequoia Connect and Deel trace
evidence is in git history (see `blocker-classes.md`).
