"""DOM-based extraction strategy: one company -> one output dict.

:class:`DomStrategy` is the browser-use / deterministic-matcher pipeline
wrapped in the :class:`~job_discovery.extraction.base.ExtractionStrategy`
protocol so the CLI can dispatch through
:func:`~job_discovery.extraction.base.get_strategy` uniformly with the
API strategies.

The pieces:

- :func:`~job_discovery.settings.launch_runtime_browser` — Playwright
  launches the browser, with a CDP port browser-use attaches to.
- :func:`~job_discovery.extraction.dom.agent.tools.build_tools` — the
  two tools the agent calls (``extract_job_links``,
  ``report_no_matching_location_filter``) and the capture they record
  into.
- :func:`~job_discovery.extraction.dom.agent.runner.build_agent` — the
  browser-use ``Agent`` and ``Browser``.

The job list comes only from the capture, never from the model's final
answer, so every URL in a report is one the deterministic matcher
returned. :func:`_build_output` maps the capture and browser-use's run
result onto :func:`~job_discovery.extraction.base.build_report`.

``extract_jobs`` is kept as a free-function facade for scripts and
internal callers — :class:`DomStrategy` is a thin wrapper that maps
``Company`` + ``RunContext`` onto ``extract_jobs``'s keyword arguments.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urlparse

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from job_discovery.domain.company import Company, RuntimeHooks
from job_discovery.extraction.base import RunContext, build_report
from job_discovery.extraction.dom.collector import collect_job_links
from job_discovery.extraction.dom.rules import derive_path_prefix
from job_discovery.settings import (
    AGENT_RUN_TIMEOUT_SEC,
    DEFAULT_MAX_STEPS,
    DEFAULT_MODEL,
    RENDER_SCROLL_COUNT,
    RENDER_WAIT_SEC,
    launch_capture_browser,
    launch_runtime_browser,
    navigation_timeout_ms,
)

if TYPE_CHECKING:  # pragma: no cover - typing-only import
    from browser_use.agent.views import AgentHistoryList
    from playwright.async_api import Page

    from job_discovery.extraction.dom.agent.tools import ExtractionCapture

logger = logging.getLogger(__name__)


class DomStrategy:
    """browser-use agent + deterministic DOM matcher strategy."""

    name: ClassVar[str] = "dom"

    async def extract(self, company: Company, ctx: RunContext) -> dict[str, Any]:
        """Run the DOM strategy against ``company``.

        Maps ``company``'s identity + link-rule fields and ``ctx``'s
        runtime knobs onto :func:`extract_jobs`. The
        :class:`~job_discovery.domain.region.TargetRegion` on ``ctx`` is
        consumed indirectly: the agent's ``GOAL_PROMPT`` and Case C
        tool description were already rendered from
        :data:`~job_discovery.domain.region.COSTA_RICA_LATAM` at import
        time; parameterising them per-call is.

        ``company.hooks`` is threaded through to
        :func:`extract_jobs` so the deterministic pre-extract stages
        (CSS injection, expand rounds, walker override, filter-applied
        prompt clause) fire during the run. Corpus companies default to
        an inert :class:`~job_discovery.domain.company.RuntimeHooks`
        (pydantic default), which is a byte-identical no-op relative to
        the pre-hooks code path.

        When ``company.pre_filter_urls`` is non-empty, dispatches
        to :meth:`_extract_prefiltered` — an agent-less multi-state
        union path that skips the LLM entirely and never imports
        :func:`~job_discovery.extraction.dom.agent.runner.build_agent`. The
        dispatch happens *before* any call into :func:`extract_jobs`,
        so ``OPENAI_API_KEY`` is not consulted on the prefiltered path
        (structural, not conditional — closes C18 in the integrate-company
        skill's ``references/blocker-classes.md``). Corpus companies
        default to the empty tuple, so the single-state branch is
        byte-identical for every non-declaring entry.
        """
        if company.pre_filter_urls:
            return await self._extract_prefiltered(company, ctx)
        return await extract_jobs(
            company_name=company.name,
            job_board_url=company.job_board_url,
            sample_job_url=company.sample_job_url,
            path_prefix=company.link_rule.path_prefix,
            min_depth=company.link_rule.min_depth,
            suppress_selector=company.link_rule.suppress_ancestor_selector,
            paginate=company.paginate,
            hooks=company.hooks,
            model=ctx.model,
            headless=ctx.headless,
            max_steps=ctx.max_steps,
        )

    async def _extract_prefiltered(
        self, company: Company, ctx: RunContext
    ) -> dict[str, Any]:
        """Agent-less multi-state union path.

        Navigates a fresh Playwright page across every URL in
        ``company.pre_filter_urls`` in declaration order, running the
        deterministic matcher (or, when ``company.paginate=True``, the
        pagination walker) at each state via
        :func:`~job_discovery.extraction.dom.collector.collect_job_links`
        and unioning the URL sets across states. No browser-use
        ``Agent`` is constructed, no
        ``GOAL_PROMPT`` is rendered, and
        :func:`~job_discovery.extraction.dom.agent.runner.build_agent` is never
        imported on this code path — ``OPENAI_API_KEY`` is not
        consulted at any point (structural, not conditional). This is
        what makes the C18 closure structural: a Plan A entry with a
        Cloudflare-hostile board that refuses the LLM run still yields
        deterministic, region-correct extraction with the key
        absent from the environment.

        The per-state settle loop
        (``asyncio.sleep(RENDER_WAIT_SEC)`` followed by
        ``RENDER_SCROLL_COUNT`` iterations of ``window.scrollBy`` +
        ``asyncio.sleep(1)``) is byte-identical to the loop in
        ``scripts/capture_snapshot.py`` ( promoted both
        constants from capture-local literals to
        :mod:`job_discovery.settings` for exactly this parity). Each
        state's DOM is therefore the same shape at matcher time
        on-disk as it is live, closing the harness-vs-runtime drift
        class before it opens.

        hooks (``pre_extract_css``, ``expand_selector``,
        ``next_control_selector``) run once *per state* — a fresh hard
        navigation between states resets the DOM, so the
        CSS-persistence limitation never applies here (re-injection
        happens naturally on each state). ``filter_already_applied``
        is prompt-side only and this path renders no prompt, so the
        flag is unread — this is why
        :class:`~job_discovery.domain.company.Company` does not
        reject the combination.

        On any per-state exception (launch / navigate / scroll /
        matcher-call), or a state whose navigation answers an HTTP error
        status (4xx or 5xx), the ``union`` set is cleared, the
        exception's ``str(e)`` is captured into
        ``metadata.error``, and the run returns a report with
        ``jobs=[]``. ``states_visited`` still reflects the *declared*
        URL count (``len(company.pre_filter_urls)``), not the
        successfully-completed count, so the metadata line answers
        "how many states did the plan visit?" not "how many states
        succeeded?". The browser is always closed, even on
        early-navigation failure. A zero-anchor state is
        **not** an error — it unions the empty set and the run
        proceeds to the next state.
        """
        # Origin + base_path derivation mirrors build_tools (the sole
        # other site that derives these from a Company). Kept inline
        # rather than reaching through build_tools because build_tools
        # also registers browser-use tools the agent-less path never
        # uses — importing it here would drag browser-use into this
        # LLM-free path for no functional gain.
        parsed = urlparse(company.job_board_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        base_path = (
            company.link_rule.path_prefix
            if company.link_rule.path_prefix is not None
            else derive_path_prefix(company.sample_job_url)
        )

        start_time = time.time()
        union: set[str] = set()
        error_str: str | None = None

        # Per-board settle, defaulting to the shared constants. A board
        # whose listing hydrates slower than the global would otherwise
        # have the matcher run against an empty document and return a
        # confident zero; ``hooks.render_wait_sec`` raises the floor for
        # that one board without moving it for the other 106. The
        # schema guarantees these are only set alongside
        # ``pre_filter_urls``, i.e. only on this code path, so capture
        # and runtime still observe the same DOM.
        wait_s = (
            company.hooks.render_wait_sec
            if company.hooks.render_wait_sec is not None
            else RENDER_WAIT_SEC
        )
        scroll_n = (
            company.hooks.render_scroll_count
            if company.hooks.render_scroll_count is not None
            else RENDER_SCROLL_COUNT
        )

        try:
            # Launch invariant: the same launcher as capture_snapshot,
            # so this path renders each state with the browser, flags
            # and UA its snapshot was captured with.
            async with async_playwright() as playwright:
                capture = await launch_capture_browser(
                    playwright, headless=ctx.headless
                )
                try:
                    page = await capture.browser.new_page(user_agent=capture.user_agent)
                    for url in company.pre_filter_urls:
                        response = await page.goto(
                            url, timeout=navigation_timeout_ms(wait_s)
                        )
                        # An error page is a failed run, not an empty board:
                        # the batch stores a zero over the board's last good
                        # URL set, while an error keeps it (Auxis's iCIMS
                        # portal answering 504).
                        if response is not None and response.status >= 400:
                            raise RuntimeError(f"HTTP {response.status} from {url}")
                        await asyncio.sleep(wait_s)
                        for _ in range(scroll_n):
                            await page.evaluate(
                                "() => { window.scrollBy(0, window.innerHeight); }"
                            )
                            await asyncio.sleep(1)
                        state_urls = await collect_job_links(
                            page,
                            base_path,
                            origin,
                            min_depth=company.link_rule.min_depth,
                            paginate=company.paginate,
                            hooks=company.hooks,
                            suppress_selector=(
                                company.link_rule.suppress_ancestor_selector
                            ),
                        )
                        union.update(state_urls)
                finally:
                    await capture.browser.close()
        except Exception as e:
            logger.exception("Prefiltered extraction failed for %s", company.name)
            error_str = str(e)
            union.clear()

        elapsed = time.time() - start_time
        return build_report(
            strategy=DomStrategy.name,
            company_name=company.name,
            company_url=company.job_board_url,
            jobs=sorted(union),
            elapsed=elapsed,
            model=None,
            agent_steps=None,
            agent_completed=None,
            agent_had_errors=None,
            error=error_str,
            states_visited=len(company.pre_filter_urls),
        )


async def extract_jobs(
    company_name: str,
    job_board_url: str,
    sample_job_url: str,
    *,
    path_prefix: str | None = None,
    min_depth: int = 1,
    suppress_selector: str | None = None,
    paginate: bool = False,
    hooks: RuntimeHooks | None = None,
    model: str = DEFAULT_MODEL,
    headless: bool = True,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> dict[str, Any]:
    """Extract job listings from a career page using the browser-use agent.

    Kept as a free function for backwards compatibility with scripts
    and internal callers that predate the strategy port;
    :meth:`DomStrategy.extract` is a thin wrapper.

    Args:
        company_name: Name of the company.
        job_board_url: URL of the career page (the job listing page).
        sample_job_url: Example URL of an individual job posting, used
            to determine which links on the job board are valid jobs
            when ``path_prefix`` is not supplied.
        path_prefix: Optional explicit override for the same-origin path
            prefix that job links must start with. Bypasses derivation
            from ``sample_job_url``. See
            ``extraction.dom.agent.tools.build_tools`` for details.
        min_depth: Minimum path-tail depth in the id-in-path branch of
            the matcher (mirrors ``LinkRule.min_depth``). Default of
            ``1`` is byte-identical to the legacy matcher. See
            ``extraction.dom.agent.tools.build_tools`` for details.
        suppress_selector: container-suppression selector
            (mirrors ``LinkRule.suppress_ancestor_selector``). ``None``
            is byte-identical to the legacy matcher. See
            ``extraction.dom.agent.tools.build_tools`` for details.
        paginate: opt-in (mirrors ``Company.paginate``). When
            ``True`` the collector delegates to
            :func:`~job_discovery.extraction.dom.collector.walk_and_collect`,
            which unions matcher results across paginated DOM states via
            a driver-side click. Default ``False`` is byte-identical to
            the single-shot behaviour.
        hooks: :class:`~job_discovery.domain.company.RuntimeHooks`
            executed between agent handoff and matcher invocation.
            Forwarded verbatim to ``build_tools`` (the single
            normalisation site), where ``None`` is converted to an
            inert instance. ``filter_already_applied`` is read here
            via ``(hooks or RuntimeHooks()).filter_already_applied``
            and threaded to :func:`build_agent` — a read-only peek at
            the flag, NOT a second normalisation site (no local
            variable holds a normalised hooks object outside the
            argument to ``build_tools``). Default ``None``
            preserves the pre-hooks legacy signature.
        model: OpenAI model identifier.
        headless: Run browser in headless mode.
        max_steps: Maximum agent steps before stopping.

    Returns:
        Dict with company info, extraction result, and metadata (shape
        authored by
        :func:`~job_discovery.extraction.base.build_report`).
    """
    # Deferred imports: ``extraction.dom.agent.tools`` transitively loads
    # ``extraction/__init__.py`` (via ``from ...extraction.dom.collector
    # import collect_job_links``), which loads this strategy module.
    # Importing these at module top would create an order-sensitive
    # cycle that is dormant along the CLI's import path but active for
    # any caller that imports ``extraction.dom.agent.tools`` first (e.g.
    # the ``extractor_ground_truth.py`` diagnostic used by the
    # integrate-company workflow). Function-local imports resolve after
    # both modules have fully initialised. They also keep browser-use
    # off the agent-less paths.
    from job_discovery.extraction.dom.agent.runner import build_agent
    from job_discovery.extraction.dom.agent.tab import resolve_agent_page
    from job_discovery.extraction.dom.agent.tools import build_tools

    # Read-only peek at filter_already_applied — NOT a second
    # normalisation site. build_tools owns the sole None -> RuntimeHooks()
    # conversion for the internal plumbing.
    filter_already_applied = (hooks or RuntimeHooks()).filter_already_applied

    start_time = time.time()
    history: AgentHistoryList | None = None
    capture: ExtractionCapture | None = None
    workspace = Path(tempfile.mkdtemp(prefix="job-discovery-agent-"))

    try:
        async with (
            async_playwright() as playwright,
            launch_runtime_browser(playwright, headless=headless) as runtime,
        ):
            # Open the board in the browser's only tab before browser-use
            # attaches: Browser(cdp_url=...) then starts the agent there.
            # A slow load is not fatal: the tab still shows the board, and
            # the agent is told to go there and waits for it itself.
            try:
                response = await runtime.page.goto(
                    job_board_url,
                    wait_until="domcontentloaded",
                    timeout=navigation_timeout_ms(RENDER_WAIT_SEC),
                )
            except PlaywrightTimeoutError:
                response = None
                logger.warning("Slow initial load of %s; continuing", job_board_url)
            # An error page is a failed run, not an empty board: the agent
            # would extract zero links from it, and the batch would store
            # that zero over the board's last good URL set, while an error
            # keeps it. Checked before the agent is built, so a dead board
            # costs no model call.
            if response is not None and response.status >= 400:
                raise RuntimeError(f"HTTP {response.status} from {job_board_url}")

            async def resolve_page() -> Page:
                return await resolve_agent_page(runtime.context, browser.name)

            job_link_tools = build_tools(
                job_board_url,
                sample_job_url,
                resolve_page=resolve_page,
                path_prefix=path_prefix,
                min_depth=min_depth,
                suppress_selector=suppress_selector,
                paginate=paginate,
                hooks=hooks,
            )
            capture = job_link_tools.capture
            agent, browser = build_agent(
                job_board_url=job_board_url,
                tools=job_link_tools.tools,
                model=model,
                cdp_url=runtime.cdp_url,
                workspace=workspace,
                filter_already_applied=filter_already_applied,
            )
            try:
                history = await agent.run(
                    max_steps=max_steps, timeout=AGENT_RUN_TIMEOUT_SEC
                )
            finally:
                await browser.stop()
            logger.info(
                "Agent run: %s, %d steps, usage %s, cost %s USD",
                history.status,
                history.number_of_steps(),
                history.usage,
                history.cost_usd,
            )
        return _build_output(
            company_name=company_name,
            company_url=job_board_url,
            model=model,
            capture=capture,
            history=history,
            elapsed=time.time() - start_time,
            error=_run_error_line(history.error) if history is not None else None,
        )
    except Exception as e:
        logger.exception("Agent extraction failed for %s", company_name)
        return _build_output(
            company_name=company_name,
            company_url=job_board_url,
            model=model,
            capture=None,
            history=history,
            elapsed=time.time() - start_time,
            error=str(e),
        )
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


_NO_TOOL_CALLED = (
    "agent finished without calling extract_job_links or "
    "report_no_matching_location_filter"
)


def _run_error_line(error: str | None) -> str | None:
    """Return browser-use's run error without any provider response body.

    browser-use reports a failed run as ``"<Type>: <exception text>"``,
    and pydantic-ai's model exceptions append the provider's response
    body after ``", body:"``, which can quote model output. The report's
    ``error`` is logged and stored by the batch, so only the first line
    before the body is kept.
    """
    if not error:
        return error
    return error.split(", body:", 1)[0].splitlines()[0]


def _build_output(
    *,
    company_name: str,
    company_url: str,
    model: str,
    capture: ExtractionCapture | None,
    history: AgentHistoryList | None,
    elapsed: float,
    error: str | None,
) -> dict[str, Any]:
    """Build the report from the tools' capture and browser-use's run result.

    Delegates to :func:`~job_discovery.extraction.base.build_report` for
    the report shape. ``jobs`` is the capture's list, or empty when no
    tool recorded one. The agent fields map browser-use 1.0's result:

    - ``agent_steps``: model requests (``number_of_steps()``).
    - ``agent_completed``: the run ended by ``finish``, including the
      forced delivery turn at ``max_steps`` or the timeout
      (``status == "completed"``).
    - ``agent_had_errors``: the run did not complete, an error ended
      it, or it finished without either tool recording a result (an
      empty list from ``report_no_matching_location_filter`` is a
      result; no call at all is a failed run, reported in ``error``).
      browser-use 1.0 keeps only the error that ended a run; cell
      errors the agent recovered from are not counted, unlike 0.x.

    With no ``history`` (the run failed before browser-use returned)
    the fields are ``0`` / ``False`` / ``True``. API strategies emit
    ``None`` for the same fields.
    """
    jobs = capture.jobs if capture is not None and capture.jobs is not None else []
    no_tool_called = history is not None and (capture is None or capture.jobs is None)
    if no_tool_called and error is None:
        error = _NO_TOOL_CALLED
    return build_report(
        strategy=DomStrategy.name,
        company_name=company_name,
        company_url=company_url,
        jobs=jobs,
        elapsed=elapsed,
        model=model,
        agent_steps=history.number_of_steps() if history else 0,
        agent_completed=history.is_done() if history else False,
        agent_had_errors=(
            (not history.is_done() or history.has_errors() or no_tool_called)
            if history
            else True
        ),
        error=error,
    )
