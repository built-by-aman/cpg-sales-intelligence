"""CLI: `python -m forecasting` runs backtest + refit + writes gold.forecast(_metrics)."""

from __future__ import annotations

import logging

from config import CONFIG

from .forecast import build_forecast


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    summary = build_forecast(db_path=CONFIG.db_path)

    print(f"\n=== Forecast build in {CONFIG.db_path} ===\n")
    width = max(len(k) for k in summary)
    for name, val in summary.items():
        if isinstance(val, float):
            print(f"  {name.ljust(width)}  {val:.4f}")
        elif isinstance(val, dict):
            print(f"  {name.ljust(width)}  {val}")
        else:
            print(f"  {name.ljust(width)}  {val}")


if __name__ == "__main__":
    main()
