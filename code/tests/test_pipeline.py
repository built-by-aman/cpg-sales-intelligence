"""Smoke test for the end-to-end pipeline orchestrator.

This is the single test that exercises the full chain
data_gen → bronze → silver → gold → forecasting via the public
`build_all()` API. Per-step correctness is covered exhaustively elsewhere
(`test_data_gen`, `test_ingestion`, `test_transform`, `test_gold`,
`test_forecasting`); this test only proves that the orchestrator wires
the steps in the right order, populates the shared db_path, and returns
a per-step timing summary.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from pipeline import build_all


def test_pipeline_runs_end_to_end_and_populates_warehouse(tmp_path: Path):
    db = tmp_path / "warehouse.duckdb"
    raw = tmp_path / "raw"
    summary = build_all(db_path=db, raw_dir=raw)

    # Every step ran in order and reported a positive elapsed time.
    step_names = [s["step"] for s in summary["steps"]]
    assert step_names == [
        "data_gen", "ingestion", "transform.silver",
        "transform.gold", "forecasting",
    ]
    assert all(s["seconds"] >= 0 for s in summary["steps"])
    assert summary["total_seconds"] >= 0

    # The warehouse exists and carries the expected schemas + key tables.
    assert db.exists()
    con = duckdb.connect(str(db), read_only=True)
    try:
        schemas = {
            r[0] for r in con.execute(
                "SELECT DISTINCT table_schema FROM information_schema.tables"
            ).fetchall()
        }
        assert {"bronze", "silver", "gold"} <= schemas
        table_names = {
            f"{r[0]}.{r[1]}" for r in con.execute("""
                SELECT table_schema, table_name FROM information_schema.tables
                WHERE table_schema IN ('bronze', 'silver', 'gold')
            """).fetchall()
        }
        # Spot-check the headline tables from each layer.
        assert "bronze.invoices"           in table_names
        assert "silver.fact_sell_in"       in table_names
        assert "gold.sales_by_geo"         in table_names
        assert "gold.forecast_champion"    in table_names

        # Forecast must have rows for at least one real (non-UNKNOWN) series.
        n = con.execute(
            "SELECT COUNT(*) FROM gold.forecast_champion WHERE category != 'UNKNOWN'"
        ).fetchone()[0]
        assert n > 0
    finally:
        con.close()
