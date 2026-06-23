"""CLI: `python -m transform [--layer silver|gold|all]`.

Defaults to `--layer all` — builds silver first, then gold.
"""

from __future__ import annotations

import argparse
import logging

from .config import DEFAULT_DB_PATH
from .gold import build_gold
from .silver import build_silver


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build silver / gold schemas in data/warehouse.duckdb."
    )
    parser.add_argument(
        "--layer",
        choices=["silver", "gold", "all"],
        default="all",
        help="Which layer(s) to (re)build. Default: all.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.layer in ("silver", "all"):
        ledger = build_silver(db_path=DEFAULT_DB_PATH)
        print(f"\n=== Silver build in {DEFAULT_DB_PATH} ===\n")
        for section, vals in ledger.items():
            print(f"{section}:")
            if isinstance(vals, dict):
                w = max((len(k) for k in vals), default=0)
                for k, v in vals.items():
                    print(f"  {k.ljust(w)}  {v}")
            else:
                print(f"  {vals}")
            print()

    if args.layer in ("gold", "all"):
        counts = build_gold(db_path=DEFAULT_DB_PATH)
        print(f"\n=== Gold build in {DEFAULT_DB_PATH} ===\n")
        w = max((len(k) for k in counts), default=0)
        for k, v in counts.items():
            print(f"  {k.ljust(w)}  {v:>10,d} rows")


if __name__ == "__main__":
    main()
