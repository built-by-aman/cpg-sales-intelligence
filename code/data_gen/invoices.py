"""Sell-in: B2B invoices at line grain, plus dirtying + schema-drift split."""

from __future__ import annotations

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
from .utils import days_in_month, format_date_mixed, month_minus

# Probability an invoice line exists for a given (store, sku, month).
P_LINE = 0.50

# FX applied when invoice is billed in EUR (USD list-price → EUR amount).
USD_TO_EUR = 0.92

# Orphan SKUs intentionally absent from product_master.
ORPHAN_SKUS = ["GHOST-001", "GHOST-002", "GHOST-003"]


def build_invoices(
    cfg: GenConfig,
    dims: dict,
    rng: np.random.Generator,
) -> pd.DataFrame:
    products = dims["products"]
    customers = dims["customers"]
    stores = dims["stores"]
    promos = dims["promos"]
    currencies: dict[str, str] = dims["currencies"]

    sku_base = {row.sku: float(rng.uniform(1.5, 8.0)) for row in products.itertuples(index=False)}
    cat_map = dict(zip(products.sku, products.category, strict=True))
    price_map = dict(zip(products.sku, products.list_price, strict=True))
    cust_channel = dict(zip(customers.customer_id, customers.channel, strict=True))
    cust_type = dict(zip(customers.customer_id, customers.customer_type, strict=True))

    promo_idx = build_promo_index(promos)
    first_month = month_minus(cfg.end_month, cfg.n_months - 1)
    base_year = first_month.year

    store_records = [
        (s.store_id, s.customer_id, s.region) for s in stores.itertuples(index=False)
    ]

    rows = []
    inv_seq = 1
    for m_idx in range(cfg.n_months):
        month_dt = month_minus(cfg.end_month, cfg.n_months - 1 - m_idx)
        n_days = days_in_month(month_dt)

        for store_id, customer_id, region in store_records:
            currency = currencies[customer_id]
            channel = cust_channel[customer_id]
            type_weight = CUSTOMER_TYPE_WEIGHT[cust_type[customer_id]]

            for sku, base in sku_base.items():
                if rng.random() > P_LINE:
                    continue
                category = cat_map[sku]
                demand = (
                    base
                    * monthly_factor(month_dt.month, category)
                    * REGION_POPULARITY[region]
                    * yearly_trend(month_dt, base_year)
                    * promo_lift(sku, category, region, month_dt, promo_idx)
                    * type_weight
                    * float(rng.lognormal(0.0, 0.20))
                )
                qty = max(1, int(round(demand)))

                inv_id = f"INV-{inv_seq:07d}"
                inv_seq += 1
                day = int(rng.integers(1, n_days + 1))
                inv_date = month_dt.replace(day=day)

                list_p = price_map[sku]
                unit_price = round(list_p * float(rng.uniform(0.70, 1.00)), 2)
                if currency == "EUR":
                    unit_price = round(unit_price * USD_TO_EUR, 2)

                rows.append({
                    "invoice_id": inv_id,
                    "invoice_date": inv_date,
                    "customer_id": customer_id,
                    "store_id": store_id,
                    "sku": sku,
                    "quantity": float(qty),
                    "unit_price": float(unit_price),
                    "currency": currency,
                    "channel": channel,
                })

    df = pd.DataFrame(rows)
    # Returns — flip a small fraction of quantities to negative.
    n_returns = max(1, int(len(df) * cfg.return_rate))
    ret_idx = rng.choice(df.index.to_numpy(), size=n_returns, replace=False)
    df.loc[ret_idx, "quantity"] = -df.loc[ret_idx, "quantity"].abs()
    return df


def dirty_invoices(
    df: pd.DataFrame, cfg: GenConfig, rng: np.random.Generator
) -> pd.DataFrame:
    """Inject quality issues: nulls, zeros, orphans, mixed dates, duplicates."""

    # Null unit_price (~5%).
    n_null_p = int(len(df) * cfg.null_price_rate)
    if n_null_p:
        idx = rng.choice(df.index.to_numpy(), size=n_null_p, replace=False)
        df.loc[idx, "unit_price"] = np.nan

    # Null OR zero quantity (~3% total, split evenly).
    n_null_q = int(len(df) * cfg.null_qty_rate)
    if n_null_q:
        idx = rng.choice(df.index.to_numpy(), size=n_null_q, replace=False)
        half = len(idx) // 2
        df.loc[idx[:half], "quantity"] = np.nan
        df.loc[idx[half:], "quantity"] = 0.0

    # Orphan SKUs (~0.5%).
    n_orphan = max(3, int(len(df) * cfg.orphan_rate))
    idx = rng.choice(df.index.to_numpy(), size=n_orphan, replace=False)
    df.loc[idx, "sku"] = [ORPHAN_SKUS[i % len(ORPHAN_SKUS)] for i in range(len(idx))]

    # Mixed date formats — convert invoice_date (date objects) to strings.
    df["invoice_date"] = df["invoice_date"].apply(lambda d: format_date_mixed(d, rng))

    # Duplicates (~2%) — append exact copies, reset index.
    n_dups = int(len(df) * cfg.dup_rate)
    if n_dups:
        dup_idx = rng.choice(df.index.to_numpy(), size=n_dups, replace=False)
        df = pd.concat([df, df.loc[dup_idx].copy()], ignore_index=True)

    return df


def split_pos_a_b(
    df: pd.DataFrame, cfg: GenConfig
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Route a designated customer's invoices to pos_b with renamed columns."""
    mask = df["customer_id"] == cfg.pos_b_customer_id
    pos_a = df.loc[~mask].copy().reset_index(drop=True)
    pos_b = df.loc[mask].copy().reset_index(drop=True)

    pos_b = pos_b.rename(columns={
        "invoice_id":   "inv_no",
        "invoice_date": "date",
        "customer_id":  "cust_id",
        "store_id":     "store",
        "sku":          "item_sku",
        "quantity":     "qty",
        "unit_price":   "price",
        "currency":     "curr",
        # `channel` keeps its name.
    })
    return pos_a, pos_b


POS_A_COLUMNS = [
    "invoice_id", "invoice_date", "customer_id", "store_id",
    "sku", "quantity", "unit_price", "currency", "channel",
]
POS_B_COLUMNS = [
    "inv_no", "date", "cust_id", "store",
    "item_sku", "qty", "price", "curr", "channel",
]
