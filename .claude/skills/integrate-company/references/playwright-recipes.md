# Playwright MCP recipes

Investigation tools for `integrate-company`. MCP explains what a page does;
the bundled `scripts/extractor_ground_truth.py` and a live run stay the gates.

The tools that pay back the most per call are summarised below. Full names
begin with `mcp__playwright__` (e.g. `mcp__playwright__browser_navigate`);
recipes use the shorthand form.

| Tool | Use it to |
|---|---|
| `browser_navigate` | Load the `job_board_url` (or a candidate replacement) in a real browser. |
| `browser_snapshot` | Get the accessibility tree to see actual element types (`<a>` vs `<button>`), iframes, and structure. |
| `browser_evaluate` | Run JS in the page to count or inspect anchors, dedupe hrefs, scroll programmatically. |
| `browser_network_requests` | List XHR/fetch calls — often the fastest way to find an internal jobs API returning JSON. |
| `browser_network_request` | Fetch the full body of a specific request found via `browser_network_requests`. |
| `browser_console_messages` | Surface JS errors that may explain why listings never render. |
| `browser_click` / `browser_wait_for` | Apply a filter, click "Load more", change category, then re-count. |
| `browser_take_screenshot` | Capture a login wall, captcha, or empty state for the blocker report. |

## Recipes

Each recipe answers one debugging question. Run the tools in order; insert
`browser_wait_for` between actions that trigger network calls.

***Example: count jobs the way a human would.*** This counts every same-origin
anchor whose path matches your candidate prefix, giving a fast sanity check
before running the extractor diagnostic. Call `browser_evaluate` with this
function after `browser_navigate`:

```js
() => {
  const PREFIX = "/jobs";              // your candidate prefix
  const ORIGIN = location.origin;
  const links = [...document.querySelectorAll('a[href]')]
    .map(a => new URL(a.href, ORIGIN))
    .filter(u => u.origin === ORIGIN)
    .filter(u => u.pathname.startsWith(PREFIX + "/") ||
                 (u.pathname === PREFIX && u.search.length > 0));
  const unique = [...new Set(links.map(u => u.href))];
  return { count: unique.length, sample: unique.slice(0, 5) };
}
```

***Example: find a hidden jobs API.*** Many career sites render listings from
an internal JSON endpoint; finding it gives the true count without DOM
heuristics. The sequence is `browser_navigate`, then a short wait, then list
and inspect matching XHRs:

```text
1. browser_navigate         -> <job_board_url>
2. browser_wait_for         (time: 4)
3. browser_network_requests (filter: "jobs|careers|positions|openings|requisitions")
4. browser_network_request  (index: N, part: "response-body")
```

If the response is JSON with a job array, its length is the authoritative
human-equivalent count, and `job_board_url` should point at the host serving
that XHR.

***Example: detect cross-origin or iframe-hosted boards.*** This tells whether
the real board lives on a different host (Greenhouse, Lever, recruitcrm.io)
embedded into the company's marketing page:

```js
() => ({
  iframes: [...document.querySelectorAll('iframe')].map(f => f.src),
  hosts: Object.entries(
    [...document.querySelectorAll('a[href]')].reduce((m, a) => {
      const h = new URL(a.href, location.origin).host;
      m[h] = (m[h] || 0) + 1;
      return m;
    }, {})
  ).sort((a, b) => b[1] - a[1]).slice(0, 10)
})
```

If a non-company host dominates the histogram, point `job_board_url` at that
host (or at the iframe `src`).

***Example: confirm listings are `<a>` and not buttons/divs.*** A single
snapshot is enough. If listing rows render as `button` or `generic` nodes with
`cursor=pointer` and no link, the extractor cannot match them — that is a
structural limitation to report, not a config bug. Run `browser_navigate`
followed by `browser_snapshot` and inspect the listing region.

***Example: test a filter or load-more before automating.*** This isolates
whether a filter the browser-use agent is applying shrinks the count below
`expected_jobs`. Use `browser_snapshot` to find the filter control's ref, then:

```text
1. browser_evaluate  (count recipe above)  -> baseline
2. browser_click     (target: <filter ref>)
3. browser_wait_for  (time: 2)
4. browser_evaluate  (count recipe again)  -> compare
```
