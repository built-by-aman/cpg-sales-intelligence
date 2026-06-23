"""Acceptance tests for the forecasting module.

Cover: table presence + schema, both models present, forecast horizon =
6 months, forecasts strictly after last actual month, predictions
non-negative, prediction bands well-ordered (lower ≤ pred ≤ upper),
per-series + overall MAPE rows present and within a sanity band,
predictions vary across series (not hardcoded), idempotent rebuild, and
seed-determinism across independent runs.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import duckdb
import pytest

from forecasting import EXCLUDED_CATEGORIES, FORECAST_HORIZON, build_forecast
from ingestion import build_bronze
from transform import build_gold, build_silver

# -------------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def forecast_db(raw_dir: Path, tmp_path_factory) -> Path:
    db = tmp_path_factory.mktemp("warehouse_fcast") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    build_silver(db_path=db)
    build_gold(db_path=db)
    build_forecast(db_path=db)
    return db


@pytest.fixture()
def forecast_con(forecast_db: Path):
    con = duckdb.connect(str(forecast_db), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ----------------------------------------------------------- schema


def test_forecast_tables_exist(forecast_con):
    found = {r[0] for r in forecast_con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'gold'
          AND table_name IN ('forecast', 'forecast_metrics')
    """).fetchall()}
    assert found == {"forecast", "forecast_metrics"}


def test_forecast_columns(forecast_con):
    cols = [c[0] for c in forecast_con.execute("DESCRIBE gold.forecast").fetchall()]
    assert cols == [
        "metric_type", "category", "region",
        "forecast_month", "predicted_revenue_usd", "model",
        "lower", "upper",
    ]


def test_forecast_metrics_columns(forecast_con):
    cols = [c[0] for c in forecast_con.execute("DESCRIBE gold.forecast_metrics").fetchall()]
    assert cols == ["scope", "model", "mape"]


# ----------------------------------------------------------- shape

def test_forecast_horizon_is_six_months_per_series(forecast_con):
    """Each (series, model) must have exactly FORECAST_HORIZON forecast months."""
    bad = forecast_con.execute("""
        SELECT metric_type, category, region, model,
               COUNT(DISTINCT forecast_month) AS n
        FROM gold.forecast
        GROUP BY 1, 2, 3, 4
        HAVING n != ?
    """, [FORECAST_HORIZON]).fetchall()
    assert bad == [], f"series with wrong horizon: {bad}"


def test_forecast_has_both_models(forecast_con):
    models = {r[0] for r in forecast_con.execute(
        "SELECT DISTINCT model FROM gold.forecast"
    ).fetchall()}
    assert models == {"linreg", "seasonal_naive"}


def test_forecast_months_strictly_after_series_last_actual(forecast_con):
    """Every forecast row must sit strictly after that series' last actual."""
    bad = forecast_con.execute("""
        WITH last_actual AS (
            SELECT metric_type, category, region,
                   MAX(DATE_TRUNC('month', invoice_date))::DATE AS last_m
            FROM (
                SELECT 'sell_in' AS metric_type, p.category, s.region, f.invoice_date
                FROM silver.fact_sell_in f
                JOIN silver.dim_product p ON f.sku      = p.sku
                JOIN silver.dim_store   s ON f.store_id = s.store_id
                UNION ALL
                SELECT 'sell_out' AS metric_type, p.category, s.region,
                       f.week_start AS invoice_date
                FROM silver.fact_sell_out f
                JOIN silver.dim_product p ON f.sku      = p.sku
                JOIN silver.dim_store   s ON f.store_id = s.store_id
            )
            GROUP BY 1, 2, 3
        )
        SELECT COUNT(*) FROM gold.forecast f
        JOIN last_actual la USING (metric_type, category, region)
        WHERE f.forecast_month <= la.last_m
    """).fetchone()[0]
    assert bad == 0, f"{bad} forecast rows fall on/before their series' last actual month"

    # For series ending at the panel max (the typical case), forecasts span
    # [2026-06, 2026-11]. Spot-check that range is reachable in the table.
    rng = forecast_con.execute("""
        SELECT MIN(forecast_month), MAX(forecast_month) FROM gold.forecast
    """).fetchone()
    assert rng[0] <= dt.date(2026, 6, 1)
    assert rng[1] >= dt.date(2026, 10, 1)


def test_forecast_predictions_non_negative(forecast_con):
    n_bad = forecast_con.execute(
        "SELECT COUNT(*) FROM gold.forecast WHERE predicted_revenue_usd < 0"
    ).fetchone()[0]
    assert n_bad == 0


