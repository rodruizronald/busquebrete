from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, TypedDict

from job_pipeline.content.ladder import reselect
from job_pipeline.content.model import AcquiredContent, AcquisitionFailure
from job_pipeline.runner.diagnostics import redact_url

CaptureContext = Literal["http-only", "browser-fallback", "forced-render"]

# Every possible-secret rule has a detection pattern, used by
# ``secret_findings`` on raw text and on a copy with ``\"`` unescaped, and a
# masking pattern whose ``value`` group is the span ``mask_secrets`` replaces.
# Masking patterns tolerate a backslash before quotes, so JSON inside a script
# string is masked in the raw bytes. A value that is exactly ``SECRET_MASK``
# is the only thing detection treats as safe.
SECRET_MASK = "REDACTED"
_KEYS = r"access[_-]?token|api[_-]?key|client[_-]?secret|password"
_URL_KEYS = r"token|access_token|api_key|key|secret"
_QUOTED_KEYS = rf"{_KEYS}|authorization|cookie|set-cookie"


@dataclass(frozen=True, slots=True)
class _SecretRule:
    name: str
    detect: re.Pattern[str]
    mask: re.Pattern[str]


_SECRET_RULES = (
    _SecretRule(
        "credential_assignment",
        re.compile(
            rf"(?i)(?:{_KEYS})\s*[=:]\s*(?!REDACTED(?:[\s\"'&<>\\]|$))"
            r"[^\s\"'&<>]+"
        ),
        re.compile(
            rf"(?i)(?:{_KEYS})\s*[=:]\s*(?!REDACTED(?:[\s\"'&<>\\]|$))"
            r"(?P<value>(?:[^\s\"'&<>\\]|\\(?![\"']))+)"
        ),
    ),
    _SecretRule(
        "credential_url_parameter",
        re.compile(
            rf"(?i)(?:[?&](?:{_URL_KEYS})=)(?!REDACTED(?:[&#\s\"'<>\\]|$))"
            r"[^&#\s\"'<>]+"
        ),
        re.compile(
            rf"(?i)[?&](?:{_URL_KEYS})=(?!REDACTED(?:[&#\s\"'<>\\]|$))"
            r"(?P<value>(?:[^&#\s\"'<>\\]|\\(?![\"']))+)"
        ),
    ),
    _SecretRule(
        "authorization_header",
        re.compile(
            r"(?i)(?:authorization\s*[=:]\s*(?:bearer|basic)\s+)"
            r"(?!REDACTED(?![A-Za-z0-9._~+/=-]))[A-Za-z0-9._~+/-]+=*"
        ),
        re.compile(
            r"(?i)authorization\s*[=:]\s*(?:bearer|basic)\s+"
            r"(?!REDACTED(?![A-Za-z0-9._~+/=-]))(?P<value>[A-Za-z0-9._~+/-]+=*)"
        ),
    ),
    _SecretRule(
        "cookie_header",
        re.compile(r"(?i)(?:set-cookie|cookie)\s*:(?![ \t]*REDACTED(?:[\s\"'<>\\]|$))"),
        # The header has no value group: its value runs to the end of the line.
        re.compile(r"(?i)(?:set-cookie|cookie)\s*:(?![ \t]*REDACTED(?:[\s\"'<>\\]|$))"),
    ),
    _SecretRule(
        "quoted_credential_key",
        re.compile(
            rf"(?i)[\"'](?:{_QUOTED_KEYS})[\"']\s*:\s*[\"']"
            r"(?!REDACTED[\"'])[^\"']+"
        ),
        re.compile(
            rf"(?i)\\?[\"'](?:{_QUOTED_KEYS})\\?[\"']\s*:\s*\\?[\"']"
            r"(?!REDACTED\\?[\"'])(?P<value>(?:[^\"'\\]|\\(?![\"']))+)"
        ),
    ),
    _SecretRule(
        "secret_key_prefix",
        re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
        re.compile(r"(?P<value>\bsk-[A-Za-z0-9_-]{16,})"),
    ),
)
SECRET_RULE_NAMES = tuple(rule.name for rule in _SECRET_RULES)
_COOKIE_STOP = re.compile(r"[\n<>\"']")
_ELEMENT_CLOSE = re.compile(r"</(?:script|style)\b", re.IGNORECASE)
_ELEMENT_OPEN = re.compile(r"<(script|style)\b|</(script|style)\b", re.IGNORECASE)

_MESSAGES = {
    "secret_refusal": "possible secret detected; capture was not published",
    "destination_conflict": "capture destination or publication lock already exists",
    "publication_io": "capture publication failed due to an I/O error",
    "invalid_metadata": "capture metadata is invalid",
}


class CapturePublicationError(Exception):
    category: str

    def __init__(self, category: str) -> None:
        self.category = category if category in _MESSAGES else "publication_io"
        super().__init__(_MESSAGES[self.category])


class MaskRecord(TypedDict):
    file: str
    rule: str
    count: int


