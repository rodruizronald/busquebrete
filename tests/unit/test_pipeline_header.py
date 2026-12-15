"""Visible posting header parsing, title trimming, and text augmentation.

The layouts are synthetic reductions of boards observed live on 2026-12-15
(Greenhouse, Konrad, Lever, Terumo-style SuccessFactors, Envista); no page text
from those boards is reproduced.
"""

from __future__ import annotations

from job_pipeline.content.header import (
    augment_text,
    header_lines,
    page_signals,
    visible_title_prefix,
)
from job_pipeline.settings import MAX_HEADER_LINE_CHARS, MAX_HEADER_LINES

GREENHOUSE = """
<html><head><title>Job Application for Data Engineer at Example</title>
<meta property="og:title" content="Data Engineer"></head><body>
<a href="/example">Back to jobs</a>
<div class="job__header"><div class="job__title">
<h1 class="section-header">Data Engineer</h1>
<div class="job__location"><svg><path d="M0 0"/></svg>Remote - Synthetic Valley</div>
</div><a class="btn" href="#apply">Apply</a></div>
<div class="job__description"><h2>About the role</h2>
<p>A long synthetic paragraph that describes the role and is clearly prose rather
than a header detail, so collection must stop before it reaches this sentence.</p>
</div></body></html>
"""


def test_greenhouse_header_keeps_location_and_skips_controls() -> None:
    signals = page_signals(GREENHOUSE)
    assert signals.h1 == "Data Engineer"
    assert signals.og_title == "Data Engineer"
    assert header_lines(signals, "Data Engineer") == ("Remote - Synthetic Valley",)


def test_detail_lines_after_title_stop_at_next_heading() -> None:
    html = """
    <section><nav><a href="/careers">Careers</a></nav>
    <h1>Business Analyst</h1>
    <div><span>Synthetic Country</span></div><div>Digital Delivery</div>
    <div>Full-time</div><button>Apply Now</button>
    <h2>Who We Are</h2><div>Short line after the heading</div></section>
    """
    assert header_lines(page_signals(html), "Business Analyst") == (
        "Synthetic Country",
        "Digital Delivery",
        "Full-time",
    )


def test_anchor_need_not_be_h1_and_title_repeats_are_skipped() -> None:
    html = """
    <div class="posting-headline"><h2>Customer Care Agent</h2>
    <div class="location">Remote in Synthetic Land /</div>
    <div class="team">Customer Success /</div></div>
    <div><h3>Customer Care Agent</h3></div>
    """
    signals = page_signals(html)
    assert signals.h1 is None
    assert header_lines(signals, "customer care agent") == (
        "Remote in Synthetic Land /",
        "Customer Success /",
    )


def test_label_and_value_in_one_block_form_one_line() -> None:
    html = """
    <h1>Automation Engineer</h1>
    <ul><li class="loading" aria-live="assertive">
      <strong>Please wait...</strong></li></ul>
    <div><span>Date:</span>
      <span>Nov 28, 2026</span></div>
    <div><span>Location:</span> <span>Synthetic City, SC</span></div>
    """
    assert header_lines(page_signals(html), "Automation Engineer") == (
        "Date: Nov 28, 2026",
        "Location: Synthetic City, SC",
    )


def test_hidden_markup_never_becomes_a_header_line() -> None:
    html = """
    <h1>Relations Partner</h1>
    <div hidden>hidden attribute</div>
    <div aria-hidden="true">aria hidden</div>
    <div class="job-slug hidden">relations-partner-r1</div>
    <div class="sr-only">screen reader only</div>
    <div role="status">Loading</div>
    <script>var location = "script";</script>
    <div>Synthetic City | Other City</div>
    """
    assert header_lines(page_signals(html), "Relations Partner") == (
        "Synthetic City | Other City",
    )


def test_inline_markup_joins_into_one_line_that_ends_the_header() -> None:
    html = (
        "<h1>Database Administrator</h1><div>Remote</div>"
        f"<p>We are looking for a <strong>strategic</strong> {'x' * 120} owner.</p>"
        "<div>Not part of the header</div>"
    )
    assert header_lines(page_signals(html), "Database Administrator") == ("Remote",)


def test_header_caps_line_count_and_length() -> None:
    many = "".join(f"<div>Detail {index}</div>" for index in range(12))
    lines = header_lines(page_signals(f"<h1>Role</h1>{many}"), "Role")
    assert lines is not None and len(lines) == MAX_HEADER_LINES
    long_line = "y" * (MAX_HEADER_LINE_CHARS + 1)
    html = f"<h1>Role</h1><div>{long_line}</div><div>After</div>"
    assert header_lines(page_signals(html), "Role") == ()


def test_missing_anchor_returns_none() -> None:
    assert header_lines(page_signals("<h1>Other role</h1><div>x</div>"), "Role") is None
    assert header_lines(page_signals(""), "Role") is None


