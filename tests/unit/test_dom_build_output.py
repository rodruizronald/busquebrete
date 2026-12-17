"""The DOM strategy's report comes from the tools' capture, never the model.

:func:`job_discovery.extraction.dom.strategy._build_output` maps the
:class:`~job_discovery.extraction.dom.agent.tools.ExtractionCapture` and
browser-use 1.0's run result onto the uniform report. These tests pin
that mapping with a stand-in for browser-use's ``AgentHistoryList``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from job_discovery.extraction.dom.agent.tools import ExtractionCapture
from job_discovery.extraction.dom.strategy import _build_output, _run_error_line


@dataclass
class _History:
    status: str
    steps: int = 7
    error: str | None = None

    def is_done(self) -> bool:
        return self.status == "completed"

    def has_errors(self) -> bool:
        return self.error is not None

    def number_of_steps(self) -> int:
        return self.steps


def _report(
    capture: ExtractionCapture | None, history: Any, error: str | None = None
) -> dict[str, Any]:
    return _build_output(
        company_name="Acme",
        company_url="https://example.com/careers",
        model="gpt-4.1-mini",
        capture=capture,
        history=history,
        elapsed=1.0,
        error=error,
    )


def test_jobs_come_from_the_capture() -> None:
    capture = ExtractionCapture(
        jobs=["https://example.com/careers/1"], source="extract_job_links"
    )
    report = _report(capture, _History("completed"))
    assert report["jobs"] == ["https://example.com/careers/1"]
    meta = report["metadata"]
    assert meta["agent_steps"] == 7
    assert meta["agent_completed"] is True
    assert meta["agent_had_errors"] is False


def test_no_tool_call_is_a_failed_run_not_an_empty_board() -> None:
    report = _report(ExtractionCapture(), _History("completed"))
    assert report["jobs"] == []
    assert report["metadata"]["agent_had_errors"] is True
    assert "without calling" in report["metadata"]["error"]


def test_no_matching_filter_is_a_result_not_an_error() -> None:
    capture = ExtractionCapture(jobs=[], source="report_no_matching_location_filter")
    report = _report(capture, _History("completed"))
    assert report["jobs"] == []
    assert report["metadata"]["agent_had_errors"] is False
    assert report["metadata"]["error"] is None


def test_unfinished_run_counts_as_errors_but_keeps_captured_jobs() -> None:
    capture = ExtractionCapture(
        jobs=["https://example.com/careers/2"], source="extract_job_links"
    )
    report = _report(capture, _History("max_steps"))
    assert report["jobs"] == ["https://example.com/careers/2"]
    assert report["metadata"]["agent_completed"] is False
    assert report["metadata"]["agent_had_errors"] is True


def test_run_ending_error_is_reported() -> None:
    report = _report(ExtractionCapture(), _History("error", error="boom"), error="boom")
    assert report["metadata"]["agent_had_errors"] is True
    assert report["metadata"]["error"] == "boom"


def test_no_history_uses_failure_defaults() -> None:
    report = _report(None, None, error="launch failed")
    meta = report["metadata"]
    assert report["jobs"] == []
    assert (meta["agent_steps"], meta["agent_completed"], meta["agent_had_errors"]) == (
        0,
        False,
        True,
    )


def test_run_error_drops_the_provider_response_body() -> None:
    # pydantic-ai's UnexpectedModelBehavior and ModelHTTPError put the
    # response body in their text; it must not reach logs or the database.
    multi_line = 'UnexpectedModelBehavior: bad output, body:\n{\n  "text": "x"\n}'
    one_line = "ModelHTTPError: status_code: 400, model_name: m, body: {'a': 1}"
    assert _run_error_line(multi_line) == "UnexpectedModelBehavior: bad output"
    assert (
        _run_error_line(one_line) == "ModelHTTPError: status_code: 400, model_name: m"
    )
    assert _run_error_line("TimeoutError: slow") == "TimeoutError: slow"
    assert _run_error_line(None) is None