class CaptureMetadata(TypedDict):
    company_slug: str
    context: CaptureContext
    source_url: str
    resolved_url: str | None
    captured_at: str
    status: Literal["success", "failure"]
    method: str | None
    http_status: int | None
    title: str | None
    retrieved_at: str | None
    content_hash: str | None
    file_digests: dict[str, str]
    frame: bool
    failure_category: str | None
    attempts: list[dict[str, object]]
    masked_secrets: list[MaskRecord]


class CaptureReview(TypedDict):
    status: Literal["pending"]
    checks: dict[str, bool | None]
    location_absent_at_source: bool | None
    omissions: list[str]
    required_excerpts: list[str]
    forbidden_excerpts: list[str]
    reviewer: str | None
    review_date: str | None
    content_hash: str
    file_digests: dict[str, str]


def secret_findings(*values: str) -> list[str]:
    return [
        rule.detect.pattern
        for value in values
        for rule in _SECRET_RULES
        if rule.detect.search(value) or rule.detect.search(value.replace(r"\"", '"'))
    ]


def _cookie_value_end(text: str, start: int, tags: list[tuple[int, bool]]) -> int:
    """End of a cookie header's value: its line, kept inside its element."""
    line_end = text.find("\n", start)
    line_end = len(text) if line_end == -1 else line_end
    opened = [is_open for position, is_open in tags if position < start]
    if opened and opened[-1]:
        close = _ELEMENT_CLOSE.search(text, start, line_end)
        return close.start() if close else line_end
    stop = _COOKIE_STOP.search(text, start)
    return stop.start() if stop else len(text)


def mask_secrets(text: str) -> tuple[str, dict[str, int]]:
    """Replace every possible-secret value in ``text`` with ``SECRET_MASK``.

    Returns the masked text and the number of values masked per rule name.
    Everything outside the masked spans is kept byte for byte. Callers still
    scan the result: a match this cannot mask must refuse publication.
    """
    spans: list[tuple[int, int]] = []
    counts: dict[str, int] = {}
    tags: list[tuple[int, bool]] | None = None
    for rule in _SECRET_RULES:
        for match in rule.mask.finditer(text):
            if rule.name == "cookie_header":
                if tags is None:
                    tags = [
                        (tag.start(), tag.group(1) is not None)
                        for tag in _ELEMENT_OPEN.finditer(text)
                    ]
                start = match.end()
                while start < len(text) and text[start] in " \t":
                    start += 1
                spans.append((start, _cookie_value_end(text, start, tags)))
            else:
                spans.append(match.span("value"))
            counts[rule.name] = counts.get(rule.name, 0) + 1
    if not spans:
        return text, {}
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and (start < merged[-1][1] or start == merged[-1][0]):
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    pieces: list[str] = []
    cursor = 0
    for start, end in merged:
        pieces += [text[cursor:start], SECRET_MASK]
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), counts


def mask_capture(
    result: AcquiredContent,
) -> tuple[AcquiredContent, list[MaskRecord]]:
    """Mask possible secrets in captured markup, proving the posting unchanged.

    Page and frame HTML are masked; the posting is then selected again from the
    masked markup and must match the acquired text, title, method, status,
    requisition id, and hash exactly. Otherwise the capture is refused, because
    the masked value was part of the posting itself.
    """
    page, page_counts = mask_secrets(result.acquisition_html)
    frame, frame_counts = mask_secrets(result.frame_html)
    records = [
        MaskRecord(file=name, rule=rule, count=count)
        for name, counts in (("page.html", page_counts), ("frame.html", frame_counts))
        for rule, count in sorted(counts.items())
    ]
    if not records:
        return result, []
    try:
        again = reselect(
            page,
            frame,
            method=result.method,
            url=result.resolved_url,
            http_status=result.http_status,
            retrieved_at=result.retrieved_at,
        )
    except ValueError:
        raise CapturePublicationError("secret_refusal") from None
    if not isinstance(again, AcquiredContent) or any(
        getattr(again, name) != getattr(result, name)
        for name in (
            "text",
            "title",
            "method",
            "http_status",
            "requisition_id",
            "content_hash",
        )
    ):
        raise CapturePublicationError("secret_refusal")
    return replace(result, acquisition_html=page, frame_html=frame), records


def _string_values(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _string_values(key)
            yield from _string_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _string_values(item)


def _json(value: object) -> bytes:
    if secret_findings(*_string_values(value)):
        raise CapturePublicationError("secret_refusal")
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False, ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def _safe_value(value: object, key: str = "") -> object:
    if isinstance(value, str):
        return redact_url(value) if key == "url" or key.endswith("_url") else value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, list):
        return [_safe_value(item) for item in value]
    if isinstance(value, dict):
        safe: dict[str, object] = {}
        for name, item in value.items():
            if not isinstance(name, str):
                raise CapturePublicationError("invalid_metadata")
            if name.casefold() in {
                "message",
                "error",
                "exception",
                "body",
                "html",
                "text",
                "reason",
            }:
                continue
            safe[name] = _safe_value(item, name)
        return safe
    raise CapturePublicationError("invalid_metadata")


