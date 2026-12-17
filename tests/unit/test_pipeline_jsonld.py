from __future__ import annotations

from datetime import date

from job_pipeline.content.jsonld import extract_job_postings


def test_parses_arrays_graph_types_html_and_metadata() -> None:
    html = """
    <script type="application/ld+json">not json</script>
    <script type="application/ld+json">
    {"@graph": [{"@type": "WebPage"}, {"@type": ["Thing", "JobPosting"],
      "title": "Senior Engineer",
      "description": "<h2>Role</h2><ul><li>Build APIs</li></ul>",
      "identifier": {"value": "REQ-7"}, "datePosted": "2026-10-01",
      "validThrough": "2026-12-01T23:59:59Z", "employmentType": ["FULL_TIME"],
      "hiringOrganization": {"name": "Acme"},
      "jobLocation": [{"address": {
        "addressLocality": "Heredia", "addressCountry": "CR"}}]}]}
    </script>
    """
    postings = extract_job_postings(html)
    assert len(postings) == 1
    posting = postings[0]
    assert posting.title == "Senior Engineer"
    assert "Role" in posting.description_text
    assert "Build APIs" in posting.description_text
    assert posting.identifier == "REQ-7"
    assert posting.locations == ("Heredia, CR",)
    assert posting.employment_type == ("FULL_TIME",)
    assert posting.hiring_org == "Acme"
    assert posting.is_closed(today=date(2026, 10, 23)) is False


def test_past_valid_through_is_closed_and_malformed_date_is_not() -> None:
    past = extract_job_postings(
        '<script type="application/ld+json">'
        '{"@type":"JobPosting","validThrough":"2020-01-01"}'
        "</script>"
    )[0]
    malformed = extract_job_postings(
        '<script type="application/ld+json">'
        '{"@type":"JobPosting","validThrough":"soon"}'
        "</script>"
    )[0]
    assert past.is_closed(today=date(2026, 10, 23)) is True
    assert malformed.is_closed(today=date(2026, 10, 23)) is False


def test_page_without_jsonld_has_no_postings() -> None:
    assert extract_job_postings("<html><body>No structured data</body></html>") == ()


def test_identifier_never_falls_back_to_the_organization_name() -> None:
    def posting_with(identifier: str) -> str:
        return (
            '<script type="application/ld+json">'
            f'{{"@type":"JobPosting","identifier":{identifier}}}'
            "</script>"
        )

    property_value = extract_job_postings(
        posting_with('{"@type":"PropertyValue","name":"Acme","value":"R-42"}')
    )[0]
    name_only = extract_job_postings(
        posting_with('{"@type":"PropertyValue","name":"Acme"}')
    )[0]
    plain = extract_job_postings(posting_with('"R-43"'))[0]
    assert property_value.identifier == "R-42"
    assert name_only.identifier is None
    assert plain.identifier == "R-43"


def test_title_and_locations_decode_double_encoded_entities() -> None:
    posting = extract_job_postings(
        '<script type="application/ld+json">'
        '{"@type":"JobPosting","title":"Security Engineer (AI &amp; Copilot)",'
        '"identifier":{"value":"R&amp;D-1"},'
        '"jobLocation":[{"address":{"addressLocality":"Bel&eacute;n",'
        '"addressCountry":"CR"}},"Remote &amp; Hybrid"]}'
        "</script>"
    )[0]
    assert posting.title == "Security Engineer (AI & Copilot)"
    assert posting.locations == ("Belén, CR", "Remote & Hybrid")
    assert posting.identifier == "R&amp;D-1"


def test_decoded_title_is_unchanged_when_already_plain() -> None:
    posting = extract_job_postings(
        '<script type="application/ld+json">'
        '{"@type":"JobPosting","title":"Research & Development Lead"}'
        "</script>"
    )[0]
    assert posting.title == "Research & Development Lead"