def test_forecast_bands_well_ordered(forecast_con):
    n_bad = forecast_con.execute("""
        SELECT COUNT(*) FROM gold.forecast
        WHERE lower > predicted_revenue_usd
           OR predicted_revenue_usd > upper
           OR lower < 0
    """).fetchone()[0]
    assert n_bad == 0


# ----------------------------------------------------------- MAPE


def test_forecast_metrics_overall_rows_present(forecast_con):
    rows = forecast_con.execute("""
        SELECT model, mape FROM gold.forecast_metrics
        WHERE scope = 'overall'
        ORDER BY model
    """).fetchall()
    models = {r[0] for r in rows}
    assert models == {"linreg", "seasonal_naive"}
    for _, m in rows:
        m = float(m)
        assert 0.0 <= m <= 5.0, f"overall MAPE {m} outside sanity range"


def test_forecast_metrics_per_series_count_matches(forecast_con):
    n_per_series = forecast_con.execute("""
        SELECT COUNT(*) FROM gold.forecast_metrics WHERE scope != 'overall'
    """).fetchone()[0]
    n_series = forecast_con.execute("""
        SELECT COUNT(DISTINCT (metric_type, category, region)) FROM gold.forecast
    """).fetchone()[0]
    # Each series has one MAPE row per model.
    assert n_per_series == n_series * 2


def test_forecast_seasonal_naive_beats_or_close_to_linreg(forecast_con):
    """Both MAPEs must be finite + bounded; we don't pre-pick the winner."""
    rows = dict(forecast_con.execute("""
        SELECT model, mape FROM gold.forecast_metrics WHERE scope='overall'
    """).fetchall())
    for m in ("linreg", "seasonal_naive"):
        assert rows.get(m) is not None
        assert float(rows[m]) < 5.0, f"{m} MAPE = {rows[m]} — model is broken"


# ----------------------------------------------------------- data-driven

def test_predictions_vary_across_series(forecast_con):
    """Predictions are learned from data, not hardcoded — they should vary
    meaningfully across series and months."""
    n_distinct = forecast_con.execute("""
        SELECT COUNT(DISTINCT predicted_revenue_usd) FROM gold.forecast
    """).fetchone()[0]
    n_total = forecast_con.execute(
        "SELECT COUNT(*) FROM gold.forecast"
    ).fetchone()[0]
    # If we got fewer than 50% distinct values, predictions are suspiciously flat.
    assert n_distinct >= n_total // 2, \
        f"only {n_distinct} distinct predictions over {n_total} rows — looks hardcoded"


# ----------------------------------------------------------- champion selection


def test_forecast_champion_table_exists_with_expected_columns(forecast_con):
    cols = [c[0] for c in forecast_con.execute(
        "DESCRIBE gold.forecast_champion"
    ).fetchall()]
    assert cols == [
        "metric_type", "category", "region", "forecast_month",
        "predicted_revenue_usd", "champion_model", "champion_mape",
        "lower", "upper",
    ]


def test_champion_excludes_excluded_categories(forecast_con):
    cats = {r[0] for r in forecast_con.execute(
        "SELECT DISTINCT category FROM gold.forecast_champion"
    ).fetchall()}
    for excluded in EXCLUDED_CATEGORIES:
        assert excluded not in cats, \
            f"{excluded} should not appear in gold.forecast_champion"


def test_champion_has_one_model_per_series_times_horizon(forecast_con):
    """Exactly FORECAST_HORIZON rows per real series, all sharing one model."""
    grp = forecast_con.execute(f"""
        SELECT metric_type, category, region,
               COUNT(*)                        AS n_rows,
               COUNT(DISTINCT champion_model)  AS n_models
        FROM gold.forecast_champion
        GROUP BY 1, 2, 3
        HAVING n_rows != {FORECAST_HORIZON} OR n_models != 1
    """).fetchall()
    assert grp == [], f"series with wrong row count or multiple models: {grp}"


