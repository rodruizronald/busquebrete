"""Runtime settings and defaults shared by every component.

Constants that describe *how* a run behaves (model, step cap, output
directory) rather than *what* it runs against (companies live in
``catalog``) or *how it decides* (prompt lives in ``extraction.dom.agent.prompt``).

Kept as plain module-level constants where possible; a settings class is
unnecessary until an environment variable earns one. The browser-
environment layer breaks this rule deliberately: the plausible-UA
resolver is a coroutine backed by a module-level cache because obtaining
the launch-time User-Agent requires an actual headless Chromium probe
(the token that identifies a headless launch is composed inside Chromium
at launch and is not available as a static string). Everything else in
this module remains a plain constant.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # pragma: no cover - typing-only import
    from playwright.async_api import Browser, BrowserContext, Page, Playwright

logger = logging.getLogger(__name__)

# The agent's OpenAI model, called by browser-use 1.0 through the
# Responses API. A reasoning model, priced below gpt-4.1-mini; in ultrafast
# mode it matched or beat gpt-4.1-mini on the corpus at about $0.002 a board.
DEFAULT_MODEL: str = "gpt-5.6-luna"
# Reasoning effort for reasoning models (gpt-5.x). browser-use sends
# "medium" when unset; "low" gave the same results as "medium" on the
# corpus, with fewer thinking tokens, which are billed as output.
# Non-reasoning models (gpt-4.1-mini) ignore it, with a browser-use warning.
DEFAULT_REASONING_EFFORT: str = "low"
DEFAULT_MAX_STEPS: int = 20

# Seconds browser-use's agent loop may run (``Agent.run(timeout=)``). Kept
# below the batch's 10-minute per-company timeout
# (``batch.policy.DEFAULT_TIMEOUT``) so a slow run ends inside browser-use,
# with its forced delivery turn and a clean stop, instead of being
# cancelled from outside. The browser launch and stop are not counted.
AGENT_RUN_TIMEOUT_SEC: int = 480

# Default to an "output/" directory relative to the current working
# directory. The CLI's -o flag overrides this per invocation.
OUTPUT_DIR: Path = Path("output")

# Default SQLite database location, relative to the current working
# directory like OUTPUT_DIR. ``data/`` is gitignored: the dataset answers
# "what is open right now" and is fully regenerable by re-running a
# scan, so it is never committed and backup is a file copy.
#
# Stored as a filesystem path rather than a driver URL because the path
# is what an operator types (``sqlite3 data/job-discovery.db '...'``) and what
# a backup copies. ``persistence.engine`` builds the
# ``sqlite+aiosqlite://`` URL from it, which keeps URL construction in
# exactly one place for the eventual PostgreSQL move.
DEFAULT_DATABASE_PATH: Path = Path("data") / "job-discovery.db"

# The one environment variable this module reads. It exists because two
# programs must agree on where the database is — ``job-discovery scan``,
# which writes it, and ``alembic``, which migrates it — and only one of
# them has a command-line flag. ``job-discovery scan --database PATH`` can
# point a run anywhere, but Alembic reads this module and nothing else,
# so without a shared knob the preflight's "run alembic upgrade head"
# would migrate the default file rather than the one the operator named.
#
# A *shell* variable, deliberately not a ``.env`` key: Alembic never
# loads ``.env``, and a value that reached one program but not the other
# would recreate exactly the split this variable exists to close.
DATABASE_ENV_VAR: str = "JOB_DISCOVERY_DB"


def database_path_from_env(environ: Mapping[str, str] = os.environ) -> Path:
    """Resolve the database path from *environ*, falling back to the default.

    A pure function over a mapping so the resolution rule is testable
    without reloading this module or mutating the process environment.
    A set-but-blank variable is treated as unset rather than as a path
    named ``""``.
    """
    raw = environ.get(DATABASE_ENV_VAR, "").strip()
    return Path(raw) if raw else DEFAULT_DATABASE_PATH


DATABASE_PATH: Path = database_path_from_env()

# ---------------------------------------------------------------------------
# Shared render-settle defaults
# ---------------------------------------------------------------------------
#
# Two consumers rely on the same "navigate → wait → scroll" recipe to
# bring a lazy career-page listing into a stable, extractable state:
#
# 1. ``scripts/capture_snapshot.py`` — the capture-side settle before
#    baking ``page.html`` (its ``--wait`` / ``--scroll`` argparse flags
#    default to these values).
# 2. ``DomStrategy._extract_prefiltered`` — the runtime
#    per-state settle in the agent-less multi-state path, executed
#    once per URL in ``Company.pre_filter_urls`` before invoking the
#    matcher. Byte-matching the capture recipe here is what keeps the
#    runtime and the frozen fixtures observing the same DOM.
#
# Kept as module-level constants (not a settings class) matching every
# other value in this file. Both consumers resolve a three-level chain:
# an explicit ``--wait`` / ``--scroll`` capture flag, else the board's
# ``RuntimeHooks.render_wait_sec`` / ``render_scroll_count``, else these
# defaults. The per-board level was added for Edwards Lifesciences,
# whose Algolia/React-InstantSearch listing renders no job anchors at
# 8s, 12s, 20s or 30s; across three trials the first anchor appeared
# at 46s, 50s and 49s. The matcher was therefore returning a confident
# zero against an unhydrated document. The schema confines those
# overrides to ``pre_filter_urls`` boards, which is exactly the runtime
# path that reads these constants, so raising a board's settle moves
# its capture and its runtime together and the byte-matching above
# still holds.
RENDER_WAIT_SEC: int = 8
RENDER_SCROLL_COUNT: int = 3

# Navigation ceiling for the capture-side tools, which call Playwright's
# ``page.goto`` directly. Playwright defaults to 30s and waits for the
# ``load`` event. A board slow enough to need a raised
# ``RuntimeHooks.render_wait_sec`` can also be slow to fire ``load``,
# and then the capture dies on navigation before the settle it was
# configured with ever runs. Edwards Lifesciences is the case, but
# intermittently: measured over four cold/warm samples its ``load``
# arrived at 51.7s, 2.9s, 2.2s and 2.8s. Only the cold load exceeds
# Playwright's default, which is precisely why a fixed 30s ceiling is
# the wrong shape — it converts an occasional slow start into a hard
# failure. Resolved as ``max(this, settle + margin)`` at the call
# sites rather than a flat constant, so a board that raises its settle
# raises its navigation ceiling with it and the two cannot drift.
# The runtime's agent-less paths (``pre_filter_urls`` boards, the
# Coveo token mint) also call ``page.goto`` and use the same ceiling.
NAVIGATION_TIMEOUT_SEC: int = 30
NAVIGATION_TIMEOUT_MARGIN_SEC: int = 30


def navigation_timeout_ms(wait_s: int) -> int:
    """Return the ``page.goto`` timeout in ms for a given settle.

    ``max(NAVIGATION_TIMEOUT_SEC, wait_s + NAVIGATION_TIMEOUT_MARGIN_SEC)``
    — never below Playwright's own default, and always comfortably
    above the configured settle so the navigation ceiling scales with
    the board rather than capping it.
    """
    return max(NAVIGATION_TIMEOUT_SEC, wait_s + NAVIGATION_TIMEOUT_MARGIN_SEC) * 1000


# ---------------------------------------------------------------------------
# browser-environment layer — plausible User-Agent
# ---------------------------------------------------------------------------
#
# Dev.Pro's WAF returns HTTP 403 to any browser whose User-Agent string
# contains the substring ``HeadlessChrome`` (C14 in
# ``.claude/skills/integrate-company/references/blocker-classes.md``). The
# three-way isolation experiment, recorded in the catalogue removed in #33
# (``git show ee2f466^:blockers/INTEGRATION_BLOCKERS.md``), pins the
# mechanism precisely: the WAF greps
# for the literal ``HeadlessChrome`` token in the UA header — no other
# bot-detection surface (``navigator.webdriver``, canvas fingerprint,
# TLS fingerprint, request rate) is checked. Stripping the token from
# the UA — replacing ``HeadlessChrome/<v>`` with ``Chrome/<v>`` — closes
# C14 at every launch site (runtime agent, probe, capture, ground-truth
# diagnostic).
#
# ``derive_plausible_ua`` below is the single source of truth for the
# derived UA (a pure string transform, unit-tested in isolation). Every
# launch site reads the default UA from the binary it actually launched
# and passes it through this transform: :func:`launch_capture_browser`
# for the Playwright-only paths, :func:`launch_runtime_browser` for the
# agent path.


def derive_plausible_ua(default_ua: str) -> str:
    """Strip the ``HeadlessChrome/<v>`` token from a Chromium UA string.

    Pure string transform: replaces the product token
    ``HeadlessChrome/`` with ``Chrome/``. The version segment following
    the slash (e.g. ``149.0.7827.55``) is preserved verbatim, so the UA
    stays consistent with the Chromium binary the runtime actually
    launches — no version pinning, no drift as Playwright updates its
    bundled Chromium.

    A headed launch's default UA does not contain the ``HeadlessChrome``
    token in the first place, so passing a headed UA through this
    function is a byte-identical no-op. That property is deliberate:
    every launch site can call the resolver unconditionally, keeping
    the environment invariant identical across headed and headless
    runs.

    Args:
        default_ua: The UA string Chromium composes at launch. Typically
            obtained by reading ``navigator.userAgent`` from a throwaway
            page in a headless Chromium process.

    Returns:
        The UA with the ``HeadlessChrome/`` token replaced by
        ``Chrome/``. Byte-identical to the input when the token is
        absent.
    """
    # The ``HeadlessChrome/`` token appears exactly once in a Chromium
    # UA and only when the launch is headless — a single ``str.replace``
    # is sufficient (and byte-identical to a regex substitution for
    # this fixed literal).
    return default_ua.replace("HeadlessChrome/", "Chrome/")


# ---------------------------------------------------------------------------
# browser-environment layer — capture-side launch configuration
# ---------------------------------------------------------------------------
#
# The UA helpers above close C14, where a WAF greps the UA header for
# ``HeadlessChrome``. Two corpus boards reject the capture-side tools
# for reasons the UA cannot reach, and they fail differently:
#
# - **Edwards Lifesciences** times out on ``goto``. It is detecting the
#   automation surface: adding
#   ``--disable-blink-features=AutomationControlled`` (which clears
#   ``navigator.webdriver``) is sufficient on its own.
# - **McKinsey & Company** returns ``net::ERR_HTTP2_PROTOCOL_ERROR``
#   before any page code runs. The flag does *not* help; only a
#   different binary does. Playwright's bundled Chromium is refused
#   while Google Chrome (``channel="chrome"``) and browser-use's own
#   Chromium 134 both connect, so the rejection keys on something about
#   the bundled build rather than on automation signals. The precise
#   discriminator was not isolated — this records what was measured,
#   not a TLS-fingerprint theory.
#
# Hence two settings rather than one: the flag fixes Edwards, the
# channel fixes McKinsey, and only both together reach all three of
# Edwards, McKinsey, and the unaffected control boards.
#
# These apply to every launch site. Playwright launches every browser
# this project drives, capture-side and runtime alike:
# :func:`launch_capture_browser` for the tools and the runtime's
# agent-less paths, and :func:`launch_runtime_browser` for the agent
# path, which browser-use 1.0 then attaches to over CDP. One channel,
# one flag set and one UA rule therefore hold everywhere, so a board
# validated with the capture tools runs under the same browser at
# runtime.
BROWSER_LAUNCH_ARGS: tuple[str, ...] = (
    "--password-store=basic",
    "--use-mock-keychain",
    "--disable-blink-features=AutomationControlled",
)

# Playwright browser channel the capture-side tools prefer. ``"chrome"``
# resolves to a locally installed Google Chrome. It is a *preference*,
# not a requirement: :func:`launch_capture_browser` falls back to the
# bundled Chromium when Chrome is absent, because every board except
# McKinsey captures fine either way and a missing Chrome must not break
# the other 106.
CAPTURE_BROWSER_CHANNEL: str = "chrome"


class CaptureBrowser(NamedTuple):
    """A launched capture browser paired with the UA it should present.

    The two travel together on purpose. The channel fallback means the
    binary that starts is not known in advance, and pairing a UA from
    one build with another build's engine advertises one major version
    while running another, which is exactly the kind of inconsistency
    bot management looks for. Making the launch hand back its own UA
    removes the opportunity to mismatch them rather than relying on
    every call site to remember.
    """

    browser: Browser
    user_agent: str


async def launch_capture_browser(
    playwright: Playwright, *, headless: bool = True
) -> CaptureBrowser:
    """Launch the browser the capture-side tools share, with its UA.

    Prefers :data:`CAPTURE_BROWSER_CHANNEL` and falls back to
    Playwright's bundled Chromium when that channel is not installed,
    logging a warning that names the consequence. The fallback is a
    real degradation — McKinsey's board is unreachable under the
    bundled build — so it is warned about rather than silent, but it is
    not fatal: a machine without Chrome can still capture every other
    board in the corpus.

    The returned UA is read from the launched instance and passed
    through :func:`derive_plausible_ua`, so it tracks whichever binary
    actually started — including across the fallback, where the answer
    differs. That keeps the C14 ``HeadlessChrome`` strip in force
    without a version mismatch.

    Args:
        playwright: An entered ``async_playwright()`` context.
        headless: Forwarded to ``chromium.launch``.

    Returns:
        A :class:`CaptureBrowser`. The caller owns closing ``browser``.
    """
    # Local import: ``job_discovery.settings`` is a leaf module imported
    # by the schema, the catalog, the CLI and the reporting layer, and
    # must not drag Playwright in at import time. Only the launch sites —
    # which have already paid that cost — reach this function.
    from playwright.async_api import Error as PlaywrightError

    args = list(BROWSER_LAUNCH_ARGS)
    try:
        browser = await playwright.chromium.launch(
            channel=CAPTURE_BROWSER_CHANNEL, headless=headless, args=args
        )
    except PlaywrightError as exc:
        # Narrow on purpose: a missing channel raises
        # ``BrowserType.launch: Unsupported chromium channel "..."``.
        # Catching bare ``Exception`` here would relabel an unrelated
        # launch failure (bad args, sandbox refusal) as "Chrome not
        # installed" and then retry it identically, losing the real
        # error behind a misleading warning.
        logger.warning(
            "Chromium channel %r unavailable (%s); falling back to the "
            "bundled build. Boards that reject it — currently McKinsey & "
            "Company — will fail to load.",
            CAPTURE_BROWSER_CHANNEL,
            exc,
        )
        browser = await playwright.chromium.launch(headless=headless, args=args)

    page = await browser.new_page()
    try:
        default_ua: str = await page.evaluate("() => navigator.userAgent")
    finally:
        await page.close()
    return CaptureBrowser(browser=browser, user_agent=derive_plausible_ua(default_ua))


# ---------------------------------------------------------------------------
# browser-environment layer — runtime (agent) launch
# ---------------------------------------------------------------------------
#
# browser-use 1.0 no longer launches a browser we can configure: its
# ``Browser`` rejects launch args and a user agent. So Playwright
# launches the agent's browser too, with the same channel, flags and UA
# rule as the capture tools, and browser-use attaches to it over CDP
# (``Browser(cdp_url=...)``). Playwright keeps its own connection, which
# is how the deterministic matcher reaches the agent's page.
#
# ``launch_persistent_context`` is used, not ``launch``, because only a
# known profile dir lets us read ``DevToolsActivePort``, the file in
# which Chrome writes the port that ``--remote-debugging-port=0``
# picked. Port 0 lets the OS choose, so concurrent companies never
# collide on a port.

# How long to wait for Chrome to write ``DevToolsActivePort`` after the
# launch returns. It is normally there at once; this only bounds a slow
# machine.
DEVTOOLS_PORT_WAIT_SEC: float = 10.0

# The plausible UA of the runtime binary, probed once per process.
# Unlike the capture tools, the runtime must pass the UA as a launch
# flag (``--user-agent=``) so it also covers tabs browser-use opens over
# its own CDP connection, and a flag has to be known before the launch.
_RUNTIME_UA: str | None = None


class RuntimeBrowser(NamedTuple):
    """The agent's browser: Playwright's handle plus browser-use's CDP URL.

    ``page`` is the tab the run starts in. Callers navigate it to the job
    board before attaching browser-use, so that browser-use's
    ``Browser(cdp_url=...)``, which attaches the agent to the only open
    page, starts the agent there.
    """

    context: BrowserContext
    page: Page
    cdp_url: str


async def _runtime_user_agent(playwright: Playwright) -> str:
    """Return the plausible UA of the binary the runtime launches (memoized).

    Probes with :func:`launch_capture_browser`, which applies the same
    channel preference and fallback as :func:`launch_runtime_browser`,
    so the UA's version matches the engine that runs under it.
    """
    global _RUNTIME_UA
    if _RUNTIME_UA is None:
        probe = await launch_capture_browser(playwright)
        try:
            _RUNTIME_UA = probe.user_agent
        finally:
            await probe.browser.close()
    return _RUNTIME_UA


async def _read_devtools_port(user_data_dir: Path) -> int:
    """Wait for Chrome's ``DevToolsActivePort`` file and return the port."""
    path = user_data_dir / "DevToolsActivePort"
    deadline = time.monotonic() + DEVTOOLS_PORT_WAIT_SEC
    while True:
        try:
            first_line = path.read_text().splitlines()[0]
            return int(first_line)
        except (OSError, IndexError, ValueError):
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Chrome did not report a DevTools port within "
                    f"{DEVTOOLS_PORT_WAIT_SEC:g}s ({path} missing or empty)."
                ) from None
            await asyncio.sleep(0.1)


