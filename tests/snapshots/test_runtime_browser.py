"""Real-Chromium checks for ``settings.launch_runtime_browser``.

The byte-exact ``HeadlessChrome/`` → ``Chrome/`` transform is pinned by
the browser-free tests in ``tests/unit/test_settings.py``. These tests
launch the agent's browser for real, to confirm the UA the runtime
presents to origins does not carry the token the C14 WAF greps for (see
``.claude/skills/integrate-company/references/blocker-classes.md``), and
that browser-use can reach it over the CDP URL. They live in this suite
rather than beside the transform tests because they need an installed
Chromium, the same cost class as the snapshot replays, and
``tests/unit/`` must run without one.

The launcher uses Playwright's async API, so each check is driven by
``run_async`` on a background thread's own loop: the sync API this
suite's other tests use leaves the main thread unable to run an event
loop.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, NamedTuple

from playwright.async_api import async_playwright

from job_discovery.settings import launch_runtime_browser
from tests.unit.asyncio_harness import run_async


class _Probe(NamedTuple):
    user_agent: str
    webdriver: Any
    cdp_version: dict[str, Any]


async def _launch_and_probe() -> _Probe:
    async with (
        async_playwright() as playwright,
        launch_runtime_browser(playwright) as runtime,
    ):
        user_agent: str = await runtime.page.evaluate("() => navigator.userAgent")
        webdriver = await runtime.page.evaluate("() => navigator.webdriver")
        with urllib.request.urlopen(f"{runtime.cdp_url}/json/version") as resp:
            version: dict[str, Any] = json.load(resp)
        return _Probe(user_agent, webdriver, version)


class TestLaunchRuntimeBrowser:
    """Integration checks against a real Playwright launch."""

    def test_user_agent_strips_headless_token(self) -> None:
        probe = run_async(_launch_and_probe())
        assert "Chrome/" in probe.user_agent
        assert "HeadlessChrome" not in probe.user_agent

    def test_automation_flag_is_cleared(self) -> None:
        assert run_async(_launch_and_probe()).webdriver is False

    def test_cdp_url_answers(self) -> None:
        # browser-use's Browser(cdp_url=...) reads this same endpoint.
        version = run_async(_launch_and_probe()).cdp_version
        assert "webSocketDebuggerUrl" in version
