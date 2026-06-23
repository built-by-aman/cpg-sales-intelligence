"""End-to-end pipeline: data_gen → bronze → silver → gold → forecasting."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from data_gen import generate_all
from forecasting import build_forecast
from ingestion import build_bronze
from transform import build_gold, build_silver

log = logging.getLogger(__name__)


def build_all(
    db_path: str | Path,
    raw_dir: str | Path,
    *,
    seed: int | None = None,
) -> dict:
    """Run every step in order. Returns a per-step timing + counts summary."""
    db_path = Path(db_path)
    raw_dir = Path(raw_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    summary: dict = {"steps": []}

    def _run(name: str, fn):
        t0 = time.perf_counter()
        log.info("pipeline: %s …", name)
        result = fn()
        elapsed = round(time.perf_counter() - t0, 2)
        log.info("pipeline: %s done in %.2fs", name, elapsed)
        summary["steps"].append({
            "step": name,
            "seconds": elapsed,
            "result": result,
        })

    _run("data_gen",      lambda: generate_all(output_dir=raw_dir, seed=seed))
    _run("ingestion",     lambda: build_bronze(db_path=db_path, raw_dir=raw_dir))
    _run("transform.silver", lambda: build_silver(db_path=db_path)["table_counts"])
    _run("transform.gold",   lambda: build_gold(db_path=db_path))
    _run("forecasting",   lambda: build_forecast(db_path=db_path))

    summary["db_path"] = str(db_path)
    summary["raw_dir"] = str(raw_dir)
    summary["total_seconds"] = round(sum(s["seconds"] for s in summary["steps"]), 2)
    return summary
