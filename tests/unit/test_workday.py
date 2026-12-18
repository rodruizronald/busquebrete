"""Unit tests for the Workday strategy.

Structurally mirrors ``test_peopleforce.py``: respx-mocked HTTP, recorded
tenants replayed byte-for-byte, and a never-raises invariant. Workday
resolves the region per run, so selection carries the weight here —
Costa Rica only, location facets only, every facet queried and unioned —
together with the two failure modes either side of an empty result (a
board with no Costa Rica value versus a broken response), which must
stay distinguishable.

The recorded tenants (``tests/fixtures/api/workday/<slug>.json``) hold
every request the adapter made against the live boards on 2026-12-18
and the response to each; the replay route answers by request body, the
same discrimination the real endpoint makes. Synthetic payloads cover
what no recorded tenant exercises: more than one page, the API's paging
quirks, overlap across facets, and every error path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from job_discovery.domain.company import Company
from job_discovery.domain.region import COSTA_RICA_LATAM
from job_discovery.extraction.ats import workday as wd
from job_discovery.extraction.ats.workday import (
    FacetValue,
    WorkdayBoard,
    WorkdayStrategy,
    flatten_facets,
    select_region_values,
)
from job_discovery.extraction.base import RunContext

FIXTURES = Path(__file__).parent.parent / "fixtures" / "api" / "workday"

BOARD_URL = "https://acme.wd5.myworkdayjobs.com/en-US/Careers"
API_URL = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"

# Per recorded tenant: the Costa Rica values selected per facet, and the
# exact posting paths emitted (relative to the board URL). Amex GBT also
# offers "Latin America Region" (17 postings), which must not appear.
RECORDED: dict[str, tuple[dict[str, list[str]], list[str]]] = {
    "american_express_global_business_travel": (
        {"locationHierarchy2": ["Costa Rica"], "locations": ["San Jose, Costa Rica"]},
        [
            "job/San-Jose-Costa-Rica/Travel-Consultant-II_J-86748-1",
            "job/San-Jose-Costa-Rica/Travel-Experience-Counselor-I---Entry-Level--Start-Date--August-3rd_J-87244",
        ],
    ),
    "apm_terminals": (
        {"locations": ["Costa Rica, Limon, 70101"]},
        [
            "job/Costa-Rica-Limon-70101/IT-Manager_R203547-1",
            "job/Costa-Rica-Limon-70101/IT-OT-Terminal-Support-Analyst_R198283",
            "job/Costa-Rica-Limon-70101/People-Function-Assistant_R206127",
            "job/Costa-Rica-Limon-70101/Receptionist_R206125",
            "job/Costa-Rica-Limon-70101/Workshop-Electromechanic_R206043",
        ],
    ),
    "babel": (
        {"locationCountry": ["Costa Rica"]},
        ["job/SAN-JOS/Consultor-en-Gobierno-de-Datos_JR109961"],
    ),
    "cloudera": (
        {"locationCountry": ["Costa Rica"], "locations": ["Costa Rica-Remote"]},
        ["job/Ireland-Remote/Sr-Staff-Platform-Operations-Engineer_261367-1"],
    ),
    "cohesity": ({}, []),
    "intel": (
        {"locations": ["Costa Rica, San Jose"]},
        [
            "job/Costa-Rica-San-Jose/AI-Platforms-Engineer_JR0289991",
            "job/Costa-Rica-San-Jose/IT-LTG-Student-Systems-Analyst_JR0288638",
            "job/Costa-Rica-San-Jose/PnP-Lab-Eng-Intern-Worker_JR0289168",
            "job/Costa-Rica-San-Jose/Software-Application-Development-Engineer_JR0290000",
            "job/Costa-Rica-San-Jose/Software-Asset-Management-Analyst_JR0289754",
            "job/Costa-Rica-San-Jose/Systems-and-Solutions-Engineer_JR0289558",
        ],
    ),
    "lseg": (
        {
            "locationCountry": ["Costa Rica"],
            "primaryLocation": ["CRI-Lagunilla de Heredia-Ultra"],
        },
        [
            "job/CRI-Lagunilla-de-Heredia-Ultra/Sales-Order-Specialist_R0124276",
            "job/CRI-Lagunilla-de-Heredia-Ultra/Senior-Marketing-Specialist--Partner-Marketing_R0122839-1",
            "job/CRI-Lagunilla-de-Heredia-Ultra/Senior-Specialist--Product-Marketing--Fixed-term-_R0125318-1",
        ],
    ),
    "medtronic": (
        {
            "locationCountry": ["Costa Rica"],
            "locationRegionStateProvince": ["Alajuela"],
            "locations": ["Alajuela Coyol, Alajuela, Costa Rica"],
        },
        [
            "job/Alajuela-Coyol-Alajuela-Costa-Rica/Maquinista-I_R78947-1",
            "job/Alajuela-Coyol-Alajuela-Costa-Rica/Operador-de-Maquina-I_R75756-1",
        ],
    ),
    "tomia": ({}, []),
    "unisys": (
        {"locationCountry": ["Costa Rica"]},
        [
            "job/San-Jose-Costa-Rica/Assoc-Eng-Software-App-Eng--Future-Project-_REQ575644",
            "job/San-Jose-Costa-Rica/Assoc-Prin-Software-App-Eng_REQ575638",
            "job/San-Jose-Costa-Rica/Eng-Software-App-Eng---Future-Project-_REQ575647",
            "job/San-Jose-Costa-Rica/Functional-Technical-Analyst---Future-Project-_REQ575673",
            "job/San-Jose-Costa-Rica/QA-Tester_REQ575669",
            "job/San-Jose-Costa-Rica/Service-Management_REQ575635",
            "job/San-Jose-Costa-Rica/Soporte-y-Mantenimiento-de-Aplicaciones---Future-Project-_REQ575677",
            "job/San-Jose-Costa-Rica/Sr-Eng-Software-App-Eng---Future-Project-_REQ575641",
            "job/San-Jose-Costa-Rica/Sr-Eng-Software-App-Eng---Future-Project-_REQ575650",
        ],
    ),
    "world_kinect": (
        {"locations": ["SAN JOSE, COSTA RICA"]},
        [
            "job/SAN-JOSE-COSTA-RICA/Commercial-Support-Operations-Pricing-Analyst_R23248",
            "job/SAN-JOSE-COSTA-RICA/IT-Cloud-Engineer-III_R23191",
            "job/SAN-JOSE-COSTA-RICA/IT-Principal-Business-Analyst-II--Oracle-ERP-SCM--_R22961",
        ],
    ),
}


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Skip real sleeps; record the requested delays."""
    delays: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(wd, "_sleep", _fake_sleep)
    return delays


