"""Possible-secret masking keeps detection and masks only the matched values.

The shapes below are synthetic copies of what the live diagnostic found in
real career-page markup: none of the values is a real key.
"""

from __future__ import annotations

import pytest

from job_pipeline.runner.capture import (
    SECRET_MASK,
    SECRET_RULE_NAMES,
    mask_secrets,
    secret_findings,
)

# Every string the capture and integration tests rely on being flagged.
KNOWN_SECRETS = [
    "api_key=PRIVATE",
    "api_key=private-secret",
    "Authorization: Bearer abc.def.ghi",
    "Authorization:\nBearer abc.def.ghi",
    "Authorization:\tBearer abc.def.ghi",
    "api_key=\nPRIVATE",
    "api_key=\tPRIVATE",
    "Set-Cookie: session=PRIVATE",
    '<a href="https://jobs.example.com/1?token=PRIVATE">job</a>',
    '"api_key": "PRIVATE"',
    "sk-abcdefghijklmnopqrstuvwx",
]

# (shape, markup, value that must disappear, rule expected to mask it)
SHAPES = [
    (
        "js_flag",
        "<script>t={...e,password:!0};x()</script>",
        "!0};x()",
        "credential_assignment",
    ),
    (
        "variable_reference",
        "<script>var c = {\n  accessToken: someToken,\n};</script>",
        "someToken,",
        "credential_assignment",
    ),
    (
        "cookie_object_key",
        '<script>cfg = {cookie: {path: "/", sameSite: "lax"}}\nrun()</script>',
        '{path: "/", sameSite: "lax"}}',
        "cookie_header",
    ),
    (
        "template_url",
        "<script>u=`https://translation.example.com/v2?key=${apiKey}`;</script>",
        "${apiKey}`;",
        "credential_url_parameter",
    ),
    (
        "css_selector",
        "<style>.form-field password:hover { color: red }</style>",
        "hover",
        "credential_assignment",
    ),
    (
        "maps_key_url",
        '<script src="https://maps.example.com/api/js?key=AIzaFAKE0123456789abcdef">'
        "</script>",
        "AIzaFAKE0123456789abcdef",
        "credential_url_parameter",
    ),
    (
        "json_api_key",
        '<script>window.cfg={"apiKey":"fake0123456789abcdef","region":"x"}</script>',
        "fake0123456789abcdef",
        "quoted_credential_key",
    ),
    (
        "widget_apikey",
        '<script src="https://cdn.example.com/w.js?apikey=fake0123456789abcdefgh">'
        "</script>",
        "fake0123456789abcdefgh",
        "credential_assignment",
    ),
    (
        "token_link",
        '<a href="https://widgets.example.com/positions?token=FAKE0123456789&x=1">'
        "Jobs</a>",
        "FAKE0123456789",
        "credential_url_parameter",
    ),
    (
        "escaped_json",
        '<script>var s = "{\\"apiKey\\":\\"fake0123456789\\"}";</script>',
        "fake0123456789",
        "quoted_credential_key",
    ),
    (
        "translated_label",
        '<script>{"password":"Contraseña","next":"Siguiente"}</script>',
        "Contraseña",
        "quoted_credential_key",
    ),
]


def _outside_unchanged(original: str, masked: str) -> None:
    cursor = 0
    for piece in masked.split(SECRET_MASK):
        found = original.find(piece, cursor)
        assert found != -1, "text outside a masked value changed"
        cursor = found + len(piece)


@pytest.mark.parametrize("secret", KNOWN_SECRETS)
def test_detection_is_unchanged_and_masking_clears_it(secret: str) -> None:
    assert secret_findings(secret)
    masked, counts = mask_secrets(secret)
    assert not secret_findings(masked)
    assert sum(counts.values()) == 1
    assert set(counts) <= set(SECRET_RULE_NAMES)
    _outside_unchanged(secret, masked)


