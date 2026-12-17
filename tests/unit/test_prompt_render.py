"""Golden byte-identity tests for the region-parametrised prompt renders.

 extracts the region-specific tokens (intro noun phrase,
quoted / unquoted option list, preference pair) from ``GOAL_PROMPT``
and the ``report_no_matching_location_filter`` tool description into
:class:`job_discovery.domain.region.TargetRegion`. That refactor was
behaviourally invisible to the agent — the model received the exact
same bytes it did in the legacy literals — and the goldens below
were the frozen legacy strings copied verbatim.

 lands the first deliberate clause-content change on top
of that baseline: two new C3 sentences (native ``<select>`` vocab in
1a, ISO country codes + Search/Apply/Submit click in Case B) and one
new C4 block (collapsed-section reveal preamble in STEP 2 plus a
matching IMPORTANT bullet). The ``GOLDEN_GOAL_PROMPT`` below is
updated in lockstep with ``src/job_discovery/navigation/prompt.py``
so a byte-drift can never sneak in undocumented — any future clause
change must land here in the same commit.

The browser-use 1.0 migration changed three prompt sentences and the
Case C tool description: the agent must call ``finish`` after either
tool, because a tool can no longer end the run, and links the agent
collects itself in Python are discarded. Triple-quoted string literals
with real newlines in source keep the fixtures immune to
escape-round-trip errors when they are next edited.
"""

from __future__ import annotations

from job_discovery.domain.region import COSTA_RICA_LATAM
from job_discovery.extraction.dom.agent.prompt import GOAL_PROMPT, build_goal_prompt
from job_discovery.extraction.dom.agent.tools import build_no_match_description

# ---------------------------------------------------------------------------
# Golden: GOAL_PROMPT for COSTA_RICA_LATAM.
# ---------------------------------------------------------------------------
GOLDEN_GOAL_PROMPT: str = """You are on a company career page with a job board listing open positions. Your task is to return the URLs for job listings that apply to the target region (Costa Rica or Latin America).

STEP 1 — FILTER (always start here):

1a. IDENTIFY. Scan the page for any location or region filter: a dropdown, combobox, checkbox group, tag list, or radio group whose label mentions location, region, country, city, office, or similar. A CLOSED combobox or dropdown still counts as a filter — do not skip it. A native HTML select element also counts as a filter — identify it by a name, id, or associated label containing tokens like country, location, region, office, city, pais, or país. A control whose name, id, and label mention none of those tokens is still the location filter if the options it offers include "Costa Rica", "CR", "LATAM", or "Latin America" — identify such a control by its option texts. Always interact with the control the page actually shows you: where a native select element is hidden behind a custom dropdown widget, use that widget's visible trigger and option list, not the hidden select.

1b. INSPECT. If a candidate filter exists, OPEN it (click the dropdown, expand the combobox, reveal the tag list) so its full option list is visible. You cannot decide between Case B and Case C without seeing the actual options.

1c. DECIDE. Handle exactly one of these three cases.

Case A — no location/region filter of any kind exists on the page. Go straight to STEP 2 and extract every listing.

Case B — the filter's options include "Costa Rica", "CR", "LATAM", or "Latin America". Select the first matching option, preferring "Costa Rica"/"CR" over "LATAM"/"Latin America" when both are offered. Filter options may be ISO country codes rather than full country names — treat "CR" or "CRI" as Costa Rica. If the filter sits in a form with a Search, Apply, Submit, or Filter button, click that button after selecting the option so the filter is applied. That button must belong to the filter control itself; a button labelled "Apply Here", "Apply Now", "Apply for this job", or "View and Apply" is a job-application affordance, not a filter submit — never click it. If selecting the option already updates the listings, no button click is needed. Then go to STEP 2 and extract the filtered listings.

Case C — the filter's options are visible, and none of "Costa Rica", "CR", "LATAM", or "Latin America" appear among them. Do NOT extract. Call the report_no_matching_location_filter tool (a tool call of its own, not python code), then call finish. This ends the run with an empty result, meaning the company has no listings applicable to the target region.

STEP 2 — EXTRACT (Cases A and B only):
Before extracting, if listings are grouped under collapsed section headers — for example headers labelled with a role count like "3 open roles", "5 positions", or "10 jobs", or an explicit Expand or Show affordance — click each such header first to reveal its listings. Do not expand unrelated accordions (FAQ, cookie banner, footer, help). Once the page is ready (filter applied if applicable, collapsed sections revealed, content loaded, scrolled to reveal all listings), call the extract_job_links tool. It is a tool call of its own, like finish — never call it from python code, where it does not exist. It takes no arguments — the tool already knows how to identify valid job link URLs based on the company configuration. When it returns the job list, call finish right away; the tool has already recorded the list, so you do not need to repeat it.

IMPORTANT:
- Do NOT click into individual job pages. Stay on the listing page.
- If you need to scroll to reveal more listings, do so before extracting.
- Use the extract_job_links tool to extract — do NOT collect job links yourself with Python or JavaScript. Links you collect yourself are discarded.
- In Case C, call report_no_matching_location_filter INSTEAD of extract_job_links. Do not fall back to extract_job_links in Case C.
- A closed dropdown/combobox labelled with a location-like term (Office, Location, Region, Country, City, ...) is a filter. Open it before deciding between Cases B and C.
- Scrolling alone does not expand collapsed sections — click each section header to reveal the listings it contains.
"""

