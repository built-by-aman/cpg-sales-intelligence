"""Sell-out: POS at store × sku × week grain.

Derived from the SAME per-(sku, region) demand the invoice generator uses,
then shaped into a consumer-sales signal:

  raw_weekly[t]   = base[sku] / 4.33
                  × monthly_factor(month(t), category)
                  × region_popularity(region)
                  × yearly_trend(t)
                  × promo_lift(sku|category, region, t)
                  × customer_type_weight(store→customer→type)

  lagged[t]       = raw_weekly[t - store_lag]              # 1..3 weeks per store
  smoothed[t]     = trailing_mean(lagged, smooth_weeks)    # consumer demand is steadier
  noisy[t]        = smoothed[t] × lognormal(0, σ)          # modest week-level noise

  units[t]        = round( noisy[t] × global_scale )
  global_scale    = target_ratio × Σ NET sell-in / Σ noisy

The global scale pins window-level conservation: cumulative POS lands at
`target_ratio` × cumulative NET sell-in (where `target_ratio` is drawn from
`[cfg.pos_target_ratio_lo, cfg.pos_target_ratio_hi]`). Weekly ratios then
swing above and below 1.0 — channel inventory builds up after each invoice
arrives at a retailer and depletes through consumer demand. That swing is
the signal `gold_sellin_vs_sellout` will surface.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .config import GenConfig
from .demand import (
    CUSTOMER_TYPE_WEIGHT,
    REGION_POPULARITY,
    build_promo_index,
    monthly_factor,
    promo_lift,
    yearly_trend,
)
from .utils import mondays_between, month_minus

RETAIL_MARKUP_LOW = 1.10
RETAIL_MARKUP_HIGH = 1.50

POS_NULL_UNITS_RATE = 0.02
POS_DUP_RATE = 0.005


def build_pos(
    cfg: GenConfig,
    dims: dict,
    rng: np.random.Generator,
    invoices_df: pd.DataFrame,
) -> pd.DataFrame:
    """Generate the POS panel. `invoices_df` is the dirtied sell-in DataFrame
    used to compute the cumulative net-sell-in target for window-level scaling."""

    products = dims["products"]
    stores = dims["stores"]
    customers = dims["customers"]
    promos = dims["promos"]

    sku_base = {
        row.sku: float(rng.uniform(1.5, 8.0))
        for row in products.itertuples(index=False)
    }
    cat_map = dict(zip(products.sku, products.category, strict=True))
    price_map = dict(zip(products.sku, products.list_price, strict=True))
    cust_type_map = dict(zip(customers.customer_id, customers.customer_type, strict=True))

    promo_idx = build_promo_index(promos)
    first_month = month_minus(cfg.end_month, cfg.n_months - 1)
    base_year = first_month.year

    last_day = month_minus(cfg.end_month, -1) - timedelta(days=1)
    weeks = mondays_between(first_month, last_day)
    n_weeks = len(weeks)
    month_keys = [w.replace(day=1) for w in weeks]

    store_records = [
        (s.store_id, s.region, cust_type_map[s.customer_id])
        for s in stores.itertuples(index=False)
    ]

    # Per-store inventory lag (1..L weeks, deterministic from rng).
    store_lag = {
        sid: int(rng.integers(cfg.pos_lag_weeks_min, cfg.pos_lag_weeks_max + 1))
        for sid, _, _ in store_records
    }

    smooth_w = cfg.pos_smooth_weeks
    sigma = cfg.pos_noise_sigma

    raw_records: list[tuple[str, str, str, float]] = []
    raw_total = 0.0

    for store_id, region, cust_type in store_records:
        type_w = CUSTOMER_TYPE_WEIGHT[cust_type]
        region_w = REGION_POPULARITY[region]

        for sku, base in sku_base.items():
            category = cat_map[sku]
            # 1) deterministic weekly demand — SAME formula as sell-in, /4.33.
            series = [
                (base / 4.33)
                * monthly_factor(month_keys[t].month, category)
                * region_w
                * yearly_trend(month_keys[t], base_year)
                * promo_lift(sku, category, region, weeks[t], promo_idx)
                * type_w
                for t in range(n_weeks)
            ]

            # 2) per-store inventory lag (front-pad with the first value).
            lag = store_lag[store_id]
            lagged = ([series[0]] * lag) + series[:-lag] if lag else list(series)

            # 3) trailing moving-average smoothing over `smooth_w` weeks.
            smoothed: list[float] = []
            window_sum = 0.0
            for t in range(n_weeks):
                window_sum += lagged[t]
                if t >= smooth_w:
                    window_sum -= lagged[t - smooth_w]
                smoothed.append(window_sum / min(t + 1, smooth_w))

            # 4) modest week-level noise; accumulate raw total for scaling.
            for t in range(n_weeks):
                val = smoothed[t] * float(rng.lognormal(0.0, sigma))
                raw_records.append((store_id, sku, weeks[t].isoformat(), val))
                raw_total += val

    # 5) global scale so cumulative POS ≈ target × cumulative NET sell-in.
    net_sellin = float(invoices_df["quantity"].dropna().sum())
    target_ratio = float(rng.uniform(cfg.pos_target_ratio_lo, cfg.pos_target_ratio_hi))
    scale = (target_ratio * net_sellin / raw_total) if raw_total > 0 else 1.0

    # 6) materialise rows (include 0-unit rows — POS panels are dense).
    rows = []
    for store_id, sku, week_str, val in raw_records:
        units = int(round(val * scale))
        if units < 0:
            units = 0
        retail_price = round(
            price_map[sku] * float(rng.uniform(RETAIL_MARKUP_LOW, RETAIL_MARKUP_HIGH)),
            2,
        )
        rows.append({
            "store_id":    store_id,
            "sku":         sku,
            "week_start":  week_str,
            "units_sold":  float(units),
            "retail_price": float(retail_price),
            "currency":    "USD",
        })
    df = pd.DataFrame(rows)

    # 7) light quality issues.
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
