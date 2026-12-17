"""Navigation layer: the browser-use agent that reaches page state.

This layer owns the non-deterministic half of the pipeline: the
LLM-driven agent that applies filters and reveals listings before the
deterministic matcher runs.

- ``prompt.py``: the goal prompt.
- ``tools.py``: the two tools the agent calls, and the capture that
  records their result.
- ``tab.py``: finds the agent's tab as a Playwright page.
- ``runner.py``: builds the browser-use ``Agent``.

browser-use reads two environment variables on import, so they are set
here, before any module of this package imports it. Setting them with
``setdefault`` lets an explicit value in the environment win.

- ``ANONYMIZED_TELEMETRY=false``: no usage events to browser-use's
  PostHog project.
- ``BROWSER_USE_NO_UPDATE_CHECK=1``: no PyPI version check per process.
"""

import os

os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")
os.environ.setdefault("BROWSER_USE_NO_UPDATE_CHECK", "1")