def _company(url: str = BOARD_URL, name: str = "Acme") -> Company:
    return Company(
        name=name,
        job_board_url=url,
        sample_job_url=f"{url}/job/Costa-Rica/Engineer_R1",
        strategy="workday",
    )


def _ctx() -> RunContext:
    return RunContext(
        model="unused", headless=True, max_steps=1, region=COSTA_RICA_LATAM
    )


def _run(coro: Any) -> Any:
    """Drive a coroutine in a worker thread's fresh loop (see test_talentbrew)."""
    result: dict[str, Any] = {}

    def _worker() -> None:
        loop = asyncio.new_event_loop()
        try:
            result["value"] = loop.run_until_complete(coro)
        except BaseException as exc:  # noqa: BLE001 — re-raised on main
            result["error"] = exc
        finally:
            loop.close()

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result["value"]


def _body(request: httpx.Request) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(request.content)
    return body


def _key(body: dict[str, Any]) -> str:
    return json.dumps([body["appliedFacets"], body["offset"]], sort_keys=True)


def _mock(
    responder: Callable[[httpx.Request], httpx.Response],
    calls: list[httpx.Request] | None = None,
) -> respx.MockRouter:
    router = respx.mock(assert_all_called=False)

    def _dispatch(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request)
        return responder(request)

    router.route(method="POST").mock(side_effect=_dispatch)
    return router


def _extract(
    router: respx.MockRouter, company: Company | None = None
) -> dict[str, Any]:
    with router:
        report = _run(WorkdayStrategy().extract(company or _company(), _ctx()))
    assert isinstance(report, dict)
    return report


