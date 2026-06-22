"""Top-level orchestrator: writes all dimension + fact files to data/raw."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from .config import DATA_RAW, GenConfig
from .dimensions import (
    make_customer_master,
    make_product_master,
    make_promo_calendar,
    make_region_ref,
    make_store_region,
)
from .invoices import build_invoices, dirty_invoices, split_pos_a_b
from .pos import build_pos

log = logging.getLogger(__name__)


def generate_all(
    output_dir: str | Path | None = None,
    seed: int | None = None,
) -> dict[str, int]:
    """Generate all raw files. Returns a mapping of file → row count."""
    cfg = GenConfig() if seed is None else GenConfig().with_overrides(seed=seed)
    out = Path(output_dir) if output_dir is not None else DATA_RAW
    out.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(cfg.seed)

    products = make_product_master(cfg, rng)
    region_ref = make_region_ref()
    customers, currencies = make_customer_master()
    stores = make_store_region(cfg, customers, rng)
    promos = make_promo_calendar(cfg, products, rng)

    products.to_csv(out / "product_master.csv", index=False)
    region_ref.to_csv(out / "region_ref.csv", index=False)
    customers.to_csv(out / "customer_master.csv", index=False)
    stores.to_csv(out / "store_region.csv", index=False)
    promos.to_csv(out / "promo_calendar.csv", index=False)

    dims = {
        "products":   products,
        "customers":  customers,
        "stores":     stores,
        "promos":     promos,
        "currencies": currencies,
    }

    invoices = build_invoices(cfg, dims, rng)
    invoices = dirty_invoices(invoices, cfg, rng)
    pos_a, pos_b = split_pos_a_b(invoices, cfg)
    pos_a.to_csv(out / "invoices_pos_a.csv", index=False)
    pos_b.to_csv(out / "invoices_pos_b.csv", index=False)

    pos = build_pos(cfg, dims, rng, invoices_df=invoices)
    pos.to_csv(out / "pos_sellout.csv", index=False)

    counts = {
        "product_master":   len(products),
        "region_ref":       len(region_ref),
        "customer_master":  len(customers),
        "store_region":     len(stores),
        "promo_calendar":   len(promos),
        "invoices_pos_a":   len(pos_a),
        "invoices_pos_b":   len(pos_b),
        "pos_sellout":      len(pos),
    }
    log.info("generator wrote %s", counts)
    return counts