def _review(result: AcquiredContent, digests: dict[str, str]) -> CaptureReview:
    return {
        "status": "pending",
        "checks": {"title": None, "description": None, "location": None},
        "location_absent_at_source": None,
        "omissions": [],
        "required_excerpts": [],
        "forbidden_excerpts": [],
        "reviewer": None,
        "review_date": None,
        "content_hash": result.content_hash,
        "file_digests": dict(digests),
    }


def _payloads(
    result: AcquiredContent | AcquisitionFailure,
    company_slug: str,
    source_url: str,
    context: str,
    attempts: list[dict[str, object]],
) -> tuple[dict[str, bytes], list[MaskRecord]]:
    if context not in {"http-only", "browser-fallback", "forced-render"}:
        raise CapturePublicationError("invalid_metadata")
    typed_context: CaptureContext
    if context == "http-only":
        typed_context = "http-only"
    elif context == "browser-fallback":
        typed_context = "browser-fallback"
    else:
        typed_context = "forced-render"
    safe_attempts: list[dict[str, object]] = []
    for attempt in attempts:
        safe = _safe_value(attempt)
        if not isinstance(safe, dict):
            raise CapturePublicationError("invalid_metadata")
        safe_attempts.append(safe)
    payloads: dict[str, bytes] = {}
    success = isinstance(result, AcquiredContent)
    masked: list[MaskRecord] = []
    if isinstance(result, AcquiredContent):
        result, masked = mask_capture(result)
    if isinstance(result, AcquiredContent):
        payloads["page.html"] = result.acquisition_html.encode("utf-8")
        if result.frame_html:
            payloads["frame.html"] = result.frame_html.encode("utf-8")
        payloads["content.txt"] = (result.text + "\n").encode("utf-8")
    digests = {
        name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()
    }
    metadata: CaptureMetadata = {
        "company_slug": company_slug,
        "context": typed_context,
        "source_url": redact_url(source_url),
        "resolved_url": redact_url(result.resolved_url)
        if result.resolved_url
        else None,
        "captured_at": datetime.now(UTC).isoformat(),
        "status": "success" if success else "failure",
        "method": result.method if isinstance(result, AcquiredContent) else None,
        "http_status": result.http_status,
        "title": result.title if isinstance(result, AcquiredContent) else None,
        "retrieved_at": (
            result.retrieved_at.isoformat()
            if isinstance(result, AcquiredContent)
            else None
        ),
        "content_hash": (
            result.content_hash if isinstance(result, AcquiredContent) else None
        ),
        "file_digests": dict(digests),
        "frame": bool(result.frame_html)
        if isinstance(result, AcquiredContent)
        else False,
        "failure_category": result.category
        if isinstance(result, AcquisitionFailure)
        else None,
        "attempts": safe_attempts,
        "masked_secrets": masked,
    }
    payloads["meta.json"] = _json(metadata)
    if isinstance(result, AcquiredContent):
        digests["meta.json"] = hashlib.sha256(payloads["meta.json"]).hexdigest()
        payloads["review.json"] = _json(_review(result, digests))
    if secret_findings(*(data.decode("utf-8") for data in payloads.values())):
        raise CapturePublicationError("secret_refusal")
    return payloads, masked


def _check_destination(output: Path) -> None:
    if os.path.lexists(output):
        raise CapturePublicationError("destination_conflict")


@contextmanager
def _publication_lock(output: Path) -> Iterator[None]:
    output.parent.mkdir(parents=True, exist_ok=True)
    _check_destination(output)
    lock = output.with_name(f".{output.name}.lock")
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise CapturePublicationError("destination_conflict") from None
    try:
        with handle:
            _check_destination(output)
            yield
    finally:
        lock.unlink()


def preflight_output(output: Path) -> None:
    try:
        with _publication_lock(output):
            temporary = Path(
                tempfile.mkdtemp(prefix=f".{output.name}.", dir=output.parent)
            )
            shutil.rmtree(temporary)
    except OSError:
        raise CapturePublicationError("publication_io") from None


def publish_capture(
    output: Path,
    *,
    result: AcquiredContent | AcquisitionFailure,
    company_slug: str,
    source_url: str,
    context: str,
    attempts: list[dict[str, object]],
) -> int:
    """Publish a capture atomically; return how many markup values were masked."""
    try:
        payloads, masked = _payloads(
            result, company_slug, source_url, context, attempts
        )
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise CapturePublicationError("invalid_metadata") from None
    temporary: Path | None = None
    try:
        with _publication_lock(output):
            try:
                temporary = Path(
                    tempfile.mkdtemp(prefix=f".{output.name}.", dir=output.parent)
                )
                for name, data in payloads.items():
                    (temporary / name).write_bytes(data)
                _check_destination(output)
                temporary.rename(output)
                temporary = None
            finally:
                if temporary is not None:
                    shutil.rmtree(temporary)
    except OSError:
        raise CapturePublicationError("publication_io") from None
    return sum(record["count"] for record in masked)
