"""Acceptance tests for silver: typed/conformed dims, cleaned facts, audited rejects.

Cover: table presence, dim PK uniqueness/non-null, state canonicalisation,
fact_sell_in cleanliness (0 dupes, 0 null unit_price, 0 null/zero qty, every
date in-window, every revenue populated, orphans → UNKNOWN, returns flagged),
fact_sell_out cleanliness, row-accounting reconciliation
(bronze = silver_fact + silver_rejects), referential integrity to every dim,
and idempotency of rebuild.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from ingestion import build_bronze
from transform import (
    SILVER_DIMS,
    SILVER_FACTS,
    SILVER_OTHER,
    build_silver,
)

# -------------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def silver_db(raw_dir: Path, tmp_path_factory) -> Path:
    db = tmp_path_factory.mktemp("warehouse_silver") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    build_silver(db_path=db)
    return db


@pytest.fixture()
def silver_con(silver_db: Path):
    con = duckdb.connect(str(silver_db), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ----------------------------------------------------------- presence


def test_all_silver_tables_exist(silver_con):
    found = {r[0] for r in silver_con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'silver'
    """).fetchall()}
    expected = {t.split(".")[1] for t in SILVER_DIMS + SILVER_FACTS + SILVER_OTHER}
    assert found == expected, f"missing/extra silver tables: {found ^ expected}"


def test_dim_product_unknown_member_exists(silver_con):
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.dim_product WHERE sku = 'UNKNOWN'"
    ).fetchone()[0]
    assert n == 1, "expected exactly one UNKNOWN member in silver.dim_product"


# ----------------------------------------------------------- dim hygiene


@pytest.mark.parametrize("table,pk", [
    ("silver.dim_product",  "sku"),
    ("silver.dim_customer", "customer_id"),
    ("silver.dim_store",    "store_id"),
    ("silver.dim_date",     "date"),
])
def test_dim_pk_unique_and_non_null(silver_con, table, pk):
    n_null = silver_con.execute(
        f"SELECT COUNT(*) FROM {table} WHERE {pk} IS NULL"
    ).fetchone()[0]
    assert n_null == 0, f"{table}.{pk} has {n_null} null values"
    n_dups = silver_con.execute(
        f"SELECT COUNT(*) - COUNT(DISTINCT {pk}) FROM {table}"
    ).fetchone()[0]
    assert n_dups == 0, f"{table}.{pk} has {n_dups} duplicates"


def test_dim_store_states_all_canonical(silver_con):
    """Every dim_store state must appear in bronze.region_ref (the clean lookup)."""
    bad = silver_con.execute("""
        SELECT DISTINCT state FROM silver.dim_store
        WHERE state NOT IN (SELECT state FROM bronze.region_ref)
    """).fetchall()
    assert bad == [], f"non-canonical states in dim_store: {bad}"


# ----------------------------------------------------- fact_sell_in shape


def test_fact_sell_in_no_duplicate_canonical_rows(silver_con):
    n_dupes = silver_con.execute("""
        SELECT COUNT(*) - COUNT(DISTINCT (
            invoice_id, invoice_date, customer_id, store_id, sku,
            quantity, unit_price, currency_orig
        )) FROM silver.fact_sell_in
    """).fetchone()[0]
    assert n_dupes == 0


def test_fact_sell_in_no_null_unit_price_usd(silver_con):
    """All rows must have a usable USD price (imputed if originally null)."""
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE unit_price_usd IS NULL"
    ).fetchone()[0]
    assert n == 0


def test_fact_sell_in_no_null_or_zero_quantity(silver_con):
    n = silver_con.execute("""
        SELECT COUNT(*) FROM silver.fact_sell_in
        WHERE quantity IS NULL OR quantity = 0
    """).fetchone()[0]
    assert n == 0


def test_fact_sell_in_all_invoice_dates_present(silver_con):
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE invoice_date IS NULL"
    ).fetchone()[0]
    assert n == 0


def test_fact_sell_in_dates_inside_window(silver_con):
    bad = silver_con.execute("""
        SELECT COUNT(*) FROM silver.fact_sell_in
        WHERE invoice_date < DATE '2024-06-01'
           OR invoice_date > DATE '2026-05-31'
    """).fetchone()[0]
    assert bad == 0, f"{bad} rows have invoice_date outside the 24-month window"


def test_fact_sell_in_revenue_usd_populated(silver_con):
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE revenue_usd IS NULL"
    ).fetchone()[0]
    assert n == 0


def test_fact_sell_in_orphan_skus_mapped_to_unknown(silver_con):
    n_orphans = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE sku_unknown"
    ).fetchone()[0]
    n_unknown = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE sku = 'UNKNOWN'"
    ).fetchone()[0]
    assert n_orphans > 0, "expected some orphan-SKU rows after silver"
    assert n_orphans == n_unknown, \
        f"sku_unknown flag count ({n_orphans}) != sku='UNKNOWN' count ({n_unknown})"


def test_fact_sell_in_returns_flagged(silver_con):
    n_returns = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE is_return"
    ).fetchone()[0]
    # ~3% returns of ~14k input → ~420; some lost to dedup/qty rejects.
    assert 300 <= n_returns <= 500, f"is_return count {n_returns} outside expected range"
    # Returns must yield negative USD revenue.
    n_pos_returns = silver_con.execute("""
        SELECT COUNT(*) FROM silver.fact_sell_in WHERE is_return AND revenue_usd >= 0
    """).fetchone()[0]
    assert n_pos_returns == 0, "returns must have negative revenue_usd"


