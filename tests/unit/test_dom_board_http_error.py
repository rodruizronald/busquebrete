"""The agent path fails a board whose page answers an HTTP error.

An error page has no job anchors, so an agent run on it would report zero
jobs, and a scan would store that zero over the board's last good URL set.
:func:`job_discovery.extraction.dom.strategy.extract_jobs` checks the
status of the board's first load and fails the run before the agent is
built. The browser launch is stubbed; no browser or model is used.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import pytest

from job_discovery.extraction.dom import strategy as strategy_mod
from job_discovery.extraction.dom.agent import runner as runner_mod
from tests.unit.asyncio_harness import run_async

_BOARD = "https://example.com/careers"


@dataclass(frozen=True)
class _Response:
    status: int


class _Page:
    def __init__(self, status: int) -> None:
        self.status = status

    async def goto(self, url: str, **_kwargs: Any) -> _Response:
        return _Response(self.status)


@dataclass
class _Runtime:
    page: _Page
    context: Any = None
    cdp_url: str = "http://127.0.0.1:1"


class _Playwright:
    async def __aenter__(self) -> _Playwright:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


def _install(monkeypatch: pytest.MonkeyPatch, status: int) -> list[str]:
    built: list[str] = []

    @asynccontextmanager
    async def fake_launch(_playwright: Any, **_kwargs: Any) -> AsyncIterator[_Runtime]:
        yield _Runtime(page=_Page(status))

    def fake_build_agent(**_kwargs: Any) -> Any:
        built.append("agent")
        raise RuntimeError("stop after the agent is built")

    monkeypatch.setattr(strategy_mod, "async_playwright", _Playwright)
    monkeypatch.setattr(strategy_mod, "launch_runtime_browser", fake_launch)
    monkeypatch.setattr(runner_mod, "build_agent", fake_build_agent)
    return built


def _extract() -> dict[str, Any]:
    return run_async(
        strategy_mod.extract_jobs(
            company_name="Acme",
            job_board_url=_BOARD,
            sample_job_url="https://example.com/jobs/1",
        )
    )


def test_error_status_fails_the_run_before_the_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _install(monkeypatch, 504)
    report = _extract()
    assert built == []
    assert report["jobs"] == []
    assert report["metadata"]["error"] == f"HTTP 504 from {_BOARD}"
    assert report["metadata"]["agent_had_errors"] is True


def test_ok_status_goes_on_to_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    built = _install(monkeypatch, 200)
    report = _extract()
    assert built == ["agent"]
    assert report["metadata"]["error"] == "stop after the agent is built"
