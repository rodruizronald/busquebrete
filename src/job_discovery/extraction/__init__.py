"""Component 1: extraction — the port and every strategy behind it.

Seven strategies are registered here at import time:

- :class:`~job_discovery.extraction.dom.strategy.DomStrategy` — the
  browser-use agent + deterministic in-page matcher pipeline (default).
- :class:`~job_discovery.extraction.ats.greenhouse.GreenhouseStrategy` —
  the Greenhouse job-boards API adapter.
- :class:`~job_discovery.extraction.ats.phenom.PhenomStrategy` — the
  Phenom People ``refineSearch`` API adapter. Its motivating
  board, BCG, is runtime-clean on the DOM path but has no freezable
  DOM snapshot; a recorded API payload is its regression artifact
  instead, which is how C12 closes for BCG.
- :class:`~job_discovery.extraction.ats.talentbrew.TalentbrewStrategy`
  — the Talentbrew (Radancy) results-API adapter. Motivating
  board Citi shares BCG's C12 shape; Talentbrew's cleaner
  URL-addressable facet contract closes it here through a recorded
  API payload at ``tests/fixtures/api/talentbrew/<handle>.json``.
- :class:`~job_discovery.extraction.ats.coveo.CoveoStrategy` — the
  Coveo ``/rest/search/v2`` API adapter. Motivating board UST
  is a C1 case rather than C12: its React SPA renders **zero** job
  anchors at any viewport, so the postings are unreachable by any
  matcher extension and exist only as ``clickUri`` values in the
  search XHR. This adapter is therefore the only path to them, not
  merely a better regression artifact.
- :class:`~job_discovery.extraction.ats.peopleforce.PeopleForceStrategy`
  — the PeopleForce careers-board adapter. Like BambooHR below, it is
  not motivated by an unreachable DOM: the DOM path extracts this
  board correctly. What it cannot do is stay *complete*. PeopleForce
  persists one location per posting behind a single-select filter
  (C18), so a region spanning several cities has no single URL and
  the first closure was a frozen ``pre_filter_urls`` union — correct
  the day it is written and silently incomplete afterwards. This
  adapter discovers the tenant's
  live location list on every run instead of freezing it.
- :class:`~job_discovery.extraction.ats.bamboohr.BambooHrStrategy` —
  the BambooHR ``/careers/list`` adapter. Unlike its siblings this one
  is not motivated by an unreachable DOM: BambooHR's rendered board is
  perfectly matcher-friendly (two corpus entries collect from it on
  ``strategy="dom"``). It exists because the rendered board offers no
  way to *narrow* by region — no location filter, and ``/careers/<id>``
  anchors carrying no location — so the DOM path can only ever return
  the whole board. The JSON listing carries structured location, which
  is the only region discriminator BambooHR provides.
- :class:`~job_discovery.extraction.ats.workday.WorkdayStrategy` — the
  Workday jobs-API adapter. The DOM path reaches Workday boards, but
  only through a facet id frozen into the board URL, and a tenant can
  replace that id without notice (Amex GBT's was). This adapter reads
  the tenant's facet list on every run and selects the Costa Rica
  values by name, so no id is ever stored.

Registration happens in this file (rather than each strategy module
mutating :data:`~job_discovery.extraction.base.STRATEGIES` on import)
so the strategy modules stay importable in isolation and there is one
place to audit the registry.
"""

from __future__ import annotations

from job_discovery.extraction.ats.bamboohr import BambooHrStrategy
from job_discovery.extraction.ats.coveo import CoveoStrategy
from job_discovery.extraction.ats.greenhouse import GreenhouseStrategy
from job_discovery.extraction.ats.peopleforce import PeopleForceStrategy
from job_discovery.extraction.ats.phenom import PhenomStrategy
from job_discovery.extraction.ats.talentbrew import TalentbrewStrategy
from job_discovery.extraction.ats.workday import WorkdayStrategy
from job_discovery.extraction.base import STRATEGIES
from job_discovery.extraction.dom.strategy import DomStrategy

STRATEGIES[DomStrategy.name] = DomStrategy()
STRATEGIES[GreenhouseStrategy.name] = GreenhouseStrategy()
STRATEGIES[PhenomStrategy.name] = PhenomStrategy()
STRATEGIES[TalentbrewStrategy.name] = TalentbrewStrategy()
STRATEGIES[CoveoStrategy.name] = CoveoStrategy()
STRATEGIES[PeopleForceStrategy.name] = PeopleForceStrategy()
STRATEGIES[BambooHrStrategy.name] = BambooHrStrategy()
STRATEGIES[WorkdayStrategy.name] = WorkdayStrategy()
