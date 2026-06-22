"""CLI: `python -m transform` builds the silver schema in data/warehouse.duckdb."""

from __future__ import annotations

import logging

from .config import DEFAULT_DB_PATH
from .silver import build_silver


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ledger = build_silver(db_path=DEFAULT_DB_PATH)

    print(f"\n=== Silver build in {DEFAULT_DB_PATH} ===\n")
    for section, vals in ledger.items():
        print(f"{section}:")
        if isinstance(vals, dict):
            width = max((len(k) for k in vals), default=0)
            for k, v in vals.items():
                print(f"  {k.ljust(width)}  {v}")
        else:
            print(f"  {vals}")
        print()


if __name__ == "__main__":
    main()