# ---------------------------------------------------------------------------
# Golden: Case C tool description for COSTA_RICA_LATAM (legacy literal).
# ---------------------------------------------------------------------------
GOLDEN_NO_MATCH_DESCRIPTION: str = (
    "Report that this job board has a location or region filter, but "
    "the filter offers none of Costa Rica, CR, LATAM, or Latin America "
    "among its options. Call this INSTEAD of extract_job_links in that "
    "scenario (GOAL_PROMPT Case C). Requires no arguments. It records "
    "an empty job list, signalling that this company has no listings "
    "applicable to the target region. Call finish after it."
)


class TestGoalPromptGolden:
    """``GOAL_PROMPT`` must render byte-identical to the legacy literal."""

    def test_module_constant_matches_golden(self) -> None:
        assert GOAL_PROMPT == GOLDEN_GOAL_PROMPT

    def test_build_goal_prompt_costa_rica_latam_matches_golden(self) -> None:
        # ``GOAL_PROMPT`` is defined as ``build_goal_prompt(COSTA_RICA_LATAM)``,
        # so this is redundant with the previous test today — but it guards
        # against a future refactor that caches ``GOAL_PROMPT`` in some
        # other form and lets ``build_goal_prompt`` drift silently.
        assert build_goal_prompt(COSTA_RICA_LATAM) == GOLDEN_GOAL_PROMPT


class TestNoMatchDescriptionGolden:
    """The Case C tool description must render byte-identical to the legacy literal."""

    def test_build_no_match_description_costa_rica_latam_matches_golden(self) -> None:
        assert (
            build_no_match_description(COSTA_RICA_LATAM) == GOLDEN_NO_MATCH_DESCRIPTION
        )


class TestExpectedJobsNeverLeaksToPrompt:
    """Queue-only onboarding metadata must not enter the runtime prompt."""

    def test_expected_jobs_absent_from_prompt_module_source(self) -> None:
        import inspect

        import job_discovery.extraction.dom.agent.prompt as prompt_mod

        source = inspect.getsource(prompt_mod)
        assert "expected_jobs" not in source

    def test_expected_jobs_absent_from_rendered_goal_prompt(self) -> None:
        rendered = build_goal_prompt(COSTA_RICA_LATAM)
        assert "expected_jobs" not in rendered


