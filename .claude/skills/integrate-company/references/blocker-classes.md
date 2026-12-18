# Blocker classes (C1–C24)

The pattern-class vocabulary used by `scripts/probe_board.py`, the code
comments, and this skill. Recovered from `blockers/INTEGRATION_BLOCKERS.md`,
deleted in #33; its per-board investigations remain in git history:
`git show ee2f466^:blockers/INTEGRATION_BLOCKERS.md`.

Classes C1–C10 came out of round 1; C11 onward were added during round 2. A
class is *closed* when the architecture handles its shape generically, which is
not the same as every board of that shape being integrated.

| Class | Shape | Status |
|---|---|---|
| C1 | Job cards are non-anchor elements; the destination exists only in framework state, an XHR response, or a `<form>` submit | **Open** on the DOM path. Closable per board when a backing API is reachable. Two boards: Luflox (router state), Instacredit (form submit) |
| C2 | The only filter affordance is a free-text search box — no location facet | **Open** outside Greenhouse. Closed for Greenhouse tenants, which bypass the DOM entirely |
| C3 | Location filter is a native `<select>` or combobox the agent must discover and drive | Closed by the prompt playbook, including attribute-anonymous selects behind custom widgets |
| C4 | Listings hidden behind collapsed accordions, each independently openable | Closed — `hooks.expand_selector` runs bounded click-all rounds (exemplar: Jobsity). The *exclusive* accordion variant is **not** this class; see C20 |
| C5 | The real board is embedded cross-origin | Closed for Greenhouse tenants via the API path |
| C6 | Anchors inside open shadow roots | Closed — the matcher pierces open shadow roots |
| C7 | The listing is split across pages | Closed — the pagination walker |
| C8 | Anchors are present but CSS-hidden | Closed — the anchor visibility gate |
| C9 | Chrome links share the job prefix at a shallower depth | Closed — `LinkRule.min_depth` |
| C10 | Anchors inside same-origin frames | Closed — the matcher walks same-origin frame documents |
| C11 | A URL pre-filter is destroyed when the agent re-applies the same filter through a stateful widget | Closed — `pre_filter_urls` removes the agent from the loop. The prompt-side `filter_already_applied` hook is *not* a reliable closure (see note below) |
| C12 | Runtime works, but no honest snapshot exists — filter state is not URL-addressable *and* the unfiltered board dwarfs the walker cap | Closed — an API adapter's recorded payload replaces the page fixture |
| C13 | Pagination markup defeats every next-control signal (icon-only control, per-`<li>` page indicators) | Closed — class-token and load-more signals, plus a per-board selector override |
| C14 | A WAF returns 403 when the User-Agent contains `HeadlessChrome` | Closed — a plausible UA at every launch site |
| C15 | A native `<select>` filter whose CDP node dies on the SPA's rerender mid-action | Worked around per board with a URL pre-filter; the CDP interaction itself is unfixed |
| C16 | A personalized "featured" block shares origin, prefix, depth, and URL shape with the real results | Closed — `LinkRule.suppress_ancestor_selector` |
| C17 | Responsive dual-render: anchors exist only in the mobile-only block that the visibility gate correctly drops | Closed — `hooks.pre_extract_css` |
| C18 | The location filter is single-select per URL with no aggregate option covering the region | Closed — `pre_filter_urls` union |
| C19 | Fingerprint-based bot management rejects any non-browser HTTP client regardless of headers | **Partly closed** — where the gated response lands in readable page state, borrow it instead of re-issuing the request (`CoveoConfig.browser_token_key`). Still **open** where the needed data never reaches such state |
| C20 | **Exclusive** accordion: opening one section closes the others, so no DOM state ever holds the full listing — and each section may carry its own cap | **Open** — needs a nested multi-state walk; neither `expand_selector` nor the pagination walker expresses it |
| C21 | Apply-decoy: the board's only buttons matching the Case B `Search/Apply/Submit/Filter` vocabulary are job-application affordances (`Apply Here`, `View and Apply`), and clicking one leaves the listing page | Closed — Case B anti-scope guard in `extraction/dom/agent/prompt.py` naming the job-application labels and stating no click is needed when selecting the option already updates the listings |
| C22 | Hash-routed SPA: postings are well-formed `<a>`, but the job id lives **only** in the URL fragment (`#/jobs/5050`), which the matcher strips by design — every posting collapses to the board root | **Open** — needs a third link shape (id-in-fragment) with its own prefix semantics; no config knob reaches it |
| C23 | The **capture-side** browser is refused by a host the runtime reaches: `capture_snapshot` / `probe_board` drove Playwright directly while the runtime launched through browser-use 0.x, so a board could extract cleanly and still be impossible to freeze | Closed — `settings.launch_capture_browser` prefers a real-Chrome channel and adds `--disable-blink-features=AutomationControlled`, and the runtime now launches through the same config (`settings.launch_runtime_browser`). Two exemplars, each needing a different half: Edwards Lifesciences (automation surface) and McKinsey & Company (`ERR_HTTP2_PROTOCOL_ERROR` against the bundled build) |
| C24 | The listing hydrates slower than the global render settle, so the matcher runs against an empty document and returns a confident zero — indistinguishable from a board with no matching jobs | Closed — `hooks.render_wait_sec` / `render_scroll_count`, with `settings.navigation_timeout_ms` scaling the `goto` ceiling so a cold `load` cannot kill the capture first. Exemplar: Edwards Lifesciences, first anchor at 46-50s |

C23 and C24 are capture/runtime-environment classes rather than page-shape
ones: neither is about what the board renders, and both were found by a
board extracting correctly while the tooling around it failed. They are
recorded because the symptom — a snapshot that cannot be taken, or a
confident zero — reads like a blocker in the board and is not.

Three open classes sit **below every strategy**: C1 and C22 on the DOM path
and C20 in the DOM state machine. None is reachable by a prompt change; C22 is
reachable by a matcher change, but needs new prefix semantics, not a knob. C2
remains open outside Greenhouse, and C19 is open only in its residual form.

No open class now sits at the **LLM seam**. The former "C4 multi-accordion
residual" was a misdiagnosis — Deel is C20 — and C11 closed by deleting
the agent from the path rather than by persuading it.

**Note on `filter_already_applied` (bears on C11 and C3).** The prompt-side hook
holds on some boards and silently fails on others, and board platform does not
predict which. Measured failures, three runs each: doola (8/1/1 without the hook,
1/6/4 with it), Sapphire Labs (0/10 — Case C fired on a decoy filter offering
only "All" and a typo'd "Headquater"), CSC Generation (7/465/7 — a cleared Lever
facet exposing the whole board), AireSpring (12/0/12), LSEG (20/7/7 — Workday's
unfiltered page size), Progress (4/1/1). Measured holds: Cirtec Medical, DXC
Technology, Cohesity, AmEx GBT, TOMIA, Babel (the four Workday boards in that
list have since moved to `strategy="workday"` and no longer use the hook).
Workday and Lever each appear on
both sides, and DXC holds despite carrying more region-facet chrome than any
board in the corpus, so chrome presence is not the discriminator either. Treat
"URL carries the filter **and** the page renders filter chrome" as presumed
unstable: reach for `pre_filter_urls` first, and keep the hook only where three
runs prove it holds.

## Blocked boards

Tracked in `blocked-companies.json`, each on an open class:

| Board | Class |
|---|---|
| Luflox | C1 (router state) |
| Instacredit | C1 (form-submit variant) |
| HNM Systems | C22 |
| Deel | C20, reclassified from C4 |
