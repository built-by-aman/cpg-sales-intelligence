"""Gold layer: business-ready marts the API and dashboard query directly.

All five marts are built by joining silver to dims — no further cleaning,
no new calculations the LLM or forecaster shouldn't see. Returns flow
through naturally (negative `revenue_usd` in sell-in), so monthly /
quarterly / yearly aggregates are NET.

`build_gold()` is idempotent — drops and recreates the gold schema each call.

Marts:

- `gold.fact_sales`        — denormalised sell-in at line grain, every dim
                              attribute flattened in for ad-hoc drill-down.
- `gold.sales_by_geo`      — `(metric_type, region, state, year, month)`
                              with both `sell_in` and `sell_out` measures
                              UNION-ed under one `metric_type` axis.
- `gold.sales_by_category` — same shape with `(category, sub_category)`.
- `gold.sales_yoy`         — `(metric_type, state, year)` with prior-year
                              revenue + YoY pct (NULL for earliest year).
- `gold.sellin_vs_sellout` — `(region, year, month)` with sell-in vs
                              sell-out units, gap, and ratio — the channel
                              inventory-timing signal.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import duckdb

from .config import DEFAULT_DB_PATH

log = logging.getLogger(__name__)

GOLD_TABLES: list[str] = [
    "gold.fact_sales",
    "gold.sales_by_geo",
    "gold.sales_by_category",
    "gold.sales_yoy",
    "gold.sellin_vs_sellout",
]


def build_gold(db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, int]:
    """Build all gold marts. Returns table → row count."""
    db_path = Path(db_path)
    run_id = str(uuid.uuid4())
    log.info("gold build run_id=%s db=%s", run_id, db_path)

    con = duckdb.connect(str(db_path))
    try:
        con.execute("DROP SCHEMA IF EXISTS gold CASCADE")
        con.execute("CREATE SCHEMA gold")

        _build_fact_sales(con)
        _build_sales_by_geo(con)
        _build_sales_by_category(con)
        _build_sales_yoy(con)
        _build_sellin_vs_sellout(con)

        counts = _table_counts(con)
        log.info("gold build complete: %s", counts)
        return counts
    finally:
        con.close()


# ---------------------------------------------------------------- fact_sales


def _build_fact_sales(con: duckdb.DuckDBPyConnection) -> None:
    """Denormalised sell-in at line grain — every dim attribute flattened."""
    con.execute("""
        CREATE TABLE gold.fact_sales AS
        SELECT
            f.invoice_date            AS date,
            d.year, d.quarter, d.month,
            f.sku,
            p.category, p.sub_category, p.brand,
            f.store_id, s.store_name, s.state, s.region,
            f.customer_id, c.customer_type, f.channel,
            f.quantity,
            f.unit_price_usd,
            f.revenue_usd,
            f.is_return,
            f.price_imputed,
            f.sku_unknown,
            f.quality_flags
        FROM silver.fact_sell_in f
        JOIN silver.dim_product  p ON f.sku         = p.sku
        JOIN silver.dim_store    s ON f.store_id    = s.store_id
        JOIN silver.dim_customer c ON f.customer_id = c.customer_id
        JOIN silver.dim_date     d ON f.invoice_date = d.date
    """)


# ------------------------------------------------------------- sales_by_geo


def _build_sales_by_geo(con: duckdb.DuckDBPyConnection) -> None:
    """`(metric_type, region, state, year, month)` rollup of both facts."""
    con.execute("""
        CREATE TABLE gold.sales_by_geo AS
        WITH si AS (
            SELECT
                'sell_in'                          AS metric_type,
                s.region, s.state, d.year, d.month,
                SUM(f.revenue_usd)::DECIMAL(18, 4) AS revenue_usd,
                SUM(f.quantity)::DECIMAL(18, 2)    AS units
            FROM silver.fact_sell_in f
            JOIN silver.dim_store s ON f.store_id     = s.store_id
            JOIN silver.dim_date  d ON f.invoice_date = d.date
            GROUP BY 1, 2, 3, 4, 5
        ),
        so AS (
            SELECT
                'sell_out'                                 AS metric_type,
                s.region, s.state, d.year, d.month,
                SUM(f.sellout_revenue_usd)::DECIMAL(18, 4) AS revenue_usd,
                SUM(f.units_sold)::DECIMAL(18, 2)          AS units
            FROM silver.fact_sell_out f
            JOIN silver.dim_store s ON f.store_id  = s.store_id
            JOIN silver.dim_date  d ON f.week_start = d.date
            GROUP BY 1, 2, 3, 4, 5
        )
        SELECT * FROM si
        UNION ALL
        SELECT * FROM so
    """)


# -------------------------------------------------------- sales_by_category


def _build_sales_by_category(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE gold.sales_by_category AS
        WITH si AS (
            SELECT
                'sell_in'                          AS metric_type,
                p.category, p.sub_category,
                s.region, d.year, d.month,
                SUM(f.revenue_usd)::DECIMAL(18, 4) AS revenue_usd,
                SUM(f.quantity)::DECIMAL(18, 2)    AS units
            FROM silver.fact_sell_in f
            JOIN silver.dim_product p ON f.sku         = p.sku
            JOIN silver.dim_store   s ON f.store_id    = s.store_id
            JOIN silver.dim_date    d ON f.invoice_date = d.date
            GROUP BY 1, 2, 3, 4, 5, 6
        ),
        so AS (
            SELECT
                'sell_out'                                 AS metric_type,
                p.category, p.sub_category,
                s.region, d.year, d.month,
                SUM(f.sellout_revenue_usd)::DECIMAL(18, 4) AS revenue_usd,
                SUM(f.units_sold)::DECIMAL(18, 2)          AS units
            FROM silver.fact_sell_out f
            JOIN silver.dim_product p ON f.sku        = p.sku
            JOIN silver.dim_store   s ON f.store_id   = s.store_id
            JOIN silver.dim_date    d ON f.week_start = d.date
            GROUP BY 1, 2, 3, 4, 5, 6
        )
        SELECT * FROM si
        UNION ALL
        SELECT * FROM so
    """)


