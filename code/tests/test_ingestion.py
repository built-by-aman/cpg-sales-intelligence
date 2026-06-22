"""Acceptance tests for bronze ingestion.

Cover: table presence, metadata columns, invoice row count = pos_a + pos_b,
source-file tagging that distinguishes the two invoice files, pos_b rows
correctly mapped onto canonical column names, and — crucially — proof that
NO cleaning happened: null unit_price counts and duplicate-row counts in
bronze.invoices match the raw CSVs exactly.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pytest

from ingestion import (
    BRONZE_TABLES,
    CANONICAL_INVOICE_COLS,
    META_COLS,
    POS_A_FILE,
    POS_B_FILE,
    POS_B_TO_CANONICAL,
    build_bronze,
)

# -------------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def bronze_db(raw_dir: Path, tmp_path_factory) -> Path:
    db = tmp_path_factory.mktemp("warehouse") / "warehouse.duckdb"
    build_bronze(db_path=db, raw_dir=raw_dir)
    return db


@pytest.fixture()
def bronze_con(bronze_db: Path):
    con = duckdb.connect(str(bronze_db), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ------------------------------------------------------------ presence

def test_all_bronze_tables_exist(bronze_con):
    rows = bronze_con.execute("""
        SELECT table_schema || '.' || table_name
        FROM information_schema.tables
        WHERE table_schema = 'bronze'
    """).fetchall()
    found = {r[0] for r in rows}
    assert found == set(BRONZE_TABLES), f"missing/extra tables: {found ^ set(BRONZE_TABLES)}"


def test_every_bronze_table_has_metadata_columns(bronze_con):
    for table in BRONZE_TABLES:
        cols = [c[0] for c in bronze_con.execute(f"DESCRIBE {table}").fetchall()]
        missing = [m for m in META_COLS if m not in cols]
        assert not missing, f"{table} missing metadata columns: {missing}"


def test_run_id_is_uniform_within_a_run(bronze_con):
    for table in BRONZE_TABLES:
        n_run_ids = bronze_con.execute(
            f"SELECT COUNT(DISTINCT _ingest_run_id) FROM {table}"
        ).fetchone()[0]
        assert n_run_ids == 1, f"{table} has {n_run_ids} run_ids — expected 1"


# ----------------------------------------- invoice union + schema drift

def test_bronze_invoices_row_count_equals_pos_a_plus_pos_b(bronze_con, raw_dir: Path):
    n_a = len(pd.read_csv(raw_dir / POS_A_FILE))
    n_b = len(pd.read_csv(raw_dir / POS_B_FILE))
    n_bronze = bronze_con.execute(
        "SELECT COUNT(*) FROM bronze.invoices"
    ).fetchone()[0]
    assert n_bronze == n_a + n_b, f"bronze={n_bronze}, raw={n_a}+{n_b}={n_a + n_b}"


def test_bronze_invoices_source_file_distinguishes_pos_a_and_pos_b(bronze_con, raw_dir: Path):
    rows = dict(bronze_con.execute("""
        SELECT _source_file, COUNT(*) FROM bronze.invoices GROUP BY 1
    """).fetchall())
    expected = {
        POS_A_FILE: len(pd.read_csv(raw_dir / POS_A_FILE)),
        POS_B_FILE: len(pd.read_csv(raw_dir / POS_B_FILE)),
    }
    assert rows == expected


def test_pos_b_rows_have_canonical_columns_populated(bronze_con):
    """Schema-drift mapping must produce non-null canonical columns for every
    pos_b row (raw pos_b has no nulls in the columns that are renames of
    inv_no/cust_id/store/item_sku/curr/channel)."""
    rows = bronze_con.execute("""
        SELECT
            COUNT(*) AS total,
            COUNT(invoice_id)  AS n_invoice_id,
            COUNT(sku)         AS n_sku,
            COUNT(customer_id) AS n_customer_id,
            COUNT(store_id)    AS n_store_id,
            COUNT(currency)    AS n_currency,
            COUNT(channel)     AS n_channel
        FROM bronze.invoices
        WHERE _source_file = ?
    """, [POS_B_FILE]).fetchone()
    total, *col_counts = rows
    assert total > 0
    assert all(c == total for c in col_counts), \
        f"some pos_b canonical columns had nulls: {rows}"


# ------------------------------------------- proof that dirt is preserved

def test_bronze_invoices_preserves_unit_price_null_count(bronze_con, raw_dir: Path):
    pa = pd.read_csv(raw_dir / POS_A_FILE)
    pb = pd.read_csv(raw_dir / POS_B_FILE)
    raw_nulls = int(pa["unit_price"].isna().sum() + pb["price"].isna().sum())
    bronze_nulls = bronze_con.execute(
        "SELECT COUNT(*) FROM bronze.invoices WHERE unit_price IS NULL"
    ).fetchone()[0]
    assert bronze_nulls == raw_nulls, \
        f"bronze unit_price nulls={bronze_nulls}, raw={raw_nulls} — bronze altered values"


def test_bronze_invoices_preserves_duplicate_count(bronze_con, raw_dir: Path):
    pa = pd.read_csv(raw_dir / POS_A_FILE)
    pb = pd.read_csv(raw_dir / POS_B_FILE).rename(columns=POS_B_TO_CANONICAL)
    raw_dupes = int(pd.concat([pa, pb], ignore_index=True).duplicated().sum())

    bronze_df = bronze_con.execute(
        f"SELECT {', '.join(CANONICAL_INVOICE_COLS)} FROM bronze.invoices"
    ).fetchdf()
    bronze_dupes = int(bronze_df.duplicated().sum())
    assert bronze_dupes == raw_dupes, \
        f"bronze duplicate count={bronze_dupes}, raw={raw_dupes} — bronze deduped"


def test_bronze_invoices_preserves_mixed_date_formats(bronze_con):
    """The dirtied date column should survive into bronze with all four
    formats present (ISO, DD.MM.YYYY, plus the two ambiguous slash forms)."""
    dates = bronze_con.execute("""
        SELECT DISTINCT invoice_date FROM bronze.invoices WHERE invoice_date IS NOT NULL
    """).fetchdf()["invoice_date"]
    has_iso   = dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}").any()
    has_slash = dates.str.fullmatch(r"\d{2}/\d{2}/\d{4}").any()
    has_dot   = dates.str.fullmatch(r"\d{2}\.\d{2}\.\d{4}").any()
    assert has_iso and has_slash and has_dot, \
        "expected mixed date formats preserved in bronze"


def test_bronze_invoices_keeps_both_currencies(bronze_con):
    currencies = {r[0] for r in bronze_con.execute(
        "SELECT DISTINCT currency FROM bronze.invoices WHERE currency IS NOT NULL"
    ).fetchall()}
    assert {"USD", "EUR"} <= currencies


def test_bronze_invoices_keeps_orphan_skus(bronze_con):
    """Orphan SKUs (GHOST-001..003) must appear in bronze.invoices and must
    NOT appear in bronze.product_master."""
    invoice_skus = {r[0] for r in bronze_con.execute(
        "SELECT DISTINCT sku FROM bronze.invoices WHERE sku IS NOT NULL"
    ).fetchall()}
    product_skus = {r[0] for r in bronze_con.execute(
        "SELECT sku FROM bronze.product_master"
    ).fetchall()}
    orphans = invoice_skus - product_skus
    assert orphans, "expected orphan SKUs preserved in bronze.invoices"


# ----------------------------------------------- idempotency / determinism

def test_rerun_yields_same_row_counts(raw_dir: Path, tmp_path: Path):
    db1 = tmp_path / "warehouse1.duckdb"
    db2 = tmp_path / "warehouse2.duckdb"
    c1 = build_bronze(db_path=db1, raw_dir=raw_dir)
    c2 = build_bronze(db_path=db2, raw_dir=raw_dir)
    assert c1 == c2, f"counts diverged across reruns: {c1} vs {c2}"


def test_rebuild_in_place_drops_old_bronze_schema(raw_dir: Path, tmp_path: Path):
    """A second build_bronze() on an existing db must replace the schema —
    no leaked tables, no doubled row counts."""
    db = tmp_path / "warehouse.duckdb"
    c1 = build_bronze(db_path=db, raw_dir=raw_dir)
    c2 = build_bronze(db_path=db, raw_dir=raw_dir)
    assert c1 == c2
    # And the file remains a single db with exactly the expected tables.
    con = duckdb.connect(str(db), read_only=True)
    try:
        found = {r[0] + "." + r[1] for r in con.execute("""
            SELECT table_schema, table_name FROM information_schema.tables
            WHERE table_schema = 'bronze'
        """).fetchall()}
        assert found == set(BRONZE_TABLES)
    finally:
        con.close()
