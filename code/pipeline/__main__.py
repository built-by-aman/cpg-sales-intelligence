"""CLI: `python -m pipeline` runs the full build to data/warehouse.duckdb."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / "data" / "warehouse.duckdb"
DEFAULT_RAW = REPO_ROOT / "data" / "raw"


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="pipeline",
        description="Build the full lakehouse end-to-end (data_gen → bronze → silver → gold → forecasting).",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB),
                        help=f"warehouse path (default: {DEFAULT_DB})")
    parser.add_argument("--raw", default=str(DEFAULT_RAW),
                        help=f"raw CSV dir (default: {DEFAULT_RAW})")
    parser.add_argument("--seed", type=int, default=None,
                        help="override the generator seed (default: GenConfig.seed)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from .pipeline import build_all
    summary = build_all(db_path=args.db, raw_dir=args.raw, seed=args.seed)

    print("\n=== Pipeline summary ===\n")
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