# --------------------------------------------------------------- sales_yoy


def _build_sales_yoy(con: duckdb.DuckDBPyConnection) -> None:
    """Annual revenue by `(metric_type, state)` + prior year + yoy_pct (ratio)."""
    con.execute("""
        CREATE TABLE gold.sales_yoy AS
        WITH annual AS (
            SELECT metric_type, state, year,
                   SUM(revenue_usd) AS revenue_usd
            FROM gold.sales_by_geo
            GROUP BY 1, 2, 3
        ),
        lagged AS (
            SELECT *,
                LAG(revenue_usd) OVER (
                    PARTITION BY metric_type, state
                    ORDER BY year
                ) AS prior_year_revenue_usd
            FROM annual
        )
        SELECT
            metric_type, state, year,
            revenue_usd::DECIMAL(18, 4)            AS revenue_usd,
            prior_year_revenue_usd::DECIMAL(18, 4) AS prior_year_revenue_usd,
            CASE
                WHEN prior_year_revenue_usd IS NULL
                  OR prior_year_revenue_usd = 0
                THEN NULL
                ELSE ((revenue_usd - prior_year_revenue_usd)
                      / prior_year_revenue_usd)::DECIMAL(10, 4)
            END AS yoy_pct
        FROM lagged
    """)


# ----------------------------------------------------- sellin_vs_sellout


def _build_sellin_vs_sellout(con: duckdb.DuckDBPyConnection) -> None:
    """Region × year × month: sell_in vs sell_out units, gap, ratio.

    Units come from `gold.sales_by_geo` so the numbers reconcile exactly
    with the upstream rollup.
    """
    con.execute("""
        CREATE TABLE gold.sellin_vs_sellout AS
        WITH si AS (
            SELECT region, year, month, SUM(units) AS sell_in_units
            FROM gold.sales_by_geo
            WHERE metric_type = 'sell_in'
            GROUP BY 1, 2, 3
        ),
        so AS (
            SELECT region, year, month, SUM(units) AS sell_out_units
            FROM gold.sales_by_geo
            WHERE metric_type = 'sell_out'
            GROUP BY 1, 2, 3
        )
        SELECT
            COALESCE(si.region, so.region) AS region,
            COALESCE(si.year,   so.year)   AS year,
            COALESCE(si.month,  so.month)  AS month,
            COALESCE(si.sell_in_units,  0)::DECIMAL(18, 2) AS sell_in_units,
            COALESCE(so.sell_out_units, 0)::DECIMAL(18, 2) AS sell_out_units,
            (COALESCE(si.sell_in_units,  0)
           - COALESCE(so.sell_out_units, 0))::DECIMAL(18, 2) AS gap_units,
            CASE
                WHEN COALESCE(si.sell_in_units, 0) = 0 THEN NULL
                ELSE (COALESCE(so.sell_out_units, 0)
                      / si.sell_in_units)::DECIMAL(10, 4)
            END AS ratio
        FROM si FULL OUTER JOIN so USING (region, year, month)
    """)


# ------------------------------------------------------------ ledger probe


def _table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    tables = con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'gold' ORDER BY table_name
    """).fetchall()
    return {
        f"gold.{t}": con.execute(f"SELECT COUNT(*) FROM gold.{t}").fetchone()[0]
        for (t,) in tables
    }
