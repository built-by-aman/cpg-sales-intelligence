"""Silver layer: clean, typed, conformed, deduplicated, non-destructive.

`build_silver(db_path)` is idempotent — it drops and recreates the silver
schema each run. Every row removed from the input lands in `silver.rejects`
with a `reject_reason` so the cleaning is fully auditable.

Cleaning ledger (per fact table) records before/after counts for every step,
so a human or a test can reconcile bronze → silver row accounting:

    bronze.invoices = silver.fact_sell_in
                    + silver.rejects WHERE _source_table = 'bronze.invoices'
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import duckdb
import pandas as pd

from .config import (
    DEFAULT_DB_PATH,
    STATE_NORMALIZATION,
    UNKNOWN_SKU,
    SilverConfig,
)

log = logging.getLogger(__name__)

CANONICAL_INVOICE_COLS: list[str] = [
    "invoice_id", "invoice_date", "customer_id", "store_id",
    "sku", "quantity", "unit_price", "currency", "channel",
]
POS_SELLOUT_COLS: list[str] = [
    "store_id", "sku", "week_start", "units_sold", "retail_price", "currency",
]

SILVER_DIMS: list[str] = [
    "silver.dim_product",
    "silver.dim_customer",
    "silver.dim_store",
    "silver.dim_date",
]
SILVER_FACTS: list[str] = ["silver.fact_sell_in", "silver.fact_sell_out"]
SILVER_OTHER: list[str] = ["silver.rejects"]
SILVER_TABLES: list[str] = SILVER_DIMS + SILVER_FACTS + SILVER_OTHER


# --------------------------------------------------------------- public API


def build_silver(
    db_path: str | Path = DEFAULT_DB_PATH,
    cfg: SilverConfig | None = None,
) -> dict:
    """Build the silver schema. Returns the cleaning ledger."""
    cfg = cfg or SilverConfig()
    db_path = Path(db_path)
    run_id = str(uuid.uuid4())
    log.info("silver build run_id=%s db=%s", run_id, db_path)

    con = duckdb.connect(str(db_path))
    try:
        con.execute("DROP SCHEMA IF EXISTS silver CASCADE")
        con.execute("CREATE SCHEMA silver")

        _build_rejects_table(con)
        _build_dim_product(con)
        _build_dim_customer(con)
        _build_dim_store(con)

        ledger_in = _build_fact_sell_in(con, cfg)
        ledger_out = _build_fact_sell_out(con, cfg)
        _build_dim_date(con)

        ledger = {
            "fact_sell_in":      ledger_in,
            "fact_sell_out":     ledger_out,
            "rejects_by_reason": _rejects_breakdown(con),
            "table_counts":      _table_counts(con),
        }
        log.info("silver build complete: %s", ledger["table_counts"])
        return ledger
    finally:
        con.close()


# -------------------------------------------------------------- dimensions


def _build_rejects_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE silver.rejects (
            rejected_at    TIMESTAMP,
            _source_table  VARCHAR,
            _source_file   VARCHAR,
            reject_reason  VARCHAR,
            raw_payload    VARCHAR
        )
    """)


def _build_dim_product(con: duckdb.DuckDBPyConnection) -> None:
    # UNKNOWN's list_price is the average of all known list_prices so orphan
    # SKUs with NULL unit_price can still be imputed (price_imputed=true,
    # sku_unknown=true). Without this, an orphan with no price has nothing
    # to fall back to and would have to be rejected.
    con.execute(f"""
        CREATE TABLE silver.dim_product AS
        SELECT
            sku,
            category,
            sub_category,
            brand,
            package_size,
            TRY_CAST(list_price  AS DECIMAL(10, 2)) AS list_price,
            TRY_CAST(launch_date AS DATE)           AS launch_date
        FROM bronze.product_master
        UNION ALL
        SELECT
            '{UNKNOWN_SKU}', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN',
            (SELECT AVG(TRY_CAST(list_price AS DECIMAL(10, 2)))
             FROM bronze.product_master)::DECIMAL(10, 2),
            NULL::DATE
    """)


def _build_dim_customer(con: duckdb.DuckDBPyConnection) -> None:
    # Standardise casing via pandas — DuckDB has no per-word title-case.
    custs = con.execute(
        "SELECT customer_id, name, customer_type, channel FROM bronze.customer_master"
    ).fetchdf()
    custs["name"] = custs["name"].str.strip().str.title()
    con.register("_custs_titled", custs)
    try:
        con.execute("CREATE TABLE silver.dim_customer AS SELECT * FROM _custs_titled")
    finally:
        con.unregister("_custs_titled")


