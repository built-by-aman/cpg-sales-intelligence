"""CLI: `python -m ingestion` builds data/warehouse.duckdb bronze schema."""

from __future__ import annotations

import logging

from .bronze import DEFAULT_DB_PATH, DEFAULT_RAW_DIR, build_bronze


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    counts = build_bronze(db_path=DEFAULT_DB_PATH, raw_dir=DEFAULT_RAW_DIR)
    print(f"\nbronze tables in {DEFAULT_DB_PATH}:")
    width = max(len(k) for k in counts)
    for name, n in counts.items():
        print(f"  {name.ljust(width)}  {n:>8d} rows")


if __name__ == "__main__":
    main()
