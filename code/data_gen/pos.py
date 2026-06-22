"""Sell-out: POS at store × sku × week grain.

Driven by the same underlying demand as sell-in, but smoothed/shifted with its
own noise, so the two facts are related yet differ (the realistic gap).
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .config import GenConfig
from .demand import (
    REGION_POPULARITY,
    build_promo_index,
    monthly_factor,
    promo_lift,
    yearly_trend,
)
from .utils import mondays_between, month_minus

# Probability an (store, sku, week) row is recorded (POS sparsity).
P_WEEK = 0.55

# Sell-out is typically retail-priced above list. We mark up before noise.
RETAIL_MARKUP_LOW = 1.10
RETAIL_MARKUP_HIGH = 1.50

# Lighter dirtying on POS than on invoices (per the brief).
POS_NULL_UNITS_RATE = 0.02
POS_DUP_RATE = 0.005


def build_pos(
    cfg: GenConfig,
    dims: dict,
    rng: np.random.Generator,
) -> pd.DataFrame:
    products = dims["products"]
    stores = dims["stores"]
    promos = dims["promos"]

    sku_base = {row.sku: float(rng.uniform(1.5, 8.0)) for row in products.itertuples(index=False)}
    cat_map = dict(zip(products.sku, products.category, strict=True))
    price_map = dict(zip(products.sku, products.list_price, strict=True))

    promo_idx = build_promo_index(promos)
    first_month = month_minus(cfg.end_month, cfg.n_months - 1)
    base_year = first_month.year

    last_day = month_minus(cfg.end_month, -1) - timedelta(days=1)
    weeks = mondays_between(first_month, last_day)

    store_records = [
        (s.store_id, s.region) for s in stores.itertuples(index=False)
    ]

    rows = []
    for week_start in weeks:
        month_dt = week_start.replace(day=1)
        for store_id, region in store_records:
            for sku, base in sku_base.items():
                if rng.random() > P_WEEK:
                    continue
                category = cat_map[sku]
                # Weekly = monthly_base / 4.33 + own noise (wider than sell-in).
                weekly = (
                    (base / 4.33)
                    * monthly_factor(month_dt.month, category)
                    * REGION_POPULARITY[region]
                    * yearly_trend(month_dt, base_year)
                    * promo_lift(sku, category, region, week_start, promo_idx)
                    * float(rng.lognormal(0.0, 0.35))
                )
                units = max(1, int(round(weekly)))
                retail_price = round(
                    price_map[sku] * float(rng.uniform(RETAIL_MARKUP_LOW, RETAIL_MARKUP_HIGH)),
                    2,
                )
                rows.append({
                    "store_id":    store_id,
                    "sku":         sku,
                    "week_start":  week_start.isoformat(),
                    "units_sold":  float(units),
                    "retail_price": float(retail_price),
                    "currency":    "USD",
                })

    df = pd.DataFrame(rows)

    # Lighter quality issues: some nulls + occasional dupes.
    n_null = int(len(df) * POS_NULL_UNITS_RATE)
    if n_null:
        idx = rng.choice(df.index.to_numpy(), size=n_null, replace=False)
        df.loc[idx, "units_sold"] = np.nan

    n_dups = int(len(df) * POS_DUP_RATE)
    if n_dups:
        dup_idx = rng.choice(df.index.to_numpy(), size=n_dups, replace=False)
        df = pd.concat([df, df.loc[dup_idx].copy()], ignore_index=True)

    return df


POS_SELLOUT_COLUMNS = [
    "store_id", "sku", "week_start", "units_sold", "retail_price", "currency",
]