def _state_case_expr(col: str) -> str:
    """Build a SQL CASE that normalises `col` against STATE_NORMALIZATION."""
    body = "\n".join(
        f"        WHEN '{dirty}' THEN '{clean}'"
        for dirty, clean in STATE_NORMALIZATION.items()
    )
    return (
        f"CASE LOWER(TRIM({col}))\n"
        f"{body}\n"
        f"        ELSE UPPER(TRIM({col}))\n"
        f"    END"
    )


def _build_dim_store(con: duckdb.DuckDBPyConnection) -> None:
    state_expr = _state_case_expr("state")
    con.execute(f"""
        CREATE TABLE silver.dim_store AS
        SELECT
            store_id,
            customer_id,
            store_name,
            {state_expr} AS state,
            region,
            demographic_tier
        FROM bronze.store_region
    """)


def _build_dim_date(con: duckdb.DuckDBPyConnection) -> None:
    """Built AFTER both facts so the date range reflects the cleaned data."""
    lo, hi = con.execute("""
        SELECT
            LEAST(MIN(invoice_date),
                  (SELECT MIN(week_start) FROM silver.fact_sell_out)) AS lo,
            GREATEST(MAX(invoice_date),
                     (SELECT MAX(week_start) FROM silver.fact_sell_out)) AS hi
        FROM silver.fact_sell_in
    """).fetchone()

    rng = pd.date_range(lo, hi)
    dim = pd.DataFrame({
        "date":       rng.date,
        "year":       rng.year.astype("int32"),
        "quarter":    rng.quarter.astype("int32"),
        "month":      rng.month.astype("int32"),
        "month_name": rng.month_name(),
        "week_start": (rng - pd.to_timedelta(rng.weekday, unit="D")).date,
    })
    con.register("_dim_date_df", dim)
    try:
        con.execute("CREATE TABLE silver.dim_date AS SELECT * FROM _dim_date_df")
    finally:
        con.unregister("_dim_date_df")


# ----------------------------------------------------------- fact: sell-in


def _to_json_payload(cols: list[str]) -> str:
    """A DuckDB struct literal serialisable via to_json() → VARCHAR."""
    pairs = ", ".join(f"'{c}': {c}" for c in cols)
    return f"to_json({{{pairs}}})::VARCHAR"


def _push_rejects(
    con: duckdb.DuckDBPyConnection,
    *,
    source_table: str,
    cols: list[str],
    where: str,
    reason: str,
) -> None:
    """Insert rows matching `where` into silver.rejects with a JSON payload."""
    payload = _to_json_payload(cols)
    con.execute(f"""
        INSERT INTO silver.rejects
        SELECT
            CURRENT_TIMESTAMP,
            '{source_table}',
            _source_file,
            '{reason}',
            {payload}
        FROM {where}
    """)