def _facet(parameter: str, *values: tuple[str, str]) -> dict[str, Any]:
    return {
        "facetParameter": parameter,
        "descriptor": parameter,
        "values": [{"descriptor": d, "id": i, "count": 1} for i, d in values],
    }


def _page(
    paths: list[str], total: int, facets: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "total": total,
        "jobPostings": [{"externalPath": p, "title": p} for p in paths],
    }
    if facets is not None:
        payload["facets"] = facets
    return payload


CR_COUNTRY = _facet("locationCountry", ("cr-country", "Costa Rica"))


def _board(
    discovery: dict[str, Any],
    filtered: Callable[[dict[str, Any]], dict[str, Any]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Answer the unfiltered request with ``discovery``, the rest via ``filtered``."""

    def _respond(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if not body["appliedFacets"]:
            return httpx.Response(200, json=discovery)
        return httpx.Response(200, json=filtered(body))

    return _respond


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


class TestWorkdayBoard:
    def test_parses_tenant_locale_and_site(self) -> None:
        board = WorkdayBoard.from_url(
            "https://babelgroup.wd103.myworkdayjobs.com/es/REC_External_Career_Site"
        )
        assert board == WorkdayBoard(
            host="babelgroup.wd103.myworkdayjobs.com",
            tenant="babelgroup",
            locale="es",
            site="REC_External_Career_Site",
        )
        assert board.jobs_api_url == (
            "https://babelgroup.wd103.myworkdayjobs.com"
            "/wday/cxs/babelgroup/REC_External_Career_Site/jobs"
        )

    def test_posting_url_keeps_the_board_locale_and_no_query(self) -> None:
        board = WorkdayBoard.from_url(BOARD_URL)
        assert board.posting_url("/job/Costa-Rica/Engineer_R1") == (
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Costa-Rica/Engineer_R1"
        )

    @pytest.mark.parametrize(
        "url",
        [
            "https://acme.wd5.myworkdayjobs.com/Careers",  # no locale
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers?locations=abc",
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers/jobs",
            "https://acme.example.com/en-US/Careers",
            "https://myworkdayjobs.com/en-US/Careers",
        ],
    )
    def test_rejects_other_shapes(self, url: str) -> None:
        with pytest.raises(ValueError):
            WorkdayBoard.from_url(url)


class TestFlattenFacets:
    def test_nested_groups_attribute_leaves_to_the_inner_parameter(self) -> None:
        facets = [
            {
                "facetParameter": "locationMainGroup",
                "values": [
                    {
                        "facetParameter": "locationHierarchy1",
                        "values": [
                            {"descriptor": "Latin America", "id": "a", "count": 3}
                        ],
                    },
                    {
                        "facetParameter": "locationHierarchy2",
                        "values": [{"descriptor": "Costa Rica", "id": "b", "count": 2}],
                    },
                ],
            },
            _facet("timeType", ("ft", "Full time")),
        ]
        assert flatten_facets(facets) == [
            FacetValue("locationHierarchy1", "a", "Latin America", 3),
            FacetValue("locationHierarchy2", "b", "Costa Rica", 2),
            FacetValue("timeType", "ft", "Full time", 1),
        ]

    def test_malformed_entries_are_skipped(self) -> None:
        facets = [
            {
                "facetParameter": "locations",
                "values": [{"id": 1}, "x", {"descriptor": "y"}],
            }
        ]
        assert flatten_facets(facets) == []


class TestSelectRegionValues:
    def test_country_only_never_the_broader_region(self) -> None:
        values = flatten_facets(
            [
                _facet("locationHierarchy1", ("latam", "Latin America Region")),
                _facet("locationHierarchy2", ("cr", "Costa Rica")),
                _facet(
                    "locations", ("sj", "San Jose, Costa Rica"), ("mx", "Mexico City")
                ),
            ]
        )
        assert select_region_values(values, COSTA_RICA_LATAM) == {
            "locationHierarchy2": ["cr"],
            "locations": ["sj"],
        }

    def test_non_location_facets_are_ignored(self) -> None:
        values = flatten_facets([_facet("jobFamilyGroup", ("x", "CR Operations"))])
        assert select_region_values(values, COSTA_RICA_LATAM) == {}

    def test_duplicate_ids_collapse(self) -> None:
        values = [
            FacetValue("locations", "a", "Costa Rica", 1),
            FacetValue("locations", "a", "Costa Rica", 1),
        ]
        assert select_region_values(values, COSTA_RICA_LATAM) == {"locations": ["a"]}


# ---------------------------------------------------------------------------
# Recorded tenants
# ---------------------------------------------------------------------------


def _recorded(slug: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(
        (FIXTURES / f"{slug}.json").read_text(encoding="utf-8")
    )
    return payload


def _replay(slug: str) -> Callable[[httpx.Request], httpx.Response]:
    exchanges = {
        _key(e["request"]): e["response"] for e in _recorded(slug)["exchanges"]
    }

    def _respond(request: httpx.Request) -> httpx.Response:
        key = _key(_body(request))
        assert key in exchanges, f"unrecorded request for {slug}: {key}"
        return httpx.Response(200, json=exchanges[key])

    return _respond


def test_every_fixture_has_expectations() -> None:
    assert {p.stem for p in FIXTURES.glob("*.json")} == set(RECORDED)


@pytest.mark.parametrize("slug", sorted(RECORDED))
class TestRecordedTenants:
    def test_selected_values(self, slug: str) -> None:
        discovery = _recorded(slug)["exchanges"][0]["response"]
        values = flatten_facets(discovery["facets"])
        selected = select_region_values(values, COSTA_RICA_LATAM)
        names = {
            parameter: sorted(
                {
                    v.descriptor
                    for v in values
                    if v.parameter == parameter and v.id in ids
                }
            )
            for parameter, ids in selected.items()
        }
        assert names == RECORDED[slug][0]

    def test_emits_exactly_the_recorded_postings(self, slug: str) -> None:
        board_url = _recorded(slug)["board_url"]
        report = _extract(_mock(_replay(slug)), _company(board_url, slug))
        assert report["metadata"]["error"] is None
        expected = sorted(f"{board_url}/{path}" for path in RECORDED[slug][1])
        assert sorted(report["jobs"]) == expected
        assert report["metadata"]["total_jobs_found"] == len(expected)
        assert all("?" not in url for url in report["jobs"])


def test_amex_offers_latin_america_region_but_returns_only_costa_rica() -> None:
    discovery = _recorded("american_express_global_business_travel")["exchanges"][0]
    descriptors = {
        v.descriptor for v in flatten_facets(discovery["response"]["facets"])
    }
    assert "Latin America Region" in descriptors
    assert len(RECORDED["american_express_global_business_travel"][1]) == 2


# ---------------------------------------------------------------------------
# Synthetic boards
# ---------------------------------------------------------------------------


class TestEmptyAndBrokenSemantics:
    def test_no_costa_rica_value_is_honest_empty_and_logs_the_offer(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        facets = [_facet("locations", ("in", "Remote, Bengaluru, India"))]
        calls: list[httpx.Request] = []
        with caplog.at_level(logging.WARNING, logger=wd.__name__):
            report = _extract(
                _mock(_board(_page(["/job/x/a_1"], 4, facets), lambda _b: {}), calls)
            )
        assert report["metadata"]["error"] is None
        assert report["jobs"] == []
        assert len(calls) == 1
        assert "'Remote, Bengaluru, India'" in caplog.text

    def test_latam_only_value_is_honest_empty(self) -> None:
        facets = [_facet("locationHierarchy1", ("latam", "Latin America Region"))]
        report = _extract(_mock(_board(_page([], 17, facets), lambda _b: {})))
        assert report["metadata"]["error"] is None
        assert report["jobs"] == []

    def test_board_with_no_postings_is_honest_empty(self) -> None:
        report = _extract(_mock(_board(_page([], 0, []), lambda _b: {})))
        assert report["metadata"]["error"] is None
        assert report["jobs"] == []

    def test_postings_without_a_location_facet_is_an_error(self) -> None:
        facets = [_facet("timeType", ("ft", "Full time"))]
        report = _extract(
            _mock(_board(_page(["/job/x/a_1"], 5, facets), lambda _b: {}))
        )
        assert "no location facet" in report["metadata"]["error"]

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(200, text="<html>maintenance</html>"),
            httpx.Response(200, json=[1, 2]),
            httpx.Response(200, json={"total": 3, "facets": []}),  # no jobPostings
            httpx.Response(200, json={"jobPostings": [], "facets": []}),  # no total
        ],
    )
    def test_malformed_discovery_is_an_error(self, response: httpx.Response) -> None:
        report = _extract(_mock(lambda _r: response))
        assert report["metadata"]["error"] is not None
        assert report["jobs"] == []

    def test_posting_without_external_path_is_an_error(self) -> None:
        def filtered(_body: dict[str, Any]) -> dict[str, Any]:
            return {"total": 1, "jobPostings": [{"title": "no path"}]}

        report = _extract(_mock(_board(_page([], 1, [CR_COUNTRY]), filtered)))
        assert "externalPath" in report["metadata"]["error"]

    def test_report_shape(self) -> None:
        report = _extract(
            _mock(
                _board(_page([], 1, [CR_COUNTRY]), lambda _b: _page(["/job/CR/a_1"], 1))
            )
        )
        meta = report["metadata"]
        assert meta["strategy"] == "workday"
        assert meta["model"] is None
        assert meta["agent_steps"] is None
        assert meta["agent_completed"] is None
        assert meta["agent_had_errors"] is None
        assert report["jobs"] == [f"{BOARD_URL}/job/CR/a_1"]


class TestPagination:
    def test_pages_until_the_first_page_total(self) -> None:
        paths = [f"/job/CR/p_{i}" for i in range(45)]
        calls: list[httpx.Request] = []

        def filtered(body: dict[str, Any]) -> dict[str, Any]:
            offset = body["offset"]
            # Later pages report total 0, as the real API does.
            return _page(paths[offset : offset + 20], 45 if offset == 0 else 0)

        report = _extract(_mock(_board(_page([], 45, [CR_COUNTRY]), filtered), calls))
        assert report["jobs"] == [f"{BOARD_URL}{p}" for p in paths]
        assert [_body(c)["offset"] for c in calls[1:]] == [0, 20, 40]
        assert all(_body(c)["limit"] == 20 for c in calls)

    def test_offset_past_the_end_is_never_requested(self) -> None:
        # The real API still returns postings past the end; asking for
        # them would duplicate or invent results.
        def filtered(body: dict[str, Any]) -> dict[str, Any]:
            return _page([f"/job/CR/o{body['offset']}_{i}" for i in range(20)], 40)

        calls: list[httpx.Request] = []
        report = _extract(_mock(_board(_page([], 40, [CR_COUNTRY]), filtered), calls))
        assert len(report["jobs"]) == 40
        assert len(calls) == 3

    def test_a_reserved_page_terminates(self) -> None:
        same = [f"/job/CR/s_{i}" for i in range(20)]
        calls: list[httpx.Request] = []
        report = _extract(
            _mock(
                _board(_page([], 500, [CR_COUNTRY]), lambda _b: _page(same, 500)), calls
            )
        )
        assert len(report["jobs"]) == 20
        assert len(calls) == 3  # discovery, page 1, repeated page 2

    def test_page_cap(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(wd, "MAX_PAGES", 3)

        def filtered(body: dict[str, Any]) -> dict[str, Any]:
            return _page([f"/job/CR/c{body['offset']}_{i}" for i in range(20)], 10_000)

        with caplog.at_level(logging.WARNING, logger=wd.__name__):
            report = _extract(_mock(_board(_page([], 10_000, [CR_COUNTRY]), filtered)))
        assert len(report["jobs"]) == 60
        assert "page cap" in caplog.text


class TestFacetUnion:
    FACETS = [
        _facet("locationCountry", ("cr-country", "Costa Rica")),
        _facet("locations", ("cr-remote", "Costa Rica-Remote")),
    ]

    def test_each_facet_is_queried_alone_and_results_are_unioned(self) -> None:
        def filtered(body: dict[str, Any]) -> dict[str, Any]:
            if body["appliedFacets"] == {"locationCountry": ["cr-country"]}:
                return _page(["/job/CR/shared_1"], 1)
            assert body["appliedFacets"] == {"locations": ["cr-remote"]}
            return _page(["/job/CR/shared_1", "/job/CR/remote_2"], 2)

        report = _extract(_mock(_board(_page([], 9, self.FACETS), filtered)))
        assert report["jobs"] == [
            f"{BOARD_URL}/job/CR/shared_1",
            f"{BOARD_URL}/job/CR/remote_2",
        ]

    def test_overlap_on_a_first_page_does_not_hide_a_later_page(self) -> None:
        first = [f"/job/CR/f_{i}" for i in range(20)]

        def filtered(body: dict[str, Any]) -> dict[str, Any]:
            if "locationCountry" in body["appliedFacets"]:
                return _page(first[body["offset"] : body["offset"] + 20], 20)
            if body["offset"] == 0:
                return _page(first, 21)
            return _page(["/job/CR/late_21"], 0)

        report = _extract(_mock(_board(_page([], 21, self.FACETS), filtered)))
        assert len(report["jobs"]) == 21
        assert report["jobs"][-1] == f"{BOARD_URL}/job/CR/late_21"


class TestRequestsAndRetries:
    def test_sends_a_browser_user_agent(self) -> None:
        # Workday's Cloudflare edge throttles python-httpx's default UA.
        calls: list[httpx.Request] = []
        _extract(_mock(_board(_page([], 0, []), lambda _b: {}), calls))
        assert calls[0].headers["User-Agent"].startswith("Mozilla/5.0")
        assert str(calls[0].url) == API_URL

    def test_429_is_retried_once_honouring_retry_after(
        self, _no_retry_delay: list[float]
    ) -> None:
        state = {"n": 0}

        def responder(request: httpx.Request) -> httpx.Response:
            state["n"] += 1
            if state["n"] == 1:
                return httpx.Response(429, headers={"Retry-After": "3"})
            return _board(_page([], 0, []), lambda _b: {})(request)

        report = _extract(_mock(responder))
        assert report["metadata"]["error"] is None
        assert _no_retry_delay == [3.0]

    def test_retry_after_is_capped(self, _no_retry_delay: list[float]) -> None:
        _extract(_mock(lambda _r: httpx.Response(429, headers={"Retry-After": "600"})))
        assert _no_retry_delay == [wd.MAX_RETRY_AFTER_SECONDS]

    @pytest.mark.parametrize("status", [429, 503])
    def test_two_failures_are_an_error_never_an_empty_success(
        self, status: int
    ) -> None:
        calls: list[httpx.Request] = []
        report = _extract(_mock(lambda _r: httpx.Response(status), calls))
        assert report["metadata"]["error"] == f"HTTP {status} from {API_URL}"
        assert report["jobs"] == []
        assert len(calls) == 2

    def test_client_error_is_not_retried(self) -> None:
        calls: list[httpx.Request] = []
        report = _extract(_mock(lambda _r: httpx.Response(404), calls))
        assert report["metadata"]["error"] == f"HTTP 404 from {API_URL}"
        assert len(calls) == 1

    def test_timeouts_are_an_error_and_never_raise(self) -> None:
        def responder(_request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        calls: list[httpx.Request] = []
        report = _extract(_mock(responder, calls))
        assert "ReadTimeout" in report["metadata"]["error"]
        assert len(calls) == 2

    def test_a_failure_on_a_later_page_is_an_error(self) -> None:
        def responder(request: httpx.Request) -> httpx.Response:
            body = _body(request)
            if not body["appliedFacets"]:
                return httpx.Response(200, json=_page([], 30, [CR_COUNTRY]))
            if body["offset"] == 0:
                return httpx.Response(
                    200, json=_page([f"/job/CR/a_{i}" for i in range(20)], 30)
                )
            return httpx.Response(500)

        report = _extract(_mock(responder))
        assert report["metadata"]["error"] == f"HTTP 500 from {API_URL}"
        assert report["jobs"] == []
