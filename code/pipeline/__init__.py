"""End-to-end pipeline orchestrator.

`build_all(db_path, raw_dir)` runs every step in order:
  data_gen → ingestion (bronze) → transform (silver + gold) → forecasting

Every step is idempotent (drops + recreates its own schema or rewrites the
raw CSVs), so re-running the pipeline on an existing warehouse yields the
same row counts as a fresh build.

Public CLI: `python -m pipeline [--db PATH] [--raw PATH]`.
"""

from .pipeline import build_all

__all__ = ["build_all"]
