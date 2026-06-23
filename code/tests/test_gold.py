"""Acceptance tests for gold marts.

Cover: presence + non-null key columns, metric_type axis carries both
sell_in and sell_out, exact reconciliation against silver totals (revenue
and units), YoY arithmetic, sellin_vs_sellout gap consistency, and a
sanity check on the cumulative units ratio.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import duckdb
import pytest

from ingestion import build_bronze
from transform import GOLD_TABLES, build_gold, build_silver

# -------------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def gold_db(raw_dir: Path, tmp_path_factory) -> Path:
    db = tmp_path_factory.mktemp("warehouse_gold") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    build_silver(db_path=db)
    build_gold(db_path=db)
    return db


@pytest.fixture()
def gold_con(gold_db: Path):
    con = duckdb.connect(str(gold_db), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ------------------------------------------------------------- presence


def test_all_gold_tables_exist(gold_con):
    found = {r[0] for r in gold_con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'gold'
    """).fetchall()}
    expected = {t.split(".")[1] for t in GOLD_TABLES}
    assert found == expected, f"missing/extra gold tables: {found ^ expected}"


def test_fact_sales_key_columns_non_null(gold_con):
    n_bad = gold_con.execute("""
        SELECT COUNT(*) FROM gold.fact_sales
        WHERE date IS NULL
           OR sku IS NULL
           OR store_id IS NULL
           OR customer_id IS NULL
           OR region IS NULL
           OR state IS NULL
           OR revenue_usd IS NULL
    """).fetchone()[0]
    assert n_bad == 0, f"{n_bad} fact_sales rows have null key columns"


def test_fact_sales_row_count_matches_silver_fact_sell_in(gold_con):
    """gold.fact_sales is a denormalised JOIN, no row drop."""
    silver_n = gold_con.execute("SELECT COUNT(*) FROM silver.fact_sell_in").fetchone()[0]
    gold_n = gold_con.execute("SELECT COUNT(*) FROM gold.fact_sales").fetchone()[0]
    assert silver_n == gold_n


def test_sales_by_geo_key_columns_non_null(gold_con):
    n = gold_con.execute("""
        SELECT COUNT(*) FROM gold.sales_by_geo
        WHERE metric_type IS NULL OR region IS NULL OR state IS NULL
           OR year IS NULL OR month IS NULL OR revenue_usd IS NULL
    """).fetchone()[0]
    assert n == 0


def test_sales_by_category_key_columns_non_null(gold_con):
    n = gold_con.execute("""
        SELECT COUNT(*) FROM gold.sales_by_category
        WHERE metric_type IS NULL OR category IS NULL OR sub_category IS NULL
           OR region IS NULL OR year IS NULL OR month IS NULL OR revenue_usd IS NULL
    """).fetchone()[0]
    assert n == 0


@pytest.mark.parametrize("table", ["gold.sales_by_geo", "gold.sales_by_category"])
def test_mart_has_both_metric_types(gold_con, table):
    metrics = {r[0] for r in gold_con.execute(
        f"SELECT DISTINCT metric_type FROM {table}"
    ).fetchall()}
    assert metrics == {"sell_in", "sell_out"}, f"{table} metric_types = {metrics}"


# ------------------------------------------------------- reconciliation


@pytest.mark.parametrize("mart,metric,silver_table,silver_col", [
    ("gold.sales_by_geo",      "sell_in",  "silver.fact_sell_in",  "revenue_usd"),
    ("gold.sales_by_geo",      "sell_out", "silver.fact_sell_out", "sellout_revenue_usd"),
    ("gold.sales_by_category", "sell_in",  "silver.fact_sell_in",  "revenue_usd"),
    ("gold.sales_by_category", "sell_out", "silver.fact_sell_out", "sellout_revenue_usd"),
])
def test_revenue_reconciles_with_silver(gold_con, mart, metric, silver_table, silver_col):
    silver = float(gold_con.execute(
        f"SELECT SUM({silver_col}) FROM {silver_table}"
    ).fetchone()[0])
    gold = float(gold_con.execute(
        f"SELECT SUM(revenue_usd) FROM {mart} WHERE metric_type = '{metric}'"
    ).fetchone()[0])
    assert abs(silver - gold) < 0.01, \
        f"{mart}/{metric}: silver={silver:.4f}, gold={gold:.4f}, diff={silver - gold:.4f}"


