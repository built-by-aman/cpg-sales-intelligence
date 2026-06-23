"""Streamlit dashboard — single-screen thin client over the FastAPI service.

One scrollable page. Filters live in a compact row at the top with
sensible defaults so every section renders on first paint. No tabs.

Run with:

    streamlit run code/ui/app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_CODE = _HERE.parent
if str(_CODE) not in sys.path:
    sys.path.insert(0, str(_CODE))

import streamlit as st  # noqa: E402

from ui import api_client, views  # noqa: E402
from ui.config import API_BASE_URL  # noqa: E402

st.set_page_config(
    page_title="CPG Sales Intelligence",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Pin the filter bar to the top of the viewport on scroll.
# Strategy: drop an invisible marker `<span class="sticky-marker">` inside the
# bordered container, then use CSS `:has()` to find that container by its
# child marker. This works in every modern Streamlit / browser without
# depending on Streamlit's internal CSS class naming (which keeps changing).
st.markdown(
    """
    <style>
      /* The bordered container that holds our marker becomes sticky. */
      div[data-testid="stVerticalBlockBorderWrapper"]:has(.sticky-marker),
      div[data-testid="stVerticalBlock"]:has(> div > .sticky-marker) {
        position: sticky !important;
        top: 3.25rem;                         /* clear Streamlit's top chrome */
        z-index: 9999;
        background-color: #ffffff !important; /* solid: no see-through text */
        border: 1px solid #e5e7eb !important;
        border-radius: 0.5rem !important;
        padding: 0.6rem 0.9rem !important;
        margin-bottom: 0.75rem !important;
        box-shadow: 0 4px 12px rgba(0,0,0,0.08);
      }
      /* Force readable text inside the sticky bar regardless of theme. */
      div[data-testid="stVerticalBlockBorderWrapper"]:has(.sticky-marker) *,
      div[data-testid="stVerticalBlock"]:has(> div > .sticky-marker) * {
        color: #1f2937 !important;
      }
      /* Radio + selectbox option text on white bg. */
      div[data-testid="stVerticalBlockBorderWrapper"]:has(.sticky-marker)
        [data-baseweb="select"] div { color: #1f2937 !important; }

      /* Hide the marker itself. */
      .sticky-marker { display: none !important; }

      /* Tighten page top so the sticky bar tucks under the title cleanly. */
      section[data-testid="stMain"] .block-container { padding-top: 1.5rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _label(x) -> str:
    return "(all)" if x is None else str(x)


def _check_api() -> bool:
    try:
        api_client.health()
        return True
    except api_client.APIError:
        return False


# ------------------------------------------------------------ header

st.title("CPG Sales Intelligence")
st.caption(
    f"Read-only dashboard · all numbers via the API (`{API_BASE_URL}`). "
    "Adjust the filters below; every section re-queries automatically."
)

if not _check_api():
    st.error(
        f"API unavailable at `{API_BASE_URL}`. Start it with "
        f"`uvicorn api.app:app --host 0.0.0.0 --port 8000` or "
        f"`python run.py`."
    )
    st.stop()


# ------------------------------------------------------ filter bar (top)

with st.container(border=True):
    # Invisible marker — the CSS above finds this container via :has().
    st.markdown('<span class="sticky-marker"></span>', unsafe_allow_html=True)
    c1, c2, c3, c4, c5 = st.columns([1.0, 1.2, 0.8, 1.4, 0.8])
    with c1:
        metric_type = st.radio(
            "Metric", ["sell_in", "sell_out"],
            horizontal=True, key="metric_type",
        )
    with c2:
        region = st.selectbox(
            "Region",
            [None, "North", "South", "East", "West", "Central"],
            format_func=_label, key="region",
        )
    with c3:
        state = st.text_input("State", "", key="state",
                              help="2-letter code, optional")
    with c4:
        category = st.selectbox(
            "Category",
            ["Beverages", "Snacks", "PersonalCare", "Dairy", "Confectionery"],
            index=0, key="category",
        )
    with c5:
        # 2025 is the only complete calendar year in the demo data; default to it.
        year = st.selectbox(
            "Year",
            [None, 2024, 2025, 2026],
            index=2, format_func=_label, key="year",
        )

filters = {
    "metric_type": metric_type,
    "region":      region,
    "state":       state.upper() if state.strip() else None,
    "category":    category,
    "year":        year,
}


# ----------------------------------------------------- single-screen layout

st.divider()
st.subheader("Geography")
views.render_geo_view(filters)

st.divider()
st.subheader("Category mix")
views.render_category_view(filters)

st.divider()
st.subheader("Monthly trend + champion forecast")
views.render_trend_forecast_view(filters)

st.divider()
st.subheader("Sell-in vs sell-out (inventory-timing signal)")
views.render_gap_view(filters)

st.divider()
left, right = st.columns(2)
with left:
    st.subheader("Narrate trends")
    views.render_insights_panel(filters)
with right:
    st.subheader("Ask a question")
    views.render_ask_box()

st.divider()
st.caption(f"API: {API_BASE_URL}  ·  use the sidebar (top-left arrow) "
           f"if you'd rather have a vertical filter bar.")
