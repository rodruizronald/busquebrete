"""browser-use ``Agent`` wiring for the job-extraction run.

``build_agent`` pairs the OpenAI model, a browser-use ``Browser``
attached over CDP to the browser Playwright launched
(``settings.launch_runtime_browser``), the agent's tools, and the task
prompt.

browser-use 1.0 options used here, and why:

- ``judge=False``: the built-in LLM judge costs an extra call per run
  and grades the agent trace against the literal task text (with no
  ground-truth job count), so it fails correct runs. Success is measured
  from the captured job list and the run status instead.
- ``use_vision=False``: no screenshots reach the model. The task is
  read from the DOM, and screenshots cost tokens.
- ``mode="ultrafast"``: adds browser-use's ``bu`` helpers to the REPL:
  ``bu.state()`` lists the page's controls by id, and ``bu.click(id)`` /
  ``bu.type(id, text)`` act on them with real input events. In the
  default mode gpt-4.1-mini had to find filters with its own JS and
  clicked with ``el.click()``, which custom dropdowns ignore.
- ``workspace``: the agent's working directory. The caller passes a
  temp dir it deletes after the run, so nothing the agent writes
  outlives it.
"""

from __future__ import annotations

from pathlib import Path

from browser_use import Agent, Browser, ChatOpenAI, Tools

from job_discovery.domain.region import COSTA_RICA_LATAM
from job_discovery.extraction.dom.agent.prompt import GOAL_PROMPT, build_goal_prompt
from job_discovery.settings import DEFAULT_REASONING_EFFORT


def build_task(job_board_url: str, *, filter_already_applied: bool = False) -> str:
    """Return the agent's task text for ``job_board_url``."""
    goal_prompt: str = (
        build_goal_prompt(COSTA_RICA_LATAM, filter_already_applied=True)
        if filter_already_applied
        else GOAL_PROMPT
    )
    return f"Go to {job_board_url}\n\n{goal_prompt}"


def build_agent(
    *,
    job_board_url: str,
    tools: Tools,
    model: str,
    cdp_url: str,
    workspace: Path,
    filter_already_applied: bool = False,
) -> tuple[Agent, Browser]:
    """Build the browser-use agent and the ``Browser`` it drives.

    Args:
        job_board_url: Career page the agent is told to go to.
        tools: The agent's tools
            (:func:`~job_discovery.extraction.dom.agent.tools.build_tools`).
        model: OpenAI model name.
        cdp_url: CDP endpoint of the browser Playwright launched. The
            caller has already opened the job board in its only tab, so
            browser-use attaches the agent to that tab.
        workspace: The agent's working directory; the caller deletes it.
        filter_already_applied: Insert the "filter already applied"
            clause into the goal prompt
            (``RuntimeHooks.filter_already_applied``).

    Returns:
        The agent and its ``Browser``. browser-use starts the browser in
        ``Agent.run`` and stops its daemon when the run ends; it never
        closes a browser it attached to by ``cdp_url``.
    """
    browser = Browser(cdp_url=cdp_url)
    agent = Agent(
        task=build_task(job_board_url, filter_already_applied=filter_already_applied),
        llm=ChatOpenAI(model=model),
        browser=browser,
        tools=tools,
        workspace=workspace,
        judge=False,
        use_vision=False,
        mode="ultrafast",
        reasoning=DEFAULT_REASONING_EFFORT,
    )
    return agent, browser
