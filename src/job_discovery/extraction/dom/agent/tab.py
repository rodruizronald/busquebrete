"""Find the agent's tab as a Playwright page.

browser-use 1.0 drives the browser from a REPL subprocess through a
browser-harness daemon, so its tools no longer receive a page handle.
Our tools still need one: the deterministic matcher runs through
Playwright, which launched the browser and stays connected to it (see
``settings.launch_runtime_browser``).

:func:`resolve_agent_page` asks the daemon which tab the agent is
attached to (``{'meta': 'current_tab'}``), then finds the Playwright page
with that CDP target id. ``_daemon_request`` is a private browser-use
function: this is the one place that depends on it, and browser-use is
pinned to an exact version. If the daemon cannot answer, the only open
web page is used; with several open and no answer, the call fails
rather than guess.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing-only import
    from playwright.async_api import BrowserContext, Page

logger = logging.getLogger(__name__)

# URL prefixes of tabs that are not a web page (browser-use's own list).
_INTERNAL_URL_PREFIXES: tuple[str, ...] = (
    "about:",
    "chrome:",
    "chrome-",
    "devtools:",
    "edge:",
    "brave:",
)


def _daemon_current_target(daemon_name: str | None) -> str | None:
    """Return the target id of the daemon's current tab, or ``None``."""
    if not daemon_name:
        return None
    from browser_use.browser.browser import _daemon_request

    try:
        reply = _daemon_request(daemon_name, {"meta": "current_tab"}, timeout=5)
    except Exception as exc:  # the daemon is gone or did not answer
        logger.debug("browser-harness current_tab failed: %s", exc)
        return None
    target = reply.get("targetId")
    return str(target) if target else None


async def _target_id(context: BrowserContext, page: Page) -> str | None:
    """Return the CDP target id of ``page``, or ``None`` if it closed."""
    try:
        session = await context.new_cdp_session(page)
        try:
            info = await session.send("Target.getTargetInfo")
        finally:
            await session.detach()
    except Exception as exc:  # the page closed while we asked
        logger.debug("Target.getTargetInfo failed: %s", exc)
        return None
    target: str = info["targetInfo"]["targetId"]
    return target


async def resolve_agent_page(context: BrowserContext, daemon_name: str | None) -> Page:
    """Return the Playwright page of the tab the agent is working in.

    Args:
        context: The Playwright context of the runtime browser.
        daemon_name: browser-use's daemon name (``Browser.name``), set
            while the browser is started.

    Raises:
        RuntimeError: the agent's tab cannot be determined.
    """
    pages = [page for page in context.pages if not page.is_closed()]
    target = await asyncio.to_thread(_daemon_current_target, daemon_name)
    if target is not None:
        for page in pages:
            if await _target_id(context, page) == target:
                return page
    web_pages = [p for p in pages if not p.url.startswith(_INTERNAL_URL_PREFIXES)]
    if len(web_pages) == 1:
        return web_pages[0]
    raise RuntimeError(
        f"Could not determine the agent's tab: {len(web_pages)} web pages open "
        f"and the browser-use daemon reported "
        f"{'no tab' if target is None else f'unknown target {target}'}."
    )
