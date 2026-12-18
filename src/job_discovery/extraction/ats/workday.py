"""Workday jobs-API adapter with per-run facet resolution by name.

Workday boards (``<tenant>.<wdN>.myworkdayjobs.com/<locale>/<site>``)
are single-page apps that load their listing from a JSON endpoint on
the same host::

    POST https://<host>/wday/cxs/<tenant>/<site>/jobs
    {"appliedFacets": {...}, "limit": 20, "offset": N, "searchText": ""}

The response carries the postings (``jobPostings[].externalPath``), the
size of the filtered set (``total``) and the board's filter options
(``facets``), each value with a human-readable ``descriptor``, an opaque
``id`` and a ``count``.

Why an adapter and not the DOM path
===================================

The DOM path reached these boards only through a facet id frozen into
the board URL. Tenant-specific ids can be replaced (Amex GBT's was),
Workday silently ignores an id the tenant does not offer (the whole
board comes back), and a location with no postings is absent from the
facet list, so on a board with zero Costa Rica jobs a stale id cannot
even be checked. This adapter stores no id: every run reads the facet
list and selects the values whose descriptor names Costa Rica.

Contract
========

- **Selection.** A value is selected when its facet is a location facet
  (``facetParameter`` contains ``location``, case ignored: the
  ``locationCountry`` / ``locations`` / ``locationHierarchy*`` /
  ``primaryLocation`` / ``locationRegionStateProvince`` family) and
  :meth:`~job_discovery.domain.region.TargetRegion.matches_preferred`
  accepts its descriptor — Costa Rica only. A broader-region value
  ("Latin America Region", 17 postings on Amex GBT against 2 for
  "Costa Rica") is never selected, and never used as a fallback: a
  Costa Rica value disappears from the list whenever its count reaches
  zero, so a fallback would swap the result set for LATAM postings
  every time that happened.
- **One query per facet, unioned.** Workday ORs values within one facet
  and ANDs across facets, so a single combined query could drop a
  posting tagged with Costa Rica at one granularity only. Each selected
  facet is queried on its own and the results are unioned by URL.
- **Paging.** At most :data:`PAGE_SIZE` postings per request (a request
  for 50 returns none). ``total`` is reported on a query's first page
  only (later pages say ``0``), and an offset past the end still returns
  postings, so the walk ends when the offset reaches the first page's
  ``total``, when a page adds no new URL, or at :data:`MAX_PAGES`.
- **URLs.** ``https://<host>/<locale>/<site><externalPath>`` with no
  query string. The rendered board copies its own filter query onto
  every posting link; ``job_pipeline.identity.url_key`` drops the
  ``locations`` / ``locationCountry`` forms of it, so the clean URL keys
  identically for postings the DOM path stored with them.
- **Empty versus broken.** No location value naming Costa Rica is an
  honest empty result (logged with the values the tenant offered, so a
  Costa Rica value the region patterns miss can be spotted). A board
  with postings but no location facet, a body that is not JSON, or a
  body missing ``facets`` / ``jobPostings`` / ``total`` is an error: a
  broken contract is not an empty region.
- **Failures.** One retry on 429, 5xx or a transport error (a 429 waits
  for ``Retry-After``, capped at :data:`MAX_RETRY_AFTER_SECONDS`), then
  the run fails with ``HTTP <status> from <url>`` and the batch keeps
  the previously stored URL set. :meth:`WorkdayStrategy.extract` never
  raises.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

from job_discovery.domain.company import Company, workday_board_parts
from job_discovery.domain.region import TargetRegion
from job_discovery.extraction.base import RunContext, build_report

logger = logging.getLogger(__name__)

# Largest page the jobs API serves; a request for more returns no postings.
PAGE_SIZE = 20

# Safety cap per facet query: 1,000 postings, far above any Costa Rica
# set observed (the largest, Unisys, was 9 on 2026-12-18).
MAX_PAGES = 50

# Longest ``Retry-After`` honoured before the single retry. Bursts that
# trip a tenant's limiter cleared within about a minute when measured;
# a scan does not wait that long, it fails the run and keeps the
# previous URL set.
MAX_RETRY_AFTER_SECONDS = 10.0
_DEFAULT_RETRY_DELAY_SECONDS = 2.0

# How many offered location values the empty-result warning lists.
_OFFERED_LOG_CAP = 100

_REQUEST_TIMEOUT = httpx.Timeout(30.0)

# Workday's edge is Cloudflare, which throttles non-browser clients. On
# 2026-12-18 the default ``python-httpx`` User-Agent drew HTTP 429 on 4
# of 5 tenants at one request each, 3 s apart; the same requests with
# this header all returned 200. Without it a full scan fails most
# Workday boards.
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/141.0.0.0 Safari/537.36"
)


class WorkdayHTTPError(RuntimeError):
    """A jobs-API request that ended in an HTTP error status.

    Its message is the report's ``metadata.error`` verbatim —
    ``HTTP <status> from <url>``, the form the DOM strategy's board
    check uses (PRs #47 and #48).
    """


@dataclass(frozen=True)
class WorkdayBoard:
    """A tenant board's identity, parsed from ``job_board_url``."""

    host: str
    tenant: str
    locale: str
    site: str

    @classmethod
    def from_url(cls, url: str) -> WorkdayBoard:
        """Parse ``url``; raises ``ValueError`` on any other shape."""
        host, tenant, locale, site = workday_board_parts(url)
        return cls(host=host, tenant=tenant, locale=locale, site=site)

    @property
    def jobs_api_url(self) -> str:
        """The tenant's jobs endpoint."""
        return f"https://{self.host}/wday/cxs/{self.tenant}/{self.site}/jobs"

    def posting_url(self, external_path: str) -> str:
        """The public posting URL for an API ``externalPath``."""
        return f"https://{self.host}/{self.locale}/{self.site}{external_path}"


@dataclass(frozen=True)
class FacetValue:
    """One leaf value of a Workday facet, with its owning parameter."""

    parameter: str
    id: str
    descriptor: str
    count: int | None


def flatten_facets(facets: Sequence[Any]) -> list[FacetValue]:
    """Flatten the API's possibly nested ``facets`` into leaf values.

    A group (an entry with its own ``values``) passes its
    ``facetParameter`` down, so a leaf is attributed to the innermost
    parameter — the one the server accepts in ``appliedFacets``.
    Entries without a string ``id`` and ``descriptor`` are skipped.
    """
    out: list[FacetValue] = []

    def walk(values: Any, parameter: str | None) -> None:
        if not isinstance(values, list):
            return
        for value in values:
            if not isinstance(value, Mapping):
                continue
            nested = value.get("values")
            if isinstance(nested, list):
                walk(nested, value.get("facetParameter") or parameter)
                continue
            value_id = value.get("id")
            descriptor = value.get("descriptor")
            count = value.get("count")
            if parameter and isinstance(value_id, str) and isinstance(descriptor, str):
                out.append(
                    FacetValue(
                        parameter=parameter,
                        id=value_id,
                        descriptor=descriptor,
                        count=count if isinstance(count, int) else None,
                    )
                )

    for facet in facets:
        if isinstance(facet, Mapping):
            walk(facet.get("values"), facet.get("facetParameter"))
    return out


def is_location_facet(parameter: str) -> bool:
    """Whether ``parameter`` names a location facet."""
    return "location" in parameter.lower()


def select_region_values(
    values: Sequence[FacetValue], region: TargetRegion
) -> dict[str, list[str]]:
    """Map each location facet to the ids of its preferred-region values.

    Deduplicated and in first-seen order, so the requests are stable
    run to run for an unchanged board.
    """
    selected: dict[str, list[str]] = {}
    for value in values:
        if not is_location_facet(value.parameter):
            continue
        if not region.matches_preferred(value.descriptor):
            continue
        ids = selected.setdefault(value.parameter, [])
        if value.id not in ids:
            ids.append(value.id)
    return selected


def request_body(
    applied_facets: Mapping[str, list[str]], offset: int
) -> dict[str, Any]:
    """The jobs-API request body for one page."""
    return {
        "appliedFacets": dict(applied_facets),
        "limit": PAGE_SIZE,
        "offset": offset,
        "searchText": "",
    }


async def _sleep(seconds: float) -> None:
    """Indirection so tests can skip the retry delay."""
    await asyncio.sleep(seconds)


def _retry_delay(response: httpx.Response | None) -> float:
    if response is not None and response.status_code == 429:
        header = response.headers.get("Retry-After")
        try:
            return (
                min(float(header), MAX_RETRY_AFTER_SECONDS)
                if header
                else _DEFAULT_RETRY_DELAY_SECONDS
            )
        except ValueError:
            return _DEFAULT_RETRY_DELAY_SECONDS
    return _DEFAULT_RETRY_DELAY_SECONDS


async def _post(
    client: httpx.AsyncClient, url: str, body: Mapping[str, Any]
) -> dict[str, Any]:
    """POST ``body`` with one retry on 429, 5xx or a transport error.

    Raises:
        WorkdayHTTPError: ``HTTP <status> from <url>`` once retries are spent,
            or at once for any other 4xx.
        httpx.TransportError: A second transport failure.
        ValueError: The body is not a JSON object.
    """
    for attempt in (1, 2):
        try:
            response = await client.post(url, json=body)
        except httpx.TransportError as exc:
            if attempt == 1:
                logger.warning("Workday transport error for %s: %s; retrying", url, exc)
                await _sleep(_DEFAULT_RETRY_DELAY_SECONDS)
                continue
            raise
        status = response.status_code
        if (status == 429 or 500 <= status < 600) and attempt == 1:
            delay = _retry_delay(response)
            logger.warning(
                "Workday returned HTTP %s for %s; retrying in %.1fs", status, url, delay
            )
            await _sleep(delay)
            continue
        if status >= 400:
            raise WorkdayHTTPError(f"HTTP {status} from {url}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError(f"Workday returned a non-JSON body from {url}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"Workday returned a non-object JSON body from {url}")
        return payload
    raise RuntimeError(
        f"Workday request loop exited without a response for {url}"
    )  # pragma: no cover


def _postings(payload: Mapping[str, Any], url: str) -> list[Any]:
    postings = payload.get("jobPostings")
    if not isinstance(postings, list):
        raise ValueError(f"Workday response from {url} has no jobPostings list")
    return postings


def _external_path(posting: Any, url: str) -> str:
    path = posting.get("externalPath") if isinstance(posting, Mapping) else None
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError(f"Workday posting from {url} has no externalPath: {posting!r}")
    return path


class WorkdayStrategy:
    """Workday jobs-API adapter; Costa Rica facet values resolved per run."""

    name: ClassVar[str] = "workday"

    async def extract(self, company: Company, ctx: RunContext) -> dict[str, Any]:
        """Resolve the Costa Rica facet values, then fetch their postings.

        Never raises out — every failure is folded into an error report
        so the batch's per-company loop stays intact.
        """
        start = time.time()
        error: str | None = None
        jobs: list[str] = []
        try:
            board = WorkdayBoard.from_url(company.job_board_url)
            api = board.jobs_api_url
            async with httpx.AsyncClient(
                timeout=_REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
            ) as client:
                first = await _post(client, api, request_body({}, 0))
                facets = first.get("facets")
                total = first.get("total")
                _postings(first, api)
                if not isinstance(facets, list) or not isinstance(total, int):
                    raise ValueError(
                        f"Workday response from {api} lacks a facets list or an "
                        f"integer total"
                    )
                values = flatten_facets(facets)
                offered = [v for v in values if is_location_facet(v.parameter)]
                if total == 0:
                    logger.info(
                        "Workday board for company=%s lists no postings", company.name
                    )
                elif not offered:
                    raise ValueError(
                        f"Workday board for company={company.name!r} lists {total} "
                        f"postings but no location facet at {api}; the region "
                        f"cannot be resolved"
                    )
                else:
                    selected = select_region_values(values, ctx.region)
                    if not selected:
                        self._log_no_match(company, ctx.region, offered)
                    else:
                        logger.info(
                            "Workday selected %s for company=%s: %s",
                            ctx.region.name,
                            company.name,
                            "; ".join(
                                f"{v.parameter}={v.descriptor!r} ({v.count})"
                                for v in offered
                                if v.id in selected.get(v.parameter, ())
                            ),
                        )
                        jobs = await self._collect(client, board, selected)
        except Exception as exc:  # noqa: BLE001 — deliberate catch-all
            logger.exception("WorkdayStrategy failed for company=%s", company.name)
            error = (
                str(exc)
                if isinstance(exc, WorkdayHTTPError)
                else f"{type(exc).__name__}: {exc}"
            )
            jobs = []

        return build_report(
            strategy=self.name,
            company_name=company.name,
            company_url=company.job_board_url,
            jobs=jobs,
            elapsed=time.time() - start,
            model=None,
            agent_steps=None,
            agent_completed=None,
            agent_had_errors=None,
            error=error,
        )

    @staticmethod
    def _log_no_match(
        company: Company, region: TargetRegion, offered: Sequence[FacetValue]
    ) -> None:
        names = sorted({v.descriptor for v in offered})
        shown = ", ".join(repr(n) for n in names[:_OFFERED_LOG_CAP])
        more = len(names) - _OFFERED_LOG_CAP
        logger.warning(
            "Workday board for company=%s offers %s location values, none naming "
            "%s; emitting an empty result. Offered: %s%s",
            company.name,
            len(names),
            region.name,
            shown,
            f" (+{more} more)" if more > 0 else "",
        )

    @staticmethod
    async def _collect(
        client: httpx.AsyncClient,
        board: WorkdayBoard,
        selected: Mapping[str, list[str]],
    ) -> list[str]:
        """Page each selected facet's query and union the posting URLs."""
        api = board.jobs_api_url
        seen: set[str] = set()
        ordered: list[str] = []
        for parameter, ids in selected.items():
            total: int | None = None
            offset = 0
            walked: set[str] = set()
            for _ in range(MAX_PAGES):
                payload = await _post(
                    client, api, request_body({parameter: ids}, offset)
                )
                if total is None:
                    reported = payload.get("total")
                    if not isinstance(reported, int):
                        raise ValueError(
                            f"Workday response from {api} for {parameter} lacks an "
                            f"integer total"
                        )
                    total = reported
                urls = [
                    board.posting_url(_external_path(p, api))
                    for p in _postings(payload, api)
                ]
                # Stop on a page that adds nothing to *this* facet's walk
                # (the API re-serving a page); overlap with an earlier
                # facet is expected and only skips the duplicate.
                new_here = [u for u in urls if u not in walked]
                walked.update(new_here)
                for url in new_here:
                    if url not in seen:
                        seen.add(url)
                        ordered.append(url)
                offset += PAGE_SIZE
                if not new_here or offset >= total:
                    break
            else:
                logger.warning(
                    "Workday hit the %s-page cap on %s for %s; keeping the %s "
                    "postings collected so far",
                    MAX_PAGES,
                    parameter,
                    board.host,
                    len(ordered),
                )
        return ordered
