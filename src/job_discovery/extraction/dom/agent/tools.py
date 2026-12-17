"""browser-use ``Tools`` for the job-extraction agent, and their capture.

``build_tools`` registers two tools on a fresh ``browser_use.Tools``:

- ``extract_job_links`` — runs ``EXTRACT_JOB_LINKS_JS`` against the
  agent's tab via ``extraction.dom.collector.collect_job_links`` and
  records the URLs in the :class:`ExtractionCapture`. The tool takes no
  arguments; the ``base_path`` and ``origin`` the matcher needs are
  closed over from the arguments passed to ``build_tools``.

- ``report_no_matching_location_filter`` — the ``GOAL_PROMPT`` Case C
  escape hatch. Records an empty job list.

The capture is the only source of the run's job list. browser-use 1.0
lets only the model end a run (``finish``), and the model could put
anything in its final answer, so the final answer is never parsed: the
URLs are exactly what the deterministic matcher returned. If the tools
are called more than once, the last call wins. If neither is called,
the capture stays empty and the run reports no jobs.

The ``base_path`` for the matcher is either the caller-supplied
``path_prefix`` override or the default derived from ``sample_job_url``
via ``extraction.dom.rules.derive_path_prefix``. The origin is derived
from ``job_board_url``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, NamedTuple
from urllib.parse import urlparse

from browser_use import Tools
from browser_use.tools import ActionResult

from job_discovery.domain.company import RuntimeHooks
from job_discovery.domain.region import COSTA_RICA_LATAM, TargetRegion
from job_discovery.extraction.dom.collector import collect_job_links
from job_discovery.extraction.dom.rules import derive_path_prefix, is_posting_url

if TYPE_CHECKING:  # pragma: no cover - typing-only import
    from playwright.async_api import Page

logger = logging.getLogger(__name__)


def build_no_match_description(region: TargetRegion) -> str:
    """Render the Case C tool description for the given :class:`TargetRegion`.

    The description is a *second* rendering of the same
    ``filter_tokens`` that :mod:`job_discovery.extraction.dom.agent.prompt`
    renders into ``GOAL_PROMPT`` — same tokens, comma-form and unquoted
    (browser-use surfaces tool descriptions to the model as plain
    prose, not as quoted string enumerations). ``build_tools`` passes
    the result straight to the action decorator; a golden test in
    ``tests/unit/test_prompt_render.py`` pins the
    :data:`COSTA_RICA_LATAM` render.
    """
    return (
        "Report that this job board has a location or region filter, but "
        f"the filter offers none of {region.format_unquoted_options()} "
        "among its options. Call this INSTEAD of extract_job_links in that "
        "scenario (GOAL_PROMPT Case C). Requires no arguments. It records "
        "an empty job list, signalling that this company has no listings "
        "applicable to the target region. Call finish after it."
    )


ToolName = Literal["extract_job_links", "report_no_matching_location_filter"]


@dataclass
class ExtractionCapture:
    """What the tools recorded during one run.

    ``jobs`` is ``None`` until a tool records a result. ``source`` names
    the tool that recorded it.
    """

    jobs: list[str] | None = None
    source: ToolName | None = None


class JobLinkTools(NamedTuple):
    """The registered ``Tools``, their capture, and the tool functions.

    The functions are exposed so the ground-truth script and the tests
    can call a tool directly, exactly as the agent would.
    """

    tools: Tools
    capture: ExtractionCapture
    extract_job_links: Callable[[], Coroutine[Any, Any, ActionResult]]
    report_no_matching_location_filter: Callable[[], Coroutine[Any, Any, ActionResult]]


def build_tools(
    job_board_url: str,
    sample_job_url: str,
    *,
    resolve_page: Callable[[], Awaitable[Page]],
    path_prefix: str | None = None,
    min_depth: int = 1,
    suppress_selector: str | None = None,
    paginate: bool = False,
    region: TargetRegion = COSTA_RICA_LATAM,
    hooks: RuntimeHooks | None = None,
) -> JobLinkTools:
    """Build the agent's tools and the capture they record into.

    Args:
        job_board_url: The career page URL (the listing page).
        sample_job_url: An example URL of an individual job posting, used
            to derive the path prefix that identifies valid job links when
            ``path_prefix`` is not supplied.
        path_prefix: Optional explicit override for the same-origin path
            prefix that job links must start with. When provided, this
            string is used verbatim and ``sample_job_url`` is not consulted
            for prefix derivation. Use it for boards whose URL shape does
            not fit the "strip the last path segment" heuristic (e.g.
            Simplicant's ``/jobs/<id-slug>/detail``).
        resolve_page: Returns the Playwright page the agent is working
            in, at the moment the tool runs. The agent path passes
            :func:`~job_discovery.extraction.dom.agent.tab.resolve_agent_page`;
            the ground-truth script passes its own page.
        min_depth: Minimum path-tail depth in the id-in-path branch of
            the matcher (mirrors ``LinkRule.min_depth``). The default of
            ``1`` is byte-identical to the legacy matcher; raise it
            when the board's chrome links share the prefix at shallow
            depths and real postings live deeper (C9: Databricks,
            Avionyx/iCIMS).
        suppress_selector: container-suppression selector
            (mirrors ``LinkRule.suppress_ancestor_selector``). Anchors
            inside a matching ancestor are dropped by the matcher. Use
            it when a board renders a section whose anchors are
            URL-indistinguishable from the real postings (C16: Ulteig's
            UKG "Featured opportunities"). ``None`` (the default) is
            byte-identical to the legacy matcher.
        paginate: opt-in for boards that partition their listing
            across multiple DOM states (Techwarely, BCG). When ``True``
            the registered ``extract_job_links`` tool delegates to
            :func:`~job_discovery.extraction.dom.collector.walk_and_collect`,
            which advances state via a driver-side click on the
            ``[data-jal-next]`` marker stamped by the discovery JS. The
            default of ``False`` is byte-identical to the single-page
            single-shot code path.
        region: Target :class:`TargetRegion` whose ``filter_tokens`` are
            rendered into the Case C tool description. Defaults to
            :data:`COSTA_RICA_LATAM` so existing callers (the CLI, the
            ground-truth script) keep their legacy signatures.
        hooks: :class:`RuntimeHooks` executed between agent
            handoff and matcher invocation. This is the **single
            normalisation site** for the plumbing chain — ``None`` is
            converted to an inert :class:`RuntimeHooks` here and the
            normalised value is forwarded verbatim to
            :func:`~job_discovery.extraction.dom.collector.collect_job_links`.
            Downstream consumers gate on :attr:`RuntimeHooks.is_inert`
            (never ``is None``) so the pre-hooks code path is exactly
            recovered when the caller passes ``None`` or an inert
            instance. ``filter_already_applied`` is read by the
            prompt-rendering layer only (see
            :func:`~job_discovery.extraction.dom.agent.runner.build_agent`) and is
            not consulted inside the tool wrapper.
    """
    tools = Tools()
    capture = ExtractionCapture()

    # Single-site normalisation: every downstream consumer sees a
    # concrete RuntimeHooks and can gate on is_inert. Callers that
    # already hold a Company instance pass company.hooks (guaranteed
    # non-None by the pydantic default); the None branch exists for
    # the free-function extract_jobs facade and its legacy callers.
    hooks_normalised: RuntimeHooks = hooks if hooks is not None else RuntimeHooks()

    parsed = urlparse(job_board_url)
    origin_str = f"{parsed.scheme}://{parsed.netloc}"
    base_path = (
        path_prefix if path_prefix is not None else derive_path_prefix(sample_job_url)
    )

    @tools.action(
        "Extract all job listing links from the current page. Call this "
        "once you have navigated to the job listings page, applied any "
        "filters, and scrolled to reveal all listings. The tool already "
        "knows how to identify valid job links and records them as the "
        "result. No arguments needed. Call finish after it."
    )
    async def extract_job_links() -> ActionResult:
        # Posting-page guard. The matcher reports whatever is on the page
        # it is handed; if the agent has wandered into a posting's detail
        # page, the honest answer is the one job link on it — a count of
        # 1 that nothing downstream can tell from a small board, and that
        # a scan would persist by deleting the board's previous URL
        # set. Refuse with an error the agent can act on instead.
        # ``is_posting_url`` mirrors the matcher's own id-in-path rule and
        # exempts both the query shape (a filtered listing root) and the
        # board's own listing path; see its docstring for why each.
        page = await resolve_page()
        current_url = page.url
        if is_posting_url(
            current_url,
            origin=origin_str,
            base_path=base_path,
            min_depth=min_depth,
            listing_url=job_board_url,
        ):
            logger.warning(
                "extract_job_links refused on a posting page (%s); "
                "the agent must return to the listing %s",
                current_url,
                job_board_url,
            )
            return ActionResult(
                error=(
                    f"Refused: the current page ({current_url}) is a single "
                    f"job posting, not the job listings page. Navigate back "
                    f"to the listings page ({job_board_url}), re-apply any "
                    f"location filter if needed, and call extract_job_links "
                    f"there."
                ),
            )
        urls = await collect_job_links(
            page,
            base_path,
            origin_str,
            min_depth=min_depth,
            suppress_selector=suppress_selector,
            paginate=paginate,
            hooks=hooks_normalised,
        )
        capture.jobs = urls
        capture.source = "extract_job_links"
        logger.info(
            "extract_job_links recorded %d links from %s", len(urls), current_url
        )
        return ActionResult(
            extracted_content=(
                f"Recorded {len(urls)} job links from {current_url}. Call finish now."
            ),
        )

    @tools.action(build_no_match_description(region))
    async def report_no_matching_location_filter() -> ActionResult:
        capture.jobs = []
        capture.source = "report_no_matching_location_filter"
        logger.info("report_no_matching_location_filter recorded an empty list")
        return ActionResult(
            extracted_content="Recorded an empty job list. Call finish now.",
        )

    return JobLinkTools(
        tools=tools,
        capture=capture,
        extract_job_links=extract_job_links,
        report_no_matching_location_filter=report_no_matching_location_filter,
    )
