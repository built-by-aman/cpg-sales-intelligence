"""Bronze ingestion: raw CSVs → DuckDB bronze schema, 1:1 with source.

Bronze rule (strict): a faithful copy of source plus load metadata. The only
schema work is reconciling pos_b's drifted column names onto the canonical
invoice schema; **values are not cleaned**. Nulls, duplicates, mixed date
formats, dual currency, and orphan SKUs all survive verbatim. Cleaning lives
in silver.

Idempotent: each call drops and recreates the `bronze` schema so a rerun on
the same raw inputs is deterministic at row-count level.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import duckdb

log = logging.getLogger(__name__)

# repo_root/code/ingestion/bronze.py → repo_root
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RAW_DIR = REPO_ROOT / "data" / "raw"
DEFAULT_DB_PATH = REPO_ROOT / "data" / "warehouse.duckdb"

# Source CSV → bronze table (1:1).
DIM_AND_POS_TABLES: dict[str, str] = {
    "product_master.csv":  "product_master",
    "customer_master.csv": "customer_master",
    "store_region.csv":    "store_region",
    "region_ref.csv":      "region_ref",
    "promo_calendar.csv":  "promo_calendar",
    "pos_sellout.csv":     "pos_sellout",
}

POS_A_FILE = "invoices_pos_a.csv"
POS_B_FILE = "invoices_pos_b.csv"

# pos_b drifted → canonical mapping. `channel` keeps its name but is listed
# here so iteration order matches the canonical column order on both sides
# of the UNION.
POS_B_TO_CANONICAL: dict[str, str] = {
    "inv_no":   "invoice_id",
    "date":     "invoice_date",
    "cust_id":  "customer_id",
    "store":    "store_id",
    "item_sku": "sku",
    "qty":      "quantity",
    "price":    "unit_price",
    "curr":     "currency",
    "channel":  "channel",
}
CANONICAL_INVOICE_COLS: list[str] = list(POS_B_TO_CANONICAL.values())

META_COLS: tuple[str, ...] = ("_source_file", "_loaded_at", "_ingest_run_id")

BRONZE_TABLES: list[str] = [f"bronze.{t}" for t in DIM_AND_POS_TABLES.values()] + ["bronze.invoices"]


def build_bronze(
    db_path: str | Path = DEFAULT_DB_PATH,
    raw_dir: str | Path = DEFAULT_RAW_DIR,
) -> dict[str, int]:
    """Build the bronze schema from raw CSVs. Returns table → row count."""

    db_path = Path(db_path)
    raw_dir = Path(raw_dir).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    run_id = str(uuid.uuid4())
    log.info("bronze build run_id=%s  raw_dir=%s  db=%s", run_id, raw_dir, db_path)

    counts: dict[str, int] = {}
    con = duckdb.connect(str(db_path))
    try:
        # Idempotent rebuild of the bronze namespace.
        con.execute("DROP SCHEMA IF EXISTS bronze CASCADE;")
        con.execute("CREATE SCHEMA bronze;")

        # 1:1 raw → bronze for the dimension + POS-sellout tables.
        for source_file, table in DIM_AND_POS_TABLES.items():
            csv_path = (raw_dir / source_file).as_posix()
            con.execute(f"""
                CREATE TABLE bronze.{table} AS
                SELECT
                    src.*,
                    '{source_file}' AS _source_file,
                    CURRENT_TIMESTAMP AS _loaded_at,
                    '{run_id}' AS _ingest_run_id
                FROM read_csv_auto('{csv_path}', all_varchar=True) AS src
            """)
            counts[f"bronze.{table}"] = con.execute(
                f"SELECT COUNT(*) FROM bronze.{table}"
            ).fetchone()[0]

        # Invoices: UNION pos_a (canonical) + pos_b (drifted → canonical).
        pos_a_path = (raw_dir / POS_A_FILE).as_posix()
        pos_b_path = (raw_dir / POS_B_FILE).as_posix()
        pa_select = ", ".join(CANONICAL_INVOICE_COLS)
        pb_select = ", ".join(
            f"{drift} AS {canon}" for drift, canon in POS_B_TO_CANONICAL.items()
        )
        con.execute(f"""
            CREATE TABLE bronze.invoices AS
            SELECT
                {pa_select},
                '{POS_A_FILE}' AS _source_file,
                CURRENT_TIMESTAMP AS _loaded_at,
                '{run_id}' AS _ingest_run_id
            FROM read_csv_auto('{pos_a_path}', all_varchar=True)
            UNION ALL
            SELECT
                {pb_select},
                '{POS_B_FILE}' AS _source_file,
                CURRENT_TIMESTAMP AS _loaded_at,
                '{run_id}' AS _ingest_run_id
            FROM read_csv_auto('{pos_b_path}', all_varchar=True)
        """)
        counts["bronze.invoices"] = con.execute(
            "SELECT COUNT(*) FROM bronze.invoices"
        ).fetchone()[0]
    finally:
        con.close()

    log.info("bronze build complete: %s", counts)
    return counts