def test_quality_flags_reflect_underlying_booleans(silver_con):
    """Sanity-check the quality_flags concatenation against the booleans."""
    rows = silver_con.execute("""
        SELECT
            COUNT(*) FILTER (
                WHERE price_imputed
                  AND (quality_flags IS NULL OR NOT quality_flags LIKE '%price_imputed%')
            ),
            COUNT(*) FILTER (
                WHERE sku_unknown
                  AND (quality_flags IS NULL OR NOT quality_flags LIKE '%sku_unknown%')
            ),
            COUNT(*) FILTER (
                WHERE is_return
                  AND (quality_flags IS NULL OR NOT quality_flags LIKE '%is_return%')
            )
        FROM silver.fact_sell_in
    """).fetchone()
    assert rows == (0, 0, 0), f"quality_flags out of sync with booleans: {rows}"


# --------------------------------------------------- row accounting / RI


def test_row_accounting_reconciles_for_sell_in(silver_con):
    """bronze.invoices == silver.fact_sell_in + silver.rejects(bronze.invoices)."""
    bronze_n = silver_con.execute("SELECT COUNT(*) FROM bronze.invoices").fetchone()[0]
    fact_n = silver_con.execute("SELECT COUNT(*) FROM silver.fact_sell_in").fetchone()[0]
    rej_n = silver_con.execute("""
        SELECT COUNT(*) FROM silver.rejects WHERE _source_table = 'bronze.invoices'
    """).fetchone()[0]
    assert bronze_n == fact_n + rej_n, \
        f"bronze={bronze_n}, fact={fact_n}, rejects={rej_n} → diff {bronze_n - (fact_n + rej_n)}"


def test_row_accounting_reconciles_for_sell_out(silver_con):
    bronze_n = silver_con.execute("SELECT COUNT(*) FROM bronze.pos_sellout").fetchone()[0]
    fact_n = silver_con.execute("SELECT COUNT(*) FROM silver.fact_sell_out").fetchone()[0]
    rej_n = silver_con.execute("""
        SELECT COUNT(*) FROM silver.rejects WHERE _source_table = 'bronze.pos_sellout'
    """).fetchone()[0]
    assert bronze_n == fact_n + rej_n, \
        f"bronze={bronze_n}, fact={fact_n}, rejects={rej_n} → diff {bronze_n - (fact_n + rej_n)}"


def test_referential_integrity_fact_sell_in(silver_con):
    """Every fact key must resolve to a row in its dim (UNKNOWN counts)."""
    checks = [
        ("sku",         "silver.dim_product",  "sku"),
        ("store_id",    "silver.dim_store",    "store_id"),
        ("customer_id", "silver.dim_customer", "customer_id"),
        ("invoice_date", "silver.dim_date",    "date"),
    ]
    for fact_col, dim_table, dim_col in checks:
        n_unresolved = silver_con.execute(f"""
            SELECT COUNT(*) FROM silver.fact_sell_in f
            LEFT JOIN {dim_table} d ON f.{fact_col} = d.{dim_col}
            WHERE d.{dim_col} IS NULL
        """).fetchone()[0]
        assert n_unresolved == 0, \
            f"fact_sell_in.{fact_col} has {n_unresolved} keys absent from {dim_table}"


def test_referential_integrity_fact_sell_out(silver_con):
    checks = [
        ("sku",        "silver.dim_product", "sku"),
        ("store_id",   "silver.dim_store",   "store_id"),
        ("week_start", "silver.dim_date",    "date"),
    ]
    for fact_col, dim_table, dim_col in checks:
        n_unresolved = silver_con.execute(f"""
            SELECT COUNT(*) FROM silver.fact_sell_out f
            LEFT JOIN {dim_table} d ON f.{fact_col} = d.{dim_col}
            WHERE d.{dim_col} IS NULL
        """).fetchone()[0]
        assert n_unresolved == 0, \
            f"fact_sell_out.{fact_col} has {n_unresolved} keys absent from {dim_table}"


# ----------------------------------------------------- fact_sell_out + rejects


def test_fact_sell_out_no_null_units(silver_con):
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_out WHERE units_sold IS NULL"
    ).fetchone()[0]
    assert n == 0


def test_fact_sell_out_revenue_populated(silver_con):
    n = silver_con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_out WHERE sellout_revenue_usd IS NULL"
    ).fetchone()[0]
    assert n == 0


def test_rejects_table_distinguishes_sources_and_reasons(silver_con):
    by_src_reason = dict(silver_con.execute("""
        SELECT _source_table || '·' || reject_reason, COUNT(*)
        FROM silver.rejects GROUP BY 1
    """).fetchall())
    assert "bronze.invoices·duplicate"        in by_src_reason
    assert "bronze.invoices·null_quantity"    in by_src_reason
    assert "bronze.invoices·zero_quantity"    in by_src_reason
    assert "bronze.pos_sellout·null_units_sold" in by_src_reason
    # Every reject must carry a non-null JSON payload.
    n_no_payload = silver_con.execute("""
        SELECT COUNT(*) FROM silver.rejects
        WHERE raw_payload IS NULL OR raw_payload = ''
    """).fetchone()[0]
    assert n_no_payload == 0


# ------------------------------------------------------- idempotency


def test_silver_rebuild_in_place_yields_same_table_counts(raw_dir: Path, tmp_path: Path):
    db = tmp_path / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    l1 = build_silver(db_path=db)
    l2 = build_silver(db_path=db)
    assert l1["table_counts"] == l2["table_counts"]
    assert l1["rejects_by_reason"] == l2["rejects_by_reason"]
