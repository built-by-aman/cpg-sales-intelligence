"""UI runtime config.

The UI is a thin HTTP client — it never reads the warehouse directly and
never calls the LLM. The only thing it needs is where to find the API.
`API_BASE_URL` is read from the environment so the same artefact runs
unchanged locally, in docker-compose, and against any deployed API.
"""

from __future__ import annotations

import os

API_BASE_URL: str = os.environ.get("API_BASE_URL", "http://localhost:8000")

# Request budget. Streamlit reruns the whole script on every widget change
# so a long-running API call would tank the UX; cap at 10 s.
REQUEST_TIMEOUT_SECONDS: int = int(os.environ.get("API_TIMEOUT", "10"))
