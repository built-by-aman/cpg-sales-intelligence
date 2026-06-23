"""Streamlit dashboard — thin HTTP client over the FastAPI service.

Entry point: `streamlit run code/ui/app.py`. Module surface is here for
testability; the live UI lives in `app.py` and `views.py`.
"""

from . import api_client, views
from .config import API_BASE_URL, REQUEST_TIMEOUT_SECONDS

__all__ = [
    "api_client",
    "views",
    "API_BASE_URL",
    "REQUEST_TIMEOUT_SECONDS",
]
