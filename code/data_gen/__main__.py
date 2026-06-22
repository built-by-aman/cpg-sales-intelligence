"""CLI: `python -m data_gen` writes all raw files to data/raw/."""

from __future__ import annotations

import logging

from .generate import generate_all


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    counts = generate_all()
    width = max(len(k) for k in counts)
    for name, n in counts.items():
        print(f"  {name.ljust(width)}  {n:>8d} rows")


if __name__ == "__main__":
    main()
