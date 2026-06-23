"""Streamlit dashboard — thin client over the FastAPI service.

Run with:

    streamlit run code/ui/app.py

`code/` must be on `PYTHONPATH` (a `pip install -e .` from the repo root is
the conventional way; the path fixup below is a belt-and-braces fallback
for users who haven't run the editable install yet).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Belt-and-braces sys.path fixup so `streamlit run code/ui/app.py` works
# from the repo root without `pip install -e .`. With editable install the
# `ui` package is already importable; this no-ops then.
_HERE = Path(__file__).resolve().parent
_CODE = _HERE.parent
if str(_CODE) not in sys.path:
    sys.path.insert(0, str(_CODE))

import streamlit as st  # noqa: E402

from ui import api_client, views  # noqa: E402
from ui.config import API_BASE_URL  # noqa: E402

# Streamlit requires `set_page_config` first.
st.set_page_config(
    page_title="CPG Sales Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ---------------------------------------------------------- API health


def _check_api() -> bool:
    try:
        api_client.health()
        return True
    except api_client.APIError:
        return False


# ----------------------------------------------------- top-of-page


st.title("CPG Sales Intelligence")
st.caption(
    f"Read-only dashboard. Every figure on this page comes from the API "
    f"(`{API_BASE_URL}`) — no DuckDB access, no LLM calls run in this process."
)

if not _check_api():
    st.error(
        f"API unavailable at `{API_BASE_URL}`. Start it with "
        f"`uvicorn api.app:app --host 0.0.0.0 --port 8000` "
        f"(or set `API_BASE_URL` to point at a deployed instance)."
    )
    st.stop()


# ----------------------------------------------------- sidebar filters


st.sidebar.header("Filters")
metric_type = st.sidebar.radio(
    "Metric", ["sell_in", "sell_out"], horizontal=True, key="metric_type",
)
region = st.sidebar.selectbox(
    "Region",
    [None, "North", "South", "East", "West", "Central"],
    format_func=lambda x: x or "(all)",
    key="region",
)
state = st.sidebar.text_input("State (2-letter, optional)", "", key="state")
category = st.sidebar.selectbox(
    "Category",
    [None, "Beverages", "Snacks", "PersonalCare", "Dairy", "Confectionery"],
    format_func=lambda x: x or "(all)",
    key="category",
)
year = st.sidebar.selectbox(
    "Year",
    [None, 2024, 2025, 2026],
    format_func=lambda x: x or "(all)",
    key="year",
)

filters = {
    "metric_type": metric_type,
    "region":      region,
    "state":       state.upper() if state.strip() else None,
    "category":    category,
    "year":        year,
}


# ------------------------------------------------------------ tabs


tab_geo, tab_cat, tab_trend, tab_gap, tab_narrate, tab_ask = st.tabs([
    "Geo",
    "Category",
    "Trend + Forecast",
    "Sell-in vs Sell-out",
    "Narrate",
    "Ask",
])

with tab_geo:
    views.render_geo_view(filters)
with tab_cat:
    views.render_category_view(filters)
with tab_trend:
    views.render_trend_forecast_view(filters)
with tab_gap:
    views.render_gap_view(filters)
with tab_narrate:
    views.render_insights_panel(filters)
with tab_ask:
    views.render_ask_box()

st.sidebar.markdown("---")
st.sidebar.caption(
    "API: " + os.environ.get("API_BASE_URL", "http://localhost:8000")
)