# ---------------------------------------------------------------------------
# Golden: GOAL_PROMPT for COSTA_RICA_LATAM with filter_already_applied=True
# . The rendered prompt inserts one NOTE clause between the
# intro paragraph and STEP 1; every other byte matches ``GOLDEN_GOAL_PROMPT``
# above.
# ---------------------------------------------------------------------------
GOLDEN_GOAL_PROMPT_FILTER_APPLIED: str = """You are on a company career page with a job board listing open positions. Your task is to return the URLs for job listings that apply to the target region (Costa Rica or Latin America).

NOTE: the location filter is already applied through the page URL; do NOT interact with any location filter control; treat the page as Case B already completed.

STEP 1 — FILTER (always start here):

1a. IDENTIFY. Scan the page for any location or region filter: a dropdown, combobox, checkbox group, tag list, or radio group whose label mentions location, region, country, city, office, or similar. A CLOSED combobox or dropdown still counts as a filter — do not skip it. A native HTML select element also counts as a filter — identify it by a name, id, or associated label containing tokens like country, location, region, office, city, pais, or país. A control whose name, id, and label mention none of those tokens is still the location filter if the options it offers include "Costa Rica", "CR", "LATAM", or "Latin America" — identify such a control by its option texts. Always interact with the control the page actually shows you: where a native select element is hidden behind a custom dropdown widget, use that widget's visible trigger and option list, not the hidden select.

1b. INSPECT. If a candidate filter exists, OPEN it (click the dropdown, expand the combobox, reveal the tag list) so its full option list is visible. You cannot decide between Case B and Case C without seeing the actual options.

1c. DECIDE. Handle exactly one of these three cases.

Case A — no location/region filter of any kind exists on the page. Go straight to STEP 2 and extract every listing.

Case B — the filter's options include "Costa Rica", "CR", "LATAM", or "Latin America". Select the first matching option, preferring "Costa Rica"/"CR" over "LATAM"/"Latin America" when both are offered. Filter options may be ISO country codes rather than full country names — treat "CR" or "CRI" as Costa Rica. If the filter sits in a form with a Search, Apply, Submit, or Filter button, click that button after selecting the option so the filter is applied. That button must belong to the filter control itself; a button labelled "Apply Here", "Apply Now", "Apply for this job", or "View and Apply" is a job-application affordance, not a filter submit — never click it. If selecting the option already updates the listings, no button click is needed. Then go to STEP 2 and extract the filtered listings.

Case C — the filter's options are visible, and none of "Costa Rica", "CR", "LATAM", or "Latin America" appear among them. Do NOT extract. Call the report_no_matching_location_filter tool (a tool call of its own, not python code), then call finish. This ends the run with an empty result, meaning the company has no listings applicable to the target region.

STEP 2 — EXTRACT (Cases A and B only):
Before extracting, if listings are grouped under collapsed section headers — for example headers labelled with a role count like "3 open roles", "5 positions", or "10 jobs", or an explicit Expand or Show affordance — click each such header first to reveal its listings. Do not expand unrelated accordions (FAQ, cookie banner, footer, help). Once the page is ready (filter applied if applicable, collapsed sections revealed, content loaded, scrolled to reveal all listings), call the extract_job_links tool. It is a tool call of its own, like finish — never call it from python code, where it does not exist. It takes no arguments — the tool already knows how to identify valid job link URLs based on the company configuration. When it returns the job list, call finish right away; the tool has already recorded the list, so you do not need to repeat it.

IMPORTANT:
- Do NOT click into individual job pages. Stay on the listing page.
- If you need to scroll to reveal more listings, do so before extracting.
- Use the extract_job_links tool to extract — do NOT collect job links yourself with Python or JavaScript. Links you collect yourself are discarded.
- In Case C, call report_no_matching_location_filter INSTEAD of extract_job_links. Do not fall back to extract_job_links in Case C.
- A closed dropdown/combobox labelled with a location-like term (Office, Location, Region, Country, City, ...) is a filter. Open it before deciding between Cases B and C.
- Scrolling alone does not expand collapsed sections — click each section header to reveal the listings it contains.
"""


class TestFilterAlreadyAppliedGolden:
    """conditional-clause switch on ``build_goal_prompt``.

    ``filter_already_applied=True`` inserts a single NOTE clause between
    the intro paragraph and STEP 1. The invariant guarded here is
    twofold:

    1. **True render is byte-identical to the frozen golden** — every
       byte outside the inserted clause must match the pre-hooks
       shape so future clause edits ripple through both goldens in the
       same commit and a byte-drift can never sneak in undocumented.
    2. **False render never carries the clause** — a regression that
       inadvertently forced the clause on would still pass the base
       golden test (which uses the default kwarg) but would leak the
       filter-applied instruction into every corpus company. The
       explicit False-branch assertion catches that class of bug.

    The base ``TestGoalPromptGolden`` class above already pins the
    False render byte-identical, so the two classes are complementary,
    not overlapping.
    """

    def test_filter_applied_render_matches_golden(self) -> None:
        rendered = build_goal_prompt(COSTA_RICA_LATAM, filter_already_applied=True)
        assert rendered == GOLDEN_GOAL_PROMPT_FILTER_APPLIED

    def test_filter_applied_render_contains_note_clause(self) -> None:
        rendered = build_goal_prompt(COSTA_RICA_LATAM, filter_already_applied=True)
        assert (
            "NOTE: the location filter is already applied through the page URL"
            in rendered
        )

    def test_default_render_omits_note_clause(self) -> None:
        # Regression guard: a wiring bug that inverts the flag would
        # still pass the base golden if the golden was regenerated,
        # but the NOTE substring must NEVER appear in the default
        # render.
        rendered = build_goal_prompt(COSTA_RICA_LATAM)
        assert "NOTE: the location filter is already applied" not in rendered

    def test_explicit_false_matches_default(self) -> None:
        assert build_goal_prompt(
            COSTA_RICA_LATAM, filter_already_applied=False
        ) == build_goal_prompt(COSTA_RICA_LATAM)