def _build_fact_sell_in(con: duckdb.DuckDBPyConnection, cfg: SilverConfig) -> dict:
    ledger: dict = {}
    win_lo = cfg.window_lo.isoformat()
    win_hi = cfg.window_hi.isoformat()
    fx = cfg.fx_eur_to_usd

    ledger["bronze_input_rows"] = con.execute(
        "SELECT COUNT(*) FROM bronze.invoices"
    ).fetchone()[0]

    # ----- Step 1: DEDUP — partition by all canonical columns, keep first.
    partition_cols = ", ".join(CANONICAL_INVOICE_COLS)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _t_numbered AS
        SELECT *,
               ROW_NUMBER() OVER (
                   PARTITION BY {partition_cols}
                   ORDER BY _loaded_at
               ) AS _rn
        FROM bronze.invoices
    """)
    ledger["duplicates_removed"] = con.execute(
        "SELECT COUNT(*) FROM _t_numbered WHERE _rn > 1"
    ).fetchone()[0]
    _push_rejects(
        con,
        source_table="bronze.invoices",
        cols=CANONICAL_INVOICE_COLS,
        where="_t_numbered WHERE _rn > 1",
        reason="duplicate",
    )

    con.execute("""
        CREATE OR REPLACE TEMP TABLE _t_step1 AS
        SELECT * EXCLUDE (_rn) FROM _t_numbered WHERE _rn = 1
    """)
    ledger["after_dedup"] = con.execute(
        "SELECT COUNT(*) FROM _t_step1"
    ).fetchone()[0]

    # ----- Step 2: DATE PARSE — try every known format; in-window wins ambiguity.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _t_dated AS
        WITH attempts AS (
            SELECT *,
                TRY_CAST(try_strptime(invoice_date, '%Y-%m-%d') AS DATE) AS d_iso,
                TRY_CAST(try_strptime(invoice_date, '%d.%m.%Y') AS DATE) AS d_dot,
                TRY_CAST(try_strptime(invoice_date, '%m/%d/%Y') AS DATE) AS d_mdy,
                TRY_CAST(try_strptime(invoice_date, '%d/%m/%Y') AS DATE) AS d_dmy
            FROM _t_step1
        )
        SELECT * EXCLUDE (d_iso, d_dot, d_mdy, d_dmy),
            COALESCE(
                d_iso,
                d_dot,
                CASE WHEN d_mdy BETWEEN DATE '{win_lo}' AND DATE '{win_hi}' THEN d_mdy END,
                CASE WHEN d_dmy BETWEEN DATE '{win_lo}' AND DATE '{win_hi}' THEN d_dmy END,
                d_mdy,
                d_dmy
            ) AS invoice_date_parsed
        FROM attempts
    """)
    ledger["date_unparseable"] = con.execute(
        "SELECT COUNT(*) FROM _t_dated WHERE invoice_date_parsed IS NULL"
    ).fetchone()[0]
    if ledger["date_unparseable"]:
        _push_rejects(
            con,
            source_table="bronze.invoices",
            cols=CANONICAL_INVOICE_COLS,
            where="_t_dated WHERE invoice_date_parsed IS NULL",
            reason="unparseable_date",
        )

    # ----- Step 3: QUANTITY — null or zero → rejects (do NOT zero-fill).
    con.execute("""
        CREATE OR REPLACE TEMP TABLE _t_qty AS
        SELECT * EXCLUDE (invoice_date),
               invoice_date_parsed AS invoice_date,
               TRY_CAST(quantity AS DECIMAL(10, 2)) AS qty_d
        FROM _t_dated
        WHERE invoice_date_parsed IS NOT NULL
    """)
    ledger["null_quantity_rejected"] = con.execute(
        "SELECT COUNT(*) FROM _t_qty WHERE qty_d IS NULL"
    ).fetchone()[0]
    ledger["zero_quantity_rejected"] = con.execute(
        "SELECT COUNT(*) FROM _t_qty WHERE qty_d = 0"
    ).fetchone()[0]
    if ledger["null_quantity_rejected"]:
        _push_rejects(
            con,
            source_table="bronze.invoices",
            cols=CANONICAL_INVOICE_COLS,
            where="_t_qty WHERE qty_d IS NULL",
            reason="null_quantity",
        )
    if ledger["zero_quantity_rejected"]:
        _push_rejects(
            con,
            source_table="bronze.invoices",
            cols=CANONICAL_INVOICE_COLS,
            where="_t_qty WHERE qty_d = 0",
            reason="zero_quantity",
        )

    # ----- Step 4: BUILD FACT — impute price, FX, orphan map, returns flag.
    # Imputation joins through silver.dim_product so the UNKNOWN member
    # (which carries the AVG list_price) catches orphan + null-price rows.
    con.execute(f"""
        CREATE TABLE silver.fact_sell_in AS
        WITH base AS (
            SELECT
                t.invoice_id,
                t.invoice_date,
                t.customer_id,
                t.store_id,
                COALESCE(p.sku, '{UNKNOWN_SKU}') AS sku_resolved,
                (p.sku IS NULL)                  AS sku_unknown,
                t.qty_d                          AS quantity,
                TRY_CAST(t.unit_price AS DECIMAL(12, 4))   AS unit_price_orig,
                t.currency                       AS currency_orig,
                t.channel,
                t._source_file,
                (t.unit_price IS NULL)           AS price_imputed
            FROM _t_qty t
            LEFT JOIN bronze.product_master p ON t.sku = p.sku
            WHERE t.qty_d IS NOT NULL AND t.qty_d != 0
        ),
        with_dim AS (
            SELECT b.*, d.list_price AS dim_list_price
            FROM base b
            JOIN silver.dim_product d ON b.sku_resolved = d.sku
        ),
        priced AS (
            SELECT *,
                COALESCE(
                    CASE WHEN price_imputed THEN dim_list_price END,
                    CASE
                        WHEN currency_orig = 'EUR' THEN unit_price_orig * {fx}
                        ELSE unit_price_orig
                    END
                )::DECIMAL(12, 4) AS unit_price_usd,
                sku_resolved AS sku
            FROM with_dim
        )
        SELECT
            invoice_id,
            invoice_date,
            customer_id,
            store_id,
            sku,
            quantity,
            unit_price_orig                                 AS unit_price,
            currency_orig,
            unit_price_usd,
            (quantity * unit_price_usd)::DECIMAL(14, 4)     AS revenue_usd,
            channel,
            price_imputed,
            sku_unknown,
            (quantity < 0)                                  AS is_return,
            NULLIF(CONCAT_WS(',',
                CASE WHEN price_imputed THEN 'price_imputed' END,
                CASE WHEN sku_unknown   THEN 'sku_unknown'   END,
                CASE WHEN (quantity < 0) THEN 'is_return'    END
            ), '')                                          AS quality_flags,
            _source_file
        FROM priced
    """)

    ledger["fact_output_rows"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in"
    ).fetchone()[0]
    ledger["returns_flagged"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE is_return"
    ).fetchone()[0]
    ledger["orphans_mapped_to_unknown"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE sku_unknown"
    ).fetchone()[0]
    ledger["prices_imputed"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE price_imputed"
    ).fetchone()[0]
    ledger["eur_converted"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_in WHERE currency_orig = 'EUR'"
    ).fetchone()[0]

    # Tidy temp tables.
    for t in ("_t_numbered", "_t_step1", "_t_dated", "_t_qty"):
        con.execute(f"DROP TABLE IF EXISTS {t}")

    return ledger