@asynccontextmanager
async def launch_runtime_browser(
    playwright: Playwright, *, headless: bool = True
) -> AsyncIterator[RuntimeBrowser]:
    """Launch the agent's browser with a CDP port and clean it up on exit.

    Prefers :data:`CAPTURE_BROWSER_CHANNEL` and falls back to the
    bundled Chromium exactly as :func:`launch_capture_browser` does, with
    :data:`BROWSER_LAUNCH_ARGS`, the plausible UA and
    ``--remote-debugging-port=0``. The profile is a fresh temp dir,
    deleted on exit along with the browser.

    Args:
        playwright: An entered ``async_playwright()`` context.
        headless: Forwarded to ``launch_persistent_context``.

    Yields:
        A :class:`RuntimeBrowser` whose ``cdp_url`` is an
        ``http://127.0.0.1:<port>`` endpoint for ``Browser(cdp_url=...)``.
    """
    from playwright.async_api import Error as PlaywrightError

    user_agent = await _runtime_user_agent(playwright)
    args = [
        *BROWSER_LAUNCH_ARGS,
        "--remote-debugging-port=0",
        f"--user-agent={user_agent}",
    ]
    user_data_dir = Path(tempfile.mkdtemp(prefix="job-discovery-browser-"))
    try:
        try:
            context = await playwright.chromium.launch_persistent_context(
                str(user_data_dir),
                channel=CAPTURE_BROWSER_CHANNEL,
                headless=headless,
                args=args,
                user_agent=user_agent,
            )
        except PlaywrightError as exc:
            # Same narrow catch and warning as launch_capture_browser.
            logger.warning(
                "Chromium channel %r unavailable (%s); falling back to the "
                "bundled build. Boards that reject it — currently McKinsey & "
                "Company — will fail to load.",
                CAPTURE_BROWSER_CHANNEL,
                exc,
            )
            context = await playwright.chromium.launch_persistent_context(
                str(user_data_dir),
                headless=headless,
                args=args,
                user_agent=user_agent,
            )
        try:
            port = await _read_devtools_port(user_data_dir)
            page = context.pages[0] if context.pages else await context.new_page()
            yield RuntimeBrowser(
                context=context, page=page, cdp_url=f"http://127.0.0.1:{port}"
            )
        finally:
            await context.close()
    finally:
        shutil.rmtree(user_data_dir, ignore_errors=True)