def test_units_reconcile_with_silver(gold_con):
    pairs = [
        ("sell_in",  "silver.fact_sell_in",  "quantity"),
        ("sell_out", "silver.fact_sell_out", "units_sold"),
    ]
    for metric, table, col in pairs:
        silver = float(gold_con.execute(f"SELECT SUM({col}) FROM {table}").fetchone()[0])
        gold = float(gold_con.execute(
            f"SELECT SUM(units) FROM gold.sales_by_geo WHERE metric_type = '{metric}'"
        ).fetchone()[0])
        assert abs(silver - gold) < 0.01, \
            f"{metric}: silver units {silver:.2f}, gold units {gold:.2f}"


# ------------------------------------------------------------------- YoY


def test_yoy_earliest_year_has_null_prior(gold_con):
    rows = gold_con.execute("""
        SELECT metric_type, state, year, prior_year_revenue_usd, yoy_pct
        FROM gold.sales_yoy
    """).fetchall()
    by_key = defaultdict(list)
    for r in rows:
        by_key[(r[0], r[1])].append(r)
    for (m, s), entries in by_key.items():
        entries.sort(key=lambda x: x[2])
        first = entries[0]
        assert first[3] is None, f"{m}/{s}/{first[2]}: prior should be NULL, got {first[3]}"
        assert first[4] is None, f"{m}/{s}/{first[2]}: yoy_pct should be NULL, got {first[4]}"


def test_yoy_prior_revenue_equals_prior_year_annual(gold_con):
    rows = gold_con.execute("""
        WITH annual AS (
            SELECT metric_type, state, year, SUM(revenue_usd) AS rev
            FROM gold.sales_by_geo GROUP BY 1, 2, 3
        )
        SELECT y.metric_type, y.state, y.year, y.prior_year_revenue_usd, a.rev
        FROM gold.sales_yoy y
        JOIN annual a
            ON y.metric_type = a.metric_type
           AND y.state       = a.state
           AND a.year        = y.year - 1
        WHERE y.prior_year_revenue_usd IS NOT NULL
    """).fetchall()
    assert rows, "expected non-null prior-year rows for years > earliest"
    for m, s, yr, prior, expected in rows:
        assert abs(float(prior) - float(expected)) < 0.01, \
            f"{m}/{s}/{yr}: prior={prior} expected={expected}"


def test_yoy_pct_matches_definition(gold_con):
    bad = gold_con.execute("""
        SELECT COUNT(*) FROM gold.sales_yoy
        WHERE yoy_pct IS NOT NULL
          AND ABS(yoy_pct
                  - ((revenue_usd - prior_year_revenue_usd)
                     / prior_year_revenue_usd)) > 0.0005
    """).fetchone()[0]
    assert bad == 0, f"{bad} rows have yoy_pct inconsistent with the definition"


# ----------------------------------------------- sellin_vs_sellout


def test_sellin_vs_sellout_gap_consistency(gold_con):
    n_bad = gold_con.execute("""
        SELECT COUNT(*) FROM gold.sellin_vs_sellout
        WHERE ABS((sell_in_units - sell_out_units) - gap_units) > 0.01
    """).fetchone()[0]
    assert n_bad == 0


def test_sellin_vs_sellout_ratio_matches_definition(gold_con):
    n_bad = gold_con.execute("""
        SELECT COUNT(*) FROM gold.sellin_vs_sellout
        WHERE sell_in_units != 0
          AND ABS(ratio - (sell_out_units / sell_in_units)) > 0.0005
    """).fetchone()[0]
    assert n_bad == 0


def test_sellin_vs_sellout_cumulative_ratio_in_band(gold_con):
    si, so = gold_con.execute("""
        SELECT SUM(sell_in_units), SUM(sell_out_units) FROM gold.sellin_vs_sellout
    """).fetchone()
    ratio = float(so) / float(si)
    # Generator targets ~0.95-1.00; silver drops a few rows for null/zero qty,
    # which shifts the ratio slightly. Acceptable band: [0.85, 1.05].
    assert 0.85 <= ratio <= 1.05, f"cumulative units ratio = {ratio:.4f}"


def test_sellin_vs_sellout_swings_both_directions(gold_con):
    """The gap is an inventory-timing signal — must swing both ways."""
    pos, neg = gold_con.execute("""
        SELECT
            COUNT(*) FILTER (WHERE gap_units > 0),
            COUNT(*) FILTER (WHERE gap_units < 0)
        FROM gold.sellin_vs_sellout
    """).fetchone()
    assert pos > 0 and neg > 0, \
        f"expected gap to swing both directions; got pos={pos} neg={neg}"


# ------------------------------------------------------------ idempotency


def test_gold_rebuild_in_place_yields_same_counts(gold_db: Path):
    c1 = build_gold(db_path=gold_db)
    c2 = build_gold(db_path=gold_db)
    assert c1 == c2