# ---------------------------------------------------------- fact: sell-out


def _build_fact_sell_out(con: duckdb.DuckDBPyConnection, cfg: SilverConfig) -> dict:
    ledger: dict = {}
    fx = cfg.fx_eur_to_usd

    ledger["bronze_input_rows"] = con.execute(
        "SELECT COUNT(*) FROM bronze.pos_sellout"
    ).fetchone()[0]

    partition_cols = ", ".join(POS_SELLOUT_COLS)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _p_numbered AS
        SELECT *,
               ROW_NUMBER() OVER (
                   PARTITION BY {partition_cols}
                   ORDER BY _loaded_at
               ) AS _rn
        FROM bronze.pos_sellout
    """)
    ledger["duplicates_removed"] = con.execute(
        "SELECT COUNT(*) FROM _p_numbered WHERE _rn > 1"
    ).fetchone()[0]
    _push_rejects(
        con,
        source_table="bronze.pos_sellout",
        cols=POS_SELLOUT_COLS,
        where="_p_numbered WHERE _rn > 1",
        reason="duplicate",
    )

    ledger["null_units_rejected"] = con.execute(
        "SELECT COUNT(*) FROM _p_numbered WHERE _rn = 1 AND units_sold IS NULL"
    ).fetchone()[0]
    if ledger["null_units_rejected"]:
        _push_rejects(
            con,
            source_table="bronze.pos_sellout",
            cols=POS_SELLOUT_COLS,
            where="_p_numbered WHERE _rn = 1 AND units_sold IS NULL",
            reason="null_units_sold",
        )

    con.execute(f"""
        CREATE TABLE silver.fact_sell_out AS
        WITH kept AS (
            SELECT *
            FROM _p_numbered
            WHERE _rn = 1 AND units_sold IS NOT NULL
        )
        SELECT
            store_id,
            sku,
            TRY_CAST(week_start  AS DATE)            AS week_start,
            TRY_CAST(units_sold  AS DECIMAL(10, 2))  AS units_sold,
            TRY_CAST(retail_price AS DECIMAL(10, 2)) AS retail_price,
            currency                                 AS currency_orig,
            (CASE
                WHEN currency = 'EUR' THEN TRY_CAST(retail_price AS DECIMAL(12, 4)) * {fx}
                ELSE TRY_CAST(retail_price AS DECIMAL(12, 4))
            END)::DECIMAL(12, 4)                     AS retail_price_usd,
            (TRY_CAST(units_sold AS DECIMAL(12, 4)) *
             (CASE
                WHEN currency = 'EUR' THEN TRY_CAST(retail_price AS DECIMAL(12, 4)) * {fx}
                ELSE TRY_CAST(retail_price AS DECIMAL(12, 4))
              END))::DECIMAL(14, 4)                  AS sellout_revenue_usd,
            _source_file
        FROM kept
    """)

    ledger["fact_output_rows"] = con.execute(
        "SELECT COUNT(*) FROM silver.fact_sell_out"
    ).fetchone()[0]

    con.execute("DROP TABLE IF EXISTS _p_numbered")
    return ledger


# ------------------------------------------------------------ ledger probes


def _rejects_breakdown(con: duckdb.DuckDBPyConnection) -> dict:
    rows = con.execute("""
        SELECT _source_table, reject_reason, COUNT(*)
        FROM silver.rejects
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).fetchall()
    return {f"{src} · {reason}": n for src, reason, n in rows}


def _table_counts(con: duckdb.DuckDBPyConnection) -> dict:
    tables = con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'silver'
        ORDER BY table_name
    """).fetchall()
    return {
        f"silver.{tbl}": con.execute(
            f"SELECT COUNT(*) FROM silver.{tbl}"
        ).fetchone()[0]
        for (tbl,) in tables
    }