@pytest.mark.parametrize(
    ("name", "markup", "value", "rule"), SHAPES, ids=[shape[0] for shape in SHAPES]
)
def test_found_markup_shapes_are_masked(
    name: str, markup: str, value: str, rule: str
) -> None:
    assert secret_findings(markup), name
    masked, counts = mask_secrets(markup)
    assert not secret_findings(masked)
    assert value not in masked
    assert counts.get(rule, 0) >= 1
    _outside_unchanged(markup, masked)


def test_escaped_json_keeps_its_escaping() -> None:
    markup = '<script>var s = "{\\"apiKey\\":\\"fake0123456789\\"}";</script>'
    masked, _ = mask_secrets(markup)
    assert masked == '<script>var s = "{\\"apiKey\\":\\"REDACTED\\"}";</script>'


@pytest.mark.parametrize(
    "safe",
    [
        "password=REDACTED",
        'api_key: REDACTED"',
        '<a href="https://x.example/?key=REDACTED">',
        "https://x.example/?token=REDACTED&page=2",
        '"apiKey":"REDACTED"',
        '\\"apiKey\\":\\"REDACTED\\"',
        "cookie: REDACTED\nnext",
        "Set-Cookie: REDACTED",
        "Authorization: Bearer REDACTED",
    ],
)
def test_the_marker_alone_is_not_a_finding(safe: str) -> None:
    assert not secret_findings(safe)
    assert mask_secrets(safe) == (safe, {})


@pytest.mark.parametrize(
    "unsafe",
    [
        "password=REDACTEDX",
        "?key=REDACTED-real",
        '"apiKey":"REDACTED1"',
        "Authorization: Bearer REDACTED.abc",
    ],
)
def test_values_that_only_start_with_the_marker_are_still_findings(
    unsafe: str,
) -> None:
    assert secret_findings(unsafe)


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        (
            '<script>a={cookie: {path: "/"}, b: 1}</script><p>after</p>',
            "<script>a={cookie: REDACTED</script><p>after</p>",
        ),
        (
            "<script>a={cookie: x}\nb=2</script>",
            "<script>a={cookie: REDACTED\nb=2</script>",
        ),
        (
            "<style>i{cookie: x} .b{}</style><main>Body</main>",
            "<style>i{cookie: REDACTED</style><main>Body</main>",
        ),
        (
            '<div data-x="cookie: abc def">Body</div>',
            '<div data-x="cookie: REDACTED">Body</div>',
        ),
        ("<p>Cookie: session=1</p>", "<p>Cookie: REDACTED</p>"),
        ("<script>cookie:\nx</script>", "<script>cookie:REDACTED\nx</script>"),
    ],
)
def test_cookie_value_runs_to_the_line_end_inside_its_element(
    markup: str, expected: str
) -> None:
    masked, counts = mask_secrets(markup)
    assert masked == expected
    assert counts == {"cookie_header": 1}
    assert not secret_findings(masked)


def test_overlapping_matches_become_one_marker_and_all_are_counted() -> None:
    markup = "<script>x={cookie: {password:!0}}</script>"
    masked, counts = mask_secrets(markup)
    assert masked == "<script>x={cookie: REDACTED</script>"
    assert counts == {"credential_assignment": 1, "cookie_header": 1}


def test_repeated_matches_are_each_masked_and_counted() -> None:
    markup = (
        '<script src="/a.js?apikey=one111"></script>'
        '<script src="/b.js?apikey=two222"></script>'
    )
    masked, counts = mask_secrets(markup)
    assert "one111" not in masked and "two222" not in masked
    assert masked.count(SECRET_MASK) == 2
    assert counts == {"credential_assignment": 2}


def test_text_without_matches_is_returned_unchanged() -> None:
    markup = "<main><h1>Engineer</h1><p>Keys to success: teamwork.</p></main>"
    assert mask_secrets(markup) == (markup, {})