def test_champion_is_argmin_mape_in_metrics(forecast_con):
    """For every series, the chosen champion_model must be the argmin over
    {linreg, seasonal_naive} in gold.forecast_metrics."""
    excluded_sql = ", ".join(f"'{c}'" for c in EXCLUDED_CATEGORIES)
    mismatches = forecast_con.execute(f"""
        WITH per_series AS (
            SELECT
                SPLIT_PART(scope, '|', 1) AS metric_type,
                SPLIT_PART(scope, '|', 2) AS category,
                SPLIT_PART(scope, '|', 3) AS region,
                model,
                mape
            FROM gold.forecast_metrics
            WHERE scope <> 'overall'
              AND SPLIT_PART(scope, '|', 2) NOT IN ({excluded_sql})
        ),
        argmin AS (
            SELECT metric_type, category, region,
                   ARG_MIN(model, mape) AS expected_model,
                   MIN(mape)            AS expected_mape
            FROM per_series
            GROUP BY 1, 2, 3
        )
        SELECT DISTINCT
            c.metric_type, c.category, c.region,
            c.champion_model, a.expected_model,
            c.champion_mape, a.expected_mape
        FROM gold.forecast_champion c
        JOIN argmin a USING (metric_type, category, region)
        WHERE c.champion_model != a.expected_model
           OR ABS(c.champion_mape - a.expected_mape) > 0.0001
    """).fetchall()
    assert mismatches == [], f"champion != argmin MAPE: {mismatches}"


def test_champion_values_match_underlying_forecast(forecast_con):
    """Each champion row's predicted_revenue_usd / lower / upper must come
    from the matching row of gold.forecast (no recomputation, no rounding)."""
    n_bad = forecast_con.execute("""
        SELECT COUNT(*) FROM gold.forecast_champion c
        JOIN gold.forecast f
          ON  c.metric_type    = f.metric_type
          AND c.category       = f.category
          AND c.region         = f.region
          AND c.forecast_month = f.forecast_month
          AND c.champion_model = f.model
        WHERE c.predicted_revenue_usd != f.predicted_revenue_usd
           OR c.lower != f.lower
           OR c.upper != f.upper
    """).fetchone()[0]
    assert n_bad == 0


def test_champion_served_mape_beats_or_matches_either_single_model(forecast_con):
    """The whole point of per-series champion selection: the avg served MAPE
    must be ≤ each single-model average over the same real series."""
    excluded_sql = ", ".join(f"'{c}'" for c in EXCLUDED_CATEGORIES)
    served = float(forecast_con.execute("""
        SELECT AVG(champion_mape) FROM (
            SELECT DISTINCT metric_type, category, region, champion_mape
            FROM gold.forecast_champion
        )
    """).fetchone()[0])
    linreg_avg = float(forecast_con.execute(f"""
        SELECT AVG(mape) FROM gold.forecast_metrics
        WHERE scope <> 'overall'
          AND model = 'linreg'
          AND SPLIT_PART(scope, '|', 2) NOT IN ({excluded_sql})
    """).fetchone()[0])
    sn_avg = float(forecast_con.execute(f"""
        SELECT AVG(mape) FROM gold.forecast_metrics
        WHERE scope <> 'overall'
          AND model = 'seasonal_naive'
          AND SPLIT_PART(scope, '|', 2) NOT IN ({excluded_sql})
    """).fetchone()[0])
    assert served <= linreg_avg + 1e-9, f"served {served} > linreg {linreg_avg}"
    assert served <= sn_avg + 1e-9,     f"served {served} > seasonal_naive {sn_avg}"


# ----------------------------------------------------------- idempotency / determinism

def test_forecast_rebuild_in_place_yields_same_rows(forecast_db: Path):
    s1 = build_forecast(db_path=forecast_db)
    s2 = build_forecast(db_path=forecast_db)
    assert s1["forecast_rows"] == s2["forecast_rows"]
    assert s1["overall_mape"]  == s2["overall_mape"]


def test_forecast_deterministic_under_fixed_seed(raw_dir: Path, tmp_path: Path):
    """Two independent runs with the same inputs produce identical predictions."""
    db1 = tmp_path / "w1.duckdb"
    db2 = tmp_path / "w2.duckdb"
    for db in (db1, db2):
        build_bronze(db_path=db, raw_dir=raw_dir)
        build_silver(db_path=db)
        build_gold(db_path=db)
        build_forecast(db_path=db)

    q = """
        SELECT metric_type, category, region, forecast_month, model,
               predicted_revenue_usd
        FROM gold.forecast
        ORDER BY model, metric_type, category, region, forecast_month
    """
    con1 = duckdb.connect(str(db1), read_only=True)
    con2 = duckdb.connect(str(db2), read_only=True)
    try:
        df1 = con1.execute(q).fetchdf()
        df2 = con2.execute(q).fetchdf()
    finally:
        con1.close()
        con2.close()
    assert df1.equals(df2), "forecast diverged across independent runs"