def test_h1_wrapping_a_link_is_still_the_anchor() -> None:
    signals = page_signals(
        '<h1><a href="/jobs/1">Platform Engineer</a></h1><p>Remote</p>'
    )
    assert signals.h1 == "Platform Engineer"
    assert header_lines(signals, "Platform Engineer") == ("Remote",)


def test_first_nonempty_h1_wins() -> None:
    html = "<h1> </h1><h1>Role A</h1><h2>Related jobs</h2><h1>Role B</h1>"
    assert page_signals(html).h1 == "Role A"


def test_unclosed_elements_do_not_hide_the_rest_of_the_page() -> None:
    html = "<div><p>First<p>Second</div><h1>Role</h1><div>Remote</div>"
    assert header_lines(page_signals(html), "Role") == ("Remote",)


def test_decorated_title_trims_to_the_visible_line() -> None:
    signals = page_signals("<div>Backend Developer</div><div>Back</div>")
    assert (
        visible_title_prefix("Backend Developer | Synthetic Board", signals)
        == "Backend Developer"
    )
    assert visible_title_prefix("Backend Developer", signals) == "Backend Developer"
    assert (
        visible_title_prefix("Backend Developers at Board", signals)
        == "Backend Developers at Board"
    )


def test_augment_prepends_only_missing_lines_and_keeps_text_as_suffix() -> None:
    text = "About the role\nBuild things.\n- • Full-time"
    result = augment_text(
        text,
        title="Data Engineer",
        headers=(("Remote", "Full-time", "Remote"),),
        locations=("Ignored, Because Visible",),
    )
    assert result == f"Data Engineer\nRemote\n{text}"


def test_augment_is_identity_when_nothing_is_missing() -> None:
    text = "Data Engineer\nRemote\nBody"
    assert (
        augment_text(text, title="data engineer", headers=(("REMOTE",),), locations=())
        is text
    )


def test_structured_location_is_used_only_when_no_document_shows_the_title() -> None:
    result = augment_text(
        "Body",
        title="Systems Analyst",
        headers=(None,),
        locations=("Synthetic City, Region, Country", "Remote"),
    )
    assert result == (
        "Systems Analyst\nLocation: Synthetic City, Region, Country; Remote\nBody"
    )
    shown = augment_text(
        "Body", title="Systems Analyst", headers=((),), locations=("Synthetic City",)
    )
    assert shown == "Systems Analyst\nBody"
    assert augment_text("Body", title=None, headers=(None,), locations=()) == "Body"


def test_frame_then_parent_headers_are_merged_without_duplicates() -> None:
    result = augment_text(
        "Body",
        title="Platform Engineer",
        headers=(None, ("Mexicali", "Remote")),
        locations=("Never used",),
    )
    assert result == "Platform Engineer\nMexicali\nRemote\nBody"


def test_long_line_of_short_parts_is_a_header_list() -> None:
    places = " | ".join(f"Remote from Synthetic Region {index}" for index in range(6))
    assert len(places) > MAX_HEADER_LINE_CHARS
    prose = "A long synthetic sentence about the role | " + "x" * 120
    html = (
        f"<h1>Product Owner</h1><div>Contract</div><div>{places}</div>"
        f"<p>{prose}</p><div>Not part of the header</div>"
    )
    assert header_lines(page_signals(html), "Product Owner") == ("Contract", places)


def test_label_headings_with_short_values_continue_the_header() -> None:
    html = """
    <h2>Business Analyst</h2>
    <h5>Type</h5><div>Full time</div>
    <h5>Location</h5><div>Synthetic City-Site</div>
    <h5>Job reference</h5><div>Req-1</div>
    <h2>About the role</h2>
    <p>A long synthetic paragraph that describes the role and is clearly prose rather
    than a header detail, so collection must stop before it reaches this sentence.</p>
    """
    assert header_lines(page_signals(html), "Business Analyst") == (
        "Type",
        "Full time",
        "Location",
        "Synthetic City-Site",
        "Job reference",
        "Req-1",
    )


def test_section_heading_followed_by_a_list_still_ends_the_header() -> None:
    html = """
    <h1>Data Engineer</h1><div>Remote</div>
    <h3>Requirements</h3><div>Synthetic skill one</div><div>Synthetic skill two</div>
    """
    assert header_lines(page_signals(html), "Data Engineer") == ("Remote",)


def test_last_label_of_a_run_is_kept_before_the_description() -> None:
    pairs = "".join(
        f"<h3>Label {index}</h3><div>Value {index}</div>" for index in range(5)
    )
    html = f"<h1>Range Engineer</h1>{pairs}<p>{'Synthetic prose. ' * 12}</p>"
    assert header_lines(page_signals(html), "Range Engineer") == tuple(
        line for index in range(5) for line in (f"Label {index}", f"Value {index}")
    )
