---
paths:
  - "src/job_discovery/extraction/**"
  - "src/job_discovery/domain/**"
  - "src/job_discovery/catalog/**"
  - "scripts/capture_snapshot.py"
  - "scripts/probe_board.py"
  - "new-companies*.json"
  - ".claude/skills/integrate-company/**"
  - "tests/fixtures/snapshots/**"
  - "tests/fixtures/api/**"
---

# Board fixes and company onboarding

## Per-company escape hatches (all inert by default)

When the agent fails a board deterministically, pin the fix on the deterministic side rather than prompt-tweaking per site: `paginate=True` (multi-page walker), `hooks.pre_extract_css` / `hooks.expand_selector` / `hooks.next_control_selector` / `hooks.filter_already_applied`, `hooks.render_wait_sec` / `hooks.render_scroll_count` (per-board settle for listings that hydrate slower than the global 8s — schema-restricted to `pre_filter_urls` boards, the only path that applies a settle), `pre_filter_urls` (agent-less union over URL variants), `LinkRule.min_depth` / `suppress_ancestor_selector`. Each default is byte-identical to the pre-feature code path. Decision guidance and the motivating board for each knob are inline in `domain/company.py`.

The capture-side tools (`scripts/capture_snapshot.py`, `scripts/probe_board.py`) drive Playwright directly and launch through `settings.launch_capture_browser`, which prefers a real-Chrome channel and adds `--disable-blink-features=AutomationControlled`. Two corpus boards refuse Playwright's bundled Chromium — Edwards Lifesciences detects the automation surface, McKinsey rejects the build outright with `ERR_HTTP2_PROTOCOL_ERROR` — and the two halves fix one each. The helper returns the UA read from the instance it launched, so it never advertises another build's major version. Chrome is a preference, not a requirement: without it the launch falls back with a warning and only McKinsey becomes uncapturable. The runtime uses the same launch config: the agent-less paths (`pre_filter_urls`, the Coveo token) and the ground-truth diagnostic call `launch_capture_browser`, and the agent path calls `settings.launch_runtime_browser` (same channel, flags and UA, plus a CDP port) and attaches browser-use 1.0 with `Browser(cdp_url=...)`. Playwright stays connected, which is how the matcher reads the agent's tab.

## Adding a company

The canonical workflow is the `integrate-company` skill, driven by the tracked `new-companies.json` queue (schema documented by `new-companies.example.json`). First step is always `scripts/probe_board.py` (read-only reconnaissance: anchor census, frame/shadow map, pagination affordances, platform fingerprint, suggested `Company(...)` snippet). Then: unfiltered ground-truth measurement (`.claude/skills/integrate-company/scripts/extractor_ground_truth.py`), live integration, exact `Output:` report capture, machine validation, snapshot capture, quality gates, and one `feat:` commit. Removing the integrated queue entry is a tracked workflow change and is staged with the integration when that removal is intended. `expected_jobs` is immutable onboarding-only queue evidence: validate it as a nonnegative JSON integer, keep it in working context, and never copy it into `Company`, runtime reports, or the database.
