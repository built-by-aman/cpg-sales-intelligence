"""Streamlit view renderers — one function per tab.

Every view:
1. Takes the shared `filters` dict from the sidebar.
2. Calls one API endpoint via `api_client`.
3. Catches `APIError` and renders a friendly message (no stack trace).
4. Renders rows as charts/tables with Plotly + Streamlit primitives.

No data transformation beyond shaping for the chart. No business logic.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from . import api_client


def _filters_for(view_filters: list[str], filters: dict[str, Any]) -> dict[str, Any]:
    """Pick only the filter keys a given endpoint accepts."""
    return {k: filters.get(k) for k in view_filters if filters.get(k) is not None}


def _rows_or_empty(resp: dict) -> pd.DataFrame:
    rows = resp.get("rows", [])
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def _api_error(label: str, exc: api_client.APIError) -> None:
    st.error(f"{label}: API unavailable. {exc}")


# ---------------------------------------------------------------- Geo view


def render_geo_view(filters: dict[str, Any]) -> None:
    st.subheader("Sales by geography")
    f = _filters_for(["metric_type", "region", "state", "year"], filters)
    try:
        resp = api_client.sales_by_geo(**f)
    except api_client.APIError as exc:
        _api_error("Geo view", exc)
        return

    df = _rows_or_empty(resp)
    if df.empty:
        st.info("No rows for the current filters.")
        return

    by_state = (
        df.groupby("state", as_index=False)["revenue_usd"]
          .sum().sort_values("revenue_usd", ascending=False)
    )

    col_map, col_bar = st.columns([3, 2])
    with col_map:
        st.markdown("**Revenue by state (USD)**")
        fig = px.choropleth(
            by_state, locations="state", locationmode="USA-states",
            color="revenue_usd", scope="usa",
            color_continuous_scale="Blues",
        )
        fig.update_layout(margin=dict(l=0, r=0, t=0, b=0))
        st.plotly_chart(fig, use_container_width=True)
    with col_bar:
        st.markdown("**Top states**")
        fig = px.bar(by_state.head(15), x="state", y="revenue_usd",
                     labels={"revenue_usd": "Revenue (USD)"})
        st.plotly_chart(fig, use_container_width=True)


# ----------------------------------------------------------- Category view


def render_category_view(filters: dict[str, Any]) -> None:
    st.subheader("Sales by category")
    f = _filters_for(["metric_type", "category", "region", "year"], filters)
    try:
        resp = api_client.sales_by_category(**f)
    except api_client.APIError as exc:
        _api_error("Category view", exc)
        return

    df = _rows_or_empty(resp)
    if df.empty:
        st.info("No rows for the current filters.")
        return

    col_cat, col_sub = st.columns(2)
    with col_cat:
        by_cat = df.groupby("category", as_index=False)["revenue_usd"].sum() \
                   .sort_values("revenue_usd", ascending=False)
        st.markdown("**By category**")
        fig = px.bar(by_cat, x="category", y="revenue_usd",
                     labels={"revenue_usd": "Revenue (USD)"})
        st.plotly_chart(fig, use_container_width=True)
    with col_sub:
        by_sub = df.groupby(["category", "sub_category"], as_index=False)["revenue_usd"].sum() \
                   .sort_values("revenue_usd", ascending=False)
        st.markdown("**By sub-category**")
        fig = px.bar(by_sub.head(20), x="sub_category", y="revenue_usd",
                     color="category",
                     labels={"revenue_usd": "Revenue (USD)"})
        st.plotly_chart(fig, use_container_width=True)


# ----------------------------------------------------- Trend + Forecast view


def render_trend_forecast_view(filters: dict[str, Any]) -> None:
    st.subheader("Monthly trend + champion forecast")

    if not filters.get("category"):
        st.info("Pick a **category** in the sidebar to see the trend + forecast.")
        return

    hist_f = _filters_for(["metric_type", "category", "region"], filters)
    try:
        hist_resp = api_client.sales_by_category(**hist_f)
        fc_resp = api_client.forecast(**hist_f)
    except api_client.APIError as exc:
        _api_error("Trend view", exc)
        return

    hist = _rows_or_empty(hist_resp)
    fc = _rows_or_empty(fc_resp)

    if hist.empty:
        st.info("No historical rows for the current filters.")
        return

    # Monthly totals from history.
    hist["month_date"] = pd.to_datetime(
        hist.assign(day=1)[["year", "month", "day"]]
    )
    hist_monthly = (
        hist.groupby("month_date", as_index=False)["revenue_usd"].sum()
            .sort_values("month_date")
    )
    hist_monthly["series"] = "actual"

    if not fc.empty:
        fc_monthly = (
            fc.groupby("forecast_month", as_index=False)["predicted_revenue_usd"]
              .sum()
              .rename(columns={"forecast_month": "month_date",
                               "predicted_revenue_usd": "revenue_usd"})
        )
        fc_monthly["month_date"] = pd.to_datetime(fc_monthly["month_date"])
        fc_monthly["series"] = "forecast"
        combined = pd.concat([hist_monthly, fc_monthly], ignore_index=True)
    else:
        combined = hist_monthly

    fig = px.line(
        combined, x="month_date", y="revenue_usd",
        color="series", line_dash="series",
        labels={"month_date": "Month", "revenue_usd": "Revenue (USD)"},
        markers=True,
    )
    st.plotly_chart(fig, use_container_width=True)

    # Same-months YoY compare — protects against partial calendar years.
    _render_same_months_yoy(hist_monthly)


def _render_same_months_yoy(hist_monthly: pd.DataFrame) -> None:
    if hist_monthly.empty:
        return
    hist = hist_monthly.copy()
    hist["year"] = hist["month_date"].dt.year
    hist["month"] = hist["month_date"].dt.month
    years = sorted(hist["year"].unique().tolist())
    if len(years) < 2:
        return
    current_year, prior_year = years[-1], years[-2]
    months_this_year = sorted(
        hist.loc[hist["year"] == current_year, "month"].unique().tolist()
    )
    if not months_this_year:
        return
    compare = (
        hist[(hist["year"].isin([current_year, prior_year]))
             & (hist["month"].isin(months_this_year))]
        .pivot_table(index="month", columns="year",
                     values="revenue_usd", aggfunc="sum")
        .reset_index()
    )
    st.markdown(
        f"**Same-month YoY: {current_year} vs {prior_year}** "
        f"(months {min(months_this_year)}–{max(months_this_year)})"
    )
    fig = px.bar(
        compare.melt(id_vars="month", var_name="year", value_name="revenue_usd"),
        x="month", y="revenue_usd", color="year", barmode="group",
        labels={"revenue_usd": "Revenue (USD)", "month": "Month"},
    )
    st.plotly_chart(fig, use_container_width=True)


# --------------------------------------------------------------- Gap view


def render_gap_view(filters: dict[str, Any]) -> None:
    st.subheader("Sell-in vs sell-out (inventory-timing signal)")
    f = _filters_for(["region"], filters)
    try:
        resp = api_client.sales_gap(**f)
    except api_client.APIError as exc:
        _api_error("Gap view", exc)
        return

    df = _rows_or_empty(resp)
    if df.empty:
        st.info("No rows for the current filters.")
        return

    df["month_date"] = pd.to_datetime(df.assign(day=1)[["year", "month", "day"]])

    # Aggregate over regions if multiple are present (e.g. region filter empty).
    monthly = (
        df.groupby("month_date", as_index=False)
          [["sell_in_units", "sell_out_units", "gap_units"]]
          .sum()
          .sort_values("month_date")
    )
    long = monthly.melt(
        id_vars="month_date",
        value_vars=["sell_in_units", "sell_out_units"],
        var_name="metric", value_name="units",
    )

    fig = px.line(long, x="month_date", y="units", color="metric",
                  markers=True,
                  labels={"month_date": "Month", "units": "Units"})
    st.plotly_chart(fig, use_container_width=True)

    fig2 = px.bar(monthly, x="month_date", y="gap_units",
                  labels={"month_date": "Month",
                          "gap_units": "Gap (sell_in − sell_out)"})
    st.plotly_chart(fig2, use_container_width=True)


# ----------------------------------------------------------- Insights panels


def render_insights_panel(filters: dict[str, Any]) -> None:
    st.subheader("Narrate trends")
    st.caption("Numbers are computed by the API in SQL; the LLM only narrates.")

    if "narrate_result" not in st.session_state:
        st.session_state["narrate_result"] = None

    if st.button("Generate narration"):
        narrate_filters = {k: v for k, v in filters.items()
                           if v is not None and k in {"metric_type", "region", "category"}}
        try:
            st.session_state["narrate_result"] = api_client.narrate(narrate_filters)
        except api_client.APIError as exc:
            _api_error("Narrate", exc)
            return

    result = st.session_state.get("narrate_result")
    if result:
        st.markdown(result["prose"])
        with st.expander("Numbers used (deterministic SQL context)"):
            st.json(result["numbers_used"])


def render_ask_box() -> None:
    st.subheader("Ask a question")
    st.caption(
        "Text-to-SQL over the gold schema. The query is validated read-only "
        "before running; rejected queries surface the reason."
    )

    question = st.text_input("Your question", key="ask_input",
                             placeholder="e.g. Which region had the highest sell-in revenue in 2025?")
    if st.button("Ask") and question.strip():
        try:
            resp = api_client.ask(question.strip())
        except api_client.APIError as exc:
            _api_error("Ask", exc)
            return
        st.markdown(resp.get("answer", ""))
        if resp.get("guard_reason"):
            st.warning(f"Query rejected: {resp['guard_reason']}")
        else:
            rows = resp.get("rows", [])
            if rows:
                st.dataframe(pd.DataFrame(rows), use_container_width=True)
            else:
                st.info("Query returned no rows.")
        with st.expander("Generated SQL (transparency)"):
            st.code(resp.get("generated_sql", ""), language="sql")
