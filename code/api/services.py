"""Service layer — pure functions over gold via parameterised SQL.

Routes call these. Routes do no logic: filter parsing happens in
FastAPI's query-binding, services do the read, response shaping happens
in Pydantic on the way out.

Every WHERE clause uses the `(? IS NULL OR col = ?)` pattern so a
missing filter is a no-op without touching SQL string composition for
each combination. All values are bound via DuckDB parameters — never
interpolated.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .db import df_to_records, read_only_connection

# -------------------------------------------------------- /sales/by-geo


def get_sales_by_geo(
    db_path: Path,
    *,
    metric_type: str | None = None,
    region: str | None = None,
    state: str | None = None,
    year: int | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT metric_type, region, state, year, month,
               revenue_usd, units
        FROM gold.sales_by_geo
        WHERE (CAST(? AS VARCHAR) IS NULL OR metric_type = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR region      = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR state       = ?)
          AND (CAST(? AS INTEGER) IS NULL OR year        = ?)
        ORDER BY year, month, region, state
    """
    params = [metric_type, metric_type, region, region, state, state, year, year]
    with read_only_connection(db_path) as con:
        df = con.execute(sql, params).fetchdf()
    return df_to_records(df)


# ---------------------------------------------------- /sales/by-category


def get_sales_by_category(
    db_path: Path,
    *,
    metric_type: str | None = None,
    category: str | None = None,
    region: str | None = None,
    year: int | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT metric_type, category, sub_category, region, year, month,
               revenue_usd, units
        FROM gold.sales_by_category
        WHERE (CAST(? AS VARCHAR) IS NULL OR metric_type = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR category    = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR region      = ?)
          AND (CAST(? AS INTEGER) IS NULL OR year        = ?)
        ORDER BY year, month, category, sub_category, region
    """
    params = [
        metric_type, metric_type,
        category, category,
        region, region,
        year, year,
    ]
    with read_only_connection(db_path) as con:
        df = con.execute(sql, params).fetchdf()
    return df_to_records(df)


# ----------------------------------------------------------- /sales/yoy


def get_sales_yoy(
    db_path: Path,
    *,
    metric_type: str | None = None,
    state: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT metric_type, state, year,
               revenue_usd, prior_year_revenue_usd, yoy_pct
        FROM gold.sales_yoy
        WHERE (CAST(? AS VARCHAR) IS NULL OR metric_type = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR state       = ?)
        ORDER BY metric_type, state, year
    """
    params = [metric_type, metric_type, state, state]
    with read_only_connection(db_path) as con:
        df = con.execute(sql, params).fetchdf()
    return df_to_records(df)


# ----------------------------------------------------------- /sales/gap


def get_sales_gap(
    db_path: Path,
    *,
    region: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT region, year, month,
               sell_in_units, sell_out_units, gap_units, ratio
        FROM gold.sellin_vs_sellout
        WHERE (CAST(? AS VARCHAR) IS NULL OR region = ?)
        ORDER BY region, year, month
    """
    params = [region, region]
    with read_only_connection(db_path) as con:
        df = con.execute(sql, params).fetchdf()
    return df_to_records(df)


# ------------------------------------------------------------ /forecast


def get_forecast(
    db_path: Path,
    *,
    metric_type: str | None = None,
    category: str | None = None,
    region: str | None = None,
) -> list[dict[str, Any]]:
    """Champion-only forecast — the rows the UI and the LLM should serve.

    Both underlying models live in `gold.forecast`; this endpoint returns
    only `gold.forecast_champion` (real-category series, per-series
    champion model + its MAPE).
    """
    sql = """
        SELECT metric_type, category, region,
               forecast_month,
               predicted_revenue_usd,
               champion_model, champion_mape,
               lower, upper
        FROM gold.forecast_champion
        WHERE (CAST(? AS VARCHAR) IS NULL OR metric_type = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR category    = ?)
          AND (CAST(? AS VARCHAR) IS NULL OR region      = ?)
        ORDER BY metric_type, category, region, forecast_month
    """
    params = [
        metric_type, metric_type,
        category, category,
        region, region,
    ]
    with read_only_connection(db_path) as con:
        df = con.execute(sql, params).fetchdf()
    return df_to_records(df)
